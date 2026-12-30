#!/usr/bin/env python3
"""Sync scoped Antigravity CLI agent profiles into a managed user-level plugin.

Usage:
    python3 sync_agy_agents.py [--check] [--dry-run] [--force]
                               [--out-dir ~/.gemini/config/plugins/<skill>]
                               [--config ~/.gemini/config/<skill>.json]
                               [--<review-skill>-dir <path>]
                               [--print-start-args {coordinator,worker}]
                               [--mcp NAME ...]

Renders the Antigravity (`agy`) custom agent profiles managed by this skill
(`<skill>-coordinator`, `<skill>-worker`, one `<skill>-worker-<mcp>` per entry
in `mcps`, and one read-only
`<skill>-<review-skill>-<lens>` wrapper per lens of each companion review skill
in `REVIEW_SKILLS`, embedding that skill's `references/reviewer-contract.md`
and `references/lenses/<lens>.md`) as an Antigravity plugin named after the
skill (`plugin.json` plus `agents/*.md`) under
`~/.gemini/config/plugins/<skill>/`. Antigravity discovers that folder at user
level, so nothing is written into task git worktrees. Plugin agents are
selected by bare name (no `<plugin>:` namespace), hence the `<skill>-` prefix.

`--print-start-args <role>` verifies the plugin is synced and enabled, then
prints the startup flags for that role on one line (`--agent <skill>-<role>`).
For `worker`, `--mcp <name>...` selects `<skill>-worker-<name>` (or auto-writes
`<skill>-worker+<sorted-names>` when combining several).

Optional per-machine extras live in `<out-dir>/../../<skill>.json` (default
`~/.gemini/config/<skill>.json`, or `--config <path>`):

    {"extra_tools": {"shared": [], "coordinator": [], "worker": []},
     "mcps": {"figma": {"mcp_config": [], "extra_tools": []}}}

`extra_tools` are exact Antigravity tool names appended to the role's `tools`
allowlist (for example `search_web`). Antigravity refuses to start an agent
whose allowlist names an unknown tool. `mcps.<name>.mcp_config` are paths to
`{"mcpServers": {...}}` JSON files the person maintains. Antigravity profiles
cannot reference them, so their server definitions, secrets included, are
copied into the frontmatter of that entry's worker profiles, which are written
readable by the owner only. A profile gets all tools of each server it lists.

Role profiles list the `ai-memory` server of `<out-dir>/../../mcp_config.json`
by name by default, so nothing is copied; `"ai_memory": false` in the config
turns this off.

Each managed `.md` file embeds an HTML provenance comment immediately after its
YAML frontmatter (`<!-- <skill>-managed: sha256=<digest> -->`).

Exit codes:
    0  All managed files synced (or verified up-to-date under --check).
    1  Missing or stale files under --check, a plugin the person disabled
       (`agy plugin disable <skill>`), or config/lens/template/I/O error.
    2  Hand-edited/unmanaged conflict in --out-dir (rerun with --force), or
       unsafe symlink/non-directory/non-regular target refused.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Iterable

# Shared with the copies of this script shipped by multi-implement and
# multi-review, apart from these constants and the `mcps` support.
SKILL_NAME = "multi-implement-lite"
REVIEW_SKILLS: tuple[str, ...] = ()

SKILL_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = SKILL_DIR / "references" / "agy-agents"
DEFAULT_OUT_DIR = Path.home() / ".gemini" / "config" / "plugins" / SKILL_NAME
CONFIG_FILENAME = f"{SKILL_NAME}.json"
PLUGIN_STATE_FILENAME = "config.json"
ROLES = ("coordinator", "worker")
CONFIG_KEYS = frozenset({"ai_memory", "extra_tools", "mcps"})
MCP_ENTRY_KEYS = frozenset({"mcp_config", "extra_tools"})
MCP_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
PRIVATE_MODE = 0o600
CONFIG_ROLE_KEYS = frozenset({"shared", *ROLES})
TIER_MODELS = {"flagship": "pro", "fast/balanced": "flash"}
PLUGIN_MANIFEST = "plugin.json"
MEMORY_SERVER = "ai-memory"

TOOL_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,127}$")
LENS_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
LENS_TIER_RE = re.compile(r"^-\s*\*\*Tier\*\*:\s*`(flagship|fast/balanced)`\s*$", re.M)
PROVENANCE_RE = re.compile(
    r"\A(---\n.*?\n---\n)<!-- " + re.escape(SKILL_NAME) + r"-managed: sha256=([0-9a-f]{64}) -->\n",
    re.S,
)
FRONTMATTER_SPLIT_RE = re.compile(r"\A(---\n.*?\n---\n)", re.S)
PLACEHOLDER_RE = re.compile(r"\{\{([A-Z_]+)\}\}")


class SyncError(Exception):
    """Raised when config, lens lookup, or template rendering fails."""


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_tool_id(tool: object, source: str) -> str:
    """Validate an Antigravity tool name against wildcards, patterns, and YAML injection."""
    if not isinstance(tool, str) or not TOOL_ID_RE.match(tool):
        raise SyncError(f"invalid tool identifier from {source}: {tool!r}")
    return tool


def config_root(out_dir: Path) -> Path:
    """Return the Antigravity config directory two levels above the plugin directory."""
    return Path(os.path.abspath(os.fspath(out_dir.expanduser()))).parent.parent


def resolve_config_path(out_dir: Path, config_path: Path | None) -> tuple[Path, bool]:
    """Return (config_path, required) for the per-machine extras configuration."""
    if config_path is not None:
        return config_path.expanduser(), True
    return config_root(out_dir) / CONFIG_FILENAME, False


def read_mcp_servers(path: object, source: str) -> dict[str, dict]:
    """Read the server definitions of one MCP JSON file; errors never quote its contents."""
    if not isinstance(path, str) or not path:
        raise SyncError(f"invalid path from {source}: {path!r}")
    resolved = Path(path).expanduser()
    if not resolved.is_file():
        raise SyncError(f"MCP config file from {source} not found: '{resolved}'")
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as err:
        raise SyncError(f"cannot read MCP config file '{resolved}': {err}") from err
    except json.JSONDecodeError as err:
        raise SyncError(f"invalid JSON in MCP config file '{resolved}': {err}") from err
    servers = payload.get("mcpServers") if isinstance(payload, dict) else None
    if not isinstance(servers, dict) or not servers:
        raise SyncError(f"MCP config file '{resolved}' must contain a non-empty 'mcpServers' object")
    for name, definition in servers.items():
        if not name or not isinstance(definition, dict):
            raise SyncError(f"invalid MCP server {name!r} in '{resolved}'")
        if definition.get("name", name) != name:
            raise SyncError(f"MCP server {name!r} in '{resolved}' has a different 'name' field")
    return servers


def merge_servers(target: dict[str, dict], servers: dict[str, dict], source: str) -> None:
    for name, definition in servers.items():
        if target.setdefault(name, definition) != definition:
            raise SyncError(f"conflicting definitions of MCP server {name!r} in {source}")


def load_mcps(block: object, config_path: Path) -> dict[str, dict]:
    """Validate the `mcps` map into {name: {"extra_tools": [...], "servers": {...}}}."""
    if not isinstance(block, dict):
        raise SyncError(f"'mcps' in '{config_path}' must be a JSON object")
    mcps: dict[str, dict] = {}
    for mcp_name, entry in block.items():
        if not MCP_NAME_RE.match(mcp_name):
            raise SyncError(f"invalid MCP name in '{config_path}': {mcp_name!r}")
        if not isinstance(entry, dict):
            raise SyncError(f"'mcps.{mcp_name}' in '{config_path}' must be a JSON object")
        unknown_entry = sorted(set(entry) - MCP_ENTRY_KEYS)
        if unknown_entry:
            raise SyncError(
                f"unknown key(s) in 'mcps.{mcp_name}' of '{config_path}': {', '.join(unknown_entry)}"
            )
        for field in MCP_ENTRY_KEYS:
            if not isinstance(entry.get(field, []), list):
                raise SyncError(
                    f"'mcps.{mcp_name}.{field}' in '{config_path}' must be a JSON array"
                )
        servers: dict[str, dict] = {}
        source = f"{config_path} (mcps.{mcp_name}.mcp_config)"
        for path in entry.get("mcp_config", []):
            merge_servers(servers, read_mcp_servers(path, source), source)
        source = f"{config_path} (mcps.{mcp_name}.extra_tools)"
        tools = [validate_tool_id(item, source) for item in entry.get("extra_tools", [])]
        mcps[mcp_name] = {"extra_tools": list(dict.fromkeys(tools)), "servers": servers}
    return mcps


def load_config(config_path: Path, *, required: bool) -> dict[str, object]:
    """Load and validate {role: {"extra_tools": [...]}, "mcps": {...}}."""
    empty: dict[str, object] = {**{role: {"extra_tools": []} for role in ROLES}, "mcps": {}}
    try:
        raw = config_path.read_text(encoding="utf-8")
    except FileNotFoundError as err:
        if required:
            raise SyncError(f"config file not found: '{config_path}'") from err
        return empty
    except (OSError, UnicodeDecodeError) as err:
        raise SyncError(f"cannot read config file '{config_path}': {err}") from err

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as err:
        raise SyncError(f"invalid JSON in config file '{config_path}': {err}") from err
    if not isinstance(payload, dict):
        raise SyncError(f"config file '{config_path}' must contain a JSON object")

    unknown_top = sorted(set(payload) - CONFIG_KEYS)
    if unknown_top:
        raise SyncError(f"unknown key(s) in '{config_path}': {', '.join(unknown_top)}")
    if not isinstance(payload.get("ai_memory", True), bool):
        raise SyncError(f"'ai_memory' in '{config_path}' must be true or false")

    block = payload.get("extra_tools", {})
    if not isinstance(block, dict):
        raise SyncError(f"'extra_tools' in '{config_path}' must be a JSON object")
    unknown_roles = sorted(set(block) - CONFIG_ROLE_KEYS)
    if unknown_roles:
        raise SyncError(
            f"unknown extra_tools key(s) in '{config_path}': {', '.join(unknown_roles)}"
        )
    parsed: dict[str, list[str]] = {}
    for key in ("shared", *ROLES):
        items = block.get(key, [])
        if not isinstance(items, list):
            raise SyncError(f"'extra_tools.{key}' in '{config_path}' must be a JSON array")
        source = f"{config_path} (extra_tools.{key})"
        parsed[key] = [validate_tool_id(item, source) for item in items]

    result: dict[str, object] = {
        role: {"extra_tools": list(dict.fromkeys(parsed["shared"] + parsed[role]))}
        for role in ROLES
    }
    result["mcps"] = load_mcps(payload.get("mcps", {}), config_path)
    return result


def plugin_disabled(out_dir: Path) -> bool:
    """Report whether the person disabled this plugin with `agy plugin disable <skill>`.

    Antigravity records that as `plugins.<name>.enabled: false` in the
    `config.json` two levels above the plugin directory.
    """
    state_path = config_root(out_dir) / PLUGIN_STATE_FILENAME
    try:
        raw = state_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError) as err:
        raise SyncError(f"cannot read Antigravity plugin state '{state_path}': {err}") from err
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as err:
        raise SyncError(f"invalid JSON in Antigravity plugin state '{state_path}': {err}") from err
    plugins = payload.get("plugins") if isinstance(payload, dict) else None
    entry = plugins.get(SKILL_NAME) if isinstance(plugins, dict) else None
    return isinstance(entry, dict) and entry.get("enabled") is False


def require_enabled(out_dir: Path) -> None:
    if plugin_disabled(out_dir):
        raise SyncError(
            f"managed plugin '{SKILL_NAME}' is disabled; ask the person before running "
            f"`agy plugin enable {SKILL_NAME}`"
        )


def format_extra_tools(tools: Iterable[str], *, source: str) -> str:
    """Validate, deduplicate, and format entries appended to a `tools: [...]` list."""
    unique = dict.fromkeys(validate_tool_id(item, source) for item in tools)
    return "".join(f", {tool}" for tool in unique)


def load_review_lenses(skill_dir: Path, *, skill_name: str) -> dict[str, tuple[str, str]]:
    """Load (tier, body) for every lens guide in <skill-dir>/references/lenses/*.md."""
    lenses_dir = skill_dir / "references" / "lenses"
    if not lenses_dir.is_dir():
        raise SyncError(
            f"companion {skill_name} lenses directory not found at '{lenses_dir}' "
            f"(install '{skill_name}' alongside '{SKILL_NAME}' or pass --{skill_name}-dir)"
        )

    try:
        lens_files = sorted(p for p in lenses_dir.glob("*.md") if p.is_file())
    except OSError as err:
        raise SyncError(f"cannot list lenses directory '{lenses_dir}': {err}") from err
    if not lens_files:
        raise SyncError(f"no lens guide (.md) files found in '{lenses_dir}'")

    lenses: dict[str, tuple[str, str]] = {}
    for lens_path in lens_files:
        lens_name = lens_path.stem
        if not LENS_NAME_RE.match(lens_name):
            raise SyncError(f"invalid lens filename '{lens_path.name}' in '{lenses_dir}'")
        try:
            body = lens_path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as err:
            raise SyncError(f"cannot read lens guide '{lens_path}': {err}") from err
        tier_match = LENS_TIER_RE.search(body)
        if not tier_match:
            raise SyncError(
                f"lens guide '{lens_path}' is missing '- **Tier**: `flagship`' or '- **Tier**: `fast/balanced`'"
            )
        lenses[lens_name] = (tier_match.group(1), body)
    return lenses


def load_reviewer_contract(skill_dir: Path, *, skill_name: str) -> str:
    """Load the shared <skill-dir>/references/reviewer-contract.md embedded in every lens profile."""
    contract_path = skill_dir / "references" / "reviewer-contract.md"
    if not contract_path.is_file():
        raise SyncError(
            f"companion {skill_name} reviewer contract not found at '{contract_path}' "
            f"(install '{skill_name}' alongside '{SKILL_NAME}' or pass --{skill_name}-dir)"
        )
    try:
        return contract_path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as err:
        raise SyncError(f"cannot read reviewer contract '{contract_path}': {err}") from err


def read_template(templates_dir: Path, name: str) -> str:
    path = templates_dir / name
    if not path.is_file():
        raise SyncError(f"missing Antigravity agent template: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise SyncError(f"cannot read Antigravity agent template '{path}': {err}") from err


def render_with_provenance(template: str, values: dict[str, str]) -> str:
    stripped_template = PLACEHOLDER_RE.sub("", template)
    if "{{" in stripped_template or "}}" in stripped_template:
        raise SyncError("malformed '{{' or '}}' placeholder in agent template")

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise SyncError(f"missing template value '{key}'")
        return values[key]

    unmarked = PLACEHOLDER_RE.sub(replace, template).strip() + "\n"
    fm_match = FRONTMATTER_SPLIT_RE.match(unmarked)
    if not fm_match:
        raise SyncError("rendered agent profile is missing leading YAML frontmatter")
    digest = sha256(unmarked)
    header = fm_match.group(1)
    rest = unmarked[fm_match.end():]
    return f"{header}<!-- {SKILL_NAME}-managed: sha256={digest} -->\n{rest}"


def plugin_manifest() -> str:
    return (
        json.dumps(
            {
                "name": SKILL_NAME,
                "version": "1.0.0",
                "description": (
                    f"Managed {SKILL_NAME} Herdr agent profiles generated by "
                    "sync_agy_agents.py; do not edit."
                ),
            },
            indent=2,
        )
        + "\n"
    )


def memory_enabled(config_path: Path) -> bool:
    """The off switch: `"ai_memory": false` in the already validated host config."""
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    return payload.get("ai_memory", True)


def plan_memory(config_path: Path, out_dir: Path) -> tuple[bool, str]:
    """Return (whether role profiles name the global server, warning)."""
    if not memory_enabled(config_path):
        return False, ""
    global_config = config_root(out_dir) / "mcp_config.json"
    try:
        payload = json.loads(global_config.read_text(encoding="utf-8"))
        found = isinstance(payload["mcpServers"][MEMORY_SERVER], dict)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
        found = False
    if found:
        return True, ""
    return False, (
        f"warning: no '{MEMORY_SERVER}' MCP server in '{global_config}'; agents start without "
        "ai-memory (register it under `mcpServers` in that file)"
    )


def mcp_servers_block(servers: dict[str, dict]) -> str:
    """Frontmatter `mcpServers` list; an entry with only a name refers to agy's global config."""
    # JSON is valid YAML flow syntax and keeps every value escaped on one line.
    block = "".join(
        f"\n  - {json.dumps({'name': name, **definition})}"
        for name, definition in servers.items()
    )
    return f"\nmcpServers:{block}" if block else ""


def build_expected_files(
    *,
    review_dirs: dict[str, Path],
    templates_dir: Path = TEMPLATES_DIR,
    extra_tools: dict[str, Iterable[str]] | None = None,
    mcps: dict[str, dict] | None = None,
    mcp_combos: Iterable[tuple[str, ...]] = (),
    memory: bool = False,
) -> dict[str, str]:
    """Render every managed plugin file in memory, keyed by path relative to --out-dir."""
    extra_tools = extra_tools or {}
    mcps = mcps or {}
    files: dict[str, str] = {PLUGIN_MANIFEST: plugin_manifest()}

    memory_block = mcp_servers_block({MEMORY_SERVER: {}} if memory else {})
    for role in ROLES:
        extras = format_extra_tools(extra_tools.get(role, ()), source=f"{role} extra_tools")
        agent_name = f"{SKILL_NAME}-{role}"
        files[f"agents/{agent_name}.md"] = render_with_provenance(
            read_template(templates_dir, f"{role}.md"),
            {"AGENT_NAME": agent_name, "EXTRA_TOOLS": extras, "MCP_SERVERS": memory_block},
        )

    worker_template = read_template(templates_dir, "worker.md")
    selections = [(f"-{name}", (name,)) for name in sorted(mcps)]
    for combo in mcp_combos:
        names = tuple(sorted(dict.fromkeys(combo)))
        selections.append(("+" + "+".join(names), names))
    for suffix, names in selections:
        agent_name = f"{SKILL_NAME}-worker{suffix}"
        tools = list(extra_tools.get("worker", ()))
        servers: dict[str, dict] = {}
        for name in names:
            tools.extend(mcps[name]["extra_tools"])
            merge_servers(servers, mcps[name]["servers"], f"mcps {', '.join(names)}")
        if memory:
            servers.setdefault(MEMORY_SERVER, {})
        files[f"agents/{agent_name}.md"] = render_with_provenance(
            worker_template,
            {
                "AGENT_NAME": agent_name,
                "EXTRA_TOOLS": format_extra_tools(tools, source=f"mcps {', '.join(names)}"),
                "MCP_SERVERS": mcp_servers_block(servers),
            },
        )

    for skill_name in REVIEW_SKILLS:
        template = read_template(templates_dir, f"{skill_name}-lens.md")
        skill_dir = review_dirs[skill_name]
        lenses = load_review_lenses(skill_dir, skill_name=skill_name)
        contract = load_reviewer_contract(skill_dir, skill_name=skill_name)
        for lens_name, (tier, lens_body) in sorted(lenses.items()):
            agent_name = f"{SKILL_NAME}-{skill_name}-{lens_name}"
            files[f"agents/{agent_name}.md"] = render_with_provenance(
                template,
                {
                    "AGENT_NAME": agent_name,
                    "LENS_NAME": lens_name,
                    "TIER": tier,
                    "MODEL": TIER_MODELS[tier],
                    "CONTRACT": contract,
                    "LENS_BODY": lens_body,
                },
            )
    return files


def inspect_target(path: Path, expected_text: str) -> tuple[str, str]:
    """Inspect a managed target path.

    Returns (status, detail) where status is one of:
      - 'ok': matches expected_text
      - 'missing': file does not exist
      - 'stale': untouched managed file with older content
      - 'conflict': unmanaged or hand-edited regular file (overwritable with --force)
      - 'unsafe': symlink or directory at target path, or a symlink/non-directory
        parent (never overwritten)
    """
    parent = path.parent
    if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
        return "unsafe", f"{parent} (symlink or non-directory parent refused)"
    if path.is_symlink():
        return "unsafe", f"{path} (symlink target refused)"
    if not path.exists():
        return "missing", str(path)
    if not path.is_file():
        return "unsafe", f"{path} (not a regular file)"

    try:
        disk_text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return "conflict", f"{path} (non-UTF-8 file not generated by sync_agy_agents.py)"
    except OSError as err:
        raise SyncError(f"cannot read '{path}': {err}") from err

    if disk_text == expected_text:
        return "ok", str(path)

    if path.suffix == ".json":
        # JSON cannot carry the provenance comment: an older manifest that still
        # names this plugin is ours; anything else is somebody else's file.
        try:
            payload = json.loads(disk_text)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and payload.get("name") == SKILL_NAME:
            return "stale", str(path)
        return "conflict", f"{path} (unmanaged file not generated by sync_agy_agents.py)"

    prov = PROVENANCE_RE.match(disk_text)
    if not prov:
        return "conflict", f"{path} (unmanaged file not generated by sync_agy_agents.py)"
    unmarked_disk = prov.group(1) + disk_text[prov.end():]
    if sha256(unmarked_disk) != prov.group(2):
        return "conflict", f"{path} (hand-edited since last sync)"
    return "stale", str(path)


def inspect_all(expected: dict[str, str], out_dir: Path) -> dict[str, tuple[str, str]]:
    statuses: dict[str, tuple[str, str]] = {}
    for relpath in sorted(expected):
        parts = relpath.split("/")
        if len(parts) > 2 or any(part in ("", ".", "..") or "\\" in part for part in parts):
            raise SyncError(f"unsafe managed filename: {relpath!r}")
        status, detail = inspect_target(out_dir / relpath, expected[relpath])
        if status == "ok" and is_private(relpath) and (out_dir / relpath).stat().st_mode & 0o077:
            status, detail = "stale", f"{detail} (readable by others)"
        statuses[relpath] = (status, detail)
    return statuses


def is_private(relpath: str) -> bool:
    """Per-MCP worker profiles can embed secrets."""
    return relpath.startswith((f"agents/{SKILL_NAME}-worker-", f"agents/{SKILL_NAME}-worker+"))


def current_file_mode() -> int:
    umask = os.umask(0o077)
    os.umask(umask)
    return 0o666 & ~umask


def atomic_write(path: Path, content: str, mode: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    except OSError as err:
        raise SyncError(f"cannot create temporary file in '{path.parent}': {err}") from err
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException as err:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        if isinstance(err, OSError):
            raise SyncError(f"cannot write '{path}': {err}") from err
        raise


def out_dir_is_unsafe(out_dir: Path) -> bool:
    return out_dir.is_symlink() or (out_dir.exists() and not out_dir.is_dir())


def sync_files(
    expected: dict[str, str],
    *,
    out_dir: Path,
    check: bool = False,
    dry_run: bool = False,
    force: bool = False,
) -> int:
    if out_dir_is_unsafe(out_dir):
        print(
            f"error: output directory '{out_dir}' is a symlink or not a directory",
            file=sys.stderr,
        )
        return 2

    statuses = inspect_all(expected, out_dir)

    unsafe = sorted({detail for status, detail in statuses.values() if status == "unsafe"})
    if unsafe:
        print("error: unsafe target path(s) in output directory:", file=sys.stderr)
        for item in unsafe:
            print(f"  {item}", file=sys.stderr)
        return 2

    conflicts = [detail for status, detail in statuses.values() if status == "conflict"]
    if conflicts and (check or not force):
        print(
            "hand edits or unmanaged files detected; rerun with --force after reviewing them:",
            file=sys.stderr,
        )
        for item in conflicts:
            print(f"  {item}", file=sys.stderr)
        return 2

    agents_dir = out_dir / "agents"
    if agents_dir.is_dir():
        try:
            existing_entries = sorted(agents_dir.iterdir())
        except OSError as err:
            raise SyncError(f"cannot list output directory '{agents_dir}': {err}") from err
        for existing in existing_entries:
            if (
                f"agents/{existing.name}" not in expected
                and existing.name.endswith(".md")
                and existing.is_file()
                and not existing.is_symlink()
            ):
                try:
                    text = existing.read_text(encoding="utf-8", errors="replace")
                except OSError as err:
                    raise SyncError(f"cannot read '{existing}': {err}") from err
                if PROVENANCE_RE.match(text):
                    print(
                        f"stale  {existing} was generated by an older {SKILL_NAME} version; "
                        "delete it if obsolete"
                    )

    if check:
        drift = False
        for relpath in sorted(expected):
            status, _ = statuses[relpath]
            print(f"{status:<7} {out_dir / relpath}")
            if status != "ok":
                drift = True
        if not drift:
            require_enabled(out_dir)
        return 1 if drift else 0

    mode = current_file_mode()
    for relpath in sorted(expected):
        status, _ = statuses[relpath]
        target = out_dir / relpath
        if status == "ok":
            print(f"ok     {target}")
        elif dry_run:
            print(f"would write  {target} ({status})")
        else:
            atomic_write(
                target, expected[relpath], PRIVATE_MODE if is_private(relpath) else mode
            )
            print(f"write  {target}")
    require_enabled(out_dir)
    return 0


def start_args(
    role: str,
    expected: dict[str, str],
    *,
    out_dir: Path,
    agent_name: str | None = None,
    auto_write_relpath: str | None = None,
) -> str:
    """Return the one-line startup flags for a role, refusing an unsynced or disabled plugin."""
    if role not in ROLES:
        raise SyncError(f"unknown role: {role!r}")
    statuses = {} if out_dir_is_unsafe(out_dir) else inspect_all(expected, out_dir)
    not_ok = (
        ["<out-dir>"]
        if out_dir_is_unsafe(out_dir)
        else [
            rel
            for rel, (status, _) in statuses.items()
            if status != "ok" and rel != auto_write_relpath
        ]
    )
    if not_ok:
        raise SyncError(
            f"managed plugin in '{out_dir}' is not synced ({', '.join(not_ok)}); "
            "run sync_agy_agents.py --check first"
        )
    require_enabled(out_dir)
    if auto_write_relpath is not None:
        status, detail = statuses[auto_write_relpath]
        if status in ("conflict", "unsafe"):
            raise SyncError(f"cannot auto-write '{out_dir / auto_write_relpath}': {detail}")
        if status in ("missing", "stale"):
            atomic_write(out_dir / auto_write_relpath, expected[auto_write_relpath], PRIVATE_MODE)
    return f"--agent {agent_name or f'{SKILL_NAME}-{role}'}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"target managed plugin directory (default: ~/.gemini/config/plugins/{SKILL_NAME})",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help=f"path to machine-local JSON config (default: <out-dir>/../../{CONFIG_FILENAME})",
    )
    for skill_name in REVIEW_SKILLS:
        parser.add_argument(
            f"--{skill_name}-dir",
            type=Path,
            default=SKILL_DIR.parent / skill_name,
            help=f"path to companion {skill_name} skill directory",
        )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify managed files are present, unedited, current, and enabled; write nothing",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report planned writes without modifying disk",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite hand-edited or pre-existing unmanaged files at managed paths",
    )
    parser.add_argument(
        "--print-start-args",
        choices=ROLES,
        metavar="ROLE",
        help="verify the plugin is synced and print one role's startup flags (coordinator or worker)",
    )
    parser.add_argument(
        "--mcp",
        action="append",
        default=[],
        metavar="NAME",
        help="enable an entry from config mcps.<NAME> for worker (repeatable)",
    )
    return parser


def resolve_selected_mcps(
    requested: Iterable[str],
    mcps: dict[str, dict],
    config_path: Path,
) -> list[str]:
    selected = list(dict.fromkeys(requested))
    for name in selected:
        if not MCP_NAME_RE.match(name):
            raise SyncError(f"invalid --mcp name: {name!r}")
        if name not in mcps:
            raise SyncError(f"unknown MCP '{name}' (not defined in mcps of '{config_path}')")
    return selected


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config_path, config_required = resolve_config_path(args.out_dir, args.config)
        config = load_config(config_path, required=config_required)
        mcps: dict[str, dict] = config["mcps"]  # type: ignore[assignment]
        selected_mcps = resolve_selected_mcps(args.mcp, mcps, config_path)
        if selected_mcps and args.print_start_args == "coordinator":
            raise SyncError("--mcp is only supported with --print-start-args worker")
        combos = (tuple(sorted(selected_mcps)),) if len(selected_mcps) >= 2 else ()
        memory, warning = plan_memory(config_path, args.out_dir)
        if warning and not args.print_start_args:
            print(warning, file=sys.stderr)
        expected = build_expected_files(
            review_dirs={
                name: getattr(args, f"{name.replace('-', '_')}_dir") for name in REVIEW_SKILLS
            },
            extra_tools={role: config[role]["extra_tools"] for role in ROLES},  # type: ignore[index]
            memory=memory,
            mcps=mcps,
            mcp_combos=combos,
        )
        if args.print_start_args:
            agent_name: str | None = None
            auto_write_relpath: str | None = None
            if len(selected_mcps) == 1:
                agent_name = f"{SKILL_NAME}-worker-{selected_mcps[0]}"
            elif selected_mcps:
                agent_name = f"{SKILL_NAME}-worker+" + "+".join(sorted(selected_mcps))
                auto_write_relpath = f"agents/{agent_name}.md"
            print(
                start_args(
                    args.print_start_args,
                    expected,
                    out_dir=args.out_dir,
                    agent_name=agent_name,
                    auto_write_relpath=auto_write_relpath,
                )
            )
            return 0
        return sync_files(
            expected,
            out_dir=args.out_dir,
            check=args.check,
            dry_run=args.dry_run,
            force=args.force,
        )
    except SyncError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

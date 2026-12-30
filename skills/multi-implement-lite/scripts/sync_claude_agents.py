#!/usr/bin/env python3
"""Sync scoped Claude Code agent profiles into a managed session-only plugin.

Usage:
    python3 sync_claude_agents.py [--check] [--dry-run] [--force]
                                  [--out-dir ~/.claude/<skill>/plugin]
                                  [--config ~/.claude/<skill>.json]
                                  [--<review-skill>-dir <path>]
                                  [--print-start-args {coordinator,worker}]
                                  [--mcp NAME ...]

Renders the Claude Code custom agent profiles managed by this skill
(`coordinator`, `worker`, one `worker-<mcp>` per entry in `mcps`, the read-only `bulk-reader` sub-agent, and one read-only `<review-skill>-<lens>` wrapper per
lens of each companion review skill in `REVIEW_SKILLS`, embedding that skill's
`references/reviewer-contract.md` and `references/lenses/<lens>.md`) as a
Claude Code plugin named after the skill (`.claude-plugin/plugin.json`,
`agents/*.md`, and the `hooks/context_guard.py` script the manifest registers) under
`~/.claude/<skill>/plugin/`. The plugin is loaded per
session with `--plugin-dir`, so nothing is written to `~/.claude/agents/` or
into task git worktrees, and no other Claude session sees the profiles.

`--print-start-args <role>` verifies the plugin is synced and prints the
startup flags for that role on one line
(`--plugin-dir <out-dir> --agent <skill>:<role> --strict-mcp-config`, and the
`--autocompact` window, plus `--mcp-config <path>...` when the machine-local
config opts that role in).
For `worker`, `--mcp <name>...` selects `worker-<name>` (or auto-writes
`worker+<sorted-names>` when combining multiple MCPs) and appends the named
entries' `--mcp-config` and companion `--plugin-dir` flags.

Optional per-machine extras live in `<out-dir>/../../<skill>.json` (default
`~/.claude/<skill>.json`, or `--config <path>`):

    {"extra_tools": {"shared": [], "coordinator": [], "worker": []},
     "mcp_config":  {"shared": [], "coordinator": [], "worker": []},
     "mcps": {"figma": {"mcp_config": [], "extra_tools": [], "plugin_dir": []}}}

`extra_tools` are tool names appended to the role's `tools` allowlist
(built-ins such as `WebSearch`, `mcp__<server>__<tool>`, or server-level
wildcards `mcp__<server>__*`). `mcp_config` are paths to MCP JSON files the
person maintains; they are only checked for existence and passed through as
`--mcp-config` flags, never read or copied. `plugin_dir` are companion plugin
directories (supporting a `*` version glob resolved to the newest matching
directory) emitted as extra `--plugin-dir` flags.

The person's user-scope `ai-memory` server (`~/.claude.json`) is given to the
role profiles by default: the entry is copied to `mcp/ai-memory.json` in
--out-dir, readable by the owner only. An `ai-memory` server in a configured
`mcp_config` wins; `"ai_memory": false` in the config turns this off.

Each managed `.md` file embeds an HTML provenance comment immediately after its
YAML frontmatter (`<!-- <skill>-managed: sha256=<digest> -->`); the hook script
carries the same marker as a `#` comment after its shebang line.

Exit codes:
    0  All managed files synced (or verified up-to-date under --check).
    1  Missing or stale files under --check, or config/lens/template/I/O error.
    2  Hand-edited/unmanaged conflict in --out-dir (rerun with --force), or
       unsafe symlink/non-directory/non-regular target refused.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Iterable

# multi-implement and multi-review ship copies of this script. This one also
# manages the bulk-reader agent, the context guard hooks, and the auto-compact window.
SKILL_NAME = "multi-implement-lite"
REVIEW_SKILLS: tuple[str, ...] = ()

SKILL_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = SKILL_DIR / "references" / "claude-agents"
DEFAULT_OUT_DIR = Path.home() / ".claude" / SKILL_NAME / "plugin"
CONFIG_FILENAME = f"{SKILL_NAME}.json"
ROLES = ("coordinator", "worker")
CONFIG_KEYS = frozenset({"ai_memory", "extra_tools", "mcp_config", "mcps"})
MCP_ENTRY_KEYS = frozenset({"extra_tools", "mcp_config", "plugin_dir"})
CONFIG_ROLE_KEYS = frozenset({"shared", *ROLES})
TIER_MODELS = {"flagship": "opus", "fast/balanced": "sonnet"}
PLUGIN_MANIFEST = ".claude-plugin/plugin.json"
MEMORY_SERVER = "ai-memory"
MEMORY_TOOLS = f"mcp__{MEMORY_SERVER}__*"
MEMORY_MCP_FILE = f"mcp/{MEMORY_SERVER}.json"
PRIVATE_MODE = 0o600
SUBAGENTS = ("bulk-reader",)
HOOK_SCRIPT = "hooks/context_guard.py"
HOOK_SOURCE = SKILL_DIR / "scripts" / "context_guard.py"
# Every managed session compacts its context at this many tokens.
AUTOCOMPACT_WINDOW = "150k"

TOOL_ID_RE = re.compile(
    r"^(?:[A-Za-z][A-Za-z0-9_.-]{0,127}|mcp__[A-Za-z0-9_.-]{1,120}__\*)$"
)
MCP_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
SAFE_PATH_RE = re.compile(r"^/[A-Za-z0-9_./@+-]+$")
SAFE_GLOB_RE = re.compile(r"^/[A-Za-z0-9_./@+*-]+$")
LENS_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
LENS_TIER_RE = re.compile(r"^-\s*\*\*Tier\*\*:\s*`(flagship|fast/balanced)`\s*$", re.M)
PROVENANCE_RE = re.compile(
    r"\A(---\n.*?\n---\n)<!-- " + re.escape(SKILL_NAME) + r"-managed: sha256=([0-9a-f]{64}) -->\n",
    re.S,
)
SCRIPT_PROVENANCE_RE = re.compile(
    r"\A(#![^\n]*\n)# " + re.escape(SKILL_NAME) + r"-managed: sha256=([0-9a-f]{64})\n"
)
FRONTMATTER_SPLIT_RE = re.compile(r"\A(---\n.*?\n---\n)", re.S)
PLACEHOLDER_RE = re.compile(r"\{\{([A-Z_]+)\}\}")


class SyncError(Exception):
    """Raised when config, lens lookup, or template rendering fails."""


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_tool_id(tool: object, source: str) -> str:
    """Validate a Claude tool name against wildcards, patterns, and YAML injection."""
    if not isinstance(tool, str) or not TOOL_ID_RE.match(tool):
        raise SyncError(f"invalid tool identifier from {source}: {tool!r}")
    return tool


def safe_abspath(path: object, source: str) -> str:
    """Return an absolute path that survives unquoted shell word splitting."""
    if not isinstance(path, (str, Path)) or not str(path):
        raise SyncError(f"invalid path from {source}: {path!r}")
    resolved = os.path.abspath(os.path.expanduser(os.fspath(path)))
    if not SAFE_PATH_RE.match(resolved):
        raise SyncError(
            f"path from {source} contains whitespace or shell-special characters: {resolved!r}"
        )
    return resolved


def resolve_config_path(out_dir: Path, config_path: Path | None) -> tuple[Path, bool]:
    """Return (config_path, required) for the per-machine extras configuration."""
    if config_path is not None:
        return config_path.expanduser(), True
    resolved_out = Path(os.path.abspath(os.fspath(out_dir.expanduser())))
    return resolved_out.parent.parent / CONFIG_FILENAME, False


def load_config(config_path: Path, *, required: bool) -> dict[str, object]:
    """Load and validate {role: {"extra_tools": [...], "mcp_config": [...]}, "mcps": {...}}."""
    empty: dict[str, object] = {
        **{role: {"extra_tools": [], "mcp_config": []} for role in ROLES},
        "mcps": {},
    }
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

    parsed: dict[str, dict[str, list[str]]] = {}
    for section in ("extra_tools", "mcp_config"):
        block = payload.get(section, {})
        if not isinstance(block, dict):
            raise SyncError(f"'{section}' in '{config_path}' must be a JSON object")
        unknown_roles = sorted(set(block) - CONFIG_ROLE_KEYS)
        if unknown_roles:
            raise SyncError(
                f"unknown {section} key(s) in '{config_path}': {', '.join(unknown_roles)}"
            )
        parsed[section] = {}
        for key in ("shared", *ROLES):
            items = block.get(key, [])
            if not isinstance(items, list):
                raise SyncError(f"'{section}.{key}' in '{config_path}' must be a JSON array")
            source = f"{config_path} ({section}.{key})"
            if section == "extra_tools":
                parsed[section][key] = [validate_tool_id(item, source) for item in items]
            else:
                parsed[section][key] = [validate_mcp_config(item, source) for item in items]

    mcps_block = payload.get("mcps", {})
    if not isinstance(mcps_block, dict):
        raise SyncError(f"'mcps' in '{config_path}' must be a JSON object")
    mcps: dict[str, dict[str, list[str]]] = {}
    for mcp_name, entry in mcps_block.items():
        if not isinstance(mcp_name, str) or not MCP_NAME_RE.match(mcp_name):
            raise SyncError(f"invalid MCP name in '{config_path}': {mcp_name!r}")
        if not isinstance(entry, dict):
            raise SyncError(f"'mcps.{mcp_name}' in '{config_path}' must be a JSON object")
        unknown_entry = sorted(set(entry) - MCP_ENTRY_KEYS)
        if unknown_entry:
            raise SyncError(
                f"unknown key(s) in 'mcps.{mcp_name}' of '{config_path}': {', '.join(unknown_entry)}"
            )
        mcp_parsed: dict[str, list[str]] = {}
        for field, validator in (
            ("extra_tools", validate_tool_id),
            ("mcp_config", validate_mcp_config),
            ("plugin_dir", validate_plugin_dir),
        ):
            items = entry.get(field, [])
            if not isinstance(items, list):
                raise SyncError(
                    f"'mcps.{mcp_name}.{field}' in '{config_path}' must be a JSON array"
                )
            source = f"{config_path} (mcps.{mcp_name}.{field})"
            mcp_parsed[field] = list(dict.fromkeys(validator(item, source) for item in items))
        mcps[mcp_name] = mcp_parsed

    result: dict[str, object] = {
        role: {
            section: list(dict.fromkeys(parsed[section]["shared"] + parsed[section][role]))
            for section in ("extra_tools", "mcp_config")
        }
        for role in ROLES
    }
    result["mcps"] = mcps
    return result


def validate_mcp_config(path: object, source: str) -> str:
    """Check an opted-in MCP config path exists; its contents are never read."""
    if not isinstance(path, str):
        raise SyncError(f"invalid path from {source}: {path!r}")
    resolved = safe_abspath(path, source)
    if not os.path.isfile(resolved):
        raise SyncError(f"MCP config file from {source} not found: '{resolved}'")
    return resolved


def _natural_sort_key(path: str) -> list[tuple[int, object]]:
    return [
        (0, int(part)) if part.isdigit() else (1, part)
        for part in re.split(r"(\d+)", path)
        if part
    ]


def validate_plugin_dir(path: object, source: str) -> str:
    """Resolve a companion plugin directory (with optional * version glob)."""
    if not isinstance(path, str) or not path:
        raise SyncError(f"invalid path from {source}: {path!r}")
    expanded = os.path.abspath(os.path.expanduser(path))
    if "*" in expanded:
        if not SAFE_GLOB_RE.match(expanded):
            raise SyncError(
                f"path from {source} contains whitespace or shell-special characters: {expanded!r}"
            )
        matches = [m for m in glob.glob(expanded) if os.path.isdir(m)]
        if not matches:
            raise SyncError(f"plugin_dir from {source} matched no directory: '{expanded}'")
        chosen = max(matches, key=_natural_sort_key)
        return safe_abspath(chosen, source)
    resolved = safe_abspath(expanded, source)
    if not os.path.isdir(resolved):
        raise SyncError(f"plugin_dir from {source} not found or not a directory: '{resolved}'")
    return resolved


def format_extra_tools(tools: Iterable[str], *, source: str) -> str:
    """Validate, deduplicate, and format entries appended to a `tools:` line."""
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
        raise SyncError(f"missing Claude agent template: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise SyncError(f"cannot read Claude agent template '{path}': {err}") from err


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


def render_hook_script(source: Path = HOOK_SOURCE) -> str:
    """Return the hook script with its provenance comment after the shebang."""
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise SyncError(f"cannot read hook script '{source}': {err}") from err
    shebang, newline, rest = text.partition("\n")
    if not shebang.startswith("#!"):
        raise SyncError(f"hook script '{source}' is missing its shebang line")
    return f"{shebang}{newline}# {SKILL_NAME}-managed: sha256={sha256(text)}\n{rest}"


def plugin_manifest() -> str:
    # A missing script must not run: python3 would exit 2, which blocks the tool.
    script = f'"${{CLAUDE_PLUGIN_ROOT}}/{HOOK_SCRIPT}"'
    command = f"[ ! -f {script} ] || python3 {script}"
    return (
        json.dumps(
            {
                "name": SKILL_NAME,
                "version": "1.0.0",
                "description": (
                    f"Managed {SKILL_NAME} Herdr agent profiles generated by "
                    "sync_claude_agents.py; do not edit."
                ),
                "hooks": {
                    event: [
                        {
                            "matcher": tool,
                            "hooks": [{"type": "command", "command": command, "timeout": 10}],
                        }
                    ]
                    for event, tool in (("PreToolUse", "Read"), ("PostToolUse", "Bash"))
                },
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


def read_servers(path: Path) -> dict:
    """Return a JSON file's `mcpServers`, or {} when it has none; never quote its contents."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    servers = payload.get("mcpServers") if isinstance(payload, dict) else None
    return servers if isinstance(servers, dict) else {}


def lists_memory_server(paths: Iterable[str]) -> bool:
    return any(MEMORY_SERVER in read_servers(Path(path).expanduser()) for path in paths)


def user_config_path(out_dir: Path) -> Path:
    """`~/.claude.json`, where Claude Code keeps user-scope MCP servers."""
    return Path(os.path.abspath(out_dir)).parent.parent.parent / ".claude.json"


def plan_memory(
    config_path: Path, out_dir: Path, configured: dict[str, list[str]]
) -> tuple[dict | None, set[str], set[str], str]:
    """Return (detected entry, roles given the tools, roles given the entry, warning).

    A role whose configured `mcp_config` already lists the server keeps that one.
    """
    if not memory_enabled(config_path):
        return None, set(), set(), ""
    own = {role for role, paths in configured.items() if lists_memory_server(paths)}
    rest = set(configured) - own
    if not rest:
        return None, own, set(), ""
    user_config = user_config_path(out_dir)
    entry = read_servers(user_config).get(MEMORY_SERVER)
    if not isinstance(entry, dict):
        warning = (
            f"warning: no user-scope '{MEMORY_SERVER}' MCP server in '{user_config}'; agents start "
            f"without ai-memory (register it with `claude mcp add --scope user {MEMORY_SERVER} "
            "-- <command>`)"
        )
        return None, own, set(), warning
    return entry, own | rest, rest, ""


def with_memory_tools(extras: str, role: str, memory_roles: Iterable[str]) -> str:
    if role not in memory_roles or MEMORY_TOOLS in extras.split(", "):
        return extras
    return f"{extras}, {MEMORY_TOOLS}"


def with_memory_file(
    paths: Iterable[str], role: str, file_roles: Iterable[str], out_dir: Path
) -> list[str]:
    paths = list(paths)
    if role in file_roles and not lists_memory_server(paths):
        paths.insert(0, str(Path(os.path.abspath(out_dir)) / MEMORY_MCP_FILE))
    return paths


def build_expected_files(
    *,
    review_dirs: dict[str, Path],
    templates_dir: Path = TEMPLATES_DIR,
    extra_tools: dict[str, Iterable[str]] | None = None,
    mcps: dict[str, dict[str, list[str]]] | None = None,
    mcp_combos: Iterable[tuple[str, ...]] = (),
    memory_entry: dict | None = None,
    memory_roles: Iterable[str] = (),
) -> dict[str, str]:
    """Render every managed plugin file in memory, keyed by path relative to --out-dir."""
    extra_tools = extra_tools or {}
    mcps = mcps or {}
    files: dict[str, str] = {
        PLUGIN_MANIFEST: plugin_manifest(),
        HOOK_SCRIPT: render_hook_script(),
    }

    for role in ROLES:
        extras = format_extra_tools(extra_tools.get(role, ()), source=f"{role} extra_tools")
        extras = with_memory_tools(extras, role, memory_roles)
        values = {"EXTRA_TOOLS": extras}
        if role == "worker":
            values["PROFILE_NAME"] = "worker"
        files[f"agents/{role}.md"] = render_with_provenance(
            read_template(templates_dir, f"{role}.md"), values
        )

    worker_template = read_template(templates_dir, "worker.md")
    worker_base_tools = list(extra_tools.get("worker", ()))
    for mcp_name, mcp_cfg in sorted(mcps.items()):
        profile_name = f"worker-{mcp_name}"
        extras = format_extra_tools(
            [*worker_base_tools, *mcp_cfg.get("extra_tools", ())],
            source=f"mcps.{mcp_name}.extra_tools",
        )
        extras = with_memory_tools(extras, "worker", memory_roles)
        files[f"agents/{profile_name}.md"] = render_with_provenance(
            worker_template, {"PROFILE_NAME": profile_name, "EXTRA_TOOLS": extras}
        )

    for combo in mcp_combos:
        sorted_combo = tuple(sorted(dict.fromkeys(combo)))
        profile_name = "worker+" + "+".join(sorted_combo)
        combo_tools = [
            *worker_base_tools,
            *(tool for name in sorted_combo for tool in mcps[name].get("extra_tools", ())),
        ]
        extras = format_extra_tools(combo_tools, source=f"mcp combo {sorted_combo}")
        extras = with_memory_tools(extras, "worker", memory_roles)
        files[f"agents/{profile_name}.md"] = render_with_provenance(
            worker_template, {"PROFILE_NAME": profile_name, "EXTRA_TOOLS": extras}
        )


    for name in SUBAGENTS:
        files[f"agents/{name}.md"] = render_with_provenance(
            read_template(templates_dir, f"{name}.md"), {}
        )

    for skill_name in REVIEW_SKILLS:
        template = read_template(templates_dir, f"{skill_name}-lens.md")
        skill_dir = review_dirs[skill_name]
        lenses = load_review_lenses(skill_dir, skill_name=skill_name)
        contract = load_reviewer_contract(skill_dir, skill_name=skill_name)
        for lens_name, (tier, lens_body) in sorted(lenses.items()):
            agent_name = f"{skill_name}-{lens_name}"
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
    if memory_entry is not None:
        servers = {"mcpServers": {MEMORY_SERVER: memory_entry}}
        files[MEMORY_MCP_FILE] = json.dumps(servers, indent=2) + "\n"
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
        return "conflict", f"{path} (non-UTF-8 file not generated by sync_claude_agents.py)"
    except OSError as err:
        raise SyncError(f"cannot read '{path}': {err}") from err

    if path.parent.name == "mcp" and path.name == f"{MEMORY_SERVER}.json":
        # A generated copy of the person's own registration: any drift is stale.
        private = not path.stat().st_mode & 0o077
        return ("ok" if private and disk_text == expected_text else "stale"), str(path)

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
        return "conflict", f"{path} (unmanaged file not generated by sync_claude_agents.py)"

    prov = (SCRIPT_PROVENANCE_RE if path.suffix == ".py" else PROVENANCE_RE).match(disk_text)
    if not prov:
        return "conflict", f"{path} (unmanaged file not generated by sync_claude_agents.py)"
    unmarked_disk = prov.group(1) + disk_text[prov.end():]
    if sha256(unmarked_disk) != prov.group(2):
        return "conflict", f"{path} (hand-edited since last sync)"
    return "stale", str(path)


def inspect_all(expected: dict[str, str], out_dir: Path) -> dict[str, tuple[str, str]]:
    statuses: dict[str, tuple[str, str]] = {}
    for relpath in sorted(expected):
        parts = relpath.split("/")
        if len(parts) != 2 or any(part in ("", ".", "..") or "\\" in part for part in parts):
            raise SyncError(f"unsafe managed filename: {relpath!r}")
        statuses[relpath] = inspect_target(out_dir / relpath, expected[relpath])
    return statuses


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

    leftover = out_dir / MEMORY_MCP_FILE
    if MEMORY_MCP_FILE not in expected and leftover.is_file():
        print(f"stale  {leftover} is no longer used; delete it")

    if check:
        drift = False
        for relpath in sorted(expected):
            status, _ = statuses[relpath]
            print(f"{status:<7} {out_dir / relpath}")
            if status != "ok":
                drift = True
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
            private = relpath == MEMORY_MCP_FILE
            atomic_write(target, expected[relpath], PRIVATE_MODE if private else mode)
            print(f"write  {target}")
    return 0


def start_args(
    role: str,
    expected: dict[str, str],
    *,
    out_dir: Path,
    mcp_config: Iterable[str] = (),
    plugin_dirs: Iterable[str] = (),
    agent_name: str | None = None,
    auto_write_relpath: str | None = None,
) -> str:
    """Return the one-line startup flags for a role, refusing an unsynced plugin."""
    if role not in ROLES:
        raise SyncError(f"unknown role: {role!r}")
    target_agent = agent_name or role
    plugin_dir = safe_abspath(out_dir, "--out-dir")
    if out_dir_is_unsafe(out_dir):
        raise SyncError(
            f"managed plugin in '{plugin_dir}' is not synced (<out-dir>); "
            "run sync_claude_agents.py --check first"
        )
    statuses = inspect_all(expected, out_dir)
    not_ok = [
        rel
        for rel, (status, _) in statuses.items()
        if status != "ok" and rel != auto_write_relpath
    ]
    if not_ok:
        raise SyncError(
            f"managed plugin in '{plugin_dir}' is not synced ({', '.join(not_ok)}); "
            "run sync_claude_agents.py --check first"
        )
    if auto_write_relpath is not None:
        combo_status, detail = statuses[auto_write_relpath]
        if combo_status in ("conflict", "unsafe"):
            raise SyncError(f"cannot auto-write '{out_dir / auto_write_relpath}': {detail}")
        if combo_status in ("missing", "stale"):
            atomic_write(
                out_dir / auto_write_relpath,
                expected[auto_write_relpath],
                current_file_mode(),
            )
    args = ["--plugin-dir", plugin_dir, "--agent", f"{SKILL_NAME}:{target_agent}", "--strict-mcp-config"]
    args += ["--autocompact", AUTOCOMPACT_WINDOW]
    paths = [safe_abspath(path, "mcp_config") for path in mcp_config]
    if paths:
        args += ["--mcp-config", *paths]
    for extra_plugin_dir in plugin_dirs:
        args += ["--plugin-dir", safe_abspath(extra_plugin_dir, "plugin_dir")]
    return " ".join(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"target managed plugin directory (default: ~/.claude/{SKILL_NAME}/plugin)",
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
        help="verify managed files are present, unedited, and current; write nothing",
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
    mcps: dict[str, dict[str, list[str]]],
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
        mcps: dict[str, dict[str, list[str]]] = config["mcps"]  # type: ignore[assignment]
        selected_mcps = resolve_selected_mcps(args.mcp, mcps, config_path)
        if selected_mcps and args.print_start_args == "coordinator":
            raise SyncError("--mcp is only supported with --print-start-args worker")
        combos = (tuple(sorted(selected_mcps)),) if len(selected_mcps) >= 2 else ()
        memory_entry, memory_roles, file_roles, warning = plan_memory(
            config_path,
            args.out_dir,
            {role: config[role]["mcp_config"] for role in ROLES},
        )
        if warning and not args.print_start_args:
            print(warning, file=sys.stderr)
        expected = build_expected_files(
            review_dirs={
                name: getattr(args, f"{name.replace('-', '_')}_dir") for name in REVIEW_SKILLS
            },
            extra_tools={role: config[role]["extra_tools"] for role in ROLES},  # type: ignore[index]
            memory_entry=memory_entry,
            memory_roles=memory_roles,
            mcps=mcps,
            mcp_combos=combos,
        )
        if args.print_start_args:
            role = args.print_start_args
            role_mcp_configs = list(config[role]["mcp_config"])  # type: ignore[index]
            plugin_dirs: list[str] = []
            agent_name: str | None = None
            auto_write_relpath: str | None = None
            if selected_mcps:
                if len(selected_mcps) == 1:
                    agent_name = f"worker-{selected_mcps[0]}"
                else:
                    agent_name = "worker+" + "+".join(sorted(selected_mcps))
                    auto_write_relpath = f"agents/{agent_name}.md"
                for name in selected_mcps:
                    role_mcp_configs.extend(mcps[name]["mcp_config"])
                    plugin_dirs.extend(mcps[name]["plugin_dir"])
                role_mcp_configs = list(dict.fromkeys(role_mcp_configs))
                plugin_dirs = list(dict.fromkeys(plugin_dirs))
            print(
                start_args(
                    role,
                    expected,
                    out_dir=args.out_dir,
                    mcp_config=with_memory_file(
                        role_mcp_configs, role, file_roles, args.out_dir
                    ),
                    plugin_dirs=plugin_dirs,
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

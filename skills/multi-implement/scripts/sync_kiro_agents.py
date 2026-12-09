#!/usr/bin/env python3
"""Sync specialized Kiro custom agents into ~/.kiro/agents/ for multi-implement.

Usage:
    python3 sync_kiro_agents.py [--check] [--dry-run] [--force]
                                [--out-dir ~/.kiro/agents]
                                [--config ~/.kiro/multi-implement.json]
                                [--diff-review-dir <path>]
                                [--plan-review-dir <path>]
                                [--opus-model <slug>] [--sonnet-model <slug>]
                                [--models-json <path>] [--allow-auto-fallback]
                                [--print-models]
                                [--print-start-args {coordinator,worker}]
                                [--mcp NAME ...]

Renders and installs the namespaced Kiro custom agent profiles managed by
multi-implement (`multi-implement-coordinator.md`, `multi-implement-worker.md`,
one `multi-implement-worker-<mcp>.md` per entry in `mcps`, read-only
`diff-review-<lens>.md` wrappers embedding `diff-review/references/reviewer-contract.md`
and `diff-review/references/lenses/<lens>.md`, and read-only `plan-review-<lens>.md`
wrappers embedding `plan-review/references/reviewer-contract.md` and
`plan-review/references/lenses/<lens>.md`) into `~/.kiro/agents/` without
touching task git worktrees or non-namespaced user agents.

`--print-start-args <role>` verifies the managed profiles are synced and prints
the startup flags for that role on one line (`chat --agent multi-implement-<role>`).
For `worker`, `--mcp <name>...` selects `multi-implement-worker-<name>` (or
auto-writes `multi-implement-worker+<sorted-names>.md` when combining multiple MCPs).

Optional per-machine extra tools and per-task MCP profiles can be configured in
`<out-dir>/../multi-implement.json` (default `~/.kiro/multi-implement.json`, or
`--config <path>`):

    {"extra_tools": {"shared": [...], "coordinator": [...], "worker": [...]},
     "mcps": {"figma": {"extra_tools": [...], "allowed_tools": [...],
                        "mcp_servers": {...}, "include_mcp_json": true}}}

Each managed `.md` file embeds an HTML provenance comment immediately after its
YAML frontmatter (`<!-- multi-implement-managed: sha256=<digest> -->`; no
sidecar `.json` files are written into `~/.kiro/agents/`).

Exit codes:
    0  All managed profiles synced (or verified up-to-date under --check).
    1  Missing or stale profiles under --check, or model/lens/template/I/O error.
    2  Hand-edited/unmanaged conflict in --out-dir (rerun with --force), or
       unsafe symlink/non-directory/non-regular target refused.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable

SKILL_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = SKILL_DIR / "references" / "kiro-agents"
DEFAULT_DIFF_REVIEW_DIR = SKILL_DIR.parent / "diff-review"
DEFAULT_PLAN_REVIEW_DIR = SKILL_DIR.parent / "plan-review"
DEFAULT_OUT_DIR = Path.home() / ".kiro" / "agents"
CONFIG_FILENAME = "multi-implement.json"
BASE_AGENT_TOOLS = frozenset({"read", "write", "shell", "subagent"})
ROLES = ("coordinator", "worker")
CONFIG_TOP_KEYS = frozenset({"extra_tools", "mcps"})
EXTRA_TOOLS_KEYS = frozenset({"shared", *ROLES})
MCP_ENTRY_KEYS = frozenset({"extra_tools", "allowed_tools", "mcp_servers", "include_mcp_json"})

MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
TOOL_ID_RE = re.compile(
    r"^(?:@[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?|[A-Za-z0-9][A-Za-z0-9._-]*)$"
)
MCP_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
MCP_SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_YAML_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
LENS_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
LENS_TIER_RE = re.compile(r"^-\s*\*\*Tier\*\*:\s*`(flagship|fast/balanced)`\s*$", re.M)
PROVENANCE_RE = re.compile(
    r"\A(---\n.*?\n---\n)<!-- multi-implement-managed: sha256=([0-9a-f]{64}) -->\n",
    re.S,
)
FRONTMATTER_SPLIT_RE = re.compile(r"\A(---\n.*?\n---\n)", re.S)
DATE_TOKEN_RE = re.compile(r"^(?:19|20)\d{6}$")
PROVIDER_REV_RE = re.compile(r"(?:-v\d+)?(?::\d+)?$", re.I)
PLACEHOLDER_RE = re.compile(r"\{\{([A-Z_]+)\}\}")


class SyncError(Exception):
    """Raised when model resolution, lens lookup, or template rendering fails."""


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_model_id(slug: str, source: str) -> str:
    if not isinstance(slug, str) or not MODEL_ID_RE.match(slug):
        raise SyncError(f"invalid model identifier from {source}: {slug!r}")
    return slug


def validate_tool_id(tool: object, source: str) -> str:
    """Validate a Kiro tool or MCP identifier against wildcards and YAML injection."""
    if not isinstance(tool, str) or len(tool) > 128 or not TOOL_ID_RE.match(tool):
        raise SyncError(f"invalid tool identifier from {source}: {tool!r}")
    return tool


def resolve_config_path(out_dir: Path, config_path: Path | None) -> tuple[Path, bool]:
    """Return (config_path, required) for per-machine extra tools configuration."""
    if config_path is not None:
        return config_path.expanduser(), True
    resolved_out = Path(os.path.abspath(os.fspath(out_dir.expanduser())))
    return resolved_out.parent / CONFIG_FILENAME, False


def load_config(config_path: Path, *, required: bool) -> dict[str, object]:
    """Load and validate extra_tools and mcps from multi-implement.json."""
    empty: dict[str, object] = {"coordinator": [], "worker": [], "mcps": {}}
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

    unknown_top = sorted(set(payload) - CONFIG_TOP_KEYS)
    if unknown_top:
        raise SyncError(f"unknown key(s) in '{config_path}': {', '.join(unknown_top)}")

    extra_tools = payload.get("extra_tools", {})
    if not isinstance(extra_tools, dict):
        raise SyncError(f"'extra_tools' in '{config_path}' must be a JSON object")

    unknown_roles = sorted(set(extra_tools) - EXTRA_TOOLS_KEYS)
    if unknown_roles:
        raise SyncError(
            f"unknown extra_tools key(s) in '{config_path}': {', '.join(unknown_roles)}"
        )

    parsed: dict[str, list[str]] = {}
    for key in ("shared", *ROLES):
        raw_list = extra_tools.get(key, [])
        if not isinstance(raw_list, list):
            raise SyncError(f"'extra_tools.{key}' in '{config_path}' must be a JSON array")
        parsed[key] = [
            validate_tool_id(item, f"{config_path} (extra_tools.{key})")
            for item in raw_list
        ]

    mcps_block = payload.get("mcps", {})
    if not isinstance(mcps_block, dict):
        raise SyncError(f"'mcps' in '{config_path}' must be a JSON object")

    mcps: dict[str, dict[str, object]] = {}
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

        mcp_extra_tools = entry.get("extra_tools", [])
        if not isinstance(mcp_extra_tools, list):
            raise SyncError(
                f"'mcps.{mcp_name}.extra_tools' in '{config_path}' must be a JSON array"
            )
        validated_extra_tools = list(
            dict.fromkeys(
                validate_tool_id(item, f"{config_path} (mcps.{mcp_name}.extra_tools)")
                for item in mcp_extra_tools
            )
        )

        mcp_allowed_tools = entry.get("allowed_tools", [])
        if not isinstance(mcp_allowed_tools, list):
            raise SyncError(
                f"'mcps.{mcp_name}.allowed_tools' in '{config_path}' must be a JSON array"
            )
        validated_allowed_tools = list(
            dict.fromkeys(
                validate_tool_id(item, f"{config_path} (mcps.{mcp_name}.allowed_tools)")
                for item in mcp_allowed_tools
            )
        )

        mcp_servers = entry.get("mcp_servers", {})
        if not isinstance(mcp_servers, dict):
            raise SyncError(
                f"'mcps.{mcp_name}.mcp_servers' in '{config_path}' must be a JSON object"
            )
        validated_servers: dict[str, dict[str, object]] = {}
        for srv_name, srv_cfg in mcp_servers.items():
            if not isinstance(srv_name, str) or not MCP_SERVER_NAME_RE.match(srv_name):
                raise SyncError(
                    f"invalid server name in 'mcps.{mcp_name}.mcp_servers' of '{config_path}': {srv_name!r}"
                )
            if not isinstance(srv_cfg, dict):
                raise SyncError(
                    f"'mcps.{mcp_name}.mcp_servers.{srv_name}' in '{config_path}' must be a JSON object"
                )
            validated_servers[srv_name] = srv_cfg

        include_mcp_json = entry.get("include_mcp_json", False)
        if not isinstance(include_mcp_json, bool):
            raise SyncError(
                f"'mcps.{mcp_name}.include_mcp_json' in '{config_path}' must be a JSON boolean"
            )

        mcps[mcp_name] = {
            "extra_tools": validated_extra_tools,
            "allowed_tools": validated_allowed_tools,
            "mcp_servers": validated_servers,
            "include_mcp_json": include_mcp_json,
        }

    return {
        "coordinator": list(dict.fromkeys(parsed["shared"] + parsed["coordinator"])),
        "worker": list(dict.fromkeys(parsed["shared"] + parsed["worker"])),
        "mcps": mcps,
    }


def format_extra_tools(tools: Iterable[str], *, source: str) -> str:
    """Validate, deduplicate against base tools, and format YAML list entries."""
    seen = set(BASE_AGENT_TOOLS)
    lines: list[str] = []
    for item in tools:
        tool = validate_tool_id(item, source)
        if tool in seen:
            continue
        seen.add(tool)
        lines.append(f'\n  - "{tool}"')
    return "".join(lines)


def _yaml_key(key: str) -> str:
    return key if SAFE_YAML_KEY_RE.match(key) else json.dumps(key)


def _format_yaml_value(value: object, indent: int) -> str:
    pad = "  " * indent
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        if not value:
            return "[]"
        lines: list[str] = []
        for item in value:
            rendered = _format_yaml_value(item, indent + 1)
            if isinstance(item, dict) and item:
                lines.append(f"\n{pad}- {rendered.lstrip()}")
            elif isinstance(item, list) and item:
                lines.append(f"\n{pad}-{rendered}")
            else:
                lines.append(f"\n{pad}- {rendered}")
        return "".join(lines)
    if isinstance(value, dict):
        if not value:
            return "{}"
        lines = []
        for k, v in value.items():
            key_str = _yaml_key(str(k))
            rendered = _format_yaml_value(v, indent + 1)
            if (isinstance(v, dict) and v) or (isinstance(v, list) and v):
                lines.append(f"\n{pad}{key_str}:{rendered}")
            else:
                lines.append(f"\n{pad}{key_str}: {rendered}")
        return "".join(lines)
    raise SyncError(f"unsupported YAML value type: {type(value).__name__}")


def format_worker_extra_frontmatter(
    *,
    allowed_tools: Iterable[str] = (),
    mcp_servers: dict[str, dict[str, object]] | None = None,
    include_mcp_json: bool = False,
    source: str,
) -> str:
    """Format optional allowedTools, mcpServers, and includeMcpJson YAML frontmatter."""
    parts: list[str] = []
    unique_allowed = list(dict.fromkeys(validate_tool_id(t, source) for t in allowed_tools))
    if unique_allowed:
        parts.append("\nallowedTools:")
        for tool in unique_allowed:
            parts.append(f'\n  - "{tool}"')
    if mcp_servers:
        parts.append(f"\nmcpServers:{_format_yaml_value(mcp_servers, 1)}")
    if include_mcp_json:
        parts.append("\nincludeMcpJson: true")
    return "".join(parts)


def extract_model_ids(payload: object) -> list[str]:
    """Extract validated model slug strings from kiro-cli --list-models JSON."""
    items: object = payload
    if isinstance(payload, dict):
        for key in ("models", "availableModels", "items", "data"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        else:
            raise SyncError("unrecognized --list-models JSON object (expected a 'models' list)")
    if not isinstance(items, list):
        raise SyncError("unrecognized --list-models JSON format (expected list or object)")

    seen: set[str] = set()
    models: list[str] = []
    for entry in items:
        candidate: str | None = None
        if isinstance(entry, str):
            candidate = entry
        elif isinstance(entry, dict):
            for key in ("id", "modelId", "model_id", "slug", "name"):
                val = entry.get(key)
                if isinstance(val, str) and val:
                    candidate = val
                    break
        if candidate and MODEL_ID_RE.match(candidate) and candidate not in seen:
            seen.add(candidate)
            models.append(candidate)
    return models


def rank_family_slug(
    slug: str, family: str
) -> tuple[tuple[int, ...], int, int, int, bool, int, str]:
    """Return a comparison key ranking higher versions first and canonical slugs over dated/preview ones."""
    prefix = f"claude-{family}-"
    raw_rest = slug[len(prefix):]
    rest = PROVIDER_REV_RE.sub("", raw_rest)
    has_provider_rev = rest != raw_rest

    tokens = [tok for tok in re.split(r"[-._]", rest) if tok]
    raw_ver: list[int] = []
    idx = 0
    while idx < len(tokens) and tokens[idx].isdigit() and not DATE_TOKEN_RE.match(tokens[idx]):
        raw_ver.append(int(tokens[idx]))
        idx += 1

    while len(raw_ver) > 1 and raw_ver[-1] == 0:
        raw_ver.pop()
    version = tuple(raw_ver) if raw_ver else (0,)

    remaining = tokens[idx:]
    dates = [int(tok) for tok in remaining if DATE_TOKEN_RE.match(tok)]
    others = [tok for tok in remaining if not DATE_TOKEN_RE.match(tok)]

    if others:
        stability_rank = 0
    elif dates:
        stability_rank = 1
    else:
        stability_rank = 2

    date_num = max(dates) if dates else 0
    return (
        version,
        stability_rank,
        0 if has_provider_rev else 1,
        date_num,
        "." in rest,
        -len(rest),
        slug,
    )


def select_family_model(catalog: list[str], family: str) -> str | None:
    prefix = f"claude-{family}-"
    candidates = [m for m in catalog if m.lower().startswith(prefix)]
    if not candidates:
        return None
    return max(candidates, key=lambda s: rank_family_slug(s, family))


def query_kiro_models(kiro_bin: str = "kiro-cli") -> list[str]:
    try:
        proc = subprocess.run(
            [kiro_bin, "chat", "--list-models", "--format", "json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except FileNotFoundError as err:
        raise SyncError(
            f"'{kiro_bin}' not found on PATH; install kiro-cli or pass both "
            "--opus-model and --sonnet-model (or --models-json)"
        ) from err
    except subprocess.TimeoutExpired as err:
        raise SyncError(f"'{kiro_bin} chat --list-models --format json' timed out after 15s") from err

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        msg = detail[0] if detail else f"exit code {proc.returncode}"
        raise SyncError(f"'{kiro_bin} chat --list-models --format json' failed: {msg}")

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as err:
        raise SyncError(f"invalid JSON from '{kiro_bin} chat --list-models --format json': {err}") from err

    models = extract_model_ids(payload)
    if not models:
        raise SyncError(f"'{kiro_bin} chat --list-models --format json' returned zero usable model IDs")
    return models


def resolve_models(
    *,
    opus_override: str | None = None,
    sonnet_override: str | None = None,
    models_json: Path | None = None,
    allow_auto_fallback: bool = False,
    kiro_bin: str = "kiro-cli",
) -> tuple[str, str]:
    """Resolve (opus_model, sonnet_model) according to precedence, overrides, and fallback policy."""
    if opus_override is not None:
        validate_model_id(opus_override, "--opus-model")
    if sonnet_override is not None:
        validate_model_id(sonnet_override, "--sonnet-model")

    catalog: list[str] | None = None
    if models_json is not None:
        try:
            payload = json.loads(models_json.read_text(encoding="utf-8"))
        except OSError as err:
            raise SyncError(f"cannot read --models-json '{models_json}': {err}") from err
        except json.JSONDecodeError as err:
            raise SyncError(f"invalid JSON in --models-json '{models_json}': {err}") from err
        catalog = extract_model_ids(payload)
        if not catalog:
            raise SyncError(f"--models-json '{models_json}' contains zero usable model IDs")
    elif opus_override and sonnet_override and shutil.which(kiro_bin) is None:
        return opus_override, sonnet_override
    else:
        try:
            catalog = query_kiro_models(kiro_bin=kiro_bin)
        except SyncError as err:
            if not allow_auto_fallback:
                raise
            print(f"warn   {err}; falling back to 'auto' (--allow-auto-fallback)", file=sys.stderr)
            return opus_override or "auto", sonnet_override or "auto"

    resolved: dict[str, str] = {}
    for family, override in (("opus", opus_override), ("sonnet", sonnet_override)):
        if override is not None:
            picked = override if override in catalog else None
            missing_msg = f"--{family}-model '{override}' is not in kiro-cli model catalog"
            fatal_msg = f"{missing_msg} ({', '.join(catalog)})"
        else:
            picked = select_family_model(catalog, family)
            missing_msg = f"no 'claude-{family}-*' model available in kiro-cli catalog"
            fatal_msg = f"{missing_msg} (pass --{family}-model or --allow-auto-fallback)"

        if picked is not None:
            resolved[family] = picked
        elif allow_auto_fallback:
            print(f"warn   {missing_msg}; falling back to 'auto' (--allow-auto-fallback)", file=sys.stderr)
            resolved[family] = "auto"
        else:
            raise SyncError(fatal_msg)

    return resolved["opus"], resolved["sonnet"]


def load_review_lenses(skill_dir: Path, *, skill_name: str, cli_flag: str) -> dict[str, tuple[str, str]]:
    """Load (tier, body) for every lens guide in <skill-dir>/references/lenses/*.md."""
    lenses_dir = skill_dir / "references" / "lenses"
    if not lenses_dir.is_dir():
        raise SyncError(
            f"companion {skill_name} lenses directory not found at '{lenses_dir}' "
            f"(install '{skill_name}' alongside 'multi-implement' or pass {cli_flag})"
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
        except OSError as err:
            raise SyncError(f"cannot read lens guide '{lens_path}': {err}") from err
        tier_match = LENS_TIER_RE.search(body)
        if not tier_match:
            raise SyncError(
                f"lens guide '{lens_path}' is missing '- **Tier**: `flagship`' or '- **Tier**: `fast/balanced`'"
            )
        lenses[lens_name] = (tier_match.group(1), body)

    return lenses


def load_reviewer_contract(skill_dir: Path, *, skill_name: str, cli_flag: str) -> str:
    """Load the shared <skill-dir>/references/reviewer-contract.md embedded in every lens profile."""
    contract_path = skill_dir / "references" / "reviewer-contract.md"
    if not contract_path.is_file():
        raise SyncError(
            f"companion {skill_name} reviewer contract not found at '{contract_path}' "
            f"(install '{skill_name}' alongside 'multi-implement' or pass {cli_flag})"
        )
    try:
        return contract_path.read_text(encoding="utf-8").strip()
    except OSError as err:
        raise SyncError(f"cannot read reviewer contract '{contract_path}': {err}") from err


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
    return f"{header}<!-- multi-implement-managed: sha256={digest} -->\n{rest}"


def _merge_mcp_entries(
    names: Iterable[str],
    mcps: dict[str, dict[str, object]],
) -> dict[str, object]:
    """Merge selected mcps.<name> entries, failing loud on conflicting mcp_servers keys."""
    extra_tools: list[str] = []
    allowed_tools: list[str] = []
    mcp_servers: dict[str, dict[str, object]] = {}
    include_mcp_json = False
    ordered_names = list(names)
    for name in ordered_names:
        cfg = mcps[name]
        extra_tools.extend(cfg.get("extra_tools", ()))  # type: ignore[arg-type]
        allowed_tools.extend(cfg.get("allowed_tools", ()))  # type: ignore[arg-type]
        if cfg.get("include_mcp_json"):
            include_mcp_json = True
        servers = cfg.get("mcp_servers", {})
        if isinstance(servers, dict):
            for srv_name, srv_cfg in servers.items():
                if srv_name in mcp_servers and mcp_servers[srv_name] != srv_cfg:
                    raise SyncError(
                        f"conflicting mcp_servers definition for '{srv_name}' across MCPs {', '.join(ordered_names)}"
                    )
                mcp_servers[srv_name] = srv_cfg
    return {
        "extra_tools": list(dict.fromkeys(extra_tools)),
        "allowed_tools": list(dict.fromkeys(allowed_tools)),
        "mcp_servers": mcp_servers,
        "include_mcp_json": include_mcp_json,
    }


def build_expected_profiles(
    *,
    opus_model: str,
    sonnet_model: str,
    diff_review_dir: Path = DEFAULT_DIFF_REVIEW_DIR,
    plan_review_dir: Path = DEFAULT_PLAN_REVIEW_DIR,
    templates_dir: Path = TEMPLATES_DIR,
    coordinator_extra_tools: Iterable[str] = (),
    worker_extra_tools: Iterable[str] = (),
    mcps: dict[str, dict[str, object]] | None = None,
    mcp_combos: Iterable[tuple[str, ...]] = (),
) -> dict[str, str]:
    """Render all managed Kiro custom agent files in memory."""
    validate_model_id(opus_model, "opus_model")
    validate_model_id(sonnet_model, "sonnet_model")
    mcps = mcps or {}

    coord_tpl_path = templates_dir / "multi-implement-coordinator.md"
    worker_tpl_path = templates_dir / "multi-implement-worker.md"
    diff_lens_tpl_path = templates_dir / "diff-review-lens.md"
    plan_lens_tpl_path = templates_dir / "plan-review-lens.md"
    for path in (coord_tpl_path, worker_tpl_path, diff_lens_tpl_path, plan_lens_tpl_path):
        if not path.is_file():
            raise SyncError(f"missing Kiro agent template: {path}")

    try:
        coord_tpl = coord_tpl_path.read_text(encoding="utf-8")
        worker_tpl = worker_tpl_path.read_text(encoding="utf-8")
        diff_lens_template = diff_lens_tpl_path.read_text(encoding="utf-8")
        plan_lens_template = plan_lens_tpl_path.read_text(encoding="utf-8")
    except OSError as err:
        raise SyncError(f"cannot read Kiro agent template: {err}") from err

    diff_lenses = load_review_lenses(
        diff_review_dir, skill_name="diff-review", cli_flag="--diff-review-dir"
    )
    plan_lenses = load_review_lenses(
        plan_review_dir, skill_name="plan-review", cli_flag="--plan-review-dir"
    )

    diff_contract = load_reviewer_contract(
        diff_review_dir, skill_name="diff-review", cli_flag="--diff-review-dir"
    )
    plan_contract = load_reviewer_contract(
        plan_review_dir, skill_name="plan-review", cli_flag="--plan-review-dir"
    )

    common = {"OPUS_MODEL": opus_model, "SONNET_MODEL": sonnet_model}
    coord_extras = format_extra_tools(coordinator_extra_tools, source="coordinator_extra_tools")
    worker_base_list = list(worker_extra_tools)
    worker_extras = format_extra_tools(worker_base_list, source="worker_extra_tools")
    profiles: dict[str, str] = {
        "multi-implement-coordinator.md": render_with_provenance(
            coord_tpl, {**common, "EXTRA_TOOLS": coord_extras}
        ),
        "multi-implement-worker.md": render_with_provenance(
            worker_tpl,
            {
                **common,
                "PROFILE_NAME": "multi-implement-worker",
                "EXTRA_TOOLS": worker_extras,
                "EXTRA_FRONTMATTER": "",
            },
        ),
    }

    for mcp_name, mcp_cfg in sorted(mcps.items()):
        profile_name = f"multi-implement-worker-{mcp_name}"
        extras = format_extra_tools(
            [*worker_base_list, *mcp_cfg.get("extra_tools", ())],  # type: ignore[misc]
            source=f"mcps.{mcp_name}.extra_tools",
        )
        extra_fm = format_worker_extra_frontmatter(
            allowed_tools=mcp_cfg.get("allowed_tools", ()),  # type: ignore[arg-type]
            mcp_servers=mcp_cfg.get("mcp_servers"),  # type: ignore[arg-type]
            include_mcp_json=bool(mcp_cfg.get("include_mcp_json", False)),
            source=f"mcps.{mcp_name}.allowed_tools",
        )
        profiles[f"{profile_name}.md"] = render_with_provenance(
            worker_tpl,
            {
                **common,
                "PROFILE_NAME": profile_name,
                "EXTRA_TOOLS": extras,
                "EXTRA_FRONTMATTER": extra_fm,
            },
        )

    for combo in mcp_combos:
        sorted_combo = tuple(sorted(dict.fromkeys(combo)))
        profile_name = "multi-implement-worker+" + "+".join(sorted_combo)
        merged = _merge_mcp_entries(sorted_combo, mcps)
        extras = format_extra_tools(
            [*worker_base_list, *merged["extra_tools"]],  # type: ignore[misc]
            source=f"mcp combo {sorted_combo}",
        )
        extra_fm = format_worker_extra_frontmatter(
            allowed_tools=merged["allowed_tools"],  # type: ignore[arg-type]
            mcp_servers=merged["mcp_servers"],  # type: ignore[arg-type]
            include_mcp_json=bool(merged["include_mcp_json"]),
            source=f"mcp combo {sorted_combo} allowed_tools",
        )
        profiles[f"{profile_name}.md"] = render_with_provenance(
            worker_tpl,
            {
                **common,
                "PROFILE_NAME": profile_name,
                "EXTRA_TOOLS": extras,
                "EXTRA_FRONTMATTER": extra_fm,
            },
        )

    for prefix, template, lenses, contract in (
        ("diff-review", diff_lens_template, diff_lenses, diff_contract),
        ("plan-review", plan_lens_template, plan_lenses, plan_contract),
    ):
        for lens_name, (tier, lens_body) in sorted(lenses.items()):
            agent_name = f"{prefix}-{lens_name}"
            model = opus_model if tier == "flagship" else sonnet_model
            rendered = render_with_provenance(
                template,
                {
                    "AGENT_NAME": agent_name,
                    "LENS_NAME": lens_name,
                    "TIER": tier,
                    "MODEL": model,
                    "CONTRACT": contract,
                    "LENS_BODY": lens_body,
                },
            )
            profiles[f"{agent_name}.md"] = rendered

    return profiles


def inspect_target(path: Path, expected_text: str) -> tuple[str, str]:
    """Inspect a managed target path.

    Returns (status, detail) where status is one of:
      - 'ok': matches expected_text
      - 'missing': file does not exist
      - 'stale': untouched managed file with older content
      - 'conflict': unmanaged or hand-edited regular file (overwritable with --force)
      - 'unsafe': symlink or directory at target path (never overwritten)
    """
    if path.is_symlink():
        return "unsafe", f"{path} (symlink target refused)"
    if not path.exists():
        return "missing", str(path)
    if not path.is_file():
        return "unsafe", f"{path} (not a regular file)"

    try:
        disk_text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return "conflict", f"{path} (non-UTF-8 file not generated by sync_kiro_agents.py)"
    except OSError as err:
        raise SyncError(f"cannot read '{path}': {err}") from err

    prov = PROVENANCE_RE.match(disk_text)
    if not prov:
        return "conflict", f"{path} (unmanaged file not generated by sync_kiro_agents.py)"

    recorded_sha = prov.group(2)
    unmarked_disk = prov.group(1) + disk_text[prov.end():]
    if sha256(unmarked_disk) != recorded_sha:
        return "conflict", f"{path} (hand-edited since last sync)"
    if disk_text == expected_text:
        return "ok", str(path)
    return "stale", str(path)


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


def is_managed_namespace(filename: str) -> bool:
    return filename.endswith(".md") and (
        filename.startswith("multi-implement-")
        or filename.startswith("diff-review-")
        or filename.startswith("plan-review-")
    )


def sync_profiles(
    expected: dict[str, str],
    *,
    out_dir: Path,
    check: bool = False,
    dry_run: bool = False,
    force: bool = False,
) -> int:
    if out_dir.is_symlink() or (out_dir.exists() and not out_dir.is_dir()):
        print(
            f"error: output directory '{out_dir}' is a symlink or not a directory",
            file=sys.stderr,
        )
        return 2

    statuses: dict[str, tuple[str, str]] = {}
    for filename in sorted(expected):
        if "/" in filename or "\\" in filename or filename in (".", ".."):
            raise SyncError(f"unsafe managed filename: {filename!r}")
        statuses[filename] = inspect_target(out_dir / filename, expected[filename])

    unsafe = [detail for status, detail in statuses.values() if status == "unsafe"]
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

    if out_dir.is_dir():
        try:
            existing_entries = sorted(out_dir.iterdir())
        except OSError as err:
            raise SyncError(f"cannot list output directory '{out_dir}': {err}") from err
        for existing in existing_entries:
            if (
                existing.name not in expected
                and is_managed_namespace(existing.name)
                and existing.is_file()
                and not existing.is_symlink()
            ):
                try:
                    text = existing.read_text(encoding="utf-8", errors="replace")
                except OSError as err:
                    raise SyncError(f"cannot read '{existing}': {err}") from err
                if PROVENANCE_RE.match(text):
                    print(
                        f"stale  {existing} was generated by an older multi-implement version; "
                        "delete it if obsolete"
                    )

    if check:
        drift = False
        for filename in sorted(expected):
            status, _ = statuses[filename]
            target = out_dir / filename
            print(f"{status:<7} {target}")
            if status != "ok":
                drift = True
        return 1 if drift else 0

    mode = current_file_mode()
    for filename in sorted(expected):
        status, _ = statuses[filename]
        target = out_dir / filename
        if status == "ok":
            print(f"ok     {target}")
            continue
        if dry_run:
            print(f"would write  {target} ({status})")
        else:
            atomic_write(target, expected[filename], mode)
            print(f"write  {target}")

    return 0


def resolve_selected_mcps(
    requested: Iterable[str],
    mcps: dict[str, dict[str, object]],
    config_path: Path,
) -> list[str]:
    selected = list(dict.fromkeys(requested))
    for name in selected:
        if not MCP_NAME_RE.match(name):
            raise SyncError(f"invalid --mcp name: {name!r}")
        if name not in mcps:
            raise SyncError(f"unknown MCP '{name}' (not defined in mcps of '{config_path}')")
    return selected


def start_args(
    role: str,
    expected: dict[str, str],
    *,
    out_dir: Path,
    profile_name: str | None = None,
    auto_write_filename: str | None = None,
) -> str:
    """Verify managed profiles are synced and return one-line startup flags for a role."""
    if role not in ROLES:
        raise SyncError(f"unknown role: {role!r}")
    target_profile = profile_name or f"multi-implement-{role}"
    if out_dir.is_symlink() or (out_dir.exists() and not out_dir.is_dir()):
        raise SyncError(
            f"managed profiles in '{out_dir}' are not synced; run sync_kiro_agents.py --check first"
        )
    statuses = {
        filename: inspect_target(out_dir / filename, expected[filename])
        for filename in sorted(expected)
    }
    not_ok = [
        filename
        for filename, (status, _) in statuses.items()
        if status != "ok" and filename != auto_write_filename
    ]
    if not_ok:
        raise SyncError(
            f"managed profiles in '{out_dir}' are not synced ({', '.join(not_ok)}); "
            "run sync_kiro_agents.py --check first"
        )
    if auto_write_filename is not None:
        combo_status, detail = statuses[auto_write_filename]
        if combo_status in ("conflict", "unsafe"):
            raise SyncError(f"cannot auto-write '{out_dir / auto_write_filename}': {detail}")
        if combo_status in ("missing", "stale"):
            atomic_write(
                out_dir / auto_write_filename,
                expected[auto_write_filename],
                current_file_mode(),
            )
    return f"chat --agent {target_profile}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="target Kiro agents directory (default: ~/.kiro/agents)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="path to machine-local multi-implement JSON config (default: <out-dir>/../multi-implement.json)",
    )
    parser.add_argument(
        "--diff-review-dir",
        type=Path,
        default=DEFAULT_DIFF_REVIEW_DIR,
        help="path to companion diff-review skill directory",
    )
    parser.add_argument(
        "--plan-review-dir",
        type=Path,
        default=DEFAULT_PLAN_REVIEW_DIR,
        help="path to companion plan-review skill directory",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify managed profiles are present, unedited, and current; write nothing",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report planned writes without modifying disk",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite hand-edited or pre-existing unmanaged multi-implement-*.md / diff-review-*.md / plan-review-*.md files",
    )
    parser.add_argument(
        "--opus-model",
        help="explicit model slug override for flagship / Top tier (flagship review lenses)",
    )
    parser.add_argument(
        "--sonnet-model",
        help="explicit model slug override for Middle / Fast / advisory tier (multi-implement-coordinator, multi-implement-worker, and fast/balanced lenses)",
    )
    parser.add_argument(
        "--models-json",
        type=Path,
        help="read kiro-cli chat --list-models --format json output from a file instead of invoking kiro-cli",
    )
    parser.add_argument(
        "--allow-auto-fallback",
        action="store_true",
        help="fall back to 'auto' with a stderr warning when kiro-cli or a required tier is unavailable",
    )
    parser.add_argument(
        "--print-models",
        action="store_true",
        help="print resolved {'opus': ..., 'sonnet': ...} JSON to stdout and exit",
    )
    parser.add_argument(
        "--print-start-args",
        choices=ROLES,
        metavar="ROLE",
        help="verify managed profiles are synced and print one role's startup flags (coordinator or worker)",
    )
    parser.add_argument(
        "--mcp",
        action="append",
        default=[],
        metavar="NAME",
        help="enable an entry from config mcps.<NAME> for worker (repeatable)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        opus_model, sonnet_model = resolve_models(
            opus_override=args.opus_model,
            sonnet_override=args.sonnet_model,
            models_json=args.models_json,
            allow_auto_fallback=args.allow_auto_fallback,
        )
        if args.print_models:
            print(json.dumps({"opus": opus_model, "sonnet": sonnet_model}))
            return 0

        config_path, config_required = resolve_config_path(args.out_dir, args.config)
        config = load_config(config_path, required=config_required)
        mcps: dict[str, dict[str, object]] = config["mcps"]  # type: ignore[assignment]
        selected_mcps = resolve_selected_mcps(args.mcp, mcps, config_path)
        if selected_mcps and args.print_start_args == "coordinator":
            raise SyncError("--mcp is only supported with --print-start-args worker")
        combos = (tuple(sorted(selected_mcps)),) if len(selected_mcps) >= 2 else ()

        expected = build_expected_profiles(
            opus_model=opus_model,
            sonnet_model=sonnet_model,
            diff_review_dir=args.diff_review_dir,
            plan_review_dir=args.plan_review_dir,
            coordinator_extra_tools=config["coordinator"],  # type: ignore[arg-type]
            worker_extra_tools=config["worker"],  # type: ignore[arg-type]
            mcps=mcps,
            mcp_combos=combos,
        )
        if args.print_start_args:
            role = args.print_start_args
            profile_name: str | None = None
            auto_write_filename: str | None = None
            if selected_mcps:
                if len(selected_mcps) == 1:
                    profile_name = f"multi-implement-worker-{selected_mcps[0]}"
                else:
                    profile_name = "multi-implement-worker+" + "+".join(sorted(selected_mcps))
                    auto_write_filename = f"{profile_name}.md"
            print(
                start_args(
                    role,
                    expected,
                    out_dir=args.out_dir,
                    profile_name=profile_name,
                    auto_write_filename=auto_write_filename,
                )
            )
            return 0
        return sync_profiles(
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

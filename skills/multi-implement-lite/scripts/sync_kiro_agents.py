#!/usr/bin/env python3
"""Sync specialized Kiro custom agents into ~/.kiro/agents/ for multi-implement-lite.

Usage:
    python3 sync_kiro_agents.py [--check] [--dry-run] [--force]
                                [--out-dir ~/.kiro/agents]
                                [--config ~/.kiro/multi-implement-lite.json]
                                [--opus-model <slug>] [--sonnet-model <slug>]
                                [--models-json <path>] [--allow-auto-fallback]
                                [--print-models]

Renders and installs the namespaced Kiro custom agent profiles managed by
multi-implement-lite (`multi-implement-lite-coordinator.md` and
`multi-implement-lite-worker.md`) into `~/.kiro/agents/` without touching task
git worktrees or non-namespaced user agents.

Optional per-machine extra tools (such as MCP servers `@<server>`) can be
configured in `<out-dir>/../multi-implement-lite.json` (default
`~/.kiro/multi-implement-lite.json`, or `--config <path>`) under
`{"extra_tools": {"shared": [...], "coordinator": [...], "worker": [...]}}`.

Each managed `.md` file embeds an HTML provenance comment immediately after its
YAML frontmatter (`<!-- multi-implement-lite-managed: sha256=<digest> -->`; no
sidecar `.json` files are written into `~/.kiro/agents/`).

Exit codes:
    0  All managed profiles synced (or verified up-to-date under --check).
    1  Missing or stale profiles under --check, or model/template/I/O error.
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
DEFAULT_OUT_DIR = Path.home() / ".kiro" / "agents"
CONFIG_FILENAME = "multi-implement-lite.json"
COORDINATOR_BASE_TOOLS = frozenset({"read", "write", "shell", "subagent"})
WORKER_BASE_TOOLS = frozenset({"read", "write", "shell"})
CONFIG_TOP_KEYS = frozenset({"extra_tools"})
EXTRA_TOOLS_KEYS = frozenset({"shared", "coordinator", "worker"})

MODEL_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
TOOL_ID_RE = re.compile(
    r"\A(?:@[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?|[A-Za-z0-9][A-Za-z0-9._-]*)\Z"
)
PROVENANCE_RE = re.compile(
    r"\A(---\n.*?\n---\n)<!-- multi-implement-lite-managed: sha256=([0-9a-f]{64}) -->\n",
    re.S,
)
FRONTMATTER_SPLIT_RE = re.compile(r"\A(---\n.*?\n---\n)", re.S)
DATE_TOKEN_RE = re.compile(r"^(?:19|20)\d{6}$")
PROVIDER_REV_RE = re.compile(r"(?:-v\d+)?(?::\d+)?$", re.I)
PLACEHOLDER_RE = re.compile(r"\{\{([A-Z_]+)\}\}")


class SyncError(Exception):
    """Raised when model resolution, config loading, or template rendering fails."""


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


def load_extra_tools(config_path: Path, *, required: bool) -> tuple[list[str], list[str]]:
    """Load and validate (coordinator_tools, worker_tools) from multi-implement-lite.json."""
    try:
        raw = config_path.read_text(encoding="utf-8")
    except FileNotFoundError as err:
        if required:
            raise SyncError(f"config file not found: '{config_path}'") from err
        return [], []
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
    for key in ("shared", "coordinator", "worker"):
        raw_list = extra_tools.get(key, [])
        if not isinstance(raw_list, list):
            raise SyncError(f"'extra_tools.{key}' in '{config_path}' must be a JSON array")
        parsed[key] = [
            validate_tool_id(item, f"{config_path} (extra_tools.{key})")
            for item in raw_list
        ]

    return (
        list(dict.fromkeys(parsed["shared"] + parsed["coordinator"])),
        list(dict.fromkeys(parsed["shared"] + parsed["worker"])),
    )


def format_extra_tools(
    tools: Iterable[str], *, base_tools: frozenset[str], source: str
) -> str:
    """Validate, deduplicate against base tools, and format YAML list entries."""
    seen = set(base_tools)
    lines: list[str] = []
    for item in tools:
        tool = validate_tool_id(item, source)
        if tool in seen:
            continue
        seen.add(tool)
        lines.append(f'\n  - "{tool}"')
    return "".join(lines)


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
    require_opus: bool = True,
) -> tuple[str | None, str]:
    """Resolve (opus_model, sonnet_model) according to precedence, overrides, and fallback policy."""
    if opus_override is not None:
        validate_model_id(opus_override, "--opus-model")
    if sonnet_override is not None:
        validate_model_id(sonnet_override, "--sonnet-model")

    families: tuple[tuple[str, str | None], ...] = (
        (("opus", opus_override), ("sonnet", sonnet_override))
        if require_opus
        else (("sonnet", sonnet_override),)
    )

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
    elif sonnet_override and (not require_opus or opus_override) and shutil.which(kiro_bin) is None:
        return (opus_override if require_opus else None), sonnet_override
    else:
        try:
            catalog = query_kiro_models(kiro_bin=kiro_bin)
        except SyncError as err:
            if not allow_auto_fallback:
                raise
            print(f"warn   {err}; falling back to 'auto' (--allow-auto-fallback)", file=sys.stderr)
            return (
                (opus_override or "auto") if require_opus else None,
                sonnet_override or "auto",
            )

    resolved: dict[str, str] = {}
    for family, override in families:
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

    return resolved.get("opus"), resolved["sonnet"]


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
    return f"{header}<!-- multi-implement-lite-managed: sha256={digest} -->\n{rest}"


def build_expected_profiles(
    *,
    sonnet_model: str,
    templates_dir: Path = TEMPLATES_DIR,
    coordinator_extra_tools: Iterable[str] = (),
    worker_extra_tools: Iterable[str] = (),
) -> dict[str, str]:
    """Render all managed Kiro custom agent files in memory."""
    validate_model_id(sonnet_model, "sonnet_model")

    profile_specs = (
        (
            "multi-implement-lite-coordinator.md",
            COORDINATOR_BASE_TOOLS,
            coordinator_extra_tools,
            "coordinator_extra_tools",
        ),
        (
            "multi-implement-lite-worker.md",
            WORKER_BASE_TOOLS,
            worker_extra_tools,
            "worker_extra_tools",
        ),
    )

    profiles: dict[str, str] = {}
    for filename, base_tools, extra_tools, source in profile_specs:
        tpl_path = templates_dir / filename
        if not tpl_path.is_file():
            raise SyncError(f"missing Kiro agent template: {tpl_path}")
        try:
            tpl = tpl_path.read_text(encoding="utf-8")
        except OSError as err:
            raise SyncError(f"cannot read Kiro agent template: {err}") from err

        extras = format_extra_tools(extra_tools, base_tools=base_tools, source=source)
        profiles[filename] = render_with_provenance(
            tpl, {"SONNET_MODEL": sonnet_model, "EXTRA_TOOLS": extras}
        )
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
    return filename.endswith(".md") and filename.startswith("multi-implement-lite-")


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
                        f"stale  {existing} was generated by an older multi-implement-lite version; "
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
        help="path to machine-local multi-implement-lite JSON config (default: <out-dir>/../multi-implement-lite.json)",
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
        help="overwrite hand-edited or pre-existing unmanaged multi-implement-lite-*.md files",
    )
    parser.add_argument(
        "--opus-model",
        help="explicit model slug override for Top tier (used with --print-models)",
    )
    parser.add_argument(
        "--sonnet-model",
        help="explicit model slug override for Middle / Fast tier (multi-implement-lite-coordinator and multi-implement-lite-worker)",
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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        opus_model, sonnet_model = resolve_models(
            opus_override=args.opus_model,
            sonnet_override=args.sonnet_model,
            models_json=args.models_json,
            allow_auto_fallback=args.allow_auto_fallback,
            require_opus=args.print_models,
        )
        if args.print_models:
            print(json.dumps({"opus": opus_model, "sonnet": sonnet_model}))
            return 0

        config_path, config_required = resolve_config_path(args.out_dir, args.config)
        coord_extra_tools, worker_extra_tools = load_extra_tools(
            config_path, required=config_required
        )

        expected = build_expected_profiles(
            sonnet_model=sonnet_model,
            coordinator_extra_tools=coord_extra_tools,
            worker_extra_tools=worker_extra_tools,
        )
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

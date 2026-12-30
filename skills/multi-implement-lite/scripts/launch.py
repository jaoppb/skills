#!/usr/bin/env python3
"""Start this skill's managed agent profile with a preset model and effort.

Usage:
    python3 launch.py [--host {claude,agy}] [--preset PRESET] [--print-args]
                      [--model ID] [--effort LEVEL]
                      [--out-dir PATH] [--config PATH]
                      [extra host arguments...]

Syncs the managed profiles with the sibling `sync_<host>_agents.py` (installing
`missing` and refreshing `stale` files, never passing `--force`), then runs the
host binary with the profile's startup flags, the preset's model and effort,
and any extra arguments. Arguments after `--` are forwarded untouched.

With `--host agy` the model (the preset's or `--model`) must be listed by
`agy models`; otherwise, or when that command fails or lists nothing, nothing
is synced or started. `claude` models are not checked.

`--print-args` prints those arguments on one space-separated line instead of
running anything, for a shell function that wraps the host command. Stop on
failure, or the host would start without a profile:

    args=$(python3 launch.py --print-args) || return
    claude ${=args} "$@"    # zsh; bash: claude $args "$@"

Running the binary directly bypasses shell functions and aliases.

Exit codes:
    0    Arguments printed (the host's own exit code when it is run).
    1    Not inside Herdr where required, the `agy` model could not be confirmed
         by `agy models`, or the sync script reported an error.
    2    Usage error, hand-edited or unsafe managed files, or an extra argument
         `--print-args` cannot express on one line.
    127  Host binary not found.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The only lines that differ between the copies of this script.
SKILL_NAME = "multi-implement-lite"
PROFILE_ROLE = "coordinator"
REQUIRE_HERDR = True
DEFAULT_PRESET = "5"
# preset -> host -> (model, effort). Mirrors references/agent-effort.md;
# test_launch.py fails when they disagree. agy encodes effort in the model ID.
PRESETS: dict[str, dict[str, tuple[str, str | None]]] = {
    "1": {"claude": ("claude-fable-5-2", "medium"), "agy": ("gemini-4-carbon-medium", None)},
    "2": {"claude": ("claude-opus-5-6", "medium"), "agy": ("gemini-4-neon-medium", None)},
    "3": {"claude": ("claude-opus-5-6", "medium"), "agy": ("gemini-4-neon-medium", None)},
    "4": {"claude": ("claude-fable-5-2", "medium"), "agy": ("gemini-4-neon-medium", None)},
    "5": {"claude": ("claude-sonnet-5-6", "medium"), "agy": ("gemini-helium-medium", None)},
}

HOSTS = ("claude", "agy")


class LaunchError(Exception):
    """Raised when the host must not be started."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def build_parser() -> argparse.ArgumentParser:
    # No abbreviations: claude's `--print` must not be read as `--print-args`.
    parser = argparse.ArgumentParser(
        description=f"Start the {SKILL_NAME} {PROFILE_ROLE} profile.",
        allow_abbrev=False,
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="store_true", help="show this help")
    parser.add_argument("--host", choices=HOSTS, default="claude", help="default: claude")
    parser.add_argument(
        "--preset",
        choices=tuple(PRESETS),
        default=DEFAULT_PRESET,
        help=f"model preset from references/agent-effort.md (default: {DEFAULT_PRESET})",
    )
    parser.add_argument(
        "--print-args",
        action="store_true",
        help="print the host arguments on one line instead of running the host",
    )
    parser.add_argument("--model", help="override the preset's model")
    parser.add_argument("--effort", help="override the preset's effort")
    parser.add_argument("--out-dir", help="managed plugin directory (default: the sync script's)")
    parser.add_argument("--config", help="machine-local JSON config (default: the sync script's)")
    return parser


def check_agy_model(model: str) -> None:
    """Raise unless `agy models` lists the model."""
    refused = "nothing was started"
    try:
        result = subprocess.run(
            ["agy", "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except FileNotFoundError as err:
        raise LaunchError(f"cannot run 'agy': {err}", 127) from err
    except (OSError, subprocess.TimeoutExpired) as err:
        raise LaunchError(f"'agy models' failed: {err}; {refused}") from err
    if result.returncode != 0:
        sys.stderr.write(result.stderr)
        raise LaunchError(f"'agy models' exited {result.returncode}; {refused}")
    # One `<id>\t<display name>` line per model.
    listed = [line.split("\t")[0] for line in result.stdout.splitlines() if "\t" in line]
    if not listed:
        raise LaunchError(f"'agy models' listed no models; {refused}")
    if model not in listed:
        raise LaunchError(
            f"model '{model}' is not listed by 'agy models'; {refused}. "
            f"Pass --model with one of: {', '.join(listed)}"
        )


def run_sync(sync, argv: list[str]) -> str:
    """Run the sync script's CLI, returning its stdout or raising with its exit code."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = sync.main(argv)
    if code != 0:
        sys.stderr.write(out.getvalue())
        raise LaunchError("managed profiles are not usable (see above); nothing was started", code)
    return out.getvalue()


def profile_args(host: str, *, out_dir: str | None, config: str | None) -> list[str]:
    """Sync the managed profiles and return the role's startup flags."""
    sync = importlib.import_module(f"sync_{host}_agents")
    base: list[str] = []
    if out_dir:
        base += ["--out-dir", out_dir]
    if config:
        base += ["--config", config]
    # A plain sync writes missing and stale files and refuses hand edits.
    for line in run_sync(sync, base).splitlines():
        if not line.startswith("ok "):
            print(line, file=sys.stderr)
    return run_sync(sync, [*base, "--print-start-args", PROFILE_ROLE]).split()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    forwarded: list[str] = []
    if "--" in argv:
        split = argv.index("--")
        argv, forwarded = argv[:split], argv[split + 1 :]
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if args.help:
        # Never put help text on the stdout a caller turns into arguments.
        parser.print_help(sys.stderr if args.print_args else sys.stdout)
        return 2 if args.print_args else 0

    try:
        if REQUIRE_HERDR and os.environ.get("HERDR_ENV") != "1":
            raise LaunchError(
                f"{SKILL_NAME} runs inside Herdr only (HERDR_ENV=1 is not set); "
                "start it from a Herdr pane"
            )
        model, effort = PRESETS[args.preset][args.host]
        model = args.model or model
        if args.host == "agy":
            check_agy_model(model)
        host_args = profile_args(args.host, out_dir=args.out_dir, config=args.config)
        host_args += ["--model", model]
        if args.effort or effort:
            host_args += ["--effort", args.effort or effort]
        host_args += extra + forwarded

        if args.print_args:
            unprintable = [item for item in host_args if item.split() != [item]]
            if unprintable:
                raise LaunchError(
                    f"--print-args cannot express empty or whitespace arguments: {unprintable!r}; "
                    "append them in the calling shell function instead",
                    2,
                )
            print(" ".join(host_args))
            return 0

        sys.stderr.flush()
        try:
            os.execvp(args.host, [args.host, *host_args])
        except OSError as err:
            raise LaunchError(f"cannot run '{args.host}': {err}", 127) from err
    except LaunchError as err:
        print(f"error: {err}", file=sys.stderr)
        return err.code
    return 0


if __name__ == "__main__":
    sys.exit(main())

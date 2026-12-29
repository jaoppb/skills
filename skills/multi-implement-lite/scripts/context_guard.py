#!/usr/bin/env python3
"""Keep oversized tool results out of a managed session's context.

Shipped inside the managed Claude Code plugin by sync_claude_agents.py, for
coordinator and worker sessions. A large result stays in context and is paid for
again on every later turn. One script, two hooks:

- PreToolUse on `Read`: block whole-file reads of long files, so the caller picks
  a line range or asks the bulk-reader sub-agent. Allowed: any call for part of a
  file, images, PDFs, notebooks and binaries, instruction files (skills, project
  rules, Markdown briefs under /tmp), and every read by the bulk-reader itself.
- PostToolUse on `Bash`: save long output of a successful command to a file and
  pass on its start, its end, and the path. Failed commands never reach this
  event. Claude Code's own `bashOutputMaxChars` is not used because it also cuts
  the end off failed output, where test summaries are.

Fails open: on any unexpected input or error the original call or result stands.
"""

from __future__ import annotations

import json
import os
import sys

MAX_LINES = 350
MAX_OUTPUT_CHARS = 12000
EXCERPT_CHARS = 4000  # kept from each end of a long output
READER = "bulk-reader"
NON_TEXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".pdf", ".ipynb")
INSTRUCTION_NAMES = {"SKILL.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md", "CONTRIBUTING.md"}
SKILL_ROOTS = ("/.claude/skills/", "/.agents/skills/")


def is_instruction_file(path: str) -> bool:
    return (
        os.path.basename(path) in INSTRUCTION_NAMES
        or any(root in path for root in SKILL_ROOTS)
        or (path.startswith("/tmp/") and path.endswith(".md"))
    )


def count_lines(path: str) -> int | None:
    """Return the number of lines, or None for a binary file."""
    lines, last = 0, b"\n"
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            if b"\0" in chunk:
                return None
            lines += chunk.count(b"\n")
            last = chunk[-1:]
    return lines + (last != b"\n")


def read_refusal(payload: dict) -> str | None:
    """Return why this Read must not run, or None to let it through."""
    agent = payload.get("agent_type") or ""
    if agent.rpartition(":")[2] == READER:
        return None
    args = payload["tool_input"]
    path = os.path.join(payload.get("cwd") or "", args["file_path"])
    if path.lower().endswith(NON_TEXT) or is_instruction_file(path) or not os.path.isfile(path):
        return None
    total = count_lines(path)
    if total is None or total <= MAX_LINES:
        return None
    offset, limit = args.get("offset"), args.get("limit")
    if (offset and int(offset) > 1) or (limit and int(limit) < total):
        return None
    plugin = agent.rpartition(":")[0]
    reader = f"{plugin}:{READER}" if plugin else READER
    return (
        f"{args['file_path']} has {total} lines; whole-file reads stop at {MAX_LINES}. "
        "If you know what you need, find it with `rg -n` and Read that range with offset and limit "
        "(always do this for code you are about to edit). To understand the whole file or several "
        f"files, ask the `{reader}` agent a specific question with the paths."
    )


def shortened_output(payload: dict) -> dict | None:
    """Return a replacement Bash result, or None to keep the original."""
    response = payload["tool_response"]
    if response.get("isImage") or response.get("persistedOutputPath"):
        return None
    text = "\n".join(part for part in (response["stdout"], response.get("stderr")) if part)
    if len(text) <= MAX_OUTPUT_CHARS:
        return None
    # Next to the results Claude Code itself persists for this session.
    folder = os.path.join(os.path.splitext(payload["transcript_path"])[0], "tool-results")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, f"{os.path.basename(payload['tool_use_id'])}-full.txt")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with open(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    note = (
        f"[... {len(text) - 2 * EXCERPT_CHARS} of {len(text)} characters left out here. "
        f"Full output: {path} (search it with rg, or Read a range) ...]"
    )
    excerpt = f"{text[:EXCERPT_CHARS]}\n{note}\n{text[-EXCERPT_CHARS:]}"
    return {**response, "stdout": excerpt, "stderr": ""}


def decide(payload: dict) -> dict | None:
    """Return the hookSpecificOutput for this event, or None to stay out of the way."""
    event = (payload["hook_event_name"], payload["tool_name"])
    if event == ("PreToolUse", "Read") and (reason := read_refusal(payload)):
        return {"permissionDecision": "deny", "permissionDecisionReason": reason}
    if event == ("PostToolUse", "Bash") and (output := shortened_output(payload)):
        return {"updatedToolOutput": output}
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        decision = decide(payload)
        if decision:
            event = {"hookEventName": payload["hook_event_name"], **decision}
            print(json.dumps({"hookSpecificOutput": event}))
    except Exception:  # noqa: BLE001 - a broken guard must never stop the work
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

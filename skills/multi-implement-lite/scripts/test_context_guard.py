#!/usr/bin/env python3
"""Tests for context_guard.py, run as the hook runs: JSON on stdin, JSON on stdout."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "context_guard.py"
sys.path.insert(0, str(SCRIPT.parent))
import context_guard as cg  # noqa: E402


class GuardTestCase(unittest.TestCase):
    def setUp(self) -> None:
        # Not under /tmp or an installed skill, where the guard exempts files.
        tmp = tempfile.TemporaryDirectory(dir="/var/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_hook(self, payload: object) -> dict | None:
        text = payload if isinstance(payload, str) else json.dumps(payload)
        result = subprocess.run(
            [sys.executable, str(SCRIPT)], input=text, capture_output=True, text=True, check=False
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout else None


class ReadTests(GuardTestCase):
    def file(self, name: str, lines: int) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n" * lines, encoding="utf-8")
        return path

    def read(self, path: Path | str, agent: str = "skill:worker", **args) -> dict | None:
        return self.run_hook(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Read",
                "agent_type": agent,
                "cwd": str(self.root),
                "tool_input": {"file_path": str(path), **args},
            }
        )

    def test_long_whole_file_read_is_blocked_and_names_both_ways_forward(self) -> None:
        output = self.read(self.file("long.py", cg.MAX_LINES + 1))
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertIn("offset and limit", output["permissionDecisionReason"])
        self.assertIn("`skill:bulk-reader`", output["permissionDecisionReason"])

    def test_file_at_the_threshold_is_allowed(self) -> None:
        self.assertIsNone(self.read(self.file("ok.py", cg.MAX_LINES)))

    def test_last_line_without_newline_counts(self) -> None:
        path = self.file("long.py", cg.MAX_LINES)
        path.write_text(path.read_text(encoding="utf-8") + "end", encoding="utf-8")
        self.assertIsNotNone(self.read(path))

    def test_ranges_are_allowed_unless_they_cover_the_whole_file(self) -> None:
        path = self.file("long.py", 1000)
        self.assertIsNone(self.read(path, limit=999))
        self.assertIsNone(self.read(path, offset=400))
        self.assertIsNone(self.read(path, offset=400, limit=50))
        self.assertIsNotNone(self.read(path, limit=2000))
        self.assertIsNotNone(self.read(path, offset=1, limit=1000))

    def test_the_bulk_reader_itself_is_never_blocked(self) -> None:
        path = self.file("long.py", 1000)
        self.assertIsNone(self.read(path, agent="skill:bulk-reader"))
        self.assertIsNotNone(self.read(path, agent="skill:coordinator"))

    def test_instruction_files_are_exempt(self) -> None:
        for name in ("AGENTS.md", "x/.claude/skills/a/references/b.md", "x/.agents/skills/a/c.md"):
            with self.subTest(name=name):
                self.assertIsNone(self.read(self.file(name, 1000)))
        self.assertIsNotNone(self.read(self.file("docs/design.md", 1000)))

    def test_briefs_under_tmp_are_exempt_but_other_tmp_files_are_not(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            for name, blocked in (("brief-1.md", False), ("build.log", True)):
                path = Path(tmp) / name
                path.write_text("x\n" * 1000, encoding="utf-8")
                self.assertEqual(self.read(path) is not None, blocked, name)

    def test_non_text_and_missing_files_pass(self) -> None:
        self.assertIsNone(self.read(self.file("shot.PNG", 1000)))
        self.assertIsNone(self.read(self.root / "absent.py"))
        binary = self.root / "blob"
        binary.write_bytes(b"\0" + b"\n" * 1000)
        self.assertIsNone(self.read(binary))

    def test_relative_path_resolves_against_the_session_directory(self) -> None:
        self.file("long.py", 1000)
        self.assertIsNotNone(self.read("long.py"))


class BashTests(GuardTestCase):
    def bash(self, stdout: str, *, event: str = "PostToolUse", **response) -> dict | None:
        return self.run_hook(
            {
                "hook_event_name": event,
                "tool_name": "Bash",
                "tool_use_id": "toolu_1",
                "transcript_path": str(self.root / "session.jsonl"),
                "tool_input": {"command": "x"},
                "tool_response": {"stdout": stdout, "stderr": "", "interrupted": False, **response},
            }
        )

    def test_long_output_keeps_both_ends_and_saves_everything(self) -> None:
        text = "FIRST\n" + "é" * cg.MAX_OUTPUT_CHARS + "\n3 tests failed"
        output = self.bash(text)["updatedToolOutput"]
        self.assertTrue(output["stdout"].startswith("FIRST\n"))
        self.assertTrue(output["stdout"].endswith("\n3 tests failed"))
        self.assertLess(len(output["stdout"]), cg.MAX_OUTPUT_CHARS)
        self.assertIs(output["interrupted"], False)
        saved = self.root / "session" / "tool-results" / "toolu_1-full.txt"
        self.assertIn(str(saved), output["stdout"])
        self.assertEqual(saved.read_text(encoding="utf-8"), text)
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)

    def test_stderr_counts_and_is_kept(self) -> None:
        output = self.bash("out", stderr="e" * cg.MAX_OUTPUT_CHARS + "LAST")["updatedToolOutput"]
        self.assertTrue(output["stdout"].endswith("LAST"))
        self.assertEqual(output["stderr"], "")

    def test_short_output_is_untouched(self) -> None:
        self.assertIsNone(self.bash("x" * cg.MAX_OUTPUT_CHARS))
        self.assertFalse((self.root / "session").exists())

    def test_images_persisted_and_failed_results_are_untouched(self) -> None:
        long = "x" * (cg.MAX_OUTPUT_CHARS + 1)
        self.assertIsNone(self.bash(long, isImage=True))
        self.assertIsNone(self.bash(long, persistedOutputPath="/somewhere"))
        self.assertIsNone(self.bash(long, event="PostToolUseFailure"))

    def test_unwritable_location_keeps_the_original_output(self) -> None:
        (self.root / "session").write_text("a file, not a folder", encoding="utf-8")
        self.assertIsNone(self.bash("x" * (cg.MAX_OUTPUT_CHARS + 1)))


class FailOpenTests(GuardTestCase):
    def test_unexpected_input_never_blocks(self) -> None:
        cases = ("", "not json", "[]", "{}", {"hook_event_name": "PreToolUse", "tool_name": "Read"})
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertIsNone(self.run_hook(payload))


if __name__ == "__main__":
    unittest.main()

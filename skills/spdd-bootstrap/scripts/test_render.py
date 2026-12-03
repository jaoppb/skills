#!/usr/bin/env python3
"""Tests for render.py."""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render  # noqa: E402

TEMPLATES = {p.stem: p.read_text() for p in sorted(render.TEMPLATES.glob("*.md"))}
FLAGS = sorted({f for t in TEMPLATES.values() for f in render.ANY_FLAG.findall(t)})
VALUES = sorted({v for t in TEMPLATES.values() for v in render.INLINE_VALUE.findall(t)})


def run(flags: dict[str, bool], out: Path, *extra: str) -> tuple[int, str, dict[str, str]]:
    """Run render.main() on the real templates; return (exit code, stdout, skills by name)."""
    profile = out.parent / "profile.json"
    profile.write_text(json.dumps({"flags": flags, "values": {v: f"<{v.lower()}>" for v in VALUES}}))
    argv = ["render.py", "--profile", str(profile), "--out", str(out), *extra]
    stdout = io.StringIO()
    with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
        code = render.main()
    return code, stdout.getvalue(), {p.parent.name: p.read_text() for p in out.glob("*/SKILL.md")}


def letter_problems(text: str) -> list[str]:
    """Sub-steps that are out of sequence or empty, outside code fences."""
    problems = []
    lines = text.split("\n")
    expected = None
    fenced = False
    for i, line in enumerate(lines):
        if render.FENCE.match(line):
            fenced = not fenced
        if fenced:
            continue
        if render.NUMBERED_STEP.match(line):
            expected = "a"
        step = render.SUB_STEP.match(line)
        if not (step and expected):
            continue
        if step.group(1) != expected:
            problems.append(f"line {i + 1}: {step.group(1)}. should be {expected}.")
        expected = chr(ord(step.group(1)) + 1)
        if line.endswith(":") and render.is_empty_body(lines, i + 1):
            problems.append(f"line {i + 1}: {step.group(1)}. is empty")
    return problems


class FixSubStepsTest(unittest.TestCase):
    def test_drops_empty_sub_step_and_reletters(self) -> None:
        text = "1. Explore\n\n   a. First:\n   - one\n\n   b. Empty:\n\n   c. Third:\n   - three\n\n   d. Last sentence.\n"
        self.assertEqual(
            render.fix_sub_steps(text),
            "1. Explore\n\n   a. First:\n   - one\n\n   b. Third:\n   - three\n\n   c. Last sentence.\n",
        )

    def test_drops_empty_sub_step_before_next_numbered_step_and_at_end(self) -> None:
        text = "1. One\n\n   a. Kept.\n\n   b. Empty:\n\n2. Two\n\n   a. Empty:\n"
        self.assertEqual(render.fix_sub_steps(text), "1. One\n\n   a. Kept.\n\n2. Two\n")

    def test_closes_gap_left_by_a_removed_block(self) -> None:
        text = "1. One\n\n   a. A.\n\n   c. C.\n\n   e. E.\n\n2. Two\n\n   b. B.\n"
        self.assertEqual(render.fix_sub_steps(text), "1. One\n\n   a. A.\n\n   b. C.\n\n   c. E.\n\n2. Two\n\n   a. B.\n")

    def test_keeps_sub_step_with_a_body(self) -> None:
        for text in (
            "1. One\n\n   a. Head:\n   - bullet\n",
            "1. One\n\n   a. Head:\n\n   A paragraph that belongs to it.\n\n   b. Next.\n",
            "1. One\n\n   a. A sentence, no colon.\n\n   b. Next.\n",
        ):
            self.assertEqual(render.fix_sub_steps(text), text)

    def test_leaves_code_fences_and_text_before_the_first_step_alone(self) -> None:
        text = "   c. Before any step:\n\n1. One\n\n   ```text\n   c. Inside a fence:\n\n   ```\n\n   a. Real.\n"
        self.assertEqual(render.fix_sub_steps(text), text)


class RealTemplatesTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def render(self, flags: dict[str, bool], name: str = "skills") -> dict[str, str]:
        code, stdout, skills = run(flags, self.tmp / name)
        self.assertEqual(code, 0, stdout)
        self.assertNotIn("polish", stdout)
        return skills

    def test_issue_31_flag_set_renders_clean(self) -> None:
        flags = dict.fromkeys(FLAGS, True)
        flags.update(schema=False, domainrefs=False, design=False, adr=False, memory=True, board=True)
        skills = self.render(flags)
        self.assertEqual(len(skills), len(TEMPLATES))
        for name, text in skills.items():
            with self.subTest(skill=name):
                self.assertEqual(letter_problems(text), [])
                for phrase in ("design docs", "decision record", "Remind the user", "docs/notes.md", "use case"):
                    self.assertNotIn(phrase, text)
                self.assertFalse(re.search(r"steps? [a-z][–-][a-z]\b", text))
        analysis = skills["spdd-analysis"]
        self.assertNotIn("Targeted schema and reference exploration", analysis)
        self.assertIn("   c. **Targeted code exploration**:", analysis)
        self.assertIn("   d. **Design and decision context**:", analysis)
        self.assertIn("   e. **Controlled expansion", analysis)
        self.assertIn("/spdd-analysis #14 @<file>", analysis)
        self.assertIn("/spdd-reasons-canvas #12 @<file>", skills["spdd-reasons-canvas"])
        self.assertIn("belongs in the code or the tests.", skills["spdd-reasons-canvas"])
        self.assertIn("   **Board.** <board_after>", skills["spdd-generate"])
        self.assertNotIn("<memory_tools>", skills["spdd-generate"])
        self.assertIn("(<memory_rule>)", skills["spdd-generate"])
        self.assertNotIn("<memory_tools>", skills["spdd-sync"])

    def test_design_and_adr_on_keep_their_wording(self) -> None:
        skills = self.render(dict.fromkeys(FLAGS, True))
        self.assertIn("belongs in the code, the tests or the design docs.", skills["spdd-reasons-canvas"])
        self.assertIn("belongs in the code, the tests or the design docs.", skills["spdd-sync"])
        self.assertIn("a trap too small for a decision record, offer", skills["spdd-generate"])
        self.assertIn("   c. **Targeted schema and reference exploration**:", skills["spdd-analysis"])

    def test_flag_sweep_leaves_no_gaps_or_slots(self) -> None:
        sets = {"all-on": dict.fromkeys(FLAGS, True), "all-off": dict.fromkeys(FLAGS, False)}
        for flag in FLAGS:
            sets[f"only-{flag}-off"] = {**sets["all-on"], flag: False}
            sets[f"only-{flag}-on"] = {**sets["all-off"], flag: True}
        for label, flags in sets.items():
            for name, text in self.render(flags, label).items():
                with self.subTest(flags=label, skill=name):
                    self.assertEqual(letter_problems(text), [])
                    self.assertNotIn("{{", text)
                    self.assertFalse(re.search(r"steps? [a-z][–-][a-z]\b", text))

    def test_forced_rerun_overwrites_a_hand_edit_and_plain_rerun_reports_it(self) -> None:
        flags = dict.fromkeys(FLAGS, True)
        out = self.tmp / "skills"
        self.assertEqual(run(flags, out)[0], 0)
        skill = out / "spdd-generate" / "SKILL.md"
        raw = skill.read_text()
        skill.write_text(raw + "hand edit\n")
        self.assertEqual(run(flags, out)[0], 2)
        self.assertTrue(skill.read_text().endswith("hand edit\n"))
        self.assertEqual(run(flags, out, "--force")[0], 0)
        self.assertEqual(skill.read_text(), raw)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tests for sync_claude_agents.py.

Shared with the other skills that ship the script, plus this skill's own
bulk-reader agent, context guard hooks, and auto-compact window.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_claude_agents as sca  # noqa: E402

LENSES = {"alpha": "flagship", "beta": "fast/balanced"}


def make_review_skill(root: Path, name: str) -> Path:
    skill_dir = root / name
    lenses_dir = skill_dir / "references" / "lenses"
    lenses_dir.mkdir(parents=True)
    (skill_dir / "references" / "reviewer-contract.md").write_text(
        f"CONTRACT for {name}\n", encoding="utf-8"
    )
    for lens, tier in LENSES.items():
        (lenses_dir / f"{lens}.md").write_text(
            f"# {lens}\n\n- **Tier**: `{tier}`\n\nBODY {name} {lens}\n", encoding="utf-8"
        )
    return skill_dir


def frontmatter(text: str) -> dict[str, str]:
    lines = text.split("\n")
    assert lines[0] == "---"
    fields: dict[str, str] = {}
    for line in lines[1 : lines.index("---", 1)]:
        key, _, value = line.partition(": ")
        fields[key] = value
    return fields


class SyncTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.out_dir = self.root / "home" / sca.SKILL_NAME / "plugin"
        self.review_dirs = {
            name: make_review_skill(self.root / "skills", name) for name in sca.REVIEW_SKILLS
        }

    def build(self, **kwargs) -> dict[str, str]:
        return sca.build_expected_files(review_dirs=self.review_dirs, **kwargs)

    def cli(self, *args: str) -> tuple[int, str, str]:
        argv = ["--out-dir", str(self.out_dir)]
        for name, path in self.review_dirs.items():
            argv += [f"--{name}-dir", str(path)]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sca.main([*argv, *args])
        return code, out.getvalue(), err.getvalue()


class RenderTests(SyncTestCase):
    def test_renders_manifest_roles_and_one_profile_per_lens(self) -> None:
        files = self.build()
        expected = {
            sca.PLUGIN_MANIFEST,
            sca.HOOK_SCRIPT,
            "agents/bulk-reader.md",
            "agents/coordinator.md",
            "agents/worker.md",
        } | {f"agents/{skill}-{lens}.md" for skill in sca.REVIEW_SKILLS for lens in LENSES}
        self.assertEqual(set(files), expected)
        self.assertEqual(json.loads(files[sca.PLUGIN_MANIFEST])["name"], sca.SKILL_NAME)

    def test_role_profiles_are_scoped_and_pin_no_model(self) -> None:
        files = self.build()
        for role in sca.ROLES:
            fields = frontmatter(files[f"agents/{role}.md"])
            tools = fields["tools"].split(", ")
            self.assertEqual(fields["name"], role)
            self.assertNotIn("model", fields)
            self.assertIn("not an external specialist override", fields["description"])
            for required in ("Read", "Bash", "Monitor", "Skill", "AskUserQuestion"):
                self.assertIn(required, tools)
            self.assertFalse([tool for tool in tools if tool.startswith("mcp__")])
            self.assertIn(f"`{sca.SKILL_NAME}:{role}`", files[f"agents/{role}.md"])
            # Sub-agents are limited to the bulk reader.
            self.assertIn(f"Agent({sca.SKILL_NAME}:bulk-reader)", tools)
            self.assertNotIn("Agent", tools)
        coordinator_tools = frontmatter(files["agents/coordinator.md"])["tools"].split(", ")
        self.assertNotIn("Edit", coordinator_tools)

    def test_bulk_reader_is_read_only_on_the_cheapest_model(self) -> None:
        fields = frontmatter(self.build()["agents/bulk-reader.md"])
        self.assertEqual(fields["name"], "bulk-reader")
        self.assertEqual(fields["model"], "haiku")
        self.assertEqual(fields["tools"], "Read, Grep, Glob")

    def test_manifest_hooks_run_the_managed_script(self) -> None:
        self.cli()
        hooks = json.loads((self.out_dir / sca.PLUGIN_MANIFEST).read_text("utf-8"))["hooks"]
        self.assertEqual(
            {event: entries[0]["matcher"] for event, entries in hooks.items()},
            {"PreToolUse": "Read", "PostToolUse": "Bash"},
        )
        target = self.root / "long.py"
        target.write_text("x\n" * 1000, encoding="utf-8")
        payload = json.dumps(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Read",
                "tool_input": {"file_path": str(target)},
            }
        )

        def run() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                hooks["PreToolUse"][0]["hooks"][0]["command"],
                shell=True,
                input=payload,
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(self.out_dir)},
            )

        self.assertIn('"deny"', run().stdout)
        # python3 exits 2 on a missing script, which would block every Read.
        (self.out_dir / sca.HOOK_SCRIPT).unlink()
        gone = run()
        self.assertEqual((gone.returncode, gone.stdout), (0, ""))

    def test_lens_profiles_are_read_only_and_tier_pinned(self) -> None:
        files = self.build()
        for skill in sca.REVIEW_SKILLS:
            for lens, tier in LENSES.items():
                text = files[f"agents/{skill}-{lens}.md"]
                fields = frontmatter(text)
                self.assertEqual(fields["name"], f"{skill}-{lens}")
                self.assertEqual(fields["tools"], "Read, Grep, Glob")
                self.assertEqual(fields["model"], sca.TIER_MODELS[tier])
                self.assertIn(f"CONTRACT for {skill}", text)
                self.assertIn(f"BODY {skill} {lens}", text)
                self.assertNotIn("{{", text)

    def test_every_profile_carries_matching_provenance(self) -> None:
        for relpath, text in self.build().items():
            if relpath == sca.PLUGIN_MANIFEST:
                continue
            script = relpath == sca.HOOK_SCRIPT
            match = (sca.SCRIPT_PROVENANCE_RE if script else sca.PROVENANCE_RE).match(text)
            self.assertIsNotNone(match, relpath)
            self.assertEqual(sca.sha256(match.group(1) + text[match.end():]), match.group(2))

    def test_extra_tools_are_appended_per_role_and_deduplicated(self) -> None:
        files = self.build(extra_tools={"worker": ["WebSearch", "mcp__srv__tool", "WebSearch"]})
        worker_tools = frontmatter(files["agents/worker.md"])["tools"].split(", ")
        self.assertEqual(worker_tools[-2:], ["WebSearch", "mcp__srv__tool"])
        self.assertNotIn("WebSearch", frontmatter(files["agents/coordinator.md"])["tools"])

    def test_missing_companion_skill_or_tier_fails(self) -> None:
        if not sca.REVIEW_SKILLS:
            self.skipTest("skill ships no review lens profiles")
        skill = sca.REVIEW_SKILLS[0]
        lens_path = self.review_dirs[skill] / "references" / "lenses" / "alpha.md"
        lens_path.write_text("# alpha\n\nno tier\n", encoding="utf-8")
        with self.assertRaisesRegex(sca.SyncError, "missing '- \\*\\*Tier"):
            self.build()
        self.review_dirs[skill] = self.root / "absent"
        with self.assertRaisesRegex(sca.SyncError, f"--{skill}-dir"):
            self.build()

    def test_malformed_or_unknown_placeholder_fails(self) -> None:
        with self.assertRaisesRegex(sca.SyncError, "malformed"):
            sca.render_with_provenance("---\nname: x\n---\n{{oops}}\n", {})
        with self.assertRaisesRegex(sca.SyncError, "missing template value"):
            sca.render_with_provenance("---\nname: x\n---\n{{NOPE}}\n", {})


class ConfigTests(SyncTestCase):
    def write_config(self, payload: object) -> Path:
        path = self.root / "config.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_default_config_path_and_absent_default_is_empty(self) -> None:
        path, required = sca.resolve_config_path(self.out_dir, None)
        self.assertEqual(path, self.root / "home" / f"{sca.SKILL_NAME}.json")
        self.assertFalse(required)
        config = sca.load_config(path, required=False)
        self.assertEqual(config["worker"], {"extra_tools": [], "mcp_config": []})

    def test_explicit_missing_config_fails(self) -> None:
        with self.assertRaisesRegex(sca.SyncError, "config file not found"):
            sca.load_config(self.root / "nope.json", required=True)

    def test_shared_and_role_entries_merge(self) -> None:
        mcp_a, mcp_b = self.root / "a.json", self.root / "b.json"
        mcp_a.write_text("not even json: never read", encoding="utf-8")
        mcp_b.write_text("{}", encoding="utf-8")
        config = sca.load_config(
            self.write_config(
                {
                    "extra_tools": {"shared": ["WebSearch"], "coordinator": ["mcp__t__list"]},
                    "mcp_config": {"shared": [str(mcp_a)], "worker": [str(mcp_b), str(mcp_a)]},
                }
            ),
            required=True,
        )
        self.assertEqual(config["coordinator"]["extra_tools"], ["WebSearch", "mcp__t__list"])
        self.assertEqual(config["worker"]["extra_tools"], ["WebSearch"])
        self.assertEqual(config["coordinator"]["mcp_config"], [str(mcp_a)])
        self.assertEqual(config["worker"]["mcp_config"], [str(mcp_a), str(mcp_b)])

    def test_invalid_config_is_rejected(self) -> None:
        spaced = self.root / "with space.json"
        spaced.write_text("{}", encoding="utf-8")
        cases = {
            "must contain a JSON object": [],
            "unknown key": {"tools": {}},
            "unknown extra_tools key": {"extra_tools": {"reviewer": []}},
            "must be a JSON array": {"extra_tools": {"worker": "WebSearch"}},
            "invalid tool identifier": {"extra_tools": {"worker": ["Bash(git *)"]}},
            "invalid tool identifier ": {"extra_tools": {"worker": ["Read\n---"]}},
            "not found": {"mcp_config": {"worker": [str(self.root / "absent.json")]}},
            "shell-special": {"mcp_config": {"worker": [str(spaced)]}},
            "invalid path": {"mcp_config": {"worker": [3]}},
        }
        for message, payload in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(sca.SyncError, message.strip()):
                    sca.load_config(self.write_config(payload), required=True)

    def test_invalid_json_config_exits_1(self) -> None:
        path = self.root / "config.json"
        path.write_text("{", encoding="utf-8")
        code, _, err = self.cli("--config", str(path), "--check")
        self.assertEqual(code, 1)
        self.assertIn("error: invalid JSON", err)


class SyncTests(SyncTestCase):
    def test_check_reports_missing_then_sync_then_ok(self) -> None:
        code, out, _ = self.cli("--check")
        self.assertEqual(code, 1)
        self.assertIn("missing", out)
        self.assertFalse(self.out_dir.exists())

        code, out, _ = self.cli()
        self.assertEqual(code, 0)
        self.assertTrue((self.out_dir / sca.PLUGIN_MANIFEST).is_file())
        self.assertTrue((self.out_dir / "agents" / "worker.md").is_file())

        code, out, _ = self.cli("--check")
        self.assertEqual(code, 0)
        self.assertNotIn("missing", out)

    def test_dry_run_writes_nothing(self) -> None:
        code, out, _ = self.cli("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would write", out)
        self.assertFalse(self.out_dir.exists())

    def test_stale_managed_profile_is_refreshed(self) -> None:
        self.cli()
        target = self.out_dir / "agents" / "worker.md"
        stale = sca.render_with_provenance("---\nname: worker\n---\nold body\n", {})
        target.write_text(stale, encoding="utf-8")
        code, out, _ = self.cli("--check")
        self.assertEqual(code, 1)
        self.assertIn(f"stale   {target}", out)
        self.assertEqual(self.cli()[0], 0)
        self.assertEqual(self.cli("--check")[0], 0)

    def test_hand_edit_is_a_conflict_until_forced(self) -> None:
        self.cli()
        target = self.out_dir / "agents" / "coordinator.md"
        target.write_text(target.read_text(encoding="utf-8") + "\nmine\n", encoding="utf-8")
        for args in (("--check",), ()):
            code, _, err = self.cli(*args)
            self.assertEqual(code, 2)
            self.assertIn("hand-edited since last sync", err)
        self.assertIn("mine", target.read_text(encoding="utf-8"))
        self.assertEqual(self.cli("--force")[0], 0)
        self.assertEqual(self.cli("--check")[0], 0)

    def test_hook_script_edits_conflict_and_old_versions_refresh(self) -> None:
        self.cli()
        target = self.out_dir / sca.HOOK_SCRIPT
        current = target.read_text(encoding="utf-8")
        target.write_text(current + "# mine\n", encoding="utf-8")
        self.assertEqual(self.cli()[0], 2)
        source = self.root / "old.py"
        source.write_text("#!/usr/bin/env python3\nprint()\n", encoding="utf-8")
        target.write_text(sca.render_hook_script(source), encoding="utf-8")
        self.assertEqual(self.cli("--check")[0], 1)
        self.assertEqual(self.cli()[0], 0)
        self.assertEqual(target.read_text(encoding="utf-8"), current)

    def test_unmanaged_file_at_managed_path_is_a_conflict(self) -> None:
        (self.out_dir / "agents").mkdir(parents=True)
        (self.out_dir / "agents" / "worker.md").write_text("---\nname: worker\n---\n", "utf-8")
        code, _, err = self.cli()
        self.assertEqual(code, 2)
        self.assertIn("unmanaged file", err)

    def test_manifest_stale_when_ours_conflict_when_foreign(self) -> None:
        self.cli()
        manifest = self.out_dir / sca.PLUGIN_MANIFEST
        manifest.write_text(json.dumps({"name": sca.SKILL_NAME, "version": "0"}), "utf-8")
        self.assertEqual(self.cli("--check")[0], 1)
        self.assertEqual(self.cli()[0], 0)
        manifest.write_text(json.dumps({"name": "someone-else"}), "utf-8")
        self.assertEqual(self.cli("--check")[0], 2)

    def test_symlinks_are_refused(self) -> None:
        self.cli()
        target = self.out_dir / "agents" / "worker.md"
        victim = self.root / "victim.md"
        victim.write_text("keep", encoding="utf-8")
        target.unlink()
        target.symlink_to(victim)
        code, _, err = self.cli("--force")
        self.assertEqual(code, 2)
        self.assertIn("symlink target refused", err)
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

    def test_symlinked_parent_or_out_dir_is_refused(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.out_dir.mkdir(parents=True)
        (self.out_dir / "agents").symlink_to(elsewhere)
        code, _, err = self.cli("--force")
        self.assertEqual(code, 2)
        self.assertIn("non-directory parent refused", err)
        self.assertEqual(list(elsewhere.iterdir()), [])

        (self.out_dir / "agents").unlink()
        self.out_dir.rmdir()
        self.out_dir.symlink_to(elsewhere)
        code, _, err = self.cli()
        self.assertEqual(code, 2)
        self.assertIn("is a symlink or not a directory", err)

    def test_obsolete_managed_profile_is_reported_not_deleted(self) -> None:
        self.cli()
        obsolete = self.out_dir / "agents" / "diff-review-retired.md"
        obsolete.write_text(
            sca.render_with_provenance("---\nname: diff-review-retired\n---\nbody\n", {}), "utf-8"
        )
        code, out, _ = self.cli("--check")
        self.assertEqual(code, 0)
        self.assertIn(f"stale  {obsolete}", out)
        self.assertTrue(obsolete.exists())


class StartArgsTests(SyncTestCase):
    def test_refuses_unsynced_plugin(self) -> None:
        code, out, err = self.cli("--print-start-args", "worker")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("is not synced", err)

    def test_prints_scoped_flags_per_role(self) -> None:
        self.cli()
        for role in sca.ROLES:
            code, out, _ = self.cli("--print-start-args", role)
            self.assertEqual(code, 0)
            self.assertEqual(
                out,
                f"--plugin-dir {self.out_dir} --agent {sca.SKILL_NAME}:{role} --strict-mcp-config "
                "--autocompact 150k\n",
            )

    def test_opted_in_mcp_config_is_passed_only_to_its_role(self) -> None:
        mcp = self.root / "mcp.json"
        mcp.write_text("{}", encoding="utf-8")
        config = self.root / "config.json"
        config.write_text(json.dumps({"mcp_config": {"coordinator": [str(mcp)]}}), "utf-8")
        self.cli("--config", str(config))
        _, coordinator, _ = self.cli("--config", str(config), "--print-start-args", "coordinator")
        _, worker, _ = self.cli("--config", str(config), "--print-start-args", "worker")
        self.assertTrue(coordinator.endswith(f"--autocompact 150k --mcp-config {mcp}\n"))
        self.assertTrue(worker.endswith("--autocompact 150k\n"))

    def test_out_dir_with_whitespace_is_rejected(self) -> None:
        self.out_dir = self.root / "with space" / "plugin"
        self.assertEqual(self.cli()[0], 0)
        code, _, err = self.cli("--print-start-args", "worker")
        self.assertEqual(code, 1)
        self.assertIn("shell-special", err)


if __name__ == "__main__":
    unittest.main()

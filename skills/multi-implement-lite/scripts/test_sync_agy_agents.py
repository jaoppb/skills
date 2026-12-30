#!/usr/bin/env python3
"""Tests for sync_agy_agents.py.

Shared with the other skills that ship the script, apart from PerTaskMcpTests:
every expectation is derived from the module's own SKILL_NAME and REVIEW_SKILLS.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_agy_agents as saa  # noqa: E402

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


def tools_of(text: str) -> list[str]:
    value = frontmatter(text)["tools"]
    assert value.startswith("[") and value.endswith("]")
    return value[1:-1].split(", ")


def role_path(role: str) -> str:
    return f"agents/{saa.SKILL_NAME}-{role}.md"


class SyncTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.config_dir = self.root / "home" / "config"
        self.out_dir = self.config_dir / "plugins" / saa.SKILL_NAME
        self.review_dirs = {
            name: make_review_skill(self.root / "skills", name) for name in saa.REVIEW_SKILLS
        }

    def build(self, **kwargs) -> dict[str, str]:
        return saa.build_expected_files(review_dirs=self.review_dirs, **kwargs)

    def cli(self, *args: str) -> tuple[int, str, str]:
        argv = ["--out-dir", str(self.out_dir)]
        for name, path in self.review_dirs.items():
            argv += [f"--{name}-dir", str(path)]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = saa.main([*argv, *args])
        return code, out.getvalue(), err.getvalue()

    def write_plugin_state(self, payload: object) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        (self.config_dir / saa.PLUGIN_STATE_FILENAME).write_text(
            payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8"
        )


class RenderTests(SyncTestCase):
    def test_renders_manifest_roles_and_one_profile_per_lens(self) -> None:
        files = self.build()
        expected = {saa.PLUGIN_MANIFEST, role_path("coordinator"), role_path("worker")} | {
            f"agents/{saa.SKILL_NAME}-{skill}-{lens}.md"
            for skill in saa.REVIEW_SKILLS
            for lens in LENSES
        }
        self.assertEqual(set(files), expected)
        self.assertEqual(saa.PLUGIN_MANIFEST, "plugin.json")
        self.assertEqual(json.loads(files[saa.PLUGIN_MANIFEST])["name"], saa.SKILL_NAME)

    def test_role_profiles_are_scoped_main_agents_and_pin_no_model(self) -> None:
        files = self.build()
        for role in saa.ROLES:
            text = files[role_path(role)]
            fields = frontmatter(text)
            tools = tools_of(text)
            self.assertEqual(fields["name"], f"{saa.SKILL_NAME}-{role}")
            self.assertNotIn("model", fields)
            self.assertEqual(fields["mainAgent"], "true")
            self.assertEqual(fields["subagent"], "false")
            self.assertEqual(fields["inheritMcp"], "false")
            self.assertIn("not an external specialist override", fields["description"])
            for required in ("read_file", "run_command", "ask_question"):
                self.assertIn(required, tools)
            self.assertFalse([tool for tool in tools if tool.startswith("mcp")])
            self.assertIn(f"`{saa.SKILL_NAME}-{role}`", text)
            self.assertNotIn("{{", text)
        self.assertNotIn("edit_file", tools_of(files[role_path("coordinator")]))

    def test_subagent_tools_only_where_the_skill_dispatches_reviews(self) -> None:
        files = self.build()
        dispatching = [role for role in saa.ROLES if "invoke_subagent" in tools_of(files[role_path(role)])]
        if not saa.REVIEW_SKILLS:
            self.assertEqual(dispatching, [])
        else:
            self.assertIn("worker", dispatching)

    def test_lens_profiles_are_read_only_subagents_and_tier_pinned(self) -> None:
        files = self.build()
        for skill in saa.REVIEW_SKILLS:
            for lens, tier in LENSES.items():
                text = files[f"agents/{saa.SKILL_NAME}-{skill}-{lens}.md"]
                fields = frontmatter(text)
                self.assertEqual(fields["name"], f"{saa.SKILL_NAME}-{skill}-{lens}")
                self.assertEqual(fields["tools"], "[read_file]")
                self.assertEqual(fields["model"], saa.TIER_MODELS[tier])
                self.assertEqual(fields["mainAgent"], "false")
                self.assertEqual(fields["subagent"], "true")
                self.assertEqual(fields["inheritMcp"], "false")
                self.assertIn(f"CONTRACT for {skill}", text)
                self.assertIn(f"BODY {skill} {lens}", text)
                self.assertNotIn("{{", text)

    def test_every_profile_carries_matching_provenance(self) -> None:
        for relpath, text in self.build().items():
            if relpath == saa.PLUGIN_MANIFEST:
                continue
            match = saa.PROVENANCE_RE.match(text)
            self.assertIsNotNone(match, relpath)
            self.assertEqual(saa.sha256(match.group(1) + text[match.end():]), match.group(2))

    def test_extra_tools_are_appended_per_role_and_deduplicated(self) -> None:
        files = self.build(extra_tools={"worker": ["search_web", "schedule", "search_web"]})
        self.assertEqual(tools_of(files[role_path("worker")])[-2:], ["search_web", "schedule"])
        self.assertNotIn("search_web", tools_of(files[role_path("coordinator")]))

    def test_missing_companion_skill_or_tier_fails(self) -> None:
        if not saa.REVIEW_SKILLS:
            self.skipTest("skill ships no review lens profiles")
        skill = saa.REVIEW_SKILLS[0]
        lens_path = self.review_dirs[skill] / "references" / "lenses" / "alpha.md"
        lens_path.write_text("# alpha\n\nno tier\n", encoding="utf-8")
        with self.assertRaisesRegex(saa.SyncError, "missing '- \\*\\*Tier"):
            self.build()
        self.review_dirs[skill] = self.root / "absent"
        with self.assertRaisesRegex(saa.SyncError, f"--{skill}-dir"):
            self.build()

    def test_malformed_or_unknown_placeholder_fails(self) -> None:
        with self.assertRaisesRegex(saa.SyncError, "malformed"):
            saa.render_with_provenance("---\nname: x\n---\n{{oops}}\n", {})
        with self.assertRaisesRegex(saa.SyncError, "missing template value"):
            saa.render_with_provenance("---\nname: x\n---\n{{NOPE}}\n", {})


class ConfigTests(SyncTestCase):
    def write_config(self, payload: object) -> Path:
        path = self.root / "config.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_default_config_path_and_absent_default_is_empty(self) -> None:
        path, required = saa.resolve_config_path(self.out_dir, None)
        self.assertEqual(path, self.config_dir / f"{saa.SKILL_NAME}.json")
        self.assertFalse(required)
        config = saa.load_config(path, required=False)
        self.assertEqual(config["worker"], {"extra_tools": []})

    def test_explicit_missing_config_fails(self) -> None:
        with self.assertRaisesRegex(saa.SyncError, "config file not found"):
            saa.load_config(self.root / "nope.json", required=True)

    def test_shared_and_role_entries_merge(self) -> None:
        config = saa.load_config(
            self.write_config(
                {"extra_tools": {"shared": ["search_web"], "coordinator": ["schedule", "search_web"]}}
            ),
            required=True,
        )
        self.assertEqual(config["coordinator"]["extra_tools"], ["search_web", "schedule"])
        self.assertEqual(config["worker"]["extra_tools"], ["search_web"])

    def test_invalid_config_is_rejected(self) -> None:
        cases = {
            "must contain a JSON object": [],
            "unknown key": {"tools": {}},
            "unknown key ": {"mcp_config": {}},
            "unknown extra_tools key": {"extra_tools": {"reviewer": []}},
            "must be a JSON array": {"extra_tools": {"worker": "search_web"}},
            "invalid tool identifier": {"extra_tools": {"worker": ["mcp(server/*)"]}},
            "invalid tool identifier ": {"extra_tools": {"worker": ["read_file]\n---"]}},
        }
        for message, payload in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(saa.SyncError, message.strip()):
                    saa.load_config(self.write_config(payload), required=True)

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
        self.assertTrue((self.out_dir / saa.PLUGIN_MANIFEST).is_file())
        self.assertTrue((self.out_dir / role_path("worker")).is_file())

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
        target = self.out_dir / role_path("worker")
        stale = saa.render_with_provenance("---\nname: worker\n---\nold body\n", {})
        target.write_text(stale, encoding="utf-8")
        code, out, _ = self.cli("--check")
        self.assertEqual(code, 1)
        self.assertIn(f"stale   {target}", out)
        self.assertEqual(self.cli()[0], 0)
        self.assertEqual(self.cli("--check")[0], 0)

    def test_hand_edit_is_a_conflict_until_forced(self) -> None:
        self.cli()
        target = self.out_dir / role_path("coordinator")
        target.write_text(target.read_text(encoding="utf-8") + "\nmine\n", encoding="utf-8")
        for args in (("--check",), ()):
            code, _, err = self.cli(*args)
            self.assertEqual(code, 2)
            self.assertIn("hand-edited since last sync", err)
        self.assertIn("mine", target.read_text(encoding="utf-8"))
        self.assertEqual(self.cli("--force")[0], 0)
        self.assertEqual(self.cli("--check")[0], 0)

    def test_unmanaged_file_at_managed_path_is_a_conflict(self) -> None:
        (self.out_dir / "agents").mkdir(parents=True)
        (self.out_dir / role_path("worker")).write_text("---\nname: worker\n---\n", "utf-8")
        code, _, err = self.cli()
        self.assertEqual(code, 2)
        self.assertIn("unmanaged file", err)

    def test_manifest_stale_when_ours_conflict_when_foreign(self) -> None:
        self.cli()
        manifest = self.out_dir / saa.PLUGIN_MANIFEST
        manifest.write_text(json.dumps({"name": saa.SKILL_NAME, "version": "0"}), "utf-8")
        self.assertEqual(self.cli("--check")[0], 1)
        self.assertEqual(self.cli()[0], 0)
        manifest.write_text(json.dumps({"name": "someone-else"}), "utf-8")
        self.assertEqual(self.cli("--check")[0], 2)

    def test_symlinks_are_refused(self) -> None:
        self.cli()
        target = self.out_dir / role_path("worker")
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
        obsolete = self.out_dir / "agents" / f"{saa.SKILL_NAME}-diff-review-retired.md"
        obsolete.write_text(
            saa.render_with_provenance("---\nname: retired\n---\nbody\n", {}), "utf-8"
        )
        code, out, _ = self.cli("--check")
        self.assertEqual(code, 0)
        self.assertIn(f"stale  {obsolete}", out)
        self.assertTrue(obsolete.exists())


class PluginStateTests(SyncTestCase):
    def test_disabled_plugin_fails_check_and_start_args(self) -> None:
        self.cli()
        self.write_plugin_state({"plugins": {saa.SKILL_NAME: {"enabled": False}}})
        for args in (("--check",), ("--print-start-args", "worker")):
            code, out, err = self.cli(*args)
            self.assertEqual(code, 1)
            self.assertIn(f"error: managed plugin '{saa.SKILL_NAME}' is disabled", err)
            self.assertNotIn("--agent", out)

    def test_sync_still_writes_but_reports_disabled_plugin(self) -> None:
        self.write_plugin_state({"plugins": {saa.SKILL_NAME: {"enabled": False}}})
        code, _, err = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("is disabled", err)
        self.assertTrue((self.out_dir / saa.PLUGIN_MANIFEST).is_file())

    def test_enabled_absent_or_other_plugin_state_passes(self) -> None:
        self.cli()
        for payload in (
            {"plugins": {}},
            {"plugins": {saa.SKILL_NAME: {"enabled": True}}},
            {"plugins": {"someone-else": {"enabled": False}}},
            {"userSettings": {}},
        ):
            with self.subTest(payload=payload):
                self.write_plugin_state(payload)
                self.assertEqual(self.cli("--check")[0], 0)

    def test_unreadable_plugin_state_fails_loud(self) -> None:
        self.cli()
        self.write_plugin_state("{")
        code, _, err = self.cli("--check")
        self.assertEqual(code, 1)
        self.assertIn("invalid JSON in Antigravity plugin state", err)

    def test_drift_is_reported_before_disabled_state(self) -> None:
        self.write_plugin_state({"plugins": {saa.SKILL_NAME: {"enabled": False}}})
        code, out, err = self.cli("--check")
        self.assertEqual(code, 1)
        self.assertIn("missing", out)
        self.assertNotIn("disabled", err)


class StartArgsTests(SyncTestCase):
    def test_refuses_unsynced_plugin(self) -> None:
        code, out, err = self.cli("--print-start-args", "worker")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("is not synced", err)

    def test_prints_bare_skill_prefixed_agent_per_role(self) -> None:
        self.cli()
        for role in saa.ROLES:
            code, out, _ = self.cli("--print-start-args", role)
            self.assertEqual(code, 0)
            self.assertEqual(out, f"--agent {saa.SKILL_NAME}-{role}\n")


class PerTaskMcpTests(SyncTestCase):
    def mcp_file(self, name: str, servers: object) -> str:
        path = self.root / f"{name}.mcp.json"
        path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        return str(path)

    def make_config(self) -> Path:
        config = self.root / "config.json"
        figma = {"url": "https://figma.example/mcp", "headers": {"Authorization": "s3cret {{X}}"}}
        linear = {"command": "linear-mcp", "args": ["--stdio"]}
        config.write_text(
            json.dumps(
                {
                    "extra_tools": {"worker": ["search_web"]},
                    "mcps": {
                        "figma": {"mcp_config": [self.mcp_file("figma", {"figma": figma})]},
                        "linear": {
                            "mcp_config": [self.mcp_file("linear", {"linear": linear})],
                            "extra_tools": ["view_file"],
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        return config

    def profile(self, suffix: str) -> Path:
        return self.out_dir / "agents" / f"{saa.SKILL_NAME}-worker{suffix}.md"

    def servers(self, text: str) -> list[dict]:
        head = text.split("\n---\n", 1)[0]
        return [json.loads(line[4:]) for line in head.split("\n") if line.startswith("  - ")]

    def test_single_profile_embeds_definitions_privately_and_leaves_base_alone(self) -> None:
        before = self.build()
        config = self.make_config()
        self.assertEqual(self.cli("--config", str(config))[0], 0)
        self.assertEqual(self.cli("--config", str(config), "--check")[0], 0)
        base = self.profile("").read_text("utf-8")
        self.assertNotIn("mcpServers", base)
        self.assertNotIn("s3cret", base)
        self.assertIn("inheritMcp: false\n---\n", before[role_path("worker")])

        text = self.profile("-figma").read_text("utf-8")
        self.assertEqual(frontmatter(text)["name"], f"{saa.SKILL_NAME}-worker-figma")
        self.assertIn("search_web", tools_of(text))
        self.assertIn("inheritMcp: false\nmcpServers:\n", text)
        self.assertEqual(
            self.servers(text),
            [
                {
                    "name": "figma",
                    "url": "https://figma.example/mcp",
                    "headers": {"Authorization": "s3cret {{X}}"},
                }
            ],
        )
        self.assertEqual(self.profile("-figma").stat().st_mode & 0o777, 0o600)

        code, out, err = self.cli(
            "--config", str(config), "--print-start-args", "worker", "--mcp", "figma"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out, f"--agent {saa.SKILL_NAME}-worker-figma\n")

        # A profile others can read is drift, and sync restores it.
        self.profile("-figma").chmod(0o644)
        self.assertEqual(self.cli("--config", str(config), "--check")[0], 1)
        self.cli("--config", str(config))
        self.assertEqual(self.profile("-figma").stat().st_mode & 0o777, 0o600)

    def test_combo_is_auto_written_and_checked(self) -> None:
        config = self.make_config()
        self.cli("--config", str(config))
        flags = ("--mcp", "linear", "--mcp", "figma")
        code, out, _ = self.cli("--config", str(config), "--check", *flags)
        self.assertEqual(code, 1)
        self.assertIn("worker+figma+linear.md", out)

        code, out, err = self.cli("--config", str(config), "--print-start-args", "worker", *flags)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, f"--agent {saa.SKILL_NAME}-worker+figma+linear\n")
        combo = self.profile("+figma+linear")
        text = combo.read_text("utf-8")
        self.assertEqual([s["name"] for s in self.servers(text)], ["figma", "linear"])
        self.assertIn("view_file", tools_of(text))
        self.assertEqual(combo.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.cli("--config", str(config), "--check", *flags)[0], 0)

        combo.write_text(text + "\nedited\n", encoding="utf-8")
        code, _, err = self.cli("--config", str(config), "--print-start-args", "worker", *flags)
        self.assertEqual(code, 1)
        self.assertIn("hand-edited", err)

    def test_errors_for_coordinator_and_unknown_name(self) -> None:
        config = self.make_config()
        self.cli("--config", str(config))
        for role, name, message in (
            ("coordinator", "figma", "only supported with --print-start-args worker"),
            ("worker", "unknown", "unknown MCP 'unknown'"),
        ):
            code, out, err = self.cli(
                "--config", str(config), "--print-start-args", role, "--mcp", name
            )
            self.assertEqual((code, out), (1, ""))
            self.assertIn(message, err)

    def test_config_validation_errors_do_not_quote_secrets(self) -> None:
        broken = self.root / "broken.json"
        broken.write_text('{"mcpServers": {"a": "s3cret"', encoding="utf-8")
        first = self.mcp_file("first", {"a": {"command": "one"}})
        second = self.mcp_file("second", {"a": {"command": "two"}})
        cases = {
            "must be a JSON object": {"mcps": []},
            "invalid MCP name": {"mcps": {"Bad_Name": {}}},
            "unknown key": {"mcps": {"a": {"plugin_dir": []}}},
            "not found": {"mcps": {"a": {"mcp_config": [str(self.root / "missing.json")]}}},
            "invalid JSON": {"mcps": {"a": {"mcp_config": [str(broken)]}}},
            "non-empty 'mcpServers'": {"mcps": {"a": {"mcp_config": [self.mcp_file("e", {})]}}},
            "conflicting definitions": {"mcps": {"a": {"mcp_config": [first, second]}}},
            "invalid tool identifier": {"mcps": {"a": {"extra_tools": ["*"]}}},
        }
        path = self.root / "bad.json"
        for message, payload in cases.items():
            with self.subTest(message=message):
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaisesRegex(saa.SyncError, message) as caught:
                    saa.load_config(path, required=True)
                self.assertNotIn("s3cret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

"""The default ai-memory server of the main role profiles, for both hosts.

Identical across the skills that ship sync scripts; expectations come from the
module constants.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import sync_agy_agents as saa
import sync_claude_agents as sca

SECRET = "s3cret-token"
ENTRY = {"command": "ai-memory", "args": ["mcp-bridge"], "env": {"TOKEN": SECRET}}
OTHER = {"command": "ai-memory", "args": ["configured"]}


def write_json(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class HostTestCase(unittest.TestCase):
    module: object

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.module.main(["--out-dir", str(self.out_dir), *args])
        return code, out.getvalue(), err.getvalue()

    def sync(self) -> str:
        code, _, err = self.cli()
        self.assertEqual(code, 0, err)
        return err

    def profile(self, name: str) -> str:
        return (self.out_dir / "agents" / f"{name}.md").read_text(encoding="utf-8")

    def other_profiles(self, role_names: list[str]) -> list[str]:
        return [
            path.read_text(encoding="utf-8")
            for path in (self.out_dir / "agents").glob("*.md")
            if path.stem not in role_names
        ]


class ClaudeMemoryTests(HostTestCase):
    module = sca

    def setUp(self) -> None:
        super().setUp()
        home = self.root / "home"
        self.out_dir = home / ".claude" / sca.SKILL_NAME / "plugin"
        self.user_config = home / ".claude.json"
        self.config = home / ".claude" / sca.CONFIG_FILENAME
        self.memory_file = self.out_dir / sca.MEMORY_MCP_FILE

    def register(self) -> None:
        write_json(self.user_config, {"mcpServers": {sca.MEMORY_SERVER: ENTRY}})

    def start_args(self, role: str, *args: str) -> list[str]:
        code, out, err = self.cli("--print-start-args", role, *args)
        self.assertEqual(code, 0, err)
        return out.split()

    def test_role_profiles_get_the_user_server_from_an_owner_only_file(self) -> None:
        self.register()
        self.assertEqual(self.sync(), "")
        for role in sca.ROLES:
            self.assertIn(f", {sca.MEMORY_TOOLS}\n", self.profile(role))
            args = self.start_args(role)
            self.assertEqual(args[args.index("--mcp-config") + 1], str(self.memory_file))
        for text in self.other_profiles(list(sca.ROLES)):
            self.assertNotIn("mcp__", text)
        self.assertEqual(
            json.loads(self.memory_file.read_text(encoding="utf-8")),
            {"mcpServers": {sca.MEMORY_SERVER: ENTRY}},
        )
        self.assertEqual(self.memory_file.stat().st_mode & 0o777, 0o600)

    def test_a_readable_memory_file_is_rewritten_owner_only(self) -> None:
        self.register()
        self.sync()
        self.memory_file.chmod(0o644)
        self.assertEqual(self.cli("--check")[0], 1)
        self.sync()
        self.assertEqual(self.memory_file.stat().st_mode & 0o777, 0o600)

    def test_off_switch_adds_nothing_and_stays_quiet(self) -> None:
        self.register()
        write_json(self.config, {"ai_memory": False})
        self.assertEqual(self.sync(), "")
        self.assertFalse(self.memory_file.exists())
        for role in sca.ROLES:
            self.assertNotIn("mcp__", self.profile(role))
            self.assertNotIn("--mcp-config", self.start_args(role))

    def test_missing_registration_warns_once_and_succeeds(self) -> None:
        err = self.sync()
        self.assertEqual(len(err.splitlines()), 1)
        self.assertIn("agents start without ai-memory", err)
        for role in sca.ROLES:
            self.assertNotIn("mcp__", self.profile(role))
            code, _, start_err = self.cli("--print-start-args", role)
            self.assertEqual((code, start_err), (0, ""))

    def test_a_server_in_the_skill_config_wins(self) -> None:
        self.register()
        own = write_json(self.root / "own.json", {"mcpServers": {sca.MEMORY_SERVER: OTHER}})
        write_json(self.config, {"mcp_config": {"shared": [str(own)]}})
        self.assertEqual(self.sync(), "")
        self.assertFalse(self.memory_file.exists())
        for role in sca.ROLES:
            self.assertIn(sca.MEMORY_TOOLS, self.profile(role))
            args = self.start_args(role)
            self.assertIn(str(own), args)
            self.assertNotIn(str(self.memory_file), args)

    def test_non_boolean_switch_is_rejected(self) -> None:
        write_json(self.config, {"ai_memory": "no"})
        code, _, err = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("'ai_memory'", err)

    @unittest.skipUnless("mcps" in sca.CONFIG_KEYS, "no per-task MCP profiles")
    def test_per_task_worker_profile_keeps_memory_unless_it_brings_its_own(self) -> None:
        self.register()
        own = write_json(self.root / "own.json", {"mcpServers": {sca.MEMORY_SERVER: OTHER}})
        plain = write_json(self.root / "plain.json", {"mcpServers": {"plain": OTHER}})
        write_json(
            self.config,
            {"mcps": {"own": {"mcp_config": [str(own)]}, "plain": {"mcp_config": [str(plain)]}}},
        )
        self.sync()
        self.assertIn(sca.MEMORY_TOOLS, self.profile("worker-plain"))
        args = self.start_args("worker", "--mcp", "plain")
        self.assertIn(str(self.memory_file), args)
        self.assertIn(str(plain), args)
        args = self.start_args("worker", "--mcp", "own")
        self.assertIn(str(own), args)
        self.assertNotIn(str(self.memory_file), args)


class AgyMemoryTests(HostTestCase):
    module = saa

    def setUp(self) -> None:
        super().setUp()
        home = self.root / "config"
        self.out_dir = home / "plugins" / saa.SKILL_NAME
        self.global_config = home / "mcp_config.json"
        self.config = home / saa.CONFIG_FILENAME
        self.reference = f'\nmcpServers:\n  - {{"name": "{saa.MEMORY_SERVER}"}}\n'
        self.roles = [f"{saa.SKILL_NAME}-{role}" for role in saa.ROLES]

    def register(self) -> None:
        write_json(self.global_config, {"mcpServers": {saa.MEMORY_SERVER: ENTRY}})

    def test_role_profiles_name_the_global_server_without_copying_it(self) -> None:
        self.register()
        self.assertEqual(self.sync(), "")
        for name in self.roles:
            self.assertIn(self.reference, self.profile(name))
        for text in self.other_profiles(self.roles):
            self.assertNotIn("mcpServers", text)
        for path in self.out_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(SECRET, path.read_text(encoding="utf-8"), path)

    def test_off_switch_adds_nothing_and_stays_quiet(self) -> None:
        self.register()
        write_json(self.config, {"ai_memory": False})
        self.assertEqual(self.sync(), "")
        for name in self.roles:
            self.assertNotIn("mcpServers", self.profile(name))

    def test_missing_registration_warns_once_and_succeeds(self) -> None:
        err = self.sync()
        self.assertEqual(len(err.splitlines()), 1)
        self.assertIn("agents start without ai-memory", err)
        for name in self.roles:
            self.assertNotIn("mcpServers", self.profile(name))
            role = name.removeprefix(f"{saa.SKILL_NAME}-")
            code, _, start_err = self.cli("--print-start-args", role)
            self.assertEqual((code, start_err), (0, ""))

    def test_non_boolean_switch_is_rejected(self) -> None:
        write_json(self.config, {"ai_memory": 0})
        code, _, err = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("'ai_memory'", err)

    @unittest.skipUnless("mcps" in saa.CONFIG_KEYS, "no per-task MCP profiles")
    def test_per_task_worker_profile_keeps_memory_unless_it_brings_its_own(self) -> None:
        self.register()
        own = write_json(self.root / "own.json", {"mcpServers": {saa.MEMORY_SERVER: OTHER}})
        plain = write_json(self.root / "plain.json", {"mcpServers": {"plain": OTHER}})
        write_json(
            self.config,
            {"mcps": {"own": {"mcp_config": [str(own)]}, "plain": {"mcp_config": [str(plain)]}}},
        )
        self.sync()
        worker = f"{saa.SKILL_NAME}-worker"
        self.assertIn('{"name": "ai-memory"}', self.profile(f"{worker}-plain"))
        self.assertIn('{"name": "plain"', self.profile(f"{worker}-plain"))
        with_own = self.profile(f"{worker}-own")
        self.assertIn('"args": ["configured"]', with_own)
        self.assertEqual(with_own.count('"name": "ai-memory"'), 1)


if __name__ == "__main__":
    unittest.main()

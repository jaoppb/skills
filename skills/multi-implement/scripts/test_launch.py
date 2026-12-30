#!/usr/bin/env python3
"""Tests for launch.py.

Identical across the skills that ship the script: every expectation is derived
from the module's own constants and the skill's references/agent-effort.md.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import launch  # noqa: E402

AGENT_EFFORT = Path(__file__).resolve().parent.parent / "references" / "agent-effort.md"
MANAGED_ROLE = {
    "claude": f"agents/{launch.PROFILE_ROLE}.md",
    "agy": f"agents/{launch.SKILL_NAME}-{launch.PROFILE_ROLE}.md",
}
AGENT_NAME = {
    "claude": f"{launch.SKILL_NAME}:{launch.PROFILE_ROLE}",
    "agy": f"{launch.SKILL_NAME}-{launch.PROFILE_ROLE}",
}


def documented_presets() -> tuple[str, dict[str, dict[str, tuple[str, str | None]]]]:
    """Parse the preset table: (default, preset -> host -> (model, effort)).

    Columns are `Preset | ... | claude | agy`; a session or coordinator model is
    the first backticked ID of each host cell, and the default row is bold.
    """
    lines = AGENT_EFFORT.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| Preset |"))
    default, presets = "", {}
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        name = cells[0].strip("*`").split()[0].strip("`")
        if cells[0].startswith("**"):
            default = name
        effort = re.search(r"--effort (\w+)", cells[2])
        presets[name] = {
            "claude": (re.search(r"`([^`]+)`", cells[2]).group(1), effort.group(1)),
            "agy": (re.search(r"`([^`]+)`", cells[3]).group(1), None),
        }
    return default, presets


class PresetParityTests(unittest.TestCase):
    def test_script_presets_match_agent_effort_doc(self) -> None:
        default, presets = documented_presets()
        self.assertEqual(launch.PRESETS, presets)
        self.assertEqual(launch.DEFAULT_PRESET, default)


class LaunchTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        env = mock.patch.dict(os.environ, {"HERDR_ENV": "1"})
        env.start()
        self.addCleanup(env.stop)
        # `agy models` is faked: every preset model plus the tests' `other`.
        ids = {hosts["agy"][0] for hosts in launch.PRESETS.values()} | {"other"}
        models = mock.patch.object(
            launch.subprocess, "run", return_value=models_result(*sorted(ids))
        )
        self.agy_models = models.start()
        self.addCleanup(models.stop)

    def out_dir(self, host: str) -> Path:
        return self.root / host / "config" / "plugins" / launch.SKILL_NAME

    def run_launch(self, *args: str, host: str = "claude") -> tuple[int, str, str]:
        argv = ["--host", host, "--out-dir", str(self.out_dir(host)), *args]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = launch.main(argv)
        return code, out.getvalue(), err.getvalue()

    def printed(self, *args: str, host: str = "claude") -> list[str]:
        code, out, err = self.run_launch("--print-args", *args, host=host)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("\n"), 1, out)
        return out.split()


def models_result(*ids: str, code: int = 0) -> subprocess.CompletedProcess:
    stdout = "".join(f"{name}\tDisplay ({name})\n" for name in ids)
    return subprocess.CompletedProcess(["agy", "models"], code, stdout, "Fetching...\n")


def value_of(args: list[str], flag: str) -> str:
    assert args.count(flag) == 1, args
    return args[args.index(flag) + 1]


class PrintArgsTests(LaunchTestCase):
    def test_prints_profile_model_and_effort_after_syncing(self) -> None:
        for host in launch.HOSTS:
            with self.subTest(host=host):
                args = self.printed(host=host)
                model, effort = launch.PRESETS[launch.DEFAULT_PRESET][host]
                self.assertEqual(value_of(args, "--agent"), AGENT_NAME[host])
                self.assertEqual(value_of(args, "--model"), model)
                self.assertEqual("--effort" in args, effort is not None)
                self.assertTrue((self.out_dir(host) / MANAGED_ROLE[host]).is_file())

    def test_claude_profile_is_strictly_scoped(self) -> None:
        args = self.printed()
        self.assertIn("--strict-mcp-config", args)
        self.assertEqual(value_of(args, "--plugin-dir"), str(self.out_dir("claude")))

    def test_preset_selects_the_model(self) -> None:
        for preset, hosts in launch.PRESETS.items():
            for host, (model, _) in hosts.items():
                with self.subTest(preset=preset, host=host):
                    args = self.printed("--preset", preset, host=host)
                    self.assertEqual(value_of(args, "--model"), model)

    def test_explicit_model_and_effort_win(self) -> None:
        for host in launch.HOSTS:
            with self.subTest(host=host):
                args = self.printed("--model=other", "--effort", "high", host=host)
                self.assertEqual(value_of(args, "--model"), "other")
                self.assertEqual(value_of(args, "--effort"), "high")

    def test_extra_arguments_follow_the_managed_ones(self) -> None:
        # `--print` is claude's own flag, not an abbreviation of --print-args.
        args = self.printed("--print", "--resume", "abc", "--", "--model-ish")
        self.assertEqual(args[-4:], ["--print", "--resume", "abc", "--model-ish"])

    def test_variadic_mcp_config_cannot_swallow_extra_arguments(self) -> None:
        mcp = self.root / "mcp.json"
        mcp.write_text("{}", encoding="utf-8")
        config = self.root / "config.json"
        config.write_text(
            '{"mcp_config": {"%s": ["%s"]}}' % (launch.PROFILE_ROLE, mcp), encoding="utf-8"
        )
        args = self.printed("--config", str(config), "prompt")
        self.assertEqual(args[args.index("--mcp-config") + 2], "--model")

    def test_whitespace_argument_is_refused_with_empty_stdout(self) -> None:
        for extra in ("two words", ""):
            code, out, err = self.run_launch("--print-args", extra)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("shell function", err)

    def test_help_never_reaches_a_caller_as_arguments(self) -> None:
        code, out, _ = self.run_launch("--print-args", "--help")
        self.assertEqual((code, out), (2, ""))


class SafetyTests(LaunchTestCase):
    def test_hand_edited_profile_stops_the_launch_and_is_kept(self) -> None:
        for host in launch.HOSTS:
            with self.subTest(host=host):
                self.printed(host=host)
                target = self.out_dir(host) / MANAGED_ROLE[host]
                target.write_text("edited by hand\n", encoding="utf-8")
                with mock.patch.object(launch.os, "execvp") as execvp:
                    code, out, err = self.run_launch(host=host)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(str(target), err)
                self.assertIn("nothing was started", err)
                execvp.assert_not_called()
                self.assertEqual(target.read_text(encoding="utf-8"), "edited by hand\n")

    def test_herdr_requirement_applies_in_both_modes(self) -> None:
        os.environ.pop("HERDR_ENV")
        for args in (("--print-args",), ()):
            with self.subTest(args=args), mock.patch.object(launch.os, "execvp") as execvp:
                code, out, err = self.run_launch(*args)
                if launch.REQUIRE_HERDR:
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn("HERDR_ENV", err)
                    execvp.assert_not_called()
                    self.assertFalse(self.out_dir("claude").exists())
                else:
                    self.assertEqual(code, 0, err)


class AgyModelCheckTests(LaunchTestCase):
    def assert_refused(self, *args: str, code: int = 1) -> str:
        for mode in (("--print-args",), ()):
            with self.subTest(mode=mode), mock.patch.object(launch.os, "execvp") as execvp:
                status, out, err = self.run_launch(*mode, *args, host="agy")
                self.assertEqual((status, out), (code, ""), err)
                execvp.assert_not_called()
                self.assertFalse(self.out_dir("agy").exists())
        return err

    def test_unlisted_preset_model_is_refused_and_listed_ones_are_named(self) -> None:
        self.agy_models.return_value = models_result("gemini-x", "gemini-y")
        err = self.assert_refused()
        self.assertIn(launch.PRESETS[launch.DEFAULT_PRESET]["agy"][0], err)
        self.assertIn("gemini-x, gemini-y", err)

    def test_unlisted_explicit_model_is_refused(self) -> None:
        self.assertIn("'gone'", self.assert_refused("--model", "gone"))

    def test_model_id_must_match_whole(self) -> None:
        model = launch.PRESETS[launch.DEFAULT_PRESET]["agy"][0]
        self.agy_models.return_value = models_result(f"{model}-extra")
        self.assert_refused()

    def test_failing_agy_models_is_refused_even_with_output(self) -> None:
        self.agy_models.return_value = models_result("other", code=3)
        self.assertIn("exited 3", self.assert_refused("--model", "other"))

    def test_empty_listing_is_refused(self) -> None:
        self.agy_models.return_value = models_result()
        self.assertIn("listed no models", self.assert_refused())

    def test_timeout_is_refused(self) -> None:
        self.agy_models.side_effect = subprocess.TimeoutExpired("agy", 60)
        self.assertIn("'agy models' failed", self.assert_refused())

    def test_missing_agy_exits_127(self) -> None:
        self.agy_models.side_effect = FileNotFoundError("no agy")
        self.assert_refused(code=127)

    def test_claude_models_are_not_checked(self) -> None:
        self.printed("--model", "anything")
        self.agy_models.assert_not_called()


class ExecTests(LaunchTestCase):
    def test_runs_the_host_with_arguments_intact(self) -> None:
        for host in launch.HOSTS:
            with self.subTest(host=host), mock.patch.object(launch.os, "execvp") as execvp:
                code, _, err = self.run_launch("two words", host=host)
                self.assertEqual(code, 0, err)
                binary, argv = execvp.call_args.args
                self.assertEqual((binary, argv[0]), (host, host))
                self.assertEqual(value_of(argv, "--agent"), AGENT_NAME[host])
                self.assertEqual(argv[-1], "two words")

    def test_missing_binary_exits_127(self) -> None:
        with mock.patch.object(launch.os, "execvp", side_effect=FileNotFoundError("no claude")):
            code, _, err = self.run_launch()
        self.assertEqual(code, 127)
        self.assertIn("cannot run 'claude'", err)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Unit tests for skills/multi-implement-lite/scripts/sync_kiro_agents.py."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import sync_kiro_agents as sync  # noqa: E402


SAMPLE_MODELS = [
    {"id": "claude-haiku-4.5"},
    {"id": "claude-sonnet-4.5-20250929"},
    {"id": "claude-sonnet-4.6"},
    {"id": "claude-opus-4.5"},
    {"id": "claude-opus-4.6-20260115"},
    {"id": "claude-opus-4.6-preview"},
    {"id": "claude-opus-4.6"},
]


class SyncKiroAgentsLiteTests(unittest.TestCase):
    def test_select_family_model_ranking_and_missing_family(self) -> None:
        catalog = sync.extract_model_ids({"models": SAMPLE_MODELS})
        self.assertEqual(sync.select_family_model(catalog, "opus"), "claude-opus-4.6")
        self.assertEqual(sync.select_family_model(catalog, "sonnet"), "claude-sonnet-4.6")
        self.assertIsNone(sync.select_family_model(["claude-haiku-4.5"], "sonnet"))

        # Multi-digit semver, trailing zero, hyphenated, and provider-revision suffixes.
        self.assertEqual(
            sync.select_family_model(["claude-sonnet-4.6", "claude-sonnet-4.10"], "sonnet"),
            "claude-sonnet-4.10",
        )
        self.assertEqual(
            sync.select_family_model(["claude-opus-4.6.0", "claude-opus-4.6"], "opus"),
            "claude-opus-4.6",
        )
        self.assertEqual(
            sync.select_family_model(["claude-opus-4-6", "claude-opus-4.6"], "opus"),
            "claude-opus-4.6",
        )
        self.assertEqual(
            sync.select_family_model(
                ["claude-sonnet-4.6-v1:0", "claude-sonnet-4.6"], "sonnet"
            ),
            "claude-sonnet-4.6",
        )

    def test_resolve_models_overrides_fallback_and_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models_path = Path(tmp) / "models.json"
            models_path.write_text(json.dumps({"models": SAMPLE_MODELS}), encoding="utf-8")

            opus, sonnet = sync.resolve_models(models_json=models_path)
            self.assertEqual((opus, sonnet), ("claude-opus-4.6", "claude-sonnet-4.6"))

            # Sync-only mode does not require opus in catalog.
            sonnet_only_path = Path(tmp) / "sonnet-only.json"
            sonnet_only_path.write_text(
                json.dumps({"models": ["claude-sonnet-4.6"]}), encoding="utf-8"
            )
            opus_none, sonnet_only = sync.resolve_models(
                models_json=sonnet_only_path, require_opus=False
            )
            self.assertIsNone(opus_none)
            self.assertEqual(sonnet_only, "claude-sonnet-4.6")

            # Missing family fails loud without --allow-auto-fallback and falls back with it.
            with self.assertRaises(sync.SyncError):
                sync.resolve_models(models_json=sonnet_only_path, require_opus=True)

            with self.assertRaises(sync.SyncError):
                sync.resolve_models(opus_override="claude-opus-9.9", models_json=models_path)

            stderr = io.StringIO()
            with redirect_stderr(stderr):
                opus_fb, sonnet_fb = sync.resolve_models(
                    opus_override="claude-opus-9.9",
                    models_json=models_path,
                    allow_auto_fallback=True,
                )
            self.assertEqual((opus_fb, sonnet_fb), ("auto", "claude-sonnet-4.6"))
            self.assertIn("falling back to 'auto'", stderr.getvalue())

            # Invalid --models-json (missing, malformed, empty) fails loud.
            with self.assertRaises(sync.SyncError):
                sync.resolve_models(models_json=Path(tmp) / "missing.json")
            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not-json", encoding="utf-8")
            with self.assertRaises(sync.SyncError):
                sync.resolve_models(models_json=bad_json)
            empty_json = Path(tmp) / "empty.json"
            empty_json.write_text(json.dumps({"models": []}), encoding="utf-8")
            with self.assertRaises(sync.SyncError):
                sync.resolve_models(models_json=empty_json)

        # Offline override when kiro-cli is not on PATH.
        with mock.patch.object(sync.shutil, "which", return_value=None):
            o_off, s_off = sync.resolve_models(
                sonnet_override="claude-sonnet-4.6", require_opus=False
            )
            self.assertIsNone(o_off)
            self.assertEqual(s_off, "claude-sonnet-4.6")

            o_dual, s_dual = sync.resolve_models(
                opus_override="claude-opus-4.6",
                sonnet_override="claude-sonnet-4.6",
                require_opus=True,
            )
            self.assertEqual((o_dual, s_dual), ("claude-opus-4.6", "claude-sonnet-4.6"))

    def test_resolve_models_rejects_invalid_model_slug_with_newline(self) -> None:
        with self.assertRaises(sync.SyncError):
            sync.resolve_models(opus_override="bad model; rm -rf /")
        with self.assertRaises(sync.SyncError):
            sync.resolve_models(sonnet_override="claude-sonnet-4.6\n")

    def test_query_kiro_models_failure_paths(self) -> None:
        with mock.patch.object(sync.subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaises(sync.SyncError):
                sync.query_kiro_models()

        with mock.patch.object(
            sync.subprocess, "run", side_effect=subprocess.TimeoutExpired("kiro-cli", 15)
        ):
            with self.assertRaises(sync.SyncError):
                sync.query_kiro_models()

        with mock.patch.object(
            sync.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="", stderr="boom")
        ):
            with self.assertRaises(sync.SyncError):
                sync.query_kiro_models()

        with mock.patch.object(
            sync.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="{bad", stderr="")
        ):
            with self.assertRaises(sync.SyncError):
                sync.query_kiro_models()

        with mock.patch.object(
            sync.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="[]", stderr="")
        ):
            with self.assertRaises(sync.SyncError):
                sync.query_kiro_models()

    def test_sync_profiles_lifecycle_staleness_conflicts_and_user_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            models_path = tmp_path / "models.json"
            models_path.write_text(json.dumps({"models": SAMPLE_MODELS}), encoding="utf-8")
            out_dir = tmp_path / "agents"
            out_dir.mkdir()

            # Non-namespaced user agent and obsolete managed profile.
            user_agent = out_dir / "my-custom-agent.md"
            user_agent.write_text("# user agent\n", encoding="utf-8")
            obsolete_managed = out_dir / "multi-implement-lite-old.md"
            obsolete_managed.write_text(
                "---\nname: old\n---\n"
                f"<!-- multi-implement-lite-managed: sha256={'0' * 64} -->\nbody\n",
                encoding="utf-8",
            )

            # Initial --check reports missing (exit 1).
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--check"])
            self.assertEqual(rc, 1)
            self.assertIn("stale  ", stdout.getvalue())

            # --dry-run reports planned writes without creating files.
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertIn("would write", stdout.getvalue())
            self.assertFalse((out_dir / "multi-implement-lite-coordinator.md").exists())

            # Real sync installs only the two multi-implement-lite profiles and preserves user file.
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(user_agent.read_text(encoding="utf-8"), "# user agent\n")

            coord_path = out_dir / "multi-implement-lite-coordinator.md"
            worker_path = out_dir / "multi-implement-lite-worker.md"
            coord_text = coord_path.read_text(encoding="utf-8")
            worker_text = worker_path.read_text(encoding="utf-8")
            self.assertIn("<!-- multi-implement-lite-managed: sha256=", coord_text)
            self.assertIn("model: claude-sonnet-4.6", coord_text)
            self.assertIn("  - subagent", coord_text)
            self.assertNotIn("  - subagent", worker_text)

            # Idempotent re-sync preserves mtime and passes --check.
            mtime_before = os.stat(coord_path).st_mtime_ns
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(os.stat(coord_path).st_mtime_ns, mtime_before)

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--check"])
            self.assertEqual(rc, 0)

            # Model drift marks profiles stale (--check=1) and re-syncs cleanly without --force.
            newer_models_path = tmp_path / "models-new.json"
            newer_models_path.write_text(
                json.dumps({"models": ["claude-sonnet-4.7"]}), encoding="utf-8"
            )
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(
                    ["--out-dir", str(out_dir), "--models-json", str(newer_models_path), "--check"]
                )
            self.assertEqual(rc, 1)
            self.assertIn("stale", stdout.getvalue())

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(
                    ["--out-dir", str(out_dir), "--models-json", str(newer_models_path)]
                )
            self.assertEqual(rc, 0)
            self.assertIn("model: claude-sonnet-4.7", worker_path.read_text(encoding="utf-8"))

            # Re-sync back to 4.6 before conflict checks.
            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)]), 0
                )

            # Hand-edited, unmanaged, and non-UTF-8 files cause exit 2 (including --check) until --force.
            worker_path.write_text(worker_text + "\n# local edit\n", encoding="utf-8")
            for args in (
                ["--out-dir", str(out_dir), "--models-json", str(models_path), "--check"],
                ["--out-dir", str(out_dir), "--models-json", str(models_path)],
            ):
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    rc = sync.main(args)
                self.assertEqual(rc, 2)
                self.assertIn("hand edits or unmanaged files detected", stderr.getvalue())

            worker_path.write_text("unmanaged content\n", encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(
                    sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)]), 2
                )

            worker_path.write_bytes(b"\xff\xfe\x00")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(
                    sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)]), 2
                )

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--force"])
            self.assertEqual(rc, 0)
            self.assertEqual(worker_path.read_text(encoding="utf-8"), worker_text)

    def test_refuses_symlink_and_directory_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            models_path = tmp_path / "models.json"
            models_path.write_text(json.dumps({"models": SAMPLE_MODELS}), encoding="utf-8")

            real_dir = tmp_path / "real-agents"
            real_dir.mkdir()
            link_dir = tmp_path / "link-agents"
            link_dir.symlink_to(real_dir)

            with redirect_stderr(io.StringIO()):
                rc = sync.main(["--out-dir", str(link_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 2)

            victim = tmp_path / "victim.md"
            victim.write_text("keep me", encoding="utf-8")
            (real_dir / "multi-implement-lite-worker.md").symlink_to(victim)

            with redirect_stderr(io.StringIO()):
                rc = sync.main(["--out-dir", str(real_dir), "--models-json", str(models_path), "--force"])
            self.assertEqual(rc, 2)
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep me")

            # Directory at target path is unsafe (exit 2 even with --force).
            dir_target = tmp_path / "dir-agents"
            dir_target.mkdir()
            (dir_target / "multi-implement-lite-coordinator.md").mkdir()
            with redirect_stderr(io.StringIO()):
                rc = sync.main(["--out-dir", str(dir_target), "--models-json", str(models_path), "--force"])
            self.assertEqual(rc, 2)

    def test_extra_tools_config_override_isolation_drift_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            models_path = tmp_path / "models.json"
            models_path.write_text(json.dumps({"models": SAMPLE_MODELS}), encoding="utf-8")
            out_dir = tmp_path / "kiro" / "agents"
            cfg_path = tmp_path / "kiro" / "multi-implement-lite.json"
            cfg_path.parent.mkdir(parents=True)
            cfg_path.write_text(
                json.dumps(
                    {
                        "extra_tools": {
                            "shared": ["@git"],
                            "coordinator": ["@atlassian", "read"],
                            "worker": ["@docs/search", "subagent"],
                        }
                    }
                ),
                encoding="utf-8",
            )

            with redirect_stdout(io.StringIO()):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 0)

            coord_text = (out_dir / "multi-implement-lite-coordinator.md").read_text(encoding="utf-8")
            worker_text = (out_dir / "multi-implement-lite-worker.md").read_text(encoding="utf-8")
            self.assertIn('  - "@git"', coord_text)
            self.assertIn('  - "@atlassian"', coord_text)
            self.assertNotIn('  - "read"', coord_text)
            self.assertNotIn('  - "@docs/search"', coord_text)

            self.assertIn('  - "@git"', worker_text)
            self.assertIn('  - "@docs/search"', worker_text)
            self.assertIn('  - "subagent"', worker_text)
            self.assertNotIn('  - "@atlassian"', worker_text)

            # Config drift marks profiles stale under --check.
            cfg_path.write_text(json.dumps({"extra_tools": {"shared": ["@linear"]}}), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--check"])
            self.assertEqual(rc, 1)

            # Explicit --config override and missing required --config.
            custom_cfg = tmp_path / "custom.json"
            custom_cfg.write_text(json.dumps({"extra_tools": {"worker": ["@custom"]}}), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                rc = sync.main(
                    [
                        "--out-dir",
                        str(out_dir),
                        "--config",
                        str(custom_cfg),
                        "--models-json",
                        str(models_path),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertIn(
                '  - "@custom"',
                (out_dir / "multi-implement-lite-worker.md").read_text(encoding="utf-8"),
            )

            with redirect_stderr(io.StringIO()):
                rc = sync.main(
                    [
                        "--out-dir",
                        str(out_dir),
                        "--config",
                        str(tmp_path / "nonexistent.json"),
                        "--models-json",
                        str(models_path),
                    ]
                )
            self.assertEqual(rc, 1)

            # Reject invalid JSON, bad types, unknown keys, and unsafe tool IDs.
            bad_configs = [
                "{not-json",
                json.dumps(["not-a-dict"]),
                json.dumps({"unknown": {}}),
                json.dumps({"extra_tools": "not-a-dict"}),
                json.dumps({"extra_tools": {"unknown_role": []}}),
                json.dumps({"extra_tools": {"worker": "not-a-list"}}),
                json.dumps({"extra_tools": {"coordinator": ["*"]}}),
                json.dumps({"extra_tools": {"coordinator": ["read\n"]}}),
                json.dumps({"extra_tools": {"coordinator": ["foo/bar"]}}),
            ]
            for raw_cfg in bad_configs:
                cfg_path.write_text(raw_cfg, encoding="utf-8")
                with redirect_stderr(io.StringIO()):
                    rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
                self.assertEqual(rc, 1, f"expected exit 1 for config {raw_cfg!r}")

    def test_render_with_provenance_errors(self) -> None:
        with self.assertRaises(sync.SyncError):
            sync.render_with_provenance("---\nname: x\n---\n{{BAD", {})
        with self.assertRaises(sync.SyncError):
            sync.render_with_provenance("no frontmatter\n", {})

    def test_print_models_with_mocked_kiro_cli(self) -> None:
        fake_proc = mock.Mock(
            returncode=0,
            stdout=json.dumps({"models": SAMPLE_MODELS}),
            stderr="",
        )
        stdout = io.StringIO()
        with mock.patch.object(sync.subprocess, "run", return_value=fake_proc) as run_mock:
            with redirect_stdout(stdout):
                rc = sync.main(["--print-models"])
        self.assertEqual(rc, 0)
        run_mock.assert_called_once_with(
            ["kiro-cli", "chat", "--list-models", "--format", "json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(
            json.loads(stdout.getvalue()),
            {"opus": "claude-opus-4.6", "sonnet": "claude-sonnet-4.6"},
        )


if __name__ == "__main__":
    unittest.main()

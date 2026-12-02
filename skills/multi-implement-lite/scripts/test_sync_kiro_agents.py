#!/usr/bin/env python3
"""Unit tests for skills/multi-implement-lite/scripts/sync_kiro_agents.py."""

from __future__ import annotations

import io
import json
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
    def test_select_family_model_prefers_highest_canonical_semver(self) -> None:
        catalog = sync.extract_model_ids({"models": SAMPLE_MODELS})
        self.assertEqual(sync.select_family_model(catalog, "opus"), "claude-opus-4.6")
        self.assertEqual(sync.select_family_model(catalog, "sonnet"), "claude-sonnet-4.6")

    def test_resolve_models_validates_overrides_and_auto_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models_path = Path(tmp) / "models.json"
            models_path.write_text(json.dumps({"models": SAMPLE_MODELS}), encoding="utf-8")

            opus, sonnet = sync.resolve_models(models_json=models_path)
            self.assertEqual((opus, sonnet), ("claude-opus-4.6", "claude-sonnet-4.6"))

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

    def test_resolve_models_rejects_invalid_model_slug(self) -> None:
        with self.assertRaises(sync.SyncError):
            sync.resolve_models(opus_override="bad model; rm -rf /")

    def test_sync_profiles_lifecycle_check_dry_run_and_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            models_path = tmp_path / "models.json"
            models_path.write_text(json.dumps({"models": SAMPLE_MODELS}), encoding="utf-8")
            out_dir = tmp_path / "agents"

            # Initial --check reports missing (exit 1) without creating files.
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--check"])
            self.assertEqual(rc, 1)
            self.assertFalse(out_dir.exists())

            # --dry-run reports planned writes without creating files.
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertIn("would write", stdout.getvalue())
            self.assertFalse(out_dir.exists())

            # Real sync installs only the two multi-implement-lite profiles.
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 0)
            installed = sorted(p.name for p in out_dir.iterdir())
            self.assertEqual(
                installed,
                [
                    "multi-implement-lite-coordinator.md",
                    "multi-implement-lite-worker.md",
                ],
            )
            coord_text = (out_dir / "multi-implement-lite-coordinator.md").read_text(encoding="utf-8")
            worker_text = (out_dir / "multi-implement-lite-worker.md").read_text(encoding="utf-8")
            self.assertIn("<!-- multi-implement-lite-managed: sha256=", coord_text)
            self.assertIn("model: claude-sonnet-4.6", coord_text)
            self.assertIn("  - subagent", coord_text)
            self.assertNotIn("  - subagent", worker_text)

            # Second --check returns 0.
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--check"])
            self.assertEqual(rc, 0)

            # Hand-editing a managed file causes exit 2 without --force, and --force overwrites it.
            worker_path = out_dir / "multi-implement-lite-worker.md"
            worker_path.write_text(worker_text + "\n# local edit\n", encoding="utf-8")
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 2)
            self.assertIn("hand edits or unmanaged files detected", stderr.getvalue())

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path), "--force"])
            self.assertEqual(rc, 0)
            self.assertEqual(worker_path.read_text(encoding="utf-8"), worker_text)

    def test_refuses_symlink_target_and_symlink_out_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            models_path = tmp_path / "models.json"
            models_path.write_text(json.dumps({"models": SAMPLE_MODELS}), encoding="utf-8")

            real_dir = tmp_path / "real-agents"
            real_dir.mkdir()
            link_dir = tmp_path / "link-agents"
            link_dir.symlink_to(real_dir)

            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = sync.main(["--out-dir", str(link_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 2)

            victim = tmp_path / "victim.md"
            victim.write_text("keep me", encoding="utf-8")
            (real_dir / "multi-implement-lite-worker.md").symlink_to(victim)

            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = sync.main(["--out-dir", str(real_dir), "--models-json", str(models_path), "--force"])
            self.assertEqual(rc, 2)
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep me")

    def test_extra_tools_config_and_validation(self) -> None:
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
                            "worker": ["@docs/search"],
                        }
                    }
                ),
                encoding="utf-8",
            )

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 0)

            coord_text = (out_dir / "multi-implement-lite-coordinator.md").read_text(encoding="utf-8")
            worker_text = (out_dir / "multi-implement-lite-worker.md").read_text(encoding="utf-8")
            self.assertIn('  - "@git"', coord_text)
            self.assertIn('  - "@atlassian"', coord_text)
            self.assertNotIn('  - "read"', coord_text)
            self.assertIn('  - "@git"', worker_text)
            self.assertIn('  - "@docs/search"', worker_text)

            # Wildcard or YAML-injection tool identifiers are rejected.
            cfg_path.write_text(json.dumps({"extra_tools": {"coordinator": ["*"]}}), encoding="utf-8")
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 1)
            self.assertIn("invalid tool identifier", stderr.getvalue())

            # Unknown top-level key is rejected.
            cfg_path.write_text(json.dumps({"unknown": {}}), encoding="utf-8")
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = sync.main(["--out-dir", str(out_dir), "--models-json", str(models_path)])
            self.assertEqual(rc, 1)
            self.assertIn("unknown key(s)", stderr.getvalue())

    def test_print_models_with_mocked_kiro_cli(self) -> None:
        fake_proc = mock.Mock(
            returncode=0,
            stdout=json.dumps({"models": SAMPLE_MODELS}),
            stderr="",
        )
        stdout = io.StringIO()
        with mock.patch.object(sync.subprocess, "run", return_value=fake_proc):
            with redirect_stdout(stdout):
                rc = sync.main(["--print-models"])
        self.assertEqual(rc, 0)
        self.assertEqual(
            json.loads(stdout.getvalue()),
            {"opus": "claude-opus-4.6", "sonnet": "claude-sonnet-4.6"},
        )


if __name__ == "__main__":
    unittest.main()

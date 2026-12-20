#!/usr/bin/env python3
"""Tests for sync_kiro_agents.py."""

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
import sync_kiro_agents as ska  # noqa: E402


def write_fake_kiro_cli(directory: Path, body: str) -> Path:
    script = directory / "kiro-cli"
    script.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return script


class ModelResolutionTests(unittest.TestCase):
    def test_version_precedence_picks_highest_semantic_version_and_canonical_over_dated_or_preview(self) -> None:
        catalog = [
            "auto",
            "claude-opus-4.5",
            "claude-opus-4-6-20260201",
            "claude-opus-4.6-preview",
            "claude-opus-4.6-1m",
            "claude-opus-4.6-v1:0",
            "claude-opus-4-6",
            "claude-opus-4.6",
            "claude-sonnet-4-5-20250929",
            "claude-sonnet-4.6.0",
            "claude-sonnet-4.6-200k",
            "claude-sonnet-4.6-20260301",
            "claude-sonnet-4.6",
            "claude-haiku-4.5",
        ]
        self.assertEqual(ska.select_family_model(catalog, "opus"), "claude-opus-4.6")
        self.assertEqual(ska.select_family_model(catalog, "sonnet"), "claude-sonnet-4.6")

    def test_numeric_multi_digit_version_patch_and_date_tie_breaking(self) -> None:
        # Multi-digit minor version (4.10 > 4.6 numerically, unlike lexicographical string sort)
        self.assertEqual(
            ska.select_family_model(["claude-opus-4.6", "claude-opus-4.10"], "opus"),
            "claude-opus-4.10",
        )
        # Canonical non-provider-rev slug beats provider-rev slug even when provider-rev has a dot
        self.assertEqual(
            ska.select_family_model(["claude-opus-4.6-v1:0", "claude-opus-4-6"], "opus"),
            "claude-opus-4-6",
        )
        self.assertEqual(
            ska.select_family_model(["claude-opus-4.6", "claude-opus-4.6.1"], "opus"),
            "claude-opus-4.6.1",
        )
        self.assertEqual(
            ska.select_family_model(
                ["claude-sonnet-4-5-20250901", "claude-sonnet-4-5-20251115"],
                "sonnet",
            ),
            "claude-sonnet-4-5-20251115",
        )

    def test_extract_model_ids_supports_list_and_wrapped_object_schemas(self) -> None:
        self.assertEqual(
            ska.extract_model_ids(["auto", "claude-opus-4.6"]),
            ["auto", "claude-opus-4.6"],
        )
        self.assertEqual(
            ska.extract_model_ids(
                {
                    "models": [
                        {"id": "claude-opus-4.6", "provider": "anthropic"},
                        {"modelId": "claude-sonnet-4.6"},
                        {"id": "bad\ninjection", "name": "claude-opus-9.9"},
                    ]
                }
            ),
            ["claude-opus-4.6", "claude-sonnet-4.6"],
        )

    def test_rejects_yaml_injection_in_model_overrides(self) -> None:
        with self.assertRaises(ska.SyncError):
            ska.resolve_models(
                opus_override="claude-opus-4.6\ntools: ['*']",
                sonnet_override="claude-sonnet-4.6",
                kiro_bin="definitely-missing-kiro-cli-binary",
            )

    def test_offline_dual_overrides_succeed_when_kiro_cli_missing(self) -> None:
        opus, sonnet = ska.resolve_models(
            opus_override="claude-opus-4.6",
            sonnet_override="claude-sonnet-4.6",
            kiro_bin="definitely-missing-kiro-cli-binary",
        )
        self.assertEqual((opus, sonnet), ("claude-opus-4.6", "claude-sonnet-4.6"))

    def test_live_kiro_cli_validates_overrides_and_fails_loud_without_auto_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            fake = write_fake_kiro_cli(
                bin_dir,
                'printf \'%s\\n\' \'{"models":[{"id":"auto"},{"id":"claude-sonnet-4.6"}]}\'',
            )
            # Free-tier simulation: Sonnet exists, Opus missing -> fails loud by default
            with self.assertRaises(ska.SyncError):
                ska.resolve_models(kiro_bin=str(fake))

            # Explicit --allow-auto-fallback warns on stderr and substitutes 'auto' for Opus only
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                opus, sonnet = ska.resolve_models(
                    allow_auto_fallback=True,
                    kiro_bin=str(fake),
                )
            self.assertEqual(opus, "auto")
            self.assertEqual(sonnet, "claude-sonnet-4.6")
            self.assertIn("warn", stderr.getvalue())

            # Invalid explicit override fails loud against live catalog without fallback
            with self.assertRaises(ska.SyncError):
                ska.resolve_models(
                    opus_override="claude-opus-9.9",
                    sonnet_override="claude-sonnet-4.6",
                    kiro_bin=str(fake),
                )


class SyncAndProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.out_dir = self.tmp_path / "agents"
        self.models_json = self.tmp_path / "models.json"
        self.models_json.write_text(
            json.dumps(
                {
                    "models": [
                        {"id": "auto"},
                        {"id": "claude-opus-4.5"},
                        {"id": "claude-opus-4.6"},
                        {"id": "claude-sonnet-4.5"},
                        {"id": "claude-sonnet-4.6"},
                    ]
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(self, *extra_args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = ska.main(
                [
                    "--out-dir",
                    str(self.out_dir),
                    "--models-json",
                    str(self.models_json),
                    *extra_args,
                ]
            )
        return code, stdout.getvalue(), stderr.getvalue()

    def test_sync_installs_all_profiles_with_strict_readonly_reviewers_and_no_sidecar_json(self) -> None:
        # Before first sync, --check exits 1 (missing)
        code, out, _ = self.run_cli("--check")
        self.assertEqual(code, 1)
        self.assertIn("missing", out)

        # Dry-run writes nothing
        code, out, _ = self.run_cli("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would write", out)
        self.assertFalse(self.out_dir.exists())

        # Real sync writes 20 .md files (2 multi-implement-* + 13 diff-review-* + 5 plan-review-*) and zero .json files
        code, _, err = self.run_cli()
        self.assertEqual(code, 0, msg=err)
        written = sorted(p.name for p in self.out_dir.iterdir())
        self.assertEqual(len(written), 20)
        self.assertTrue(all(name.endswith(".md") for name in written))
        self.assertIn("multi-implement-coordinator.md", written)
        self.assertIn("multi-implement-worker.md", written)

        # --check now exits 0
        code, _, err = self.run_cli("--check")
        self.assertEqual(code, 0, msg=err)

        # Verify coordinator & worker models and subagent capability
        coord = (self.out_dir / "multi-implement-coordinator.md").read_text(encoding="utf-8")
        worker = (self.out_dir / "multi-implement-worker.md").read_text(encoding="utf-8")
        self.assertTrue(coord.startswith("---\nname: multi-implement-coordinator\n"))
        self.assertIn("<!-- multi-implement-managed: sha256=", coord)
        self.assertIn("\nmodel: claude-sonnet-4.6\n", coord)
        self.assertIn("  - subagent\n", coord)
        self.assertIn("references/dependency-graph.md", coord)
        self.assertIn("all its blockers", coord)
        self.assertNotIn("wave", coord.lower())
        self.assertTrue(worker.startswith("---\nname: multi-implement-worker\n"))
        self.assertIn("<!-- multi-implement-managed: sha256=", worker)
        # Default Preset 2 runs workers on the Fast tier: the worker profile pins Sonnet, not Opus
        self.assertIn("\nmodel: claude-sonnet-4.6\n", worker)
        self.assertNotIn("\nmodel: claude-opus-4.6\n", worker)
        self.assertIn("  - subagent\n", worker)

        # Verify every diff-review-<lens>.md and plan-review-<lens>.md is structurally read-only,
        # tier-mapped, and embeds its lens guide
        diff_lenses = ska.load_review_lenses(
            ska.DEFAULT_DIFF_REVIEW_DIR, skill_name="diff-review", cli_flag="--diff-review-dir"
        )
        plan_lenses = ska.load_review_lenses(
            ska.DEFAULT_PLAN_REVIEW_DIR, skill_name="plan-review", cli_flag="--plan-review-dir"
        )
        self.assertEqual(len(diff_lenses), 13)
        self.assertEqual(len(plan_lenses), 5)

        for prefix, lenses, artifact_hint, skill_dir in (
            ("diff-review", diff_lenses, "/tmp/skills/<repo>-<effort>/<task>/diff-r<n>.diff", ska.DEFAULT_DIFF_REVIEW_DIR),
            ("plan-review", plan_lenses, "/tmp/skills/<repo>-<effort>/coordinator/plan-r<n>.md", ska.DEFAULT_PLAN_REVIEW_DIR),
        ):
            for lens_name, (tier, lens_src) in lenses.items():
                path = self.out_dir / f"{prefix}-{lens_name}.md"
                text = path.read_text(encoding="utf-8")
                self.assertTrue(text.startswith(f"---\nname: {prefix}-{lens_name}\n"))
                _, frontmatter, body = text.split("---", 2)

                expected_model = "claude-opus-4.6" if tier == "flagship" else "claude-sonnet-4.6"
                self.assertIn(f"\nmodel: {expected_model}\n", frontmatter)
                self.assertIn("\ntools:\n  - read\n", frontmatter)
                for forbidden in ("  - write", "  - shell", "  - subagent", "str_replace", "delete_file", "fs_append"):
                    self.assertNotIn(forbidden, frontmatter)
                self.assertIn("capability: fs_read", frontmatter)
                self.assertIn('"/tmp/**"', frontmatter)
                self.assertIn("capability: fs_write\n      match:\n        - \"**\"\n      effect: deny", frontmatter)
                self.assertIn("not an external specialist override", frontmatter)

                self.assertIn(artifact_hint, body)
                self.assertIn(lens_src, body)
                contract_src = (skill_dir / "references" / "reviewer-contract.md").read_text(encoding="utf-8").strip()
                self.assertIn(contract_src, body)
                self.assertIn("Edit nothing", body)
                self.assertNotIn("{{CONTRACT}}", body)

    def test_idempotent_rerun_and_drift_detection_for_model_or_lens_changes(self) -> None:
        self.assertEqual(self.run_cli()[0], 0)
        target = self.out_dir / "diff-review-code-quality.md"
        mtime_before = target.stat().st_mtime_ns

        # Second run is a no-op and preserves mtime
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("ok     ", out)
        self.assertEqual(target.stat().st_mtime_ns, mtime_before)

        # Model upgrade makes untouched managed files cleanly stale (exit 1 on --check, 0 on re-sync)
        self.models_json.write_text(
            json.dumps(["claude-opus-4.7", "claude-sonnet-4.6"]),
            encoding="utf-8",
        )
        code, out, _ = self.run_cli("--check")
        self.assertEqual(code, 1)
        self.assertIn("stale", out)

        code, _, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("\nmodel: claude-opus-4.7\n", target.read_text(encoding="utf-8"))
        self.assertEqual(self.run_cli("--check")[0], 0)

    def test_preserves_non_namespaced_user_agents_and_guards_hand_edits(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        user_agent = self.out_dir / "my-custom-architect.md"
        user_agent.write_text("---\nname: my-custom-architect\n---\nCustom prompt.\n", encoding="utf-8")

        self.assertEqual(self.run_cli()[0], 0)
        self.assertEqual(
            user_agent.read_text(encoding="utf-8"),
            "---\nname: my-custom-architect\n---\nCustom prompt.\n",
        )

        # Hand-edit a managed file -> both --check and sync refuse with exit 2 unless --force
        managed = self.out_dir / "diff-review-security.md"
        managed.write_text(managed.read_text(encoding="utf-8") + "\nHand edit!\n", encoding="utf-8")

        code_check, _, err_check = self.run_cli("--check")
        self.assertEqual(code_check, 2)
        self.assertIn("hand-edited", err_check)

        code_sync, _, err_sync = self.run_cli()
        self.assertEqual(code_sync, 2)
        self.assertIn("--force", err_sync)
        self.assertIn("Hand edit!", managed.read_text(encoding="utf-8"))

        # --force restores clean managed profile
        self.assertEqual(self.run_cli("--force")[0], 0)
        self.assertNotIn("Hand edit!", managed.read_text(encoding="utf-8"))
        self.assertEqual(self.run_cli("--check")[0], 0)

    def test_unmanaged_namespaced_file_and_symlink_target_are_refused(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        unmanaged = self.out_dir / "multi-implement-worker.md"
        unmanaged.write_text("---\nname: multi-implement-worker\n---\nUser-authored.\n", encoding="utf-8")

        code, _, err = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("unmanaged file", err)

        # Non-UTF-8 binary content in a managed path is also treated as a conflict (exit 2)
        unmanaged.write_bytes(b"\xff\xfe\x00\x00invalid-utf8")
        code_bin, _, err_bin = self.run_cli()
        self.assertEqual(code_bin, 2)
        self.assertIn("non-UTF-8", err_bin)

        # Replace with a symlink -> refused even with --force (prevents symlink clobber)
        victim = self.tmp_path / "victim.txt"
        victim.write_text("do not touch", encoding="utf-8")
        unmanaged.unlink()
        os.symlink(victim, unmanaged)

        code_force, _, err_force = self.run_cli("--force")
        self.assertEqual(code_force, 2)
        self.assertIn("symlink target refused", err_force)
        self.assertEqual(victim.read_text(encoding="utf-8"), "do not touch")

    def test_legacy_provenance_marker_is_rejected_without_fallback_until_force(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        target = self.out_dir / "diff-review-code-quality.md"
        unmarked = "---\nname: diff-review-code-quality\n---\nLegacy body.\n"
        digest = ska.sha256(unmarked)
        header = "---\nname: diff-review-code-quality\n---\n"
        legacy_text = f"{header}<!-- herdr-multi-agent-managed: sha256={digest} -->\nLegacy body.\n"
        target.write_text(legacy_text, encoding="utf-8")

        code_check, _, err_check = self.run_cli("--check")
        self.assertEqual(code_check, 2)
        self.assertIn("unmanaged file", err_check)

        code_sync, _, err_sync = self.run_cli()
        self.assertEqual(code_sync, 2)
        self.assertIn("--force", err_sync)
        self.assertEqual(target.read_text(encoding="utf-8"), legacy_text)

        self.assertEqual(self.run_cli("--force")[0], 0)
        updated = target.read_text(encoding="utf-8")
        self.assertIn("<!-- multi-implement-managed: sha256=", updated)
        self.assertNotIn("herdr-multi-agent-managed", updated)
        self.assertEqual(self.run_cli("--check")[0], 0)

    def test_missing_review_dirs_fail_loud_and_print_models_outputs_json(self) -> None:
        code, out, _ = self.run_cli("--print-models")
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(out),
            {"opus": "claude-opus-4.6", "sonnet": "claude-sonnet-4.6"},
        )

        bad_dr = self.tmp_path / "missing-diff-review"
        code_bad, _, err_bad = self.run_cli("--diff-review-dir", str(bad_dr))
        self.assertEqual(code_bad, 1)
        self.assertIn("diff-review", err_bad)

        bad_pr = self.tmp_path / "missing-plan-review"
        code_bad_pr, _, err_bad_pr = self.run_cli("--plan-review-dir", str(bad_pr))
        self.assertEqual(code_bad_pr, 1)
        self.assertIn("plan-review", err_bad_pr)

    def test_lens_content_drift_and_tier_header_validation(self) -> None:
        dr_copy = self.tmp_path / "diff-review"
        lenses_copy = dr_copy / "references" / "lenses"
        lenses_copy.mkdir(parents=True)
        src_lenses = ska.DEFAULT_DIFF_REVIEW_DIR / "references" / "lenses"
        for src in src_lenses.glob("*.md"):
            (lenses_copy / src.name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        contract_copy = dr_copy / "references" / "reviewer-contract.md"
        contract_copy.write_text(
            (ska.DEFAULT_DIFF_REVIEW_DIR / "references" / "reviewer-contract.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        self.assertEqual(self.run_cli("--diff-review-dir", str(dr_copy))[0], 0)
        self.assertEqual(self.run_cli("--diff-review-dir", str(dr_copy), "--check")[0], 0)

        # Updating a lens guide (including '{{' syntax like GitHub Actions '${{ secrets.TOKEN }}')
        # makes --check report stale (exit 1) and re-syncs cleanly without template errors
        (lenses_copy / "testing.md").write_text(
            "# Updated Testing Rubric\n\n- **Tier**: `flagship`\n- Guard `${{ secrets.API_KEY }}` in CI.\n",
            encoding="utf-8",
        )
        code, out, _ = self.run_cli("--diff-review-dir", str(dr_copy), "--check")
        self.assertEqual(code, 1)
        self.assertIn("stale   " + str(self.out_dir / "diff-review-testing.md"), out)

        self.assertEqual(self.run_cli("--diff-review-dir", str(dr_copy))[0], 0)
        self.assertIn(
            "${{ secrets.API_KEY }}",
            (self.out_dir / "diff-review-testing.md").read_text(encoding="utf-8"),
        )

        # Editing the shared reviewer contract makes every diff-review lens profile stale
        contract_copy.write_text("# Reviewer Contract\n\n- Updated terse output rule.\n", encoding="utf-8")
        code, out, _ = self.run_cli("--diff-review-dir", str(dr_copy), "--check")
        self.assertEqual(code, 1)
        self.assertIn("stale   " + str(self.out_dir / "diff-review-code-quality.md"), out)
        self.assertEqual(self.run_cli("--diff-review-dir", str(dr_copy))[0], 0)
        self.assertIn(
            "Updated terse output rule.",
            (self.out_dir / "diff-review-security.md").read_text(encoding="utf-8"),
        )

        # A missing reviewer contract fails loud
        contract_copy.unlink()
        code_no_contract, _, err_no_contract = self.run_cli("--diff-review-dir", str(dr_copy), "--check")
        self.assertEqual(code_no_contract, 1)
        self.assertIn("reviewer contract not found", err_no_contract)
        contract_copy.write_text("# Reviewer Contract\n", encoding="utf-8")

        # A lens file missing a valid '- **Tier**: `(flagship|fast/balanced)`' line fails loud
        (lenses_copy / "broken.md").write_text("# Broken Lens Without Tier\n", encoding="utf-8")
        code_bad_tier, _, err_bad_tier = self.run_cli("--diff-review-dir", str(dr_copy), "--check")
        self.assertEqual(code_bad_tier, 1)
        self.assertIn("missing '- **Tier**:", err_bad_tier)

        # Empty lenses directory fails loud
        for p in lenses_copy.glob("*.md"):
            p.unlink()
        code_empty, _, err_empty = self.run_cli("--diff-review-dir", str(dr_copy), "--check")
        self.assertEqual(code_empty, 1)
        self.assertIn("no lens guide (.md) files found", err_empty)

    def test_plan_review_lens_drift_and_sync(self) -> None:
        pr_copy = self.tmp_path / "plan-review"
        lenses_copy = pr_copy / "references" / "lenses"
        lenses_copy.mkdir(parents=True)
        src_lenses = ska.DEFAULT_PLAN_REVIEW_DIR / "references" / "lenses"
        for src in src_lenses.glob("*.md"):
            (lenses_copy / src.name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        (pr_copy / "references" / "reviewer-contract.md").write_text(
            (ska.DEFAULT_PLAN_REVIEW_DIR / "references" / "reviewer-contract.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        self.assertEqual(self.run_cli("--plan-review-dir", str(pr_copy))[0], 0)
        (lenses_copy / "risk.md").write_text(
            "# Updated Risk Lens\n\n- **Tier**: `flagship`\n- Check rollback.\n",
            encoding="utf-8",
        )
        code, out, _ = self.run_cli("--plan-review-dir", str(pr_copy), "--check")
        self.assertEqual(code, 1)
        self.assertIn("stale   " + str(self.out_dir / "plan-review-risk.md"), out)

        self.assertEqual(self.run_cli("--plan-review-dir", str(pr_copy))[0], 0)
        self.assertIn(
            "Check rollback.",
            (self.out_dir / "plan-review-risk.md").read_text(encoding="utf-8"),
        )

    def test_out_dir_symlink_is_refused(self) -> None:
        real_dir = self.tmp_path / "real-agents"
        real_dir.mkdir()
        link_dir = self.tmp_path / "symlink-agents"
        os.symlink(real_dir, link_dir)

        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = ska.main(["--out-dir", str(link_dir), "--models-json", str(self.models_json)])
        self.assertEqual(code, 2)
        self.assertIn("symlink", stderr.getvalue())

    def test_obsolete_managed_profile_emits_stale_warning(self) -> None:
        self.assertEqual(self.run_cli()[0], 0)
        obsolete = self.out_dir / "multi-implement-legacy.md"
        obsolete.write_text(
            ska.render_with_provenance("---\nname: multi-implement-legacy\n---\nOld.\n", {}),
            encoding="utf-8",
        )
        code_obs, out_obs, _ = self.run_cli("--check")
        self.assertEqual(code_obs, 0)
        self.assertIn("multi-implement-legacy.md was generated by an older multi-implement version", out_obs)
        self.assertTrue(obsolete.exists())

    def test_kiro_cli_nonzero_exit_fails_loud_or_warns_with_fallback(self) -> None:
        fake = write_fake_kiro_cli(self.tmp_path, 'echo "not logged in" >&2; exit 1')
        with self.assertRaises(ska.SyncError):
            ska.resolve_models(kiro_bin=str(fake))

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            opus, sonnet = ska.resolve_models(allow_auto_fallback=True, kiro_bin=str(fake))
        self.assertEqual((opus, sonnet), ("auto", "auto"))
        self.assertIn("not logged in", stderr.getvalue())

    def test_extra_tools_config_scopes_roles_preserves_readonly_lenses_and_tracks_hash(self) -> None:
        # Missing default config (<out-dir>/../multi-implement.json) produces base tools with no blank line
        self.assertEqual(self.run_cli()[0], 0)
        coord_path = self.out_dir / "multi-implement-coordinator.md"
        worker_path = self.out_dir / "multi-implement-worker.md"
        self.assertIn(
            "tools:\n  - read\n  - write\n  - shell\n  - subagent\n---\n",
            coord_path.read_text(encoding="utf-8"),
        )

        # Adding <out-dir>/../multi-implement.json makes existing coordinator/worker stale (exit 1),
        # while read-only diff-review-* and plan-review-* profiles stay up-to-date (ok)
        config_path = self.tmp_path / "multi-implement.json"
        config_path.write_text(
            json.dumps(
                {
                    "extra_tools": {
                        "shared": ["read", "@context7", "web_search"],
                        "coordinator": ["@atlassian", "@context7"],
                        "worker": ["@playwright/browser_click"],
                    }
                }
            ),
            encoding="utf-8",
        )
        code, out, err = self.run_cli("--check")
        self.assertEqual(code, 1, msg=err)
        self.assertIn(f"stale   {coord_path}", out)
        self.assertIn(f"stale   {worker_path}", out)
        self.assertIn(f"ok      {self.out_dir / 'diff-review-code-quality.md'}", out)
        self.assertIn(f"ok      {self.out_dir / 'plan-review-plan-quality.md'}", out)

        # Re-sync succeeds without --force (no hand-edit conflict) and --check passes
        code_sync, _, err_sync = self.run_cli()
        self.assertEqual(code_sync, 0, msg=err_sync)
        self.assertEqual(self.run_cli("--check")[0], 0)

        coord_fm = coord_path.read_text(encoding="utf-8").split("---", 2)[1]
        worker_fm = worker_path.read_text(encoding="utf-8").split("---", 2)[1]
        self.assertIn(
            'tools:\n  - read\n  - write\n  - shell\n  - subagent\n  - "@context7"\n  - "web_search"\n  - "@atlassian"\n',
            coord_fm,
        )
        self.assertNotIn("@playwright/browser_click", coord_fm)
        self.assertIn(
            'tools:\n  - read\n  - write\n  - shell\n  - subagent\n  - "@context7"\n  - "web_search"\n  - "@playwright/browser_click"\n',
            worker_fm,
        )
        self.assertNotIn("@atlassian", worker_fm)

        # Read-only lens profiles never receive extra tools
        for lens_file in list(self.out_dir.glob("diff-review-*.md")) + list(self.out_dir.glob("plan-review-*.md")):
            fm = lens_file.read_text(encoding="utf-8").split("---", 2)[1]
            self.assertIn("\ntools:\n  - read\n", fm)
            self.assertNotIn("@atlassian", fm)
            self.assertNotIn("@context7", fm)

        # Explicit --config overrides the default <out-dir>/../multi-implement.json
        override_cfg = self.tmp_path / "override.json"
        override_cfg.write_text(json.dumps({"extra_tools": {"coordinator": ["@jira"]}}), encoding="utf-8")
        self.assertEqual(self.run_cli("--config", str(override_cfg))[0], 0)
        self.assertEqual(self.run_cli("--config", str(override_cfg), "--check")[0], 0)
        coord_override_fm = coord_path.read_text(encoding="utf-8").split("---", 2)[1]
        self.assertIn('  - "@jira"\n', coord_override_fm)
        self.assertNotIn("@atlassian", coord_override_fm)

    def test_extra_tools_config_rejects_missing_explicit_malformed_unknown_keys_and_unsafe_tools(self) -> None:
        missing = self.tmp_path / "does-not-exist.json"
        code, _, err = self.run_cli("--config", str(missing))
        self.assertEqual(code, 1)
        self.assertIn("config file not found", err)

        bad_cases = [
            ("{not json", "invalid JSON"),
            ("[]", "JSON object"),
            (json.dumps({"extraTools": {}}), "unknown key"),
            (json.dumps({"extra_tools": []}), "must be a JSON object"),
            (json.dumps({"extra_tools": {"coordinators": ["@atlassian"]}}), "unknown extra_tools key"),
            (json.dumps({"extra_tools": {"coordinator": "@atlassian"}}), "must be a JSON array"),
            (json.dumps({"extra_tools": {"worker": [123]}}), "invalid tool identifier"),
            (json.dumps({"extra_tools": {"coordinator": ["*"]}}), "invalid tool identifier"),
            (json.dumps({"extra_tools": {"coordinator": ["@*"]}}), "invalid tool identifier"),
            (json.dumps({"extra_tools": {"coordinator": ["@atlassian/*"]}}), "invalid tool identifier"),
            (json.dumps({"extra_tools": {"coordinator": ["@atlassian\ntools: ['*']"]}}), "invalid tool identifier"),
            (json.dumps({"extra_tools": {"worker": ["@atlassian/a/b"]}}), "invalid tool identifier"),
            (json.dumps({"extra_tools": {"worker": ["@atlassian/"]}}), "invalid tool identifier"),
            (json.dumps({"extra_tools": {"worker": ["bad tool"]}}), "invalid tool identifier"),
            (json.dumps({"extra_tools": {"worker": ['"quoted"']}}), "invalid tool identifier"),
        ]
        cfg = self.tmp_path / "bad.json"
        for idx, (payload, expected_err) in enumerate(bad_cases):
            with self.subTest(case=idx, expected_err=expected_err):
                cfg.write_text(payload, encoding="utf-8")
                code, _, err = self.run_cli("--config", str(cfg))
                self.assertEqual(code, 1)
                self.assertIn(expected_err, err)

    def test_per_task_mcps_render_isolated_worker_profiles_combos_and_start_args(self) -> None:
        config_path = self.tmp_path / "multi-implement.json"
        config_path.write_text(
            json.dumps(
                {
                    "extra_tools": {"worker": ["@shared-worker"]},
                    "mcps": {
                        "figma": {
                            "extra_tools": ["@figma"],
                            "allowed_tools": ["@figma/get_file"],
                            "mcp_servers": {
                                "figma": {
                                    "command": "npx",
                                    "args": ["-y", "@figma/mcp"],
                                    "env": {"FIGMA_TOKEN": "tok"},
                                }
                            },
                            "include_mcp_json": True,
                        },
                        "playwright": {
                            "extra_tools": ["@playwright/browser_click"],
                            "allowed_tools": ["@playwright/browser_click"],
                            "mcp_servers": {
                                "playwright": {"url": "http://localhost:8931/mcp"}
                            },
                        },
                    },
                }
            ),
            encoding="utf-8",
        )

        # Unsynced output refuses --print-start-args
        code_unsynced, _, err_unsynced = self.run_cli("--print-start-args", "worker")
        self.assertEqual(code_unsynced, 1)
        self.assertIn("not synced", err_unsynced)

        # Sync writes base profiles plus multi-implement-worker-figma.md and multi-implement-worker-playwright.md
        code_sync, _, err_sync = self.run_cli()
        self.assertEqual(code_sync, 0, msg=err_sync)
        self.assertEqual(self.run_cli("--check")[0], 0)

        base_worker = (self.out_dir / "multi-implement-worker.md").read_text(encoding="utf-8")
        figma_worker = (self.out_dir / "multi-implement-worker-figma.md").read_text(encoding="utf-8")
        pw_worker = (self.out_dir / "multi-implement-worker-playwright.md").read_text(encoding="utf-8")

        self.assertNotIn("@figma", base_worker)
        self.assertNotIn("mcpServers:", base_worker)
        self.assertNotIn("includeMcpJson:", base_worker)

        self.assertIn("name: multi-implement-worker-figma\n", figma_worker)
        self.assertIn('  - "@shared-worker"\n  - "@figma"\n', figma_worker)
        self.assertIn('allowedTools:\n  - "@figma/get_file"\n', figma_worker)
        self.assertIn('mcpServers:\n  figma:\n    command: "npx"\n', figma_worker)
        self.assertIn("\nincludeMcpJson: true\n", figma_worker)

        self.assertIn("name: multi-implement-worker-playwright\n", pw_worker)
        self.assertIn('  - "@playwright/browser_click"\n', pw_worker)
        self.assertNotIn("includeMcpJson:", pw_worker)
        self.assertNotIn("@figma", pw_worker)

        # Hand-editing a custom worker profile is caught by --check (exit 2)
        pw_path = self.out_dir / "multi-implement-worker-playwright.md"
        pw_path.write_text(pw_worker + "\n# hand edit\n", encoding="utf-8")
        code_conflict, _, err_conflict = self.run_cli("--check")
        self.assertEqual(code_conflict, 2)
        self.assertIn("hand-edited", err_conflict)
        self.assertEqual(self.run_cli("--force")[0], 0)
        self.assertEqual(self.run_cli("--check")[0], 0)

        # --print-start-args for coordinator, base worker, and single --mcp
        c_coord, out_coord, err_coord = self.run_cli("--print-start-args", "coordinator")
        self.assertEqual(c_coord, 0, msg=err_coord)
        self.assertEqual(out_coord.strip(), "chat --agent multi-implement-coordinator")

        c_base, out_base, err_base = self.run_cli("--print-start-args", "worker")
        self.assertEqual(c_base, 0, msg=err_base)
        self.assertEqual(out_base.strip(), "chat --agent multi-implement-worker")

        c_figma, out_figma, err_figma = self.run_cli("--print-start-args", "worker", "--mcp", "figma")
        self.assertEqual(c_figma, 0, msg=err_figma)
        self.assertEqual(out_figma.strip(), "chat --agent multi-implement-worker-figma")

        # Multi-MCP combo auto-writes sorted multi-implement-worker+figma+playwright.md
        c_combo, out_combo, err_combo = self.run_cli(
            "--print-start-args", "worker", "--mcp", "playwright", "--mcp", "figma", "--mcp", "playwright"
        )
        self.assertEqual(c_combo, 0, msg=err_combo)
        self.assertEqual(out_combo.strip(), "chat --agent multi-implement-worker+figma+playwright")
        combo_path = self.out_dir / "multi-implement-worker+figma+playwright.md"
        self.assertTrue(combo_path.is_file())
        combo_text = combo_path.read_text(encoding="utf-8")
        self.assertIn("name: multi-implement-worker+figma+playwright\n", combo_text)
        self.assertIn('  - "@figma"\n  - "@playwright/browser_click"\n', combo_text)
        self.assertIn('allowedTools:\n  - "@figma/get_file"\n  - "@playwright/browser_click"\n', combo_text)
        self.assertIn("  figma:\n", combo_text)
        self.assertIn("  playwright:\n", combo_text)
        self.assertIn("\nincludeMcpJson: true\n", combo_text)

        # Rejects --mcp with coordinator and unknown --mcp name
        c_bad_role, _, err_bad_role = self.run_cli("--print-start-args", "coordinator", "--mcp", "figma")
        self.assertEqual(c_bad_role, 1)
        self.assertIn("only supported with --print-start-args worker", err_bad_role)

        c_unknown, _, err_unknown = self.run_cli("--print-start-args", "worker", "--mcp", "nope")
        self.assertEqual(c_unknown, 1)
        self.assertIn("unknown MCP 'nope'", err_unknown)

    def test_mcps_config_validation_and_combo_server_collision_fail_loud(self) -> None:
        bad_cases = [
            (json.dumps({"mcps": []}), "'mcps' in"),
            (json.dumps({"mcps": {"Bad_Name": {}}}), "invalid MCP name"),
            (json.dumps({"mcps": {"figma": []}}), "'mcps.figma' in"),
            (json.dumps({"mcps": {"figma": {"plugin_dir": []}}}), "unknown key(s) in 'mcps.figma'"),
            (json.dumps({"mcps": {"figma": {"extra_tools": "@figma"}}}), "must be a JSON array"),
            (json.dumps({"mcps": {"figma": {"allowed_tools": [123]}}}), "invalid tool identifier"),
            (json.dumps({"mcps": {"figma": {"mcp_servers": []}}}), "must be a JSON object"),
            (json.dumps({"mcps": {"figma": {"mcp_servers": {"bad server": {}}}}}), "invalid server name"),
            (json.dumps({"mcps": {"figma": {"mcp_servers": {"srv": "cmd"}}}}), "must be a JSON object"),
            (json.dumps({"mcps": {"figma": {"include_mcp_json": "yes"}}}), "must be a JSON boolean"),
        ]
        cfg = self.tmp_path / "bad-mcps.json"
        for idx, (payload, expected_err) in enumerate(bad_cases):
            with self.subTest(case=idx, expected_err=expected_err):
                cfg.write_text(payload, encoding="utf-8")
                code, _, err = self.run_cli("--config", str(cfg))
                self.assertEqual(code, 1)
                self.assertIn(expected_err, err)

        # Conflicting mcp_servers definitions across combo MCPs fail loud
        cfg.write_text(
            json.dumps(
                {
                    "mcps": {
                        "alpha": {"mcp_servers": {"shared": {"command": "a"}}},
                        "beta": {"mcp_servers": {"shared": {"command": "b"}}},
                    }
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(self.run_cli("--config", str(cfg))[0], 0)
        code_col, _, err_col = self.run_cli(
            "--config", str(cfg), "--print-start-args", "worker", "--mcp", "alpha", "--mcp", "beta"
        )
        self.assertEqual(code_col, 1)
        self.assertIn("conflicting mcp_servers definition for 'shared'", err_col)


if __name__ == "__main__":
    unittest.main()

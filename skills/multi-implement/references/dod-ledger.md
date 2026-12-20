# Definition of Done (DoD) ledger

Long runs, held workers, and context compaction can silently drop a confirmed decision, non-goal, or edge case. A DoD ledger keeps every confirmed requirement tied to concrete verification evidence from the end of `grill-me` through PR creation.

## Create it after the grill

Right after the `grill-me` decisions settle (on `[GO <task>]`), record an **ephemeral, never-committed** ledger as a Tier 1 temp artifact (see the temp storage tiers) at `dod.md` in the task's scratch directory (`/tmp/skills/<repo>-<effort>/<task>/dod.md`, or `/tmp/skills/<repo>-<task-or-branch>/dod.md` when solo). One row per:

- Issue acceptance criterion and confirmed `grill-me` decision.
- Confirmed non-goal (a negative-boundary check that the diff stays out of it).
- Authored non-code deliverable (config templates or keys, migrations, fixtures, docs).
- Required verification item: the unfiltered full suite plus the applicable UI/runtime tier ([ui-verification.md](ui-verification.md)).

**Scale proportionally.** Skip the separate file when the task is single-step, the issue's own checklist already covers every decision, non-goal, deliverable, and verification item, and compaction risk is low; build the PR table from that checklist instead. Always create it when `grill-me` added decisions or non-goals beyond the issue, non-code deliverables exist, a UI/runtime tier applies, or the worker may sit held or idle.

## Record evidence before `diff-review`

Update every row with observed evidence:

- `PASS — <test name, command output, or file:line>`: never without observed proof; a claim, a compile-only run, or "looks right" is not evidence.
- `DEVIATION — <reason>`: the work differs from the confirmed decision.
- `UNVERIFIED — <reason>`: not verified; UI/runtime rows here are the same surfaces listed under **Unverified manually** ([ui-verification.md](ui-verification.md)).

## Surface it

Populate a `## Definition of Done` checklist in the PR body from the checked ledger, one line per row: `- [x] <item> — PASS: <evidence>`; `DEVIATION` and `UNVERIFIED` rows stay `- [ ]` with their reason so reviewers see every gap. `[DONE <task>]` carries the pass/deviation/unverified counts plus every non-`PASS` row verbatim.

**Cross-check.** Pass the ledger path to the `product-owner` reviewer ([review lens](../../diff-review/references/lenses/product-owner.md)) so it checks each `PASS` row's cited evidence against the actual diff instead of trusting self-attestation.

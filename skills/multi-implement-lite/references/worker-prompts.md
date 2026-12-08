# Prompts to and reads of a worker

## Sending a prompt

1. Say what to do first (for example `git fetch origin && git rebase origin/main`), then the scope, then where to stop. Workers automatically rebase, push, and create the pull request once local checks and tests pass, then report `[DONE <task>]`; workers still never merge (the coordinator merges when green unless opted out).
2. Check `<name>` is ready first ([reporting-protocol.md](reporting-protocol.md)), then send `herdr agent prompt <name> "<text>"`, which natively submits text and Enter. Check with `herdr agent get <name>` that the agent transitioned to `working`. Only send `herdr agent send-keys <name> enter` if inspection shows the prompt text remained pasted but unsubmitted in the pane (and ensure `<name>` is neither `blocked` on a dialog nor waiting at `[WAITING-FOR-PERSON]`).
3. Do not use `agent prompt --wait`. After sending, confirm the start with `herdr agent wait <name> --until working --timeout 15000`, then end your turn when the worker will report back; wait for the outcome only on a pane that sends nothing back, as in [reporting-protocol.md](reporting-protocol.md#waiting-between-agents-always-herdr-agent-wait---until), and never on yourself.
4. Never send a prompt or keys to an agent that is `blocked` on a dialog or whose latest visible turn ends with `[WAITING-FOR-PERSON]` ([reporting-protocol.md](reporting-protocol.md)): read its screen and tell the person which pane is waiting. The only exception is the guarded workspace trust confirmation at startup in [topology.md](topology.md).
5. After the first prompt, steer a worker only with the tagged control messages `[GO <task>]` or `[HOLD <task>]` ([reporting-protocol.md](reporting-protocol.md#coordinator-to-worker-control-messages)): one inline paragraph that starts with the tag and fills every mandatory field. A worker does not implement on an untagged or incomplete go.

## Reading a worker

- Read a short tail, not the whole screen. When the agent is idle or done, use `herdr agent read <name> --source recent-unwrapped --lines 40`. While it is `working`, `agent read --lines N` fails (`agent_not_idle`), so use `--source visible` only then and for the `[WAITING-FOR-PERSON]` check ([reporting-protocol.md](reporting-protocol.md)).
- Compaction can happen while a worker is idle; its context survives in a summary, so restate the essentials in the next prompt; every `[GO <task>]` does so through its mandatory fields ([reporting-protocol.md](reporting-protocol.md#coordinator-to-worker-control-messages)).

## First prompt of a worker (checklist)

- The task id and where its plan lives.
- The worker's host protocol file ([protocols/claude.md](protocols/claude.md), [protocols/agy.md](protocols/agy.md), [protocols/kiro.md](protocols/kiro.md), or [protocols/fallback.md](protocols/fallback.md)) so the worker loads only its own host's skill and ask/sentinel mechanics.
- The exact reference files the worker reads: its protocol file, [grilling.md](grilling.md), and [reporting-protocol.md](reporting-protocol.md). Tell it not to read the rest of the skill tree.
- First command (rebase), then **the grill**: read the issue, rules, and code, then run `grill-me` with the person in this pane ([grilling.md](grilling.md)) using the worker's protocol file. No implementation until a complete `[GO <task>]` ([reporting-protocol.md](reporting-protocol.md#coordinator-to-worker-control-messages)).
- Scope: which operations of the plan are its own, and which are another task's.
- Currently running concurrent tasks (and their predicted files) plus merged predecessors whose code or decisions it builds on, noting that it waits after `[DONE-READ]` only for the coordinator's overlap check and `[GO <task>]` (or a `[HOLD <task>]` when a new overlap appears).
- Commit message format and the parent reference that does not close the parent.
- A long brief (more than a few paragraphs, or with quotes) goes in a file: keep it to about 40 lines or fewer, link the issue and docs instead of pasting their contents, write it under `/tmp`, then send `herdr agent prompt <name> "Read <file> completely and follow it."`. A long inline prompt can arrive empty, and `>/dev/null` hides the failure; confirm with `herdr agent get <name>` that it went to `working`.
- Local verification and PR creation: the worker makes surgical commits, adds intent-verifying tests where behavior changes, rebases onto `origin/<base>` before running the final local check/lint/build/test commands until green (or documents manual verification plainly when no automated suite exists, re-running checks if any rebase moves HEAD), then pushes (`git push -u origin <branch>`), opens the PR via `gh pr create` (with `Closes #N` when applicable, `--reviewer <handles>` and `--base <predecessor-branch>` when `REVIEW_REQUIRED` / stacked PRs apply, plus branch, verified HEAD SHA, and observed local check/test results only in the PR body — omitting any pre-PR review note), and reports `[DONE <task>]` with PR URL, branch, verified HEAD SHA, and observed local check/test results only (omitting any pre-PR review note). Workers never merge; the coordinator owns merging.
- The reporting protocol with both the `agent_status` check and the `[WAITING-FOR-PERSON]` visible-tail check, plus the coordinator's pane id ([reporting-protocol.md](reporting-protocol.md)), and the coordinator-to-worker tags it will receive (`[GO <task>]` and `[HOLD <task>]`) with the rule to answer an untagged or incomplete go with `[QUESTION <task>]`.
- What it must not edit.

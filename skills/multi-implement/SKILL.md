---
name: multi-implement
description: "Coordinate several autonomous coding agents (Claude, Antigravity, Kiro, and others) through Herdr: one worktree and one agent per task, every agent starting with a grill-me session, a coordinator that always models tasks as a dependency graph with multi-lens diff-review tags (and optional pre-run plan-review), read-only review until approved, automated PR creation under a person-selected merge/review policy, per-host protocols, and a tagged reporting protocol. Use only when the user asks to start, organize or coordinate multiple agents or worktrees with Herdr, alongside the herdr skill. Do not use when pre-PR diff-review or plan-review gates are intentionally omitted for lower-risk or rapid-iteration multi-agent work (use multi-implement-lite), for implementing a single issue or task in one session (use implement or implement-lite), single-agent Herdr pane control (use herdr) or sub-agent delegation outside Herdr. Requires HERDR_ENV=1."
---

# Multi-Implement

Lessons from running a coordinator agent and several worker agents, one per task, each in its own Herdr worktree (requires the companion `herdr`, `grill-me`, `diff-review`, and `plan-review` skills installed alongside it). Load the `herdr` skill first for the CLI itself; this skill is the working method on top of it. Detect your host `--kind` from `herdr agent list` (matching `$HERDR_PANE_ID`) and load **only** the matching protocol runbook ([references/protocols/claude.md](references/protocols/claude.md), [references/protocols/agy.md](references/protocols/agy.md), [references/protocols/kiro.md](references/protocols/kiro.md), or [references/protocols/fallback.md](references/protocols/fallback.md) for any other kind). The workflow details live in the reference files linked below; read the one that matches the step you are on.

## Roles

- **Coordinator** (the session that owns the whole effort): owns the task tree, shared documents, the dependency graph and the people-facing decisions. It does not implement the workers' tasks.
- **Worker** (one per task): owns one task and only the artifacts of that task (for example its own issue body or its own branch). It never edits the coordinator's artifacts, another worker's artifacts, the parent, dependency links or planning fields; it asks the coordinator.
- **The person** decides permissions, major scope changes, the run's PR merge/review policy at intake/graph confirmation (**merge when green**, **wait for my review without stacked PRs**, or **request review from another user + `gh stack`**), and any opt-out from post-merge branch cleanup (`keep branches`). Pull request creation is automated once a worker's review approves; the coordinator executes the chosen PR policy (and deletes proven merged effort branches in post-merge cleanup unless `keep branches` was chosen). Workers still never merge.

## Three rules that always apply

1. **Every worker grills first.** Each worker's first prompt makes it read the task (including existing test, fixture, and mock conventions) and then run `grill-me` with the person in its own pane (using its host protocol's skill and ask mechanics), before any analysis, plan or code. No exceptions per task. See [references/grilling.md](references/grilling.md).
2. **The coordinator always builds the task dependency graph before spawning anything**, mapping declared dependencies, predicted file-overlap edges, and `lenses: [<baseline>, ...]` (`code-quality` for code tasks, `docs-quality` for docs-only tasks, or both for mixed substantial docs), optionally running `plan-review` when requested or when the breakdown looks under-refined/high-risk, and confirms the graph and PR policy with the person. Never start all tasks at once without it. Spawn a worker only once all of its blockers (declared dependencies and overlap predecessors) are merged onto base — except under the **request review from another user + `gh stack`** policy, where downstream tasks stack via `gh stack` once the predecessor's PR is open and verified. See [references/dependency-graph.md](references/dependency-graph.md).
3. **Every worker's work is reviewed until a review approves, then automatically creates the PR.** Before `[DONE]`, the worker runs multi-lens `diff-review` (its content-aware baseline plus assigned specialist lenses) via fresh read-only reviewers round by round until every active lens returns zero blocker and zero material findings; it then pushes and opens the PR (updating an already-open PR for the branch instead of calling `gh pr create` again; passing `--reviewer` and stacking via `gh stack` when the external-reviewer policy is active), and the coordinator verifies the PR, executes the confirmed PR merge/review policy, and runs post-merge cleanup and unblocking. See [references/review.md](references/review.md) and [references/coordinator-rules.md](references/coordinator-rules.md).

## Workflow

1. Read the tasks (issue bodies, dependencies, the code/docs they touch), build the dependency graph and assign `lenses: [<baseline>, ...]`, optionally run `plan-review` on under-refined/high-risk breakdowns, and confirm the graph, the run's PR merge/review policy (one of: **merge when green**, **wait for my review without stacked PRs**, or **request review from another user + `gh stack`** with reviewer handle(s)), and any `keep branches` cleanup opt-out with the person: [references/dependency-graph.md](references/dependency-graph.md).
2. For tasks whose blockers are all merged (initially only root tasks), create one worktree and one agent per task, choosing the preset from [references/agent-effort.md](references/agent-effort.md) and startup flags from the host protocol: [references/topology.md](references/topology.md).
3. Send each spawned worker its first prompt, grill and host protocol included: [references/worker-prompts.md](references/worker-prompts.md).
4. Workers report with the tagged protocol, always check both `agent_status` and the `[WAITING-FOR-PERSON]` visible tail so they never interrupt an open question, and every wait between agents uses `herdr agent wait --until`: [references/reporting-protocol.md](references/reporting-protocol.md).
5. As each spawned worker finishes its grill (`[DONE-READ]`), re-check graph overlap and `lenses` against the files it expects to touch, and send `[GO <task>]` promptly (see [references/reporting-protocol.md](references/reporting-protocol.md#coordinator-to-worker-control-messages)) (holding idle only if a newly discovered overlap hits a still-running task).
6. Workers run multi-lens `diff-review` on their branch until approved: [references/review.md](references/review.md).
7. Handle reports, merges and questions: [references/coordinator-rules.md](references/coordinator-rules.md).
8. When a pull request is merged, clean up proven worktrees and proven effort branches (unless opted out) and spawn newly unblocked tasks: [references/cleanup.md](references/cleanup.md).

## Reference files

| File | Content |
|------|---------|
| [references/protocols/claude.md](references/protocols/claude.md) | `--kind claude` preflight plugin sync, scoped `--plugin-dir`/`--agent`/`--strict-mcp-config` startup flags, `/grill-me`, `/diff-review`, & `/plan-review`, blocking `AskUserQuestion`, and `Agent` review dispatch |
| [references/protocols/agy.md](references/protocols/agy.md) | `--kind agy` startup flags, `SKILL.md` loading, blocking `ask_question`, `/tmp` artifact prep, and `invoke_subagent` review dispatch |
| [references/protocols/kiro.md](references/protocols/kiro.md) | `--kind kiro` preflight `~/.kiro/agents/` sync, `chat` + `--agent`/`--model`/`--effort` startup flags, `[WAITING-FOR-PERSON]` sentinel, and `subagent` review dispatch |
| [references/protocols/fallback.md](references/protocols/fallback.md) | All other `--kind` agents: bare startup, `[WAITING-FOR-PERSON]` sentinel, and native read-only sub-agent review dispatch (fail loud when unavailable) |
| [scripts/sync_claude_agents.py](scripts/sync_claude_agents.py) | Idempotent `~/.claude/multi-implement/plugin/` sync, `--check` preflight, and `--print-start-args` rendering scoped `coordinator`, `worker`, read-only `diff-review-*`, and read-only `plan-review-*` profiles from [references/claude-agents/](references/claude-agents/) |
| [scripts/sync_agy_agents.py](scripts/sync_agy_agents.py) | Idempotent `~/.gemini/config/plugins/multi-implement/` sync, `--check` preflight, and `--print-start-args` rendering scoped `multi-implement-coordinator`, `multi-implement-worker`, read-only `multi-implement-diff-review-*`, and read-only `multi-implement-plan-review-*` profiles from [references/agy-agents/](references/agy-agents/) |
| [scripts/sync_kiro_agents.py](scripts/sync_kiro_agents.py) | Idempotent `~/.kiro/agents/` sync and `--check` preflight rendering `multi-implement-*`, read-only `diff-review-*`, and read-only `plan-review-*` profiles from [references/kiro-agents/](references/kiro-agents/) |
| [references/dependency-graph.md](references/dependency-graph.md) | Building the dependency graph, overlap prediction, `lenses: [<baseline>, ...]`, optional pre-run `plan-review`, spawning unblocked tasks on merge, dispatching `[GO <task>]` after `[DONE-READ]`, re-checking with real diffs |
| [references/grilling.md](references/grilling.md) | The grill every worker starts with |
| [references/agent-effort.md](references/agent-effort.md) | Model tiers and selectable presets (Presets 1–4, default Preset 2; Top is opt-in) for coordinators and workers |
| [references/topology.md](references/topology.md) | Creating worktrees and agents, protocol selection, names, startup failures |
| [references/worker-prompts.md](references/worker-prompts.md) | Sending prompts, reading workers, first-prompt checklist |
| [references/review.md](references/review.md) | Multi-lens `diff-review` worker loop (with smart delta re-runs) and optional coordinator pre-run `plan-review` |
| [references/reporting-protocol.md](references/reporting-protocol.md) | Worker to coordinator messages, `[WAITING-FOR-PERSON]` visible-tail check, and tags |
| [references/coordinator-rules.md](references/coordinator-rules.md) | Verification, merging, decisions with the person |
| [references/cleanup.md](references/cleanup.md) | Removing finished worktrees and branches with proof |

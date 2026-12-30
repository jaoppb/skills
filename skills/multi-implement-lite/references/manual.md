# Manual steps

Read this file only when the `tools agents` probe failed ([SKILL.md](../SKILL.md#tools-agents-optional-companion)), or when a reference sends you to one section for something the CLI cannot do. A refusal from the CLI is an answer, not a reason to switch to these steps.

## Creating a worktree and agent

1. One Herdr worktree per task, created from the **primary** workspace (the repo parent, not a linked worktree: from a linked one `herdr worktree create` fails with `linked_worktree_source`; find the primary with `herdr worktree list`, field `source_workspace_id`):
   `herdr worktree create --workspace <primary> --branch <type>/<id> --base main --label <type>-<id> --no-focus`. The label names the workspace, so use the branch with the slash as a dash (`feat-232` for `feat/232`), never the repository name; rename an existing one with `herdr workspace rename <workspace-id> <type>-<id>`.
2. One agent per worktree pane: `herdr agent start <name> --kind <kind> --pane <pane-id> [-- <protocol-start-args>]`. Auto-detect the coordinator's agent kind from `herdr agent list` (matching the entry for `$HERDR_PANE_ID`, e.g. `claude`, `agy`, `kiro`, `codex`, `gemini`), and default `--kind` to that unless the person explicitly asked for a different agent kind. Resolve the matching protocol file (`claude` -> [protocols/claude.md](protocols/claude.md), `agy` -> [protocols/agy.md](protocols/agy.md), `kiro` -> [protocols/kiro.md](protocols/kiro.md), any other kind -> [protocols/fallback.md](protocols/fallback.md)); when `--kind` is `kiro`, run the `sync_kiro_agents.py --check` preflight in [protocols/kiro.md](protocols/kiro.md) before spawning workers so `~/.kiro/agents/` is synced and worktrees stay clean; when `--kind` is `claude`, run the `sync_claude_agents.py --check` preflight in [protocols/claude.md](protocols/claude.md) so the managed `~/.claude/multi-implement-lite/plugin/` profiles are synced; when `--kind` is `agy`, run the `sync_agy_agents.py --check` preflight in [protocols/agy.md](protocols/agy.md) so the managed `~/.gemini/config/plugins/multi-implement-lite/` profiles are synced. Select the worker model from [agent-effort.md](agent-effort.md), and pass any `--` startup flags defined by that protocol. Take every id from the JSON that the previous command returned; create one task at a time. A helper script that loops is fine, but pass arguments explicitly (`spawn.sh feat 68`): zsh does not word-split an unquoted `$var`, so `for a in "feat 68"; do spawn.sh $a` passes one argument.

## Startup failures

`herdr agent start` can fail with `timed out waiting for agent startup`. Read the pane (`herdr pane read <pane> --source visible`) to see whether the shell is at a clean prompt, then retry with a longer `--timeout 90000`. Old output or a half-typed command above the prompt does not matter; a pane stuck in a running command does.

`herdr agent start` can also fail with `agent_pane_busy` when the pane's shell is still loading its environment (for example after `direnv allow` or `nix print-dev-env`). Read the pane (`herdr pane read <pane> --source visible`) to confirm it is still initializing rather than stuck, wait for the shell prompt to return according to the active host protocol (for example using `Monitor` under [protocols/claude.md](protocols/claude.md)), and then retry `herdr agent start`.

`herdr agent start` can also fail with `agent_not_ready` (`agent <name> is blocked during startup and is not ready for prompts`): the agent is already running but `blocked` on a startup dialog, usually the host's workspace trust prompt for the newly created worktree ([protocols/claude.md](protocols/claude.md), [protocols/agy.md](protocols/agy.md)). Never re-run `herdr agent start` on that pane. Read `herdr agent read <name> --source visible` and confirm all three: (a) the screen is the host's workspace trust prompt, (b) the path it shows is exactly the worktree this coordinator created in this session, and (c) the highlighted option is the one that trusts the folder. On the first such dialog, ask the person once (through the coordinator's host protocol ask) for permission to confirm trust on worktrees created in this session; the answer holds for the session. With permission and all three checks passing, send exactly one `herdr agent send-keys <name> enter`, then `herdr agent wait <name> --until idle --timeout 30000`. This is the only exception to never pressing a key on a `blocked` pane ([reporting-protocol.md](reporting-protocol.md)), and it is one key per worktree: if any check fails, the screen is unreadable, permission was declined, the wait times out, or another dialog follows, press nothing more and tell the person which pane is waiting.

## Sending messages by hand

Run the readiness check ([reporting-protocol.md](reporting-protocol.md)), then:

Send with `herdr agent prompt <target> "<message>"` (no `--wait`), which natively submits text and Enter. Do not wait for a reply by polling or sleeping; follow the waiting rule below. Never blindly send keys or Enter to an agent pane — a stray Enter on a dialog picks its first option, which can accidentally answer the person's question for them.

A `[GO <task>]` or `[HOLD <task>]` is composed as one paragraph with every mandatory field ([reporting-protocol.md](reporting-protocol.md#coordinator-to-worker-control-messages)).

## Run state by hand

`run.md` ([coordinator-rules.md](coordinator-rules.md#run-state-file)) also holds the task and agent records. Per task: status, agent name, pane id, worktree, branch, PR, and any open `[HOLD <task>]` or question.

After a compaction, check it against `herdr agent list` and the open pull requests; the file and those win over the summary.

## Overlap

Before two concurrent branches push and open PRs, compare `git diff --name-only <base>..HEAD` on each, then `comm -12` of the sorted lists.

## Pushing and opening the PR

Once checks pass, the worker pushes (`git push -u origin <branch>`), opens the PR via `gh pr create` unless `gh pr list --head <branch> --state open --json url,number --limit 1` shows an open PR for the branch (then the push updates it; report the existing PR URL instead) (with `Closes #N` when applicable; under the **external reviewer + `gh stack`** policy, passing `--reviewer <handles>` and stacking on the predecessor via `gh stack` — verify `gh stack --help` in the target repo — or `gh pr create --base <predecessor-branch>` if `gh stack` is unavailable; under the other two policies, targeting the base branch without `--reviewer`; plus branch, verified HEAD SHA, and observed local check/test results only in the PR body — omitting any pre-PR review note), and reports `[DONE <task>]` with PR URL, branch, verified HEAD SHA, and observed local check/test results only (omitting any pre-PR review note).

## Merging

Only under **merge when green**, and only a PR that passes the gate in [coordinator-rules.md](coordinator-rules.md). Use `gh pr merge --delete-branch` with the merge method specified in `AGENTS.md`/`CONTRIBUTING.md` (or the first allowed method: `--merge` > `--squash` > `--rebase`); never `--admin` and never bypass branch protection. A ruleset that needs the branch up to date is satisfied through the host's update-branch call (`gh pr update-branch`) and a new green check; never `--admin`.

## Cleaning up

1. **Find what is done.** A task is done when its pull request is merged and its issue (every issue, for a batch) is closed (or, for an agent that only did read-only work, when it has reported and nothing more is planned for it). List the worktrees (`ls` the worktree root, `herdr worktree list`, `herdr workspace list`) and match each to its task and its recorded effort branches (the branch recorded at worktree creation plus any stacked-layer `<type>/<n>-<suffix>` or split branch reported in `[DONE]` or PR `headRefName`).
2. **Prove each worktree and branch is safe to remove before removing it.** Limit cleanup strictly to worktrees and branches created by this effort (never touch older or unrelated branches). Never trust PR state alone, because a worker can add a commit after the PR was opened (a review fix) that never reached the base branch.
   - For a worktree, `git status -sb` must show no uncommitted changes.
   - For both worktrees and branches (local and, if still present, remote), the tip (`<head-sha>`) must be contained in the base branch on the remote: `gh api repos/<owner>/<repo>/compare/<base>...<head-sha>` returns `behind` with `ahead_by` 0. A 404 means the commit was never pushed, so it exists only locally.
   - Do not rely on a local `origin/<base>` ref when fetch can fail; ask the host.
3. **Remove only the proven ones**, one task at a time:
   - Remove the proven worktree first: `herdr worktree remove --workspace <id>` (no `--force`). It removes the worktree directory and its workspace along with all tabs, panes, and agents inside it. Report the path it returns.
   - In the same pass, remove that task's scratch directory: `rm -rf /tmp/skills/<repo>-<effort>/<task>` (briefs, review diffs, ledgers, DoD ledger). Guard before `rm -rf`: the path is non-empty, contains no `..` or glob, and starts with `/tmp/skills/<repo>-` (never a flat `/tmp/*` glob, another effort's directory, or `/tmp/skills` itself). A kept or unproven worktree keeps its directory.
   - Then, unless the person opted out (`keep branches`) at graph confirmation, delete all of that task's proven effort branches together (the task branch and any stacked-layer or split branches):
     - Local: `git branch -D <branch>` (merge-commit PRs leave the tips unmerged from local HEAD's point of view, so `-d` refuses).
     - Remote: check whether `refs/heads/<branch>` still exists on the remote (for example `git ls-remote --exit-code --heads origin <branch>`, since the host usually deletes it after merge); only if it still exists and its remote tip passes the same `ahead_by` 0 proof, delete it with `gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<branch>`.
     - Remote-tracking ref: if `origin/<branch>` still exists locally, drop the stale ref with `git branch -dr origin/<branch>`.
4. **Keep what is not proven** (worktrees or branches) and tell the person exactly why (for example "HEAD `<sha>` is not on the base branch"), then offer the choice: push it as a small follow-up pull request or drop it. Remove it after they decide.
5. **Leave alone:** worktrees whose task is in progress, worktrees of unrelated work, older or unrelated branches not created by this effort, and this effort's branches when the person opted out at graph confirmation. A worktree that was never started (clean, at the base) may be removed with the done ones, because recreating it costs one command.
6. Do the cleanup in the same pass as the card moves and dispatching newly unblocked tasks, not as a separate round. After a merge, the order is: confirm the PR and the issue are closed, remove the proven worktree, delete its proven branches, move the cards, spawn newly unblocked tasks (and send `go` to any already-spawned worker held on that overlap), tell the person what was removed and what was kept.
7. The standing permission covers proven worktrees, workspaces, and (unless opted out at graph confirmation) proven effort branches only. It never covers an unproven worktree or branch, a worktree or branch whose task is still in progress, or anything the person did not create through this effort.

# Cleaning up finished work

Do this on your own, without being asked, as soon as you merge a task's pull request (or the person reports it merged / you see it merged). Unless the person opted out (`keep branches`) at graph confirmation, the coordinator has standing permission — recorded in the graph-confirmation record and any run brief/handoff — to remove finished worktrees, their panes, and this effort's merged branches, but only targets created by this effort that are proven merged ([manual.md](manual.md#cleaning-up), step 2; `cleanup` proves it itself); anything that does not pass is kept and raised with the person. (In **external reviewer + `gh stack`** flows, finished worker agents may already be stopped via the host protocol's "Stopping a Finished Worker" section (`protocols/<kind>.md`), while their worktrees and branches stay until merged onto base and proven here.)

Run one command per finished task, from the repository and outside that task's worktree (when the probe failed, follow [manual.md](manual.md#cleaning-up) instead):

`tools agents cleanup <task>`

It removes the worktree, the local and remote task branch it can prove are merged, and the scratch directory given to `spawn`. It refuses a busy agent, a PR that is not merged, or a dirty worktree. Add `--keep-branches` when the person chose `keep branches`, and `--unused` for a task that never opened a PR. A refusal is an answer: tell the person what it says and keep what it kept; do not remove it by hand.

By hand, with the same proof ([manual.md](manual.md#cleaning-up)): stacked-layer or split branches (`<type>/<n>-<suffix>`), and worktrees `tools agents status` does not list. After a merge, the order is: confirm the PR and the issue are closed, run `cleanup`, move the cards, spawn newly unblocked tasks (and send `go` to any already-spawned worker held on that overlap), and tell the person what was removed and what was kept.

The coordinator's standing permission covers proven worktrees, workspaces, and (unless opted out at graph confirmation) proven effort branches of this effort only.

- When no worktree of this effort remains, remove the effort's scratch tree `rm -rf /tmp/skills/<repo>-<effort>` (including `coordinator/`, with the same guard); if any worktree is kept, leave the tree and its paths in the report.
- Finish by listing what is left: worktrees, workspaces, agents of other efforts that are not yours, open follow-up issues, and anything kept and why.

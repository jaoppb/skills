# Cleaning up finished review worktrees

Reviewer worktrees are strictly read-only, so once a worker reports `[DONE <pr>]` and the coordinator has recorded its summary, the coordinator may clean up the finished review worktree without asking.

1. **Verify clean read-only state before removing**:
   - `git status -sb` inside the worktree must show no uncommitted or untracked changes.
   - Confirm `HEAD` is detached (`git symbolic-ref -q HEAD` fails) and matches the reviewed `PR_HEAD` SHA reported in `[DONE <pr>]` (or `<baseRefName>`), with no unpushed local branch commits created.
2. **Remove proven worktrees one at a time**:
   ```bash
   herdr worktree remove --workspace <id>
   ```
   Do **not** pass `--force`. Removing the workspace removes the worktree directory along with all tabs, panes, and agents inside it.
   For a split PR, a shard's `[DONE <pr>/<K>]` is not enough: keep every shard worktree of that PR until its unified review is posted or the person declined posting, then verify and remove each one as above.
   In the same pass, remove that PR's scratch directory `rm -rf /tmp/skills/<repo>-<effort>/pr-<N>` (diff, file list, findings or shard files; for a split PR only after the unified review is posted or declined). Guard before `rm -rf`: the path is non-empty, contains no `..` or glob, and starts with `/tmp/skills/<repo>-` (never a flat `/tmp/*` glob, another effort's directory, or `/tmp/skills` itself). When no review worktree of the effort remains, also remove `/tmp/skills/<repo>-<effort>`.
3. **Keep anything dirty or incomplete**: If `git status -sb` is dirty or the worker exited before `[DONE <pr>]`, leave the worktree intact and report it to the person.
4. **Temporary review branches**: If any local `review/pr-<N>` (or `review/pr-<N>-s<K>`) placeholder branch was created for worktree setup, delete it after `herdr worktree remove` (`git branch -D review/pr-<N>`) only after verifying locally that it has no unmerged commits (`git merge-base --is-ancestor review/pr-<N> origin/<baseRefName>` or empty `git log origin/<baseRefName>..review/pr-<N>`). Never delete PR author branches or unrelated local branches.

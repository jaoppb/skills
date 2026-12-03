# Intake and triage (Coordinator)

Before spawning any reviewer workers, the coordinator intakes the pull request queue, triages it, assigns `lenses`, and confirms the plan with the person.

## 1. Intake the PR queue

Gather the target PRs from the person's request (explicit PR numbers/URLs, a release milestone, or open PRs via `gh pr list`):

```bash
gh pr list --state open --json number,title,author,isDraft,baseRefName,headRefName,additions,deletions,changedFiles,labels,reviewDecision
```

For each candidate PR, inspect its changed files (`gh pr view <N> --json files,body,url,statusCheckRollup`) so triage is grounded in real diff scope rather than titles alone.

## 2. Triage and prioritize

- **Filter or flag**: Mark draft PRs, PRs with failing required CI checks, or bot/automated PRs clearly so the person can decide whether to include, defer, or skip them.
- **Note stacked PRs**: If PR B targets PR A's branch (`baseRefName != main`), note the dependency so reviewers diff against `origin/<baseRefName>` and the coordinator highlights merge order in the final summary.
- **Prioritize**: Order the queue by risk and blast radius (security/data/core architecture changes and larger diffs first, small docs/chore PRs after) or by the person's explicit priority.
- **Default scope**: Assign **one PR per worker** (`diff-review` already fans out one fresh read-only sub-agent per active lens inside each worker). Split a single PR across several workers only under [§3](#3-propose-a-split-for-a-large-pr).

## 3. Propose a split for a large PR

Propose splitting one PR across several shard workers only when **both** hold; never split without the person's confirmation in §5:

- **Size**: more than 40 changed files **or** more than 2000 changed lines (additions plus deletions), counted after excluding lockfiles, generated files, and vendored files.
- **Separable**: the remaining files fall into at least 2 groups under the grouping rule below.

Grouping rule (2 to 4 shards per PR, numbered `1..K`):

- Group by top-level directory or package boundary, keeping a source file together with its tests and docs.
- Merge small directories into one shard and subdivide an oversized directory by its next path level until shards are roughly balanced.
- Every changed file (excluded lockfiles, generated, and vendored files included) lands in **exactly one** shard; record each shard as a list of path prefixes or files.
- The person may override the groups or the shard count when confirming the queue.

A person may also ask outright to split one PR; a queue of one PR is valid when that PR is split. Record the PR's `headRefOid` (`gh pr view <N> --json headRefOid`) as the pinned `PR_HEAD` every shard must review.

## 4. Assign `lenses` and effort preset

For each PR in the queue (for a split PR, for each shard, from that shard's own files), assign:
- **Content-aware baseline** from `diff-review`: `code-quality` for code PRs, `docs-quality` for docs-only PRs, or both for mixed PRs with substantial documentation changes.
- **Conditional specialist lenses** (`testing`, `security`, `data`, `devops`, `observability`, `frontend`, `seo`, `product-owner`, `product-manager`, `performance`, `api-docs`) triggered by the PR's changed files, plus any discovered external specialist agents.
- **Effort preset** from [agent-effort.md](agent-effort.md) (default **Preset 2**: Coordinator = Middle, Worker = Fast; opt-in Top worker only for unusually large or high-risk PRs). All shards of a split PR use that PR's preset.
- **Whole-PR lenses on a split PR**: `product-owner` and `product-manager` judge the PR as a whole, so assign each to **exactly one** shard (the one holding the most core source files) and mark it `full-diff` so that shard's reviewer for that lens receives the full PR diff ([worker-review.md](worker-review.md)).

## 5. Confirm before spawning

Present the triaged table (PR number, title, base branch, size, CI/draft status, assigned `lenses`, and effort preset; for each proposed split, one row per shard with its paths, file count, and `lenses`) to the person using the host's ask protocol and wait for confirmation before creating worktrees or spawning workers.

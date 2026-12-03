# Reporting protocol and inter-agent readiness

Include these reporting rules and the coordinator's pane ID in every worker's first prompt, and run the same pre-prompt readiness check before prompting **any** Herdr agent pane (`<target>`).

1. **Check `<target>` before prompting (`agent_status` and visible tail).** Run `herdr agent get <target>`, and whenever `agent_status` is `idle` or `done`, also inspect `herdr agent read <target> --source visible`:
   - `working`: run `herdr agent wait <target> --until idle --until done --timeout 120000` **once**, then check again from step 1. If `<target>` is still `working` after that one wait, send anyway (step 2; the prompt queues behind its current turn) and move on. Never keep waiting on a `working` target: it may itself be waiting on you.
   - `blocked` (a blocking dialog is open for the person): **never send a prompt and never press a key.** A worker waiting on `<coordinator-pane>` waits with `herdr agent wait <target> --until idle --until done --timeout 120000` (up to three checks, then tells the person in its own pane); a coordinator inspecting a worker pane reads the screen and surfaces it to the person. The only exception is the guarded workspace trust confirmation at agent startup in [topology.md](topology.md).
   - `idle` or `done`, **and** `<target>`'s latest visible turn ends with `[WAITING-FOR-PERSON]` (ignoring trailing TUI input/status chrome and earlier already-answered turns; see [protocols/kiro.md](protocols/kiro.md) and [protocols/fallback.md](protocols/fallback.md)): treat `<target>` as blocked on the person — **never send a prompt and never press a key.** Wait via `herdr agent wait <target> --until working --timeout 120000` (then `--until idle --until done --timeout 120000`), or if coordinator, tell the person which pane is waiting.
   - `idle` or `done`, with **no** `[WAITING-FOR-PERSON]` in the latest visible turn: safe to send.
2. **Send without `--wait`**: Run `herdr agent prompt <target> "<message>"`. Never blindly send keys or Enter to an agent pane.
3. **Worker-to-coordinator tags** (one tagged paragraph per event, no progress chatter):
   - `[DONE <pr>]`: review finished (and formal GitHub review posted or declined by person), including PR URL, reviewed HEAD SHA, active `lenses`, verdict (`APPROVE` / `REQUEST_CHANGES`), finding counts, and GitHub review URL/status.
   - `[BLOCKED <pr>]`: cannot continue, and on what.
   - `[QUESTION <pr>]`: a decision outside the worker's scope, with options and a recommendation.
   - `[TREE <pr>]`: diff triggers an unassigned `diff-review` lens; lists the lens(es) and files and waits for `go`.
   - Shard workers of a split PR use `<pr>/<K>` in every tag (`[BLOCKED 123/2]`). Their `[DONE <pr>/<K>]` carries only the findings file path (`/tmp/review-pr-<N>-shard-<K>.md`), reviewed HEAD SHA, active `lenses`, and per-severity counts: no verdict and no GitHub status ([worker-review.md](worker-review.md#7-shard-worker-split-pr-only)).
4. **Person-facing review confirmation stays in the worker's pane**: Displaying the drafted GitHub review/inline comments and asking the person to confirm posting happens directly in the worker's pane, never relayed through the coordinator. For a split PR there is one unified review, displayed and confirmed in the coordinator's pane ([coordinator-rules.md](coordinator-rules.md#3-aggregating-a-split-pr-into-one-review)); shard workers ask the person nothing about posting.

## Waiting between agents (`herdr agent wait --until`)

Whenever one agent waits on another, use `herdr agent wait <name> --until <state> --timeout <ms>` (never `agent prompt --wait` or `sleep` loops).

**Two agents never wait on each other.** An agent that expects a prompt back (a coordinator after dispatching work to a worker that will report, a worker after sending a report that expects `go` or an answer) ends its turn instead of waiting: the reply arrives as a prompt and starts its next turn. A foreground `agent wait` keeps the waiting agent `working`, so a coordinator waiting on a worker and that worker waiting for the coordinator to go `idle` before reporting would block each other.

1. After `herdr agent prompt <name> ...`, confirm turn start: `herdr agent wait <name> --until working --timeout 15000`. If `<name>` will answer with its own prompt (a tagged report, `go`, an answer), end your turn here and skip step 2.
2. Only when `<name>` sends nothing back (for example a pane given a one-off command with no tagged report), wait for completion: `herdr agent wait <name> --until idle --until done --until blocked --timeout <ms>` (`120000` for a message round-trip, `600000` for a review turn; repeat on `timeout`).
3. Re-check readiness (`agent_status` + `--source visible`) and read output via `herdr agent read <name> --source recent-unwrapped --lines 40`.

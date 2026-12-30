# Reporting protocol and inter-agent readiness

Put the reporting rules and the coordinator's pane id in every worker's prompt, and apply the same pre-prompt readiness check before every `herdr agent prompt` to **any** Herdr agent pane (`<target>`: coordinator or worker).

1. **Check `<target>` before prompting (`agent_status` and visible tail).** Run `herdr agent get <target>` to read `agent_status`, and whenever `agent_status` is `idle` or `done`, also inspect `herdr agent read <target> --source visible`:
   - `working`: run `herdr agent wait <target> --until idle --until done --timeout 120000` **once**, then check again from step 1. If `<target>` is still `working` after that one wait, send anyway (step 2; the prompt queues behind its current turn) and move on. Never keep waiting on a `working` target: it may itself be waiting on you.
   - `blocked` (a blocking dialog is open for the person): **never send a prompt and never press a key.** A worker waiting on `<coordinator-pane>` runs `herdr agent wait <target> --until idle --until done --timeout 120000` and re-checks (up to three checks, then tells the person in its own pane); a coordinator or worker inspecting a child pane reads the screen and asks the person directly. The only exception is the guarded workspace trust confirmation at agent startup ([manual.md](manual.md#startup-failures)).
   - `idle` or `done`, **and** `<target>`'s latest visible turn ends with `[WAITING-FOR-PERSON]` (match `<target>`'s most recent turn in `--source visible`, ignoring trailing TUI input-box/status-bar chrome and ignoring `[WAITING-FOR-PERSON]` from earlier already-answered turns; see [protocols/kiro.md](protocols/kiro.md) and [protocols/fallback.md](protocols/fallback.md)): treat `<target>` as blocked on the person — **never send a prompt and never press a key.** Because `agent_status` is already `idle`/`done`, waiting for `idle`/`done` returns immediately; a worker waiting on `<coordinator-pane>` waits for the person's reply to start a turn via `herdr agent wait <target> --until working --timeout 120000` (and once `working` is observed, `herdr agent wait <target> --until idle --until done --timeout 120000`), re-checking up to three times (`3 × 120000` ms) before telling the person in its own pane. A coordinator seeing `[WAITING-FOR-PERSON]` on a worker stops and tells the person which pane is waiting.
   - `idle` or `done`, with **no** `[WAITING-FOR-PERSON]` in the latest visible turn: safe to send.
2. **Send tagged messages with `tools agents`**, which delivers them itself: it waits on a `blocked` or `working` target, never presses a key, and records the message. Workers run `tools agents report <done|done-read|question|tree|blocked> <task> ... --to <coordinator-pane>`; the coordinator runs `tools agents go <task> --case --base --overlap --context --stop` or `tools agents hold <task> --holds --behind` (`--to <pane>` for a task it did not spawn). Every field is a mandatory flag (`--help` lists them). It cannot see a `[WAITING-FOR-PERSON]` sentinel, so for a `kiro` or fallback `<target>` do the visible-tail check in step 1 first. A message with no verb (such as `[DONE-BODY <task>]`) and every message when the probe failed go by hand: [manual.md](manual.md#sending-messages-by-hand).
3. Worker-to-coordinator messages use one tagged paragraph per event, no progress chatter:
   - `[DONE <task>]`: finished, committed, pushed, and PR created, including the required PR and multi-lens Review summary fields defined in [review.md](review.md).
   - `[BLOCKED <task>]`: cannot continue, and on what.
   - `[QUESTION <task>]`: a decision that is not the worker's, with options and a recommendation.
   - `[TREE <task>]`: it needs a change to another task, the parent, a dependency link, `lenses: [...]`, or another planning field.
   - `[DONE-READ <task>]` and `[DONE-BODY <task>]`: the read-only step (the grill included, with its decisions and expected files) or a body edit is done.
4. Decisions that need the person go to the person in the worker's own pane, not through the coordinator.

## Coordinator-to-worker control messages

After the first prompt ([worker-prompts.md](worker-prompts.md)), the coordinator steers a worker only with the tagged messages below: one inline paragraph of `field: value` pairs that starts with the tag and is sent as the prompt itself, never hidden behind a "read this file" prompt. Fields carry pointers, not pasted content.

- `[GO <task>]`: the only message that authorizes implementation or a held push. Every `[GO <task>]` carries all of these fields:
  - `case`: `standard`, `post-hold`, or `post-merge` (see the cases below).
  - `base`: the branch to rebase onto before anything else (`origin/<base>`).
  - `overlap`: `clear`, or the leader task and its merged PR.
  - `lenses`: the task's full `lenses: [<baseline>, ...]`, restated even when unchanged (never a delta).
  - `context`: where the task's state lives: the issue or plan carrying the written-back `grill-me` decisions, and the brief file when one was used.
    After a split ([agent-effort.md](agent-effort.md)) the implement worker has no conversation, so `context` must be sufficient on its own: the issue or plan with the written-back decisions plus the brief file under `/tmp/skills/<repo>-<effort>/`.
  - `stop`: where the worker stops: project checks, the review loop ([review.md](review.md)), push, `gh pr create` (with `--reviewer <handles>` and `gh stack` when the external-reviewer + `gh stack` policy applies), and `[DONE <task>]`; workers never merge (coordinator owns merge).
- `[HOLD <task>]`: the worker must not start what `holds` names until a later `[GO <task>]`. It carries `holds` (`implementation` or `push`) and `behind` (the leader task, its branch, and its PR once open). Only a `[GO <task>]` releases a hold.
- `[RETAG <task>]`: the reply to a `[TREE <task>]` about a diff triggering an unassigned lens ([review.md](review.md)). It carries `lenses` (the full updated list, never a delta) and `overlap: clear`, and by itself resumes the review with the new set. When the retag's overlap re-check finds a collision, a `[HOLD <task>]` follows it. Lens changes known at go time travel in `[GO <task>]`'s `lenses` field instead (with `tools agents go`, which has no such flag, write it in `--context` as `lenses: <full list>`). `[RETAG <task>]` has no verb; send it by hand ([manual.md](manual.md#sending-messages-by-hand)).

### The three `[GO <task>]` cases

1. **`case: standard`** answers `[DONE-READ <task>]` once the overlap and `lenses` check passes. The worker rebases onto `base` and implements up to `stop`.
2. **`case: post-hold`** releases a `holds: implementation` hold once the leader merged; `overlap` names the leader and its merged PR. The worker rebases onto `base` and checks the merged changes against its confirmed `grill-me` decisions before coding. If none is invalidated it implements with no extra report. If one is, it stops before coding, re-grills the person in its own pane on the invalidated decisions only ([grilling.md](grilling.md)), writes them back, sends a fresh `[DONE-READ <task>]`, and waits for a new `[GO <task>]`.
3. **`case: post-merge`** releases a `holds: push` hold once the leader merged; `overlap` names the leader and its merged PR. The worker rebases onto `base` resolving conflicts by the priority in [worker-prompts.md](worker-prompts.md), syncs any shared artifact (such as the shared plan), re-runs the project checks and a delta review round ([review.md](review.md)), then pushes and opens the PR, and reports `[DONE <task>]`.

### What the worker does with them

- **No complete `[GO <task>]`, no implementation.** On untagged prose ("go ahead") or a `[GO <task>]` missing a mandatory field, the worker does not implement or push: it sends `[QUESTION <task>]` naming the missing fields and ends its turn. It never fills a gap from memory or from a compaction summary.
- **After compaction, rebuild from the message.** A worker compacted while idle re-reads what `context` points at and follows the fields of the latest `[GO <task>]`, not what it remembers of the first prompt.
- **`[HOLD <task>]` and `[RETAG <task>]` are never acknowledged.** A worker under `holds: implementation` ends its turn. A worker under `holds: push` keeps working (commits, checks, and the review loop), then ends its turn without pushing or reporting; `[GO <task>]` with `case: post-merge` arrives whether or not it has finished, and it completes whatever remains.

## Waiting between agents (always `herdr agent wait --until`)

Whenever one agent waits on another (worker on coordinator, coordinator on worker, a worker on a pane it started), it uses `herdr agent wait <name> --until <state> --timeout <ms>`. Never `agent prompt --wait`, never `sleep` loops, never repeated `agent get` polling.

**Two agents never wait on each other.** An agent that expects a prompt back (a coordinator after dispatching work to a worker that will report, a worker after sending a report that expects `[GO <task>]` or an answer) ends its turn instead of waiting: the reply arrives as a prompt and starts its next turn. A foreground `agent wait` keeps the waiting agent `working`, so a coordinator waiting on a worker and that worker waiting for the coordinator to go `idle` before reporting would block each other.

1. Send the prompt (without `--wait`), then confirm it started: `herdr agent wait <name> --until working --timeout 15000`. Without this, a still-`idle`/`done` target satisfies the next wait instantly. If `<name>` will answer with its own prompt (a tagged report, `[GO <task>]`, an answer), end your turn here and skip step 2.
2. Only when `<name>` sends nothing back (for example a reviewer pane a worker started that only writes its findings), wait for the outcome, naming the states explicitly: `herdr agent wait <name> --until idle --until done --until blocked --timeout <ms>`. Use `120000` for a message round-trip and `600000` for a work turn (implementation, review round), and repeat the wait on `timeout`; a timeout is not a failure, and each re-issued wait costs the waiting agent a turn.
3. When the wait finishes, check `<name>` with step 1 above (`agent_status` plus `--source visible` for `[WAITING-FOR-PERSON]`), and read its output with `--source recent-unwrapped --lines 40` rather than the whole screen ([worker-prompts.md](worker-prompts.md#reading-a-worker)). If `blocked` or ending in `[WAITING-FOR-PERSON]`, never answer or overwrite the question; inspect and surface it to the person ([worker-prompts.md](worker-prompts.md)).

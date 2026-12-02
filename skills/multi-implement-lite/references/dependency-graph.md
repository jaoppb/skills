# Dependency graph

The coordinator always builds the task dependency graph before it spawns agents or sends any go message. Never start every task at once and hope the branches do not collide.

## Planning the dependency graph (before spawning)

1. List the tasks and read each issue body, its declared dependencies, and the code or doc areas it names (screens, wiring traits, error enums, design docs, the shared plan, migrations).
2. Predict **file overlap**: two tasks that touch the same module, screen, or document cannot implement concurrently. Use the issue text, `docs/design/`, and a quick search of the code to find the likely files. When unsure, treat tasks of the same area as overlapping.
3. Build a directed acyclic graph (DAG): add declared dependency edges first (`blocker -> blocked`), then orient each predicted file-overlap pair as a directed edge chosen at planning time (the task on the critical path or with more dependents goes first). Never add an overlap edge against an existing dependency path; if declared dependencies form a cycle, stop and resolve it with the person.
4. Show the dependency graph to the person (root tasks with no blockers, plus each blocked task's declared and overlap edges with why each overlap order was chosen) and get it confirmed before spawning the first workers.

## Dispatching from the graph

- **Spawn a worker only when all of its blockers (declared dependencies and predicted file-overlap predecessors) are merged.** Do not spawn blocked tasks up front to grill early: an idle worker's prompt cache expires while it waits for blockers to merge, and the later `go` message re-reads the whole context at full price. Tasks with unmerged blockers have no worker yet and do not get grilled ahead of spawning.
- Spawn all currently unblocked tasks once the graph is confirmed (and again whenever a merge unblocks downstream tasks). Each spawned worker starts with the grill in its own pane (see [grilling.md](grilling.md)), reports `[DONE-READ <task>]` with its decisions and expected files, and waits for the coordinator's overlap check and `go`.
- When `[DONE-READ <task>]` arrives, re-check overlap. If no still-running task overlaps, send `go` promptly — do not hold an unblocked task waiting for unrelated tasks' grills or merges. The worker then rebases again and implements.
- **Rare post-grill hold:** If `[DONE-READ <task>]` uncovers a new file overlap with a still-running worker, add the directed overlap edge and leave the held worker's pane idle until that overlapping leader merges (do not assign a pre-merge read-only mismatch-check step). Once the leader merges, send `go` telling the held worker to rebase and re-check the merged changes against its confirmed grill decisions before coding (re-grilling only if the merge invalidated a decision).
- A task that needs a written artifact before its code (a canvas, a design) waits for it: do not let a worker implement first.
- **Re-check overlap on `[DONE-READ]` and real diffs.** The grill and the code can reveal files the prediction missed. Whenever `[DONE-READ <task>]` or `[TREE <task>]` uncovers a new file overlap, or before two concurrent branches push and open PRs (compare `git diff --name-only <base>..HEAD` on each, then `comm -12` of the sorted lists), add the directed overlap edge (or set merge order if both are already implementing — tell the follower to hold its push and send it a go message to rebase and resolve the conflicts, keeping both sides' intent and syncing the shared plan, once the leader merges) using the critical-path rule and notify the person. Pause to ask the person only when the order is ambiguous or changes a person-chosen priority.
- Move planning cards by hand when the automatic sync would also move something that was held on purpose.

# Kiro CLI Protocol (`--kind kiro`)

Host-specific mechanics for coordinators and workers running under `--kind kiro` (`kiro-cli`). Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "kiro"`.

## 1. Coordinator Preflight (`~/.kiro/agents/` Sync)

To keep every Herdr task worktree `git status -sb` clean for [../cleanup.md](../cleanup.md) without writing untracked `.kiro/agents/` files into worktrees while preserving per-machine tool/MCP scoping, `multi-implement-lite` syncs namespaced profiles (`multi-implement-lite-coordinator.md` and `multi-implement-lite-worker.md` rendered from [../kiro-agents/multi-implement-lite-coordinator.md](../kiro-agents/multi-implement-lite-coordinator.md) and [../kiro-agents/multi-implement-lite-worker.md](../kiro-agents/multi-implement-lite-worker.md)) into `~/.kiro/agents/` via [../../scripts/sync_kiro_agents.py](../../scripts/sync_kiro_agents.py).

Before spawning any `--kind kiro` workers, the coordinator runs:

```bash
python3 <skill-dir>/scripts/sync_kiro_agents.py --check
```

Handle the exit code strictly:
- **Exit `0`**: All managed profiles are present, unedited, and synced to the host's current `kiro-cli` models.
- **Exit `1` (`missing` or `stale` profiles)**: Run `python3 <skill-dir>/scripts/sync_kiro_agents.py` once to install or refresh untouched managed profiles automatically. If that run fails, stop and ask the person (ending with `[WAITING-FOR-PERSON]`, or using your coordinator protocol's blocking ask tool if the coordinator is not `kiro`).
- **Exit `1` (`error:` — missing `kiro-cli` or unavailable Sonnet tier) or Exit `2` (hand-edited/unmanaged `multi-implement-lite-*.md` conflict, or unsafe symlink/non-directory/non-regular target)**: **Never** pass `--force` or `--allow-auto-fallback` silently. Report the exact error to the person and ask whether to pass explicit `--sonnet-model`, `--allow-auto-fallback`, or `--force` (ending with `[WAITING-FOR-PERSON]`, or using your coordinator protocol's blocking ask tool if the coordinator is not `kiro`).

To expose machine-local MCP servers (such as `@atlassian`) or extra non-wildcard tools to `multi-implement-lite-coordinator` and/or `multi-implement-lite-worker` without triggering hand-edit conflicts, configure `<out-dir>/../multi-implement-lite.json` (default `~/.kiro/multi-implement-lite.json`, or `--config <path>`):

```json
{
  "extra_tools": {
    "shared": [],
    "coordinator": ["@atlassian"],
    "worker": []
  }
}
```

Both `sync_kiro_agents.py --check` and normal sync read this file automatically and include the extras in the managed SHA-256 hash.

## 2. Startup & Model Flags

Resolve exact available Claude model slugs on the host using:

```bash
python3 <skill-dir>/scripts/sync_kiro_agents.py --print-models
```

This queries `kiro-cli chat --list-models --format json` and picks the highest semantic `claude-opus-*` and `claude-sonnet-*` slugs (preferring canonical non-dated slugs over 8-digit dated snapshots). Look up the role's tier in [../agent-effort.md](../agent-effort.md) (default Preset 2: Coordinator = Middle `<sonnet-id>`, Worker = Fast `<sonnet-id>`, both at `medium` effort; an opt-in Top worker passes `--model <opus-id>`) and pass `chat`, `--agent`, `--model`, and `--effort` after `--`:

```bash
# Coordinator (when launched via herdr agent start)
herdr agent start <name> --kind kiro --pane <pane-id> -- chat --agent multi-implement-lite-coordinator --model <model-id> --effort medium

# Worker
herdr agent start <name> --kind kiro --pane <pane-id> -- chat --agent multi-implement-lite-worker --model <model-id> --effort medium
```

## 3. Session Identity

- Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).
- Any Kiro session identifier in `agent_session.value` from `herdr agent list` / `herdr agent get` is internal to `kiro-cli`; never pass it as a `herdr agent` target.

## 4. Skill Invocation

- Invoke `/grill-me` directly when registered as a slash command, or activate/read each skill's `SKILL.md` (`grill-me`, `herdr`) via `disclose_context` / `read` (`read_file`) and execute its workflow inline.

## 5. Asking the Person (`[WAITING-FOR-PERSON]` Sentinel)

Because `kiro-cli` does not expose a blocking multiple-choice TUI dialog tool, Kiro turns that ask a question finish with `agent_status == idle` or `done` rather than `blocked`. Whenever a `kiro` coordinator or worker asks the person a question or requests decision confirmation (including every `grill-me` question/confirmation and any preflight prompt):

1. Ask **one** concrete question at a time in prose (list options with `(Recommended)` first when enumerable).
2. Place the literal sentinel `[WAITING-FOR-PERSON]` **on its own final line** at the very end of the message, then stop immediately with no trailing text.
3. Never emit `[WAITING-FOR-PERSON]` on non-question turns. Any peer checking `--source visible` ([../reporting-protocol.md](../reporting-protocol.md)) treats a latest turn ending in `[WAITING-FOR-PERSON]` as blocked on the person.

## 6. Stopping a Finished Worker

`herdr agent stop` does not exist, and this host's exit behaviour is not verified. Stop a `--kind kiro` worker only on your own initiative (never one with an open question for the person) as follows:

1. Run the readiness check ([../reporting-protocol.md](../reporting-protocol.md)), then `herdr agent prompt <name> "<the CLI's own exit command>"`.
2. Read the pane: `herdr pane read <pane-id> --source visible`.
3. Done once the visible tail shows the shell prompt and the pane's `herdr agent list` entry is `unknown` rather than `idle`. If the pane shows a menu or any other screen, do not press keys: tell the person which pane needs an answer.

**Split worker (refine → implement).** For a task recorded as split ([../agent-effort.md](../agent-effort.md)), once its `[DONE-READ <task>]` confirms the decisions are written back and the overlap check passes, stop the refine worker as above, then start the implement worker in the same pane and worktree (under a new agent name if the old one is still listed) with the usual startup command but `--model <implement-model>` (the worker profile's tier unchanged) and send it the standard first prompt plus a complete `[GO <task>]` ([../worker-prompts.md](../worker-prompts.md)). Do not switch models in place.

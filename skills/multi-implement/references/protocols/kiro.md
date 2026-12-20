# Kiro CLI Protocol (`--kind kiro`)

Host-specific mechanics for coordinators and workers running under `--kind kiro` (`kiro-cli`). Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "kiro"`.

## 1. Coordinator Preflight (`~/.kiro/agents/` Sync)

`kiro-cli` enforces sub-agent tool restrictions (`tools: ["read"]` for read-only reviewers and `subagent` for orchestrators) through static custom agent profiles. To keep every Herdr task worktree `git status -sb` clean for [../cleanup.md](../cleanup.md) without writing untracked `.kiro/agents/` files into worktrees, `multi-implement` syncs namespaced profiles (`multi-implement-coordinator.md`, `multi-implement-worker.md`, `diff-review-<lens>.md`, and `plan-review-<lens>.md` wrappers rendered from [../kiro-agents/multi-implement-coordinator.md](../kiro-agents/multi-implement-coordinator.md), [../kiro-agents/multi-implement-worker.md](../kiro-agents/multi-implement-worker.md), [../kiro-agents/diff-review-lens.md](../kiro-agents/diff-review-lens.md), and [../kiro-agents/plan-review-lens.md](../kiro-agents/plan-review-lens.md)) into `~/.kiro/agents/` via [../../scripts/sync_kiro_agents.py](../../scripts/sync_kiro_agents.py).

Before spawning any `--kind kiro` workers (or running pre-run `plan-review` via `subagent`), the coordinator runs:

```bash
python3 <skill-dir>/scripts/sync_kiro_agents.py --check
```

Handle the exit code strictly:
- **Exit `0`**: All managed profiles are present, unedited, and synced to the host's current `kiro-cli` models and companion `diff-review` / `plan-review` lenses.
- **Exit `1` (`missing` or `stale` profiles)**: Run `python3 <skill-dir>/scripts/sync_kiro_agents.py` once to install or refresh untouched managed profiles automatically. If that run fails, stop and ask the person (ending with `[WAITING-FOR-PERSON]`, or using your coordinator protocol's blocking ask tool if the coordinator is not `kiro`).
- **Exit `1` (`error:` — missing `kiro-cli`, unavailable Opus/Sonnet tier, or missing companion `diff-review` / `plan-review` skill) or Exit `2` (hand-edited/unmanaged `multi-implement-*.md`, `diff-review-*.md`, or `plan-review-*.md` conflict, or unsafe symlink/non-directory/non-regular target)**: **Never** pass `--force` or `--allow-auto-fallback` silently. Report the exact error to the person and ask whether to pass explicit `--opus-model` / `--sonnet-model`, `--allow-auto-fallback`, or `--force` (ending with `[WAITING-FOR-PERSON]`, or using your coordinator protocol's blocking ask tool if the coordinator is not `kiro`).

To expose machine-local MCP servers (such as `@atlassian`) or extra non-wildcard tools to `multi-implement-coordinator` and/or `multi-implement-worker` — or per-task MCP profiles under `mcps.<name>` rendered as `multi-implement-worker-<name>.md` — without triggering hand-edit conflicts, configure `<out-dir>/../multi-implement.json` (default `~/.kiro/multi-implement.json`, or `--config <path>`):

```json
{
  "extra_tools": {
    "shared": [],
    "coordinator": ["@atlassian"],
    "worker": []
  },
  "mcps": {
    "figma": {
      "extra_tools": ["@figma"],
      "allowed_tools": ["@figma/get_file"],
      "mcp_servers": {
        "figma": {"command": "npx", "args": ["-y", "@figma/mcp"]}
      },
      "include_mcp_json": true
    }
  }
}
```

Both `sync_kiro_agents.py --check` and normal sync read this file automatically and include the extras and `mcps.<name>` profiles in the managed SHA-256 hash; base `multi-implement-worker.md`, `multi-implement-coordinator.md`, and read-only `diff-review-*` / `plan-review-*` profiles never receive `mcps.<name>` entries.

## 2. Startup & Model Flags

Resolve exact available Claude model slugs on the host using:

```bash
python3 <skill-dir>/scripts/sync_kiro_agents.py --print-models
```

This queries `kiro-cli chat --list-models --format json` and picks the highest semantic `claude-opus-*` and `claude-sonnet-*` slugs (preferring canonical non-dated slugs over 8-digit dated snapshots). Look up the role's tier in [../agent-effort.md](../agent-effort.md) (default Preset 2: Coordinator = Middle `<sonnet-id>`, Worker = Fast `<sonnet-id>`, both at `medium` effort; an opt-in Top worker passes `--model <opus-id>`) and pass `chat`, `--agent`, `--model`, and `--effort` after `--`:

```bash
# Coordinator (when launched via herdr agent start)
herdr agent start <name> --kind kiro --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_kiro_agents.py --print-start-args coordinator) --model <model-id> --effort medium

# Worker (or with per-task MCPs from dependency-graph.md: --mcp <name>...)
herdr agent start <name> --kind kiro --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_kiro_agents.py --print-start-args worker) --model <model-id> --effort medium
herdr agent start <name> --kind kiro --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_kiro_agents.py --print-start-args worker --mcp figma) --model <model-id> --effort medium
```

`--print-start-args <role>` verifies the managed profiles are synced and prints `chat --agent multi-implement-<profile>` on one line (combining multiple `--mcp` flags into `multi-implement-worker+<sorted-names>`, auto-writing that profile if needed, and failing loud if two selected MCPs define conflicting `mcp_servers` for the same server key). Use the command substitution directly, never through an unquoted variable (zsh does not word-split `$var`).

**Running-worker MCP recovery.** Once a Kiro worker has started under a profile, it cannot lift its profile restriction or enable a new MCP server from inside its pane. If an MCP was missed at spawn time, stop the worker ([Stopping a Finished Worker](#7-stopping-a-finished-worker)) and restart it with the task's `--mcp <name>...` flags — passing `--resume` if `kiro-cli` supports resuming the session in that worktree, or starting fresh and re-sending the context/brief:

```bash
herdr agent start <name> --kind kiro --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_kiro_agents.py --print-start-args worker --mcp <name>...) --model <model-id> --effort medium --resume
```

## 3. Session Identity

- Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).
- Any Kiro session identifier in `agent_session.value` from `herdr agent list` / `herdr agent get` and internal `invoke_sub_agent` calls are internal to `kiro-cli`; never pass them as `herdr agent` targets.

## 4. Skill Invocation

- Invoke `/grill-me`, `/diff-review`, and `/plan-review` directly when registered as slash commands, or activate/read each skill's `SKILL.md` (`grill-me`, `diff-review`, `plan-review`, `herdr`) via `disclose_context` / `read` (`read_file`) and execute its workflow inline.

## 5. Asking the Person (`[WAITING-FOR-PERSON]` Sentinel)

Because `kiro-cli` does not expose a blocking multiple-choice TUI dialog tool, Kiro turns that ask a question finish with `agent_status == idle` or `done` rather than `blocked`. Whenever a `kiro` coordinator or worker asks the person a question or requests decision confirmation (including every `grill-me` question/confirmation and any preflight prompt):

1. Ask **one** concrete question at a time in prose (list options with `(Recommended)` first when enumerable).
2. Place the literal sentinel `[WAITING-FOR-PERSON]` **on its own final line** at the very end of the message, then stop immediately with no trailing text.
3. Never emit `[WAITING-FOR-PERSON]` on non-question turns. Any peer checking `--source visible` ([../reporting-protocol.md](../reporting-protocol.md)) treats a latest turn ending in `[WAITING-FOR-PERSON]` as blocked on the person.

## 6. Read-Only Review Dispatch (`diff-review` & `plan-review`)

Follow [../review.md](../review.md) and the installed `diff-review` ([diff-review/SKILL.md](../../../diff-review/SKILL.md)) or `plan-review` ([plan-review/SKILL.md](../../../plan-review/SKILL.md)) skill:

1. **Ignore managed wrappers during Open Discovery**: When scanning `.kiro/agents/` and `~/.kiro/agents/` under `diff-review` §3 or `plan-review` §3, ignore `multi-implement-coordinator.md`, `multi-implement-worker.md`, managed `diff-review-<lens>.md` and `plan-review-<lens>.md` profiles, and any legacy `herdr-*.md` or `review-<lens>.md` profiles (marked with `<!-- multi-implement-managed: ... -->` or `"not an external specialist override"` per [../review.md](../review.md)).
2. **Write `/tmp` artifacts first**: Synced `diff-review-<lens>.md` and `plan-review-<lens>.md` profiles enforce read-only execution structurally via pure `tools: ["read"]` (omitting `write` / `fs_write` / `fs_append` / `str_replace` / `delete_file`, `shell`, and `subagent`, with `fs_read` pre-allowed on `/tmp/**`). Because reviewers have no `shell` tool, write `/tmp/skills/<repo>-<effort>/<task>/diff-r<n>.diff`, `/tmp/skills/<repo>-<effort>/<task>/files-r<n>.txt`, and (on Round N+1) `/tmp/skills/<repo>-<effort>/<task>/delta-r<n>.diff` before each `diff-review` round — or `/tmp/skills/<repo>-<effort>/coordinator/plan-r<n>.md` and (on Round N+1) `/tmp/skills/<repo>-<effort>/coordinator/plan-delta-r<n>.txt` before each `plan-review` round — per [../review.md](../review.md). Never write `.kiro/agents/` files into the worktree.
3. **One fresh `subagent` (`invoke_sub_agent`) call per active lens per round**: Invoke Kiro's native `subagent` (`invoke_sub_agent`) tool in parallel targeting the synced `diff-review-<lens>` (worker diff review) or `plan-review-<lens>` (coordinator pre-run plan review) custom agent — or a discovered read-only external `.kiro/agents/<specialist>` profile — passing the canonical reviewer brief from [../review.md](../review.md). Never combine multiple lenses into one sub-agent, and never reuse a sub-agent across rounds.
   - **Two-tier frontmatter model mapping** (synced into `~/.kiro/agents/{diff-review,plan-review}-<lens>.md` by `sync_kiro_agents.py`, inheriting session effort):
     - `flagship` → `<opus-id>` (`diff-review`: `code-quality`, `docs-quality`, `security`, `data`; `plan-review`: `plan-quality`, `feasibility`, `risk`)
     - `fast/balanced` → `<sonnet-id>` (`diff-review`: `testing`, `performance`, `devops`, `observability`, `frontend`, `seo`, `product-owner`, `product-manager`, `api-docs`; `plan-review`: `slicing-and-dependencies`, `product-alignment`)
4. **Fail loud without `subagent` or a read-only profile**: If Kiro's native `subagent` tool is unavailable, a synced `diff-review-<lens>` / `plan-review-<lens>` profile is missing, or Open Discovery finds an external specialist lacking a read-only Kiro profile (`tools: ["read"]`), never spawn temporary Herdr review tabs or CLI reviewer panes, and never self-review or fold lenses into one pass; never run a writable agent and never silently skip the specialist. Stop and follow the fail-loud rule in [../review.md](../review.md): a worker sends `[BLOCKED <task>]` naming the missing tool, profile, or specialist; a coordinator running `plan-review` asks the person, ending the turn with `[WAITING-FOR-PERSON]` (§5).

## 7. Stopping a Finished Worker

`herdr agent stop` does not exist, and this host's exit behaviour is not verified. Stop a `--kind kiro` worker only on your own initiative (never one with an open question for the person) as follows:

1. Run the readiness check ([../reporting-protocol.md](../reporting-protocol.md)), then `herdr agent prompt <name> "<the CLI's own exit command>"`.
2. Read the pane: `herdr pane read <pane-id> --source visible`.
3. Done once the visible tail shows the shell prompt and the pane's `herdr agent list` entry is `unknown` rather than `idle`. If the pane shows a menu or any other screen, do not press keys: tell the person which pane needs an answer.

**Split worker (refine → implement).** For a task recorded as split ([../agent-effort.md](../agent-effort.md)), once its `[DONE-READ <task>]` confirms the decisions are written back and the overlap check passes, stop the refine worker as above, then start the implement worker in the same pane and worktree (under a new agent name if the old one is still listed) with the usual startup command but `--model <implement-model>` (the worker profile's tier unchanged) and send it the standard first prompt plus a complete `[GO <task>]` ([../worker-prompts.md](../worker-prompts.md)). Do not switch models in place.

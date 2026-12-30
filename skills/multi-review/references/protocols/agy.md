# Antigravity Protocol (`--kind agy`)

Host-specific mechanics for coordinators and workers running under `--kind agy` (Antigravity CLI). Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "agy"`.

## 1. Preflight, Startup & Model Flags

Coordinators and workers run as scoped Antigravity agent profiles so each turn carries only the role's tools. [../../scripts/sync_agy_agents.py](../../scripts/sync_agy_agents.py) renders them (`multi-review-coordinator`, `multi-review-worker`, and one read-only `multi-review-diff-review-<lens>` wrapper per lens, from [../agy-agents/coordinator.md](../agy-agents/coordinator.md), [../agy-agents/worker.md](../agy-agents/worker.md), [../agy-agents/diff-review-lens.md](../agy-agents/diff-review-lens.md)) as a user-level plugin named `multi-review` in `~/.gemini/config/plugins/multi-review/`. Nothing is written to `.agents/` inside a worktree, so every task worktree stays `git status -sb` clean for [../cleanup.md](../cleanup.md). Plugin agents are selected by bare name, hence the `multi-review-` prefix.

| Profile | `tools` allowlist |
|---------|-------------------|
| `multi-review-coordinator` | `read_file`, `write_file`, `run_command`, `ask_question` (no `edit_file`) |
| `multi-review-worker` | `read_file`, `run_command`, `ask_question`, `invoke_subagent`, `manage_subagents`, `send_message` (no `write_file` / `edit_file`) |
| `multi-review-diff-review-<lens>` | `read_file` (read-only; tier model pinned: `flagship` → `pro`, `fast/balanced` → `flash`) |

Antigravity always adds `manage_task` (and `send_message` on sub-agents). A scoped session also loses the built-in sub-agents and built-in skills; user-installed skills stay available.

**Verified limits (agy 1.5.22).** Antigravity has no session-only agent directory, so the plugin is visible to every `agy` session on the machine while enabled; the person may run `agy plugin disable multi-review` between runs, and agents never toggle it. Per-agent MCP scoping is unverified: every profile sets the documented `inheritMcp: false`, and the only MCP server a profile lists is `ai-memory` (below); there is no other MCP opt-in. `agy` hides its flags from `ps`, so no process-level self-check exists.

**Coordinator self-check (fail loud).** A `--kind agy` coordinator first confirms its system prompt names it the managed `multi-review-coordinator` profile. If it does not, stop: do not triage, spawn, or prompt anything. Run the preflight below, then ask the person via `ask_question` to relaunch the coordinator with the launch entry point (a session cannot re-scope itself):

```bash
python3 <skill-dir>/scripts/launch.py --host agy [--preset N]
```

[../../scripts/launch.py](../../scripts/launch.py) requires `HERDR_ENV=1`, syncs the profiles (installing `missing` and refreshing `stale` files, stopping on hand edits, never `--force`), takes model from the coordinator column of [../agent-effort.md](../agent-effort.md) (`--preset 1`–`4`, default 2; `--model` win), and runs `agy` with any extra arguments. It runs the binary directly, so to keep a shell function or alias around `agy`, let it print the arguments instead and stop on failure: `args=$(python3 <skill-dir>/scripts/launch.py --host agy --print-args) || return; agy ${=args}` (zsh). It first runs `agy models` and starts nothing when the model is not listed, or when that command fails or lists nothing.

**Preflight.** Before spawning any `--kind agy` workers, the coordinator runs:

```bash
python3 <skill-dir>/scripts/sync_agy_agents.py --check
```

Handle the exit code strictly:
- **Exit `0`**: All managed files are present, unedited, current, and the plugin is enabled.
- **Exit `1` (`missing` or `stale` files)**: Run `python3 <skill-dir>/scripts/sync_agy_agents.py` once to install or refresh untouched managed files automatically. If that run fails, stop and ask the person via `ask_question`.
- **Exit `1` (`error:` — plugin disabled by the person, invalid machine-local config, or missing companion `diff-review` skill) or Exit `2` (hand-edited/unmanaged file, or unsafe symlink/non-directory/non-regular target)**: **Never** pass `--force` or run `agy plugin enable` silently. Report the exact error to the person and ask via `ask_question` how to proceed.

**Startup.** Look up `<model-id>` for the role in [../agent-effort.md](../agent-effort.md) (the role profiles pin no model). Antigravity's `agy models` catalog encodes effort inside `<model-id>` (for example `gemini-4-carbon-medium` for Top, `gemini-4-neon-medium` for Middle, and `gemini-helium-medium` for Fast — inspect live IDs with `agy models`), so pass the role's printed flag plus `--model` alone after `--`:

```bash
herdr agent start <name> --kind agy --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_agy_agents.py --print-start-args worker) --model <model-id>
```

`--print-start-args <role>` refuses an unsynced or disabled plugin and prints `--agent multi-review-<role>` on one line. Use the command substitution directly, never through an unquoted variable (zsh does not word-split `$var`).

`agy` also exposes an optional `--effort` flag (`low|medium|high|xhigh|max`); omit it for standard preset starts and use it only when explicitly overriding the effort suffix on a run.

**ai-memory by default.** Coordinator and worker profiles list the `ai-memory` server of `~/.gemini/config/mcp_config.json` by name only, so no definition is copied. `agy` may ask before each memory call, and a headless run denies it without an `mcp(ai-memory/<tool>)` allow rule; the sync never changes permissions. Review lenses do not get the server: pass them the relevant decisions in the prompt. `"ai_memory": false` in the host config turns this off; with no entry, the sync prints one warning and agents start without ai-memory.

**Machine-local opt-in.** To give a role extra built-in tools without hand-editing managed files, configure `~/.gemini/config/multi-review.json` (or `--config <path>`):

```json
{
  "extra_tools": {"shared": [], "coordinator": ["search_web"], "worker": []}
}
```

`extra_tools` are exact Antigravity tool names appended to the role's allowlist (no patterns or wildcards; Antigravity refuses to start an agent whose allowlist names an unknown tool). Read-only lens profiles never receive extras.

On first launch in a newly created worktree, Antigravity shows a blocking workspace trust prompt (`Do you trust the contents of this project?` for the worktree path, with `Yes, I trust this folder` / `No, exit`), so `herdr agent start` fails with `agent_not_ready`. Follow the guarded trust confirmation in [../topology.md](../topology.md); never re-run `herdr agent start` and never press a key outside that procedure.

## 2. Session Identity

- Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).
- `agent_session.value` and `invoke_subagent` `conversationId` handles are internal to Antigravity; never pass them to `herdr agent`.

## 3. Skill Invocation

- Slash commands (`/diff-review`, etc.) cannot be executed directly by the agent in Antigravity. Always read `diff-review/SKILL.md` (`../../../diff-review/SKILL.md`) and `herdr/SKILL.md` with `read_file` and execute inline.

## 4. Asking the Person (`ask_question` Only)

- **Always** use Antigravity's blocking `ask_question` tool for every question and confirmation with the person in your pane (including queue confirmation and formal GitHub PR review submission confirmation). Put the recommended option first, prefixed with `(Recommended)` (do not number options or add an "Other" entry manually; the UI adds both).
- **Never ask the person a question in plain prose.** Do **not** emit `[WAITING-FOR-PERSON]` under `agy`.

## 5. Read-Only `diff-review` Dispatch

Follow [../worker-review.md](../worker-review.md) and `diff-review` ([diff-review/SKILL.md](../../../diff-review/SKILL.md)):

1. **Ignore managed profiles during Open Discovery**: Under `diff-review` §3, never treat the managed `multi-review-coordinator`, `multi-review-worker`, or `multi-review-diff-review-<lens>` plugin profiles (marked with `<!-- multi-review-managed: ... -->` and `"not an external specialist override"`) as external specialist overrides, and never scan `~/.gemini/config/plugins/multi-review/`.
2. **Write `/tmp` artifacts first**: The managed lens profiles are read-only by construction (`tools: [read_file]`; no shell, so no `git diff`). Write `/tmp/skills/<repo>-<effort>/pr-<N>/diff-r1.diff` and `/tmp/skills/<repo>-<effort>/pr-<N>/files-r1.txt` with shell redirection before dispatching. Never write `.agents/` files into the worktree.
3. **One fresh `invoke_subagent` per active lens in parallel**: Name the managed agent `multi-review-diff-review-<lens>` (or a discovered read-only external specialist). Never combine lenses. The lens's tier (`diff-review/SKILL.md` §2/§4) is pinned in each managed profile's frontmatter by `sync_agy_agents.py`; pass it explicitly as `invoke_subagent`'s `Model` only for an external specialist:
   - `flagship` → `model: pro`
   - `fast/balanced` → `model: flash`
4. **Reactive wakeup**: Stop calling tools after launching the sub-agents; Antigravity resumes automatically as each replies (do not poll).
5. **Fail loud without `invoke_subagent` or a read-only profile**: If `invoke_subagent` is unavailable or a managed `multi-review-diff-review-<lens>` profile is not loaded in the session, never fall back to a writable sub-agent, never spawn temporary Herdr review tabs or CLI reviewer panes, and never self-review or fold lenses into one pass. Stop and send `[BLOCKED <pr>]` naming the missing tool or profile ([../worker-review.md](../worker-review.md) §3).

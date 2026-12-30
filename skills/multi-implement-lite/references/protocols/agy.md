# Antigravity Protocol (`--kind agy`)

Host-specific mechanics for coordinators and workers running under `--kind agy` (Antigravity CLI). Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "agy"`.

## 1. Preflight, Startup & Model Flags

Coordinators and workers run as scoped Antigravity agent profiles so each turn carries only the role's tools. [../../scripts/sync_agy_agents.py](../../scripts/sync_agy_agents.py) renders them (`multi-implement-lite-coordinator`, `multi-implement-lite-worker`, and one `multi-implement-lite-worker-<mcp>` per `mcps` entry, from [../agy-agents/coordinator.md](../agy-agents/coordinator.md), [../agy-agents/worker.md](../agy-agents/worker.md)) as a user-level plugin named `multi-implement-lite` in `~/.gemini/config/plugins/multi-implement-lite/`. Nothing is written to `.agents/` inside a worktree, so every task worktree stays `git status -sb` clean for [../cleanup.md](../cleanup.md). Plugin agents are selected by bare name, hence the `multi-implement-lite-` prefix.

| Profile | `tools` allowlist |
|---------|-------------------|
| `multi-implement-lite-coordinator` | `read_file`, `write_file`, `run_command`, `ask_question` (no `edit_file`) |
| `multi-implement-lite-worker` | `read_file`, `write_file`, `edit_file`, `run_command`, `ask_question` |

Antigravity always adds `manage_task` (and `send_message` on sub-agents). A scoped session also loses the built-in sub-agents and built-in skills; user-installed skills stay available.

**Verified limits (agy 1.5.22).** Antigravity has no session-only agent directory, so the plugin is visible to every `agy` session on the machine while enabled; the person may run `agy plugin disable multi-implement-lite` between runs, and agents never toggle it. Every profile sets `inheritMcp: false`, so a worker reaches only the MCP servers its profile lists ([per-task MCP servers](#per-task-mcp-servers); inline `command` servers verified on agy 1.6.6, remote `url` servers not). `agy` hides its flags from `ps`, so no process-level self-check exists.

**Coordinator self-check (fail loud).** A `--kind agy` coordinator first confirms its system prompt names it the managed `multi-implement-lite-coordinator` profile. If it does not, stop: do not triage, spawn, or prompt anything. Run the preflight below, then ask the person via `ask_question` to relaunch the coordinator with the launch entry point (a session cannot re-scope itself):

```bash
python3 <skill-dir>/scripts/launch.py --host agy [--preset N]
```

[../../scripts/launch.py](../../scripts/launch.py) requires `HERDR_ENV=1`, syncs the profiles (installing `missing` and refreshing `stale` files, stopping on hand edits, never `--force`), takes model from the coordinator column of [../agent-effort.md](../agent-effort.md) (`--preset 1`–`5`, default 5; `--model` win), and runs `agy` with any extra arguments. It runs the binary directly, so to keep a shell function or alias around `agy`, let it print the arguments instead and stop on failure: `args=$(python3 <skill-dir>/scripts/launch.py --host agy --print-args) || return; agy ${=args}` (zsh). It first runs `agy models` and starts nothing when the model is not listed, or when that command fails or lists nothing.

**Preflight.** Before spawning any `--kind agy` workers, the coordinator runs:

```bash
python3 <skill-dir>/scripts/sync_agy_agents.py --check
```

Handle the exit code strictly:
- **Exit `0`**: All managed files are present, unedited, current, and the plugin is enabled.
- **Exit `1` (`missing` or `stale` files)**: Run `python3 <skill-dir>/scripts/sync_agy_agents.py` once to install or refresh untouched managed files automatically. If that run fails, stop and ask the person via `ask_question`.
- **Exit `1` (`error:` — plugin disabled by the person, invalid machine-local config) or Exit `2` (hand-edited/unmanaged file, or unsafe symlink/non-directory/non-regular target)**: **Never** pass `--force` or run `agy plugin enable` silently. Report the exact error to the person and ask via `ask_question` how to proceed.

**Startup.** Look up `<model-id>` for the role in [../agent-effort.md](../agent-effort.md) (the role profiles pin no model). Antigravity's `agy models` catalog encodes effort inside `<model-id>` (for example `gemini-4-carbon-medium` for Top, `gemini-4-neon-medium` for Middle, and `gemini-helium-medium` for Fast — inspect live IDs with `agy models`), so pass the role's printed flag plus `--model` alone after `--`:

```bash
herdr agent start <name> --kind agy --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_agy_agents.py --print-start-args worker) --model <model-id>
```

`--print-start-args <role>` refuses an unsynced or disabled plugin and prints `--agent multi-implement-lite-<role>` on one line (`--mcp` selects another worker profile, below). Use the command substitution directly, never through an unquoted variable (zsh does not word-split `$var`).

`agy` also exposes an optional `--effort` flag (`low|medium|high|xhigh|max`); omit it for standard preset starts and use it only when explicitly overriding the effort suffix on a run.

**ai-memory by default.** Coordinator and worker profiles (including `worker-<mcp>`) list the `ai-memory` server of `~/.gemini/config/mcp_config.json` by name only, so no definition is copied. `agy` may ask before each memory call, and a headless run denies it without an `mcp(ai-memory/<tool>)` allow rule; the sync never changes permissions. Review lenses and `bulk-reader` do not get the server: pass them the relevant decisions in the prompt. A selected `mcps` entry that defines `ai-memory` wins over the name reference. `"ai_memory": false` in the host config turns this off; with no entry, the sync prints one warning and agents start without ai-memory.

**Machine-local opt-in.** To give a role extra built-in tools without hand-editing managed files, configure `~/.gemini/config/multi-implement-lite.json` (or `--config <path>`):

```json
{
  "extra_tools": {"shared": [], "coordinator": ["search_web"], "worker": []},
  "mcps": {"figma": {"mcp_config": ["~/.gemini/config/mcp/figma.json"], "extra_tools": []}}
}
```

`extra_tools` are exact Antigravity tool names appended to the role's allowlist (no patterns or wildcards; Antigravity refuses to start an agent whose allowlist names an unknown tool).

### Per-task MCP servers

A `mcps` entry (name: lowercase letters, digits, `-`) is off until a task asks for it; only `mcp_config` and `extra_tools` are allowed keys. Each `mcp_config` file is `{"mcpServers": {"<server>": {...}}}` in Antigravity's server format. Unlike `claude`, a profile cannot reference the file, so the sync script **copies the definitions, secrets included,** into the profile and writes it readable by the owner only (mode `0600`). Never read, print, or commit those profiles. A profile gets all tools of each server it lists.

To give one worker the servers its task names, repeat `--mcp`:

```bash
herdr agent start <name> --kind agy --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_agy_agents.py --print-start-args worker --mcp <name>) --model <model-id>
```

A normal sync renders `multi-implement-lite-worker-<name>`; several `--mcp` flags select `multi-implement-lite-worker+<sorted-names>`, written at that moment. `--mcp` is for `worker` only, and an unknown name fails. `--check --mcp <name>...` checks a selection. Sync again after changing a definition; after removing an entry, delete the profiles reported `stale`, which still hold its definitions.

The worker asks the person before an MCP call unless the person's `agy` permissions allow `mcp(<server>/<tool>)`; headless runs deny it. Never change those permissions yourself.

**Running-worker MCP recovery.** A started worker cannot gain a new server. Record `agent_session.value` from `herdr agent get <name>`, stop the worker, and restart it with the `--mcp` flags plus `--conversation <conversation-id>`.

On first launch in a newly created worktree, Antigravity shows a blocking workspace trust prompt (`Do you trust the contents of this project?` for the worktree path, with `Yes, I trust this folder` / `No, exit`), so `herdr agent start` fails with `agent_not_ready`. `tools agents spawn` confirms it ([../topology.md](../topology.md)); on the manual steps follow [../manual.md](../manual.md#startup-failures). Never re-run `herdr agent start` and never press a key outside that procedure.

## 2. Session Identity

- Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).
- The host conversation ID appears in `agent_session.value` from `herdr agent list` / `herdr agent get` (matching `<appDataDir>/brain/<conversation-id>`). Sub-agent `conversationId` handles returned by `invoke_subagent` are internal to Antigravity and are never passed to `herdr agent`.

## 3. Skill Invocation

- Slash commands (`/grill-me`, etc.) are user-facing chat shortcuts in Antigravity — the agent cannot execute slash commands directly.
- Always load agent-invoked skills (`grill-me`, `herdr`) by reading their `SKILL.md` file directly with `read_file` and executing the workflow inline.

## 4. Asking the Person (`ask_question` Only)

- **Always** use Antigravity's blocking `ask_question` tool for every question and decision confirmation with the person in your pane. Put the recommended option first, prefixed with `(Recommended)` (do not number options or add an "Other" entry manually; the UI adds both).
- **Never ask the person a question in plain prose** (this overrides standalone `grill-me`'s open-ended prose fallback inside Herdr panes; see [../grilling.md](../grilling.md)). For open-ended questions, still call `ask_question` and rely on the UI's built-in free-text **Other** input so Herdr reliably transitions `agent_status` to `blocked` and rejects incoming `herdr agent prompt` calls while waiting on the person.
- Do **not** emit `[WAITING-FOR-PERSON]` under `agy` (reserved for non-blocking hosts in [kiro.md](kiro.md) and [fallback.md](fallback.md)).

## 5. Stopping a Finished Worker

`herdr agent stop` does not exist, and this host's exit behaviour is not verified. Stop a `--kind agy` worker only on your own initiative (never one with an open question for the person) as follows:

1. Run the readiness check ([../reporting-protocol.md](../reporting-protocol.md)), then `herdr agent prompt <name> "<the CLI's own exit command>"`.
2. Read the pane: `herdr pane read <pane-id> --source visible`.
3. Done once the visible tail shows the shell prompt and the pane's `herdr agent list` entry is `unknown` rather than `idle`. If the pane shows a menu or any other screen, do not press keys: tell the person which pane needs an answer.

**Split worker (refine → implement).** For a task recorded as split ([../agent-effort.md](../agent-effort.md)), once its `[DONE-READ <task>]` confirms the decisions are written back and the overlap check passes, stop the refine worker as above, then start the implement worker in the same pane and worktree (under a new agent name if the old one is still listed) with the usual startup command but `--model <implement-model>` from the run preset's worker column and send it the standard first prompt plus a complete `[GO <task>]` ([../worker-prompts.md](../worker-prompts.md)). Do not switch models in place.

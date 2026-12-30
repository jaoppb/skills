# Claude Code Protocol (`--kind claude`)

Host-specific mechanics for coordinators and workers running under `--kind claude`. Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "claude"`.

## 1. Preflight, Startup & Model Flags

Coordinators and workers run as scoped Claude Code agent profiles so each turn carries only the role's tools and no inherited MCP servers (except `ai-memory`, added back below). [../../scripts/sync_claude_agents.py](../../scripts/sync_claude_agents.py) renders them (`coordinator`, `worker`, one `worker-<mcp>` per `mcps` entry, and the `bulk-reader` sub-agent, from [../claude-agents/](../claude-agents/)) as a session-only plugin named `multi-implement-lite` in `~/.claude/multi-implement-lite/plugin/`. Nothing is written to `~/.claude/agents/` or into a worktree, so every task worktree stays `git status -sb` clean for [../cleanup.md](../cleanup.md) and no other Claude session sees the profiles.

| Profile | `tools` allowlist |
|---------|-------------------|
| `multi-implement-lite:coordinator` | `Read`, `Grep`, `Glob`, `Bash`, `Monitor`, `Write`, `Skill`, `AskUserQuestion`, `ToolSearch`, `Agent` limited to `bulk-reader` (no `Edit`) |
| `multi-implement-lite:worker` | `Read`, `Edit`, `Write`, `Bash`, `Monitor`, `Grep`, `Glob`, `Skill`, `AskUserQuestion`, `ToolSearch`, `Agent` limited to `bulk-reader` |
| `multi-implement-lite:bulk-reader` | `Read`, `Grep`, `Glob` (read-only sub-agent on Haiku) |

**Coordinator self-check (fail loud).** A `--kind claude` coordinator first confirms it is running as its managed profile:

```bash
ps -o args= -p $PPID | grep -- '--agent multi-implement-lite:coordinator'
```

If that prints nothing and your system prompt does not name you the managed `multi-implement-lite:coordinator` profile, stop: do not triage, spawn, or prompt anything. Run the preflight below, then ask the person via `AskUserQuestion` to relaunch the coordinator with the launch entry point (a session cannot re-scope itself):

```bash
python3 <skill-dir>/scripts/launch.py [--preset N]
```

[../../scripts/launch.py](../../scripts/launch.py) requires `HERDR_ENV=1`, syncs the profiles (installing `missing` and refreshing `stale` files, stopping on hand edits, never `--force`), takes model and `--effort` from the coordinator column of [../agent-effort.md](../agent-effort.md) (`--preset 1`–`5`, default 5; `--model` and `--effort` win), and runs `claude` with any extra arguments. It runs the binary directly, so to keep a shell function or alias around `claude`, let it print the arguments instead and stop on failure: `args=$(python3 <skill-dir>/scripts/launch.py --print-args) || return; claude ${=args}` (zsh).

**Preflight.** Before spawning any `--kind claude` workers, the coordinator runs:

```bash
python3 <skill-dir>/scripts/sync_claude_agents.py --check
```

Handle the exit code strictly:
- **Exit `0`**: All managed files are present, unedited, and current.
- **Exit `1` (`missing` or `stale` files)**: Run `python3 <skill-dir>/scripts/sync_claude_agents.py` once to install or refresh untouched managed files automatically. If that run fails, stop and ask the person via `AskUserQuestion`.
- **Exit `1` (`error:` — invalid machine-local config, missing opted-in MCP config file) or Exit `2` (hand-edited/unmanaged file, or unsafe symlink/non-directory/non-regular target)**: **Never** pass `--force` silently. Report the exact error to the person and ask via `AskUserQuestion` how to proceed.

**Startup.** Look up `<model-id>` and `<effort>` for the role in [../agent-effort.md](../agent-effort.md) (the profiles pin no model) and pass the role's printed flags plus both after `--`:

```bash
herdr agent start <name> --kind claude --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_claude_agents.py --print-start-args worker) --model <model-id> --effort <effort>
```

`--print-start-args <role>` refuses an unsynced plugin and prints `--plugin-dir <plugin-dir> --agent multi-implement-lite:<role> --strict-mcp-config --autocompact 150k` on one line (plus `--mcp-config <path>...` for an opted-in role; [per-task MCP servers](#per-task-mcp-servers) add more). Use the command substitution directly, never through an unquoted variable (zsh does not word-split `$var`).

**Context limits.** Everything in context is paid for again on every turn, so the managed plugin and start flags keep it small in both roles:

- **Compaction at 150k tokens** (`--autocompact`, which overrides the person's saved window for this session only). Keep state in files: [../coordinator-rules.md](../coordinator-rules.md#run-state-file) for the coordinator; the issue's decisions and [../dod-ledger.md](../dod-ledger.md) for a worker.
- **Whole-file `Read` calls over 350 lines are blocked** by a hook ([../../scripts/context_guard.py](../../scripts/context_guard.py)). Read a range with `offset` and `limit`, or ask the `bulk-reader`. Briefs, project rules, and skill files are exempt.
- **Output of a successful shell command over 12,000 characters is shortened** to its start and end by the same script, with the full text in the file it names. Failed commands are not touched. A pipe such as `<tests> | tail` hides the exit code: run final checks without one, or with `set -o pipefail`.
- **`bulk-reader`** (`Agent` with `multi-implement-lite:bulk-reader`) answers one specific question about large or many files with `path:line` bullets. Use it to understand unfamiliar code. Do not use it for debugging, design decisions, safety-critical code, or lines you are about to edit: read those yourself, and check any fact a decision rests on.

**ai-memory by default.** Coordinator and worker profiles (including `worker-<mcp>`) get the person's user-scope `ai-memory` server (`mcpServers.ai-memory` in `~/.claude.json`) with all its tools (`mcp__ai-memory__*`). The sync copies that entry to `plugin/mcp/ai-memory.json`, readable by the owner only, and the startup flags pass it with `--mcp-config`. Review lenses and `bulk-reader` do not get it: pass them the relevant decisions in the prompt. An `ai-memory` server already listed in a role's `mcp_config` or a selected `mcps` entry wins over the detected one. `"ai_memory": false` in the host config turns this off; with no entry to copy, the sync prints one warning and agents start without ai-memory.

**Machine-local opt-in.** `--strict-mcp-config` drops every MCP server the person has configured. To give a role extra tools or MCP servers without hand-editing managed files, configure `~/.claude/multi-implement-lite.json` (or `--config <path>`):

```json
{
  "extra_tools": {"shared": [], "coordinator": ["mcp__tracker__get_issue"], "worker": []},
  "mcp_config": {"shared": [], "coordinator": ["~/.claude/mcp/tracker.json"], "worker": []},
  "mcps": {
    "figma": {
      "mcp_config": ["~/.claude/mcp/figma.json"],
      "extra_tools": ["mcp__figma__*"],
      "plugin_dir": ["~/.claude/plugins/cache/claude-plugins-official/figma/*"]
    }
  }
}
```

`extra_tools` are tool names appended to the role's allowlist (built-ins such as `WebSearch`, exact `mcp__<server>__<tool>`, or server-level wildcards `mcp__<server>__*`; bare `*` and other patterns are rejected). `mcp_config` are paths to MCP JSON files the person maintains; the script only checks that they exist and passes them through as `--mcp-config`, never reading or copying server definitions.

### Per-task MCP servers

A `mcps` entry (name: lowercase letters, digits, `-`) is off until a task asks for it; only `mcp_config`, `extra_tools`, and `plugin_dir` are allowed keys. `plugin_dir` are companion plugin directories (a `*` version glob resolves to the newest match, and fails if none matches) passed as extra `--plugin-dir` flags. A normal sync renders one `worker-<name>` profile per entry, with the worker's tools plus the entry's `extra_tools`; context limits and `bulk-reader` stay the same.

To give one worker the servers its task names, repeat `--mcp`:

```bash
herdr agent start <name> --kind claude --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_claude_agents.py --print-start-args worker --mcp <name>) --model <model-id> --effort <effort>
```

Several `--mcp` flags select `worker+<sorted-names>`, written at that moment (a hand-edited one is refused). `--mcp` is for `worker` only, and an unknown name fails. `--check --mcp <name>...` checks a selection; for a combination it reports `missing` until first use.

**Running-worker MCP recovery.** A started worker cannot gain a new MCP server or tool from inside its pane:
- If the server is **already in** the worker's profile (for example an expired OAuth sign-in), ask the person to run `/mcp` in the worker's pane and sign in again; no restart is needed.
- Otherwise record the worker's session UUID (`agent_session.value` from `herdr agent get <name>`), stop the worker, and restart it with `-- $(python3 <skill-dir>/scripts/sync_claude_agents.py --print-start-args worker --mcp <name>...) --model <model-id> --effort <effort> --resume <session-uuid>`.

On first launch in a newly created worktree, Claude Code shows a blocking workspace trust prompt (for the worktree path, with `Yes, I trust this folder` / `No, exit`), so `herdr agent start` fails with `agent_not_ready`. `tools agents spawn` confirms it ([../topology.md](../topology.md)); on the manual steps follow [../manual.md](../manual.md#startup-failures). Never re-run `herdr agent start` and never press a key outside that procedure.

When `herdr agent start` fails with `agent_pane_busy` because the pane's shell is still loading its environment (for example after `direnv allow` or `nix print-dev-env`), use the `Monitor` tool with an `until` loop rather than a foreground `Bash` `sleep` loop to wait for the shell prompt to return before retrying `herdr agent start`.

## 2. Session Identity

- Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).
- Claude's native session UUID is exposed in `agent_session.value` from `herdr agent list` / `herdr agent get`. Record it only when inspecting or resuming a Claude session directly; never pass a UUID as a `herdr agent` target.

## 3. Skill Invocation

- Invoke `/grill-me` directly when registered as a slash command in the session.
- If a skill is not registered as a slash command, read its `SKILL.md` directly (`grill-me`, `herdr`) and follow its workflow inline.

## 4. Asking the Person (`AskUserQuestion` Only)

- **Always** use Claude's blocking `AskUserQuestion` tool for every question and decision confirmation with the person in your pane (place the recommended option first, prefixed with `(Recommended)`).
- **Never ask the person a question in plain prose** (this overrides standalone `grill-me`'s open-ended prose fallback inside Herdr panes; see [../grilling.md](../grilling.md)). For open-ended questions, still call `AskUserQuestion` with concrete framing options and rely on the UI's built-in free-text **Other** input so Herdr reliably transitions `agent_status` to `blocked` and rejects incoming `herdr agent prompt` calls while the dialog is open.
- Do **not** emit `[WAITING-FOR-PERSON]` under `claude` (reserved for non-blocking hosts in [kiro.md](kiro.md) and [fallback.md](fallback.md)).

## 5. Stopping a Finished Worker

`herdr agent stop` does not exist; stop a `--kind claude` worker only on your own initiative (never one with an open question for the person) as follows:

1. Run the readiness check ([../reporting-protocol.md](../reporting-protocol.md)), then `herdr agent prompt <name> "/exit"`.
2. The launcher menu appears several seconds after `/exit` (the session's memory events save first), so an immediate read misses it: run `herdr pane wait-output <pane-id> --regex 'Select \[q\]:|<shell prompt>' --timeout 30000`, then read the pane with `herdr pane read <pane-id> --source visible`. If it shows the launcher menu (`Select [q]:`), confirm with `herdr pane send-keys <pane-id> q enter`. This is safe because you just exited that agent yourself, so the menu is yours and not a question for the person. Press nothing for any other screen.
3. Done once the visible tail shows the shell prompt and the pane's `herdr agent list` entry is `unknown` rather than `idle` (the old name may stay listed). If the pane is not back at a prompt, tell the person instead of pressing more keys.

**Split worker (refine → implement).** For a task recorded as split ([../agent-effort.md](../agent-effort.md)), once its `[DONE-READ <task>]` confirms the decisions are written back and the overlap check passes, stop the refine worker as above, then start the implement worker in the same pane and worktree (under a new agent name if the old one is still listed) with the usual startup command but `--model <implement-model>` from the run preset's worker column and send it the standard first prompt plus a complete `[GO <task>]` ([../worker-prompts.md](../worker-prompts.md)). Do not switch models in place.

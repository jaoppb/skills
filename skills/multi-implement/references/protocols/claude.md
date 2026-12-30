# Claude Code Protocol (`--kind claude`)

Host-specific mechanics for coordinators and workers running under `--kind claude`. Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "claude"`.

## 1. Preflight, Startup & Model Flags

Coordinators and workers run as scoped Claude Code agent profiles so each turn carries only the role's tools and no inherited MCP servers (except `ai-memory`, added back below). [../../scripts/sync_claude_agents.py](../../scripts/sync_claude_agents.py) renders them (`coordinator`, `worker`, and one read-only `diff-review-<lens>` / `plan-review-<lens>` wrapper per lens, from [../claude-agents/coordinator.md](../claude-agents/coordinator.md), [../claude-agents/worker.md](../claude-agents/worker.md), [../claude-agents/diff-review-lens.md](../claude-agents/diff-review-lens.md), [../claude-agents/plan-review-lens.md](../claude-agents/plan-review-lens.md)) as a session-only plugin named `multi-implement` in `~/.claude/multi-implement/plugin/`. Nothing is written to `~/.claude/agents/` or into a worktree, so every task worktree stays `git status -sb` clean for [../cleanup.md](../cleanup.md) and no other Claude session sees the profiles.

| Profile | `tools` allowlist |
|---------|-------------------|
| `multi-implement:coordinator` | `Read`, `Grep`, `Glob`, `Bash`, `Monitor`, `Write`, `Skill`, `AskUserQuestion`, `ToolSearch`, `Agent` (no `Edit`) |
| `multi-implement:worker` | `Read`, `Edit`, `Write`, `Bash`, `Monitor`, `Grep`, `Glob`, `Skill`, `AskUserQuestion`, `ToolSearch`, `Agent` |
| `multi-implement:diff-review-<lens>` | `Read`, `Grep`, `Glob` (read-only; tier model pinned: `flagship` → `opus`, `fast/balanced` → `sonnet`) |
| `multi-implement:plan-review-<lens>` | `Read`, `Grep`, `Glob` (read-only; tier model pinned: `flagship` → `opus`, `fast/balanced` → `sonnet`) |

**Coordinator self-check (fail loud).** A `--kind claude` coordinator first confirms it is running as its managed profile:

```bash
ps -o args= -p $PPID | grep -- '--agent multi-implement:coordinator'
```

If that prints nothing and your system prompt does not name you the managed `multi-implement:coordinator` profile, stop: do not triage, spawn, or prompt anything. Run the preflight below, then ask the person via `AskUserQuestion` to relaunch the coordinator with the launch entry point (a session cannot re-scope itself):

```bash
python3 <skill-dir>/scripts/launch.py [--preset N]
```

[../../scripts/launch.py](../../scripts/launch.py) requires `HERDR_ENV=1`, syncs the profiles (installing `missing` and refreshing `stale` files, stopping on hand edits, never `--force`), takes model and `--effort` from the coordinator column of [../agent-effort.md](../agent-effort.md) (`--preset 1`–`4`, default 2; `--model` and `--effort` win), and runs `claude` with any extra arguments. It runs the binary directly, so to keep a shell function or alias around `claude`, let it print the arguments instead and stop on failure: `args=$(python3 <skill-dir>/scripts/launch.py --print-args) || return; claude ${=args}` (zsh).

**Preflight.** Before spawning any `--kind claude` workers (or running pre-run `plan-review`), the coordinator runs:

```bash
python3 <skill-dir>/scripts/sync_claude_agents.py --check
```

Handle the exit code strictly:
- **Exit `0`**: All managed files are present, unedited, and current.
- **Exit `1` (`missing` or `stale` files)**: Run `python3 <skill-dir>/scripts/sync_claude_agents.py` once to install or refresh untouched managed files automatically. If that run fails, stop and ask the person via `AskUserQuestion`.
- **Exit `1` (`error:` — invalid machine-local config, missing opted-in MCP config file, or missing companion `diff-review` / `plan-review` skill) or Exit `2` (hand-edited/unmanaged file, or unsafe symlink/non-directory/non-regular target)**: **Never** pass `--force` silently. Report the exact error to the person and ask via `AskUserQuestion` how to proceed.

**Startup.** Look up `<model-id>` and `<effort>` for the role in [../agent-effort.md](../agent-effort.md) (the profiles pin no model) and pass the role's printed flags plus both after `--`:

```bash
herdr agent start <name> --kind claude --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_claude_agents.py --print-start-args worker) --model <model-id> --effort <effort>
```

`--print-start-args <role>` refuses an unsynced plugin and prints `--plugin-dir <plugin-dir> --agent multi-implement:<role> --strict-mcp-config` on one line (plus `--mcp-config <path>...` for an opted-in role). For `worker`, pass `--mcp <name>...` (for any task with `mcp: [...]` in the dependency graph) to select `multi-implement:worker-<name>` (or auto-write `multi-implement:worker+<sorted-names>` when combining multiple MCPs; validated by `--check --mcp <name>...`) and append that entry's `--mcp-config` and companion `--plugin-dir` flags for this spawn only. Use the command substitution directly, never through an unquoted variable (zsh does not word-split `$var`).

**ai-memory by default.** Coordinator and worker profiles (including `worker-<mcp>`) get the person's user-scope `ai-memory` server (`mcpServers.ai-memory` in `~/.claude.json`) with all its tools (`mcp__ai-memory__*`). The sync copies that entry to `plugin/mcp/ai-memory.json`, readable by the owner only, and the startup flags pass it with `--mcp-config`. Review lenses do not get it: pass them the relevant decisions in the prompt. An `ai-memory` server already listed in a role's `mcp_config` or a selected `mcps` entry wins over the detected one. `"ai_memory": false` in the host config turns this off; with no entry to copy, the sync prints one warning and agents start without ai-memory.

**Machine-local opt-in.** `--strict-mcp-config` drops every MCP server the person has configured. To give a role or per-task MCP profile extra tools, MCP servers, or companion plugins without hand-editing managed files, configure `~/.claude/multi-implement.json` (or `--config <path>`):

```json
{
  "extra_tools": {"shared": [], "coordinator": ["mcp__tracker__get_issue"], "worker": []},
  "mcp_config": {"shared": [], "coordinator": ["~/.claude/mcp/tracker.json"], "worker": []},
  "mcps": {
    "figma": {
      "mcp_config": ["~/.claude/multi-implement/figma.mcp.json"],
      "extra_tools": ["mcp__figma__*"],
      "plugin_dir": ["~/.claude/plugins/cache/claude-plugins-official/figma/*"]
    }
  }
}
```

`extra_tools` are tool names appended to the profile's allowlist (built-ins such as `WebSearch`, exact `mcp__<server>__<tool>`, or server-level wildcards `mcp__<server>__*`; bare `*` and arbitrary globs are rejected). `mcp_config` are paths to MCP JSON files the person maintains; the script only checks that they exist and passes them through as `--mcp-config`, never reading or copying server definitions. `plugin_dir` are companion plugin directories (supporting a `*` version glob resolved to the newest matching directory, failing loud if none match) emitted as extra `--plugin-dir` flags. Read-only lens profiles never receive extras.

**Running-worker MCP recovery.** Once a worker has started with `--strict-mcp-config`, a new MCP server or tool allowlist **cannot** be enabled from inside its pane:
- If the server is **already configured** in the worker's profile (for example an expired OAuth sign-in), ask the person to run `/mcp` in the worker's pane and sign in again; the tools connect in the running session with no restart.
- If the server or tool allowlist was **not configured** at spawn time, record the worker's Claude session UUID (`agent_session.value` from `herdr agent get <name>`), stop the worker, and restart it with `-- $(python3 <skill-dir>/scripts/sync_claude_agents.py --print-start-args worker --mcp <name>...) --model <model-id> --effort <effort> --resume <session-uuid>`.

On first launch in a newly created worktree, Claude Code shows a blocking workspace trust prompt (for the worktree path, with `Yes, I trust this folder` / `No, exit`), so `herdr agent start` fails with `agent_not_ready`. `tools agents spawn` confirms it ([../topology.md](../topology.md)); on the manual steps follow [../manual.md](../manual.md#startup-failures). Never re-run `herdr agent start` and never press a key outside that procedure.

When `herdr agent start` fails with `agent_pane_busy` because the pane's shell is still loading its environment (for example after `direnv allow` or `nix print-dev-env`), use the `Monitor` tool with an `until` loop rather than a foreground `Bash` `sleep` loop to wait for the shell prompt to return before retrying `herdr agent start`.

## 2. Session Identity

- Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).
- Claude's native session UUID is exposed in `agent_session.value` from `herdr agent list` / `herdr agent get`. Record it only when inspecting or resuming a Claude session directly; never pass a UUID as a `herdr agent` target.

## 3. Skill Invocation

- Invoke `/grill-me`, `/diff-review`, and `/plan-review` directly when registered as slash commands in the session.
- If a skill is not registered as a slash command, read its `SKILL.md` directly (`grill-me`, `diff-review`, `plan-review`, `herdr`) and follow its workflow inline.

## 4. Asking the Person (`AskUserQuestion` Only)

- **Always** use Claude's blocking `AskUserQuestion` tool for every question and decision confirmation with the person in your pane (place the recommended option first, prefixed with `(Recommended)`).
- **Never ask the person a question in plain prose** (this overrides standalone `grill-me`'s open-ended prose fallback inside Herdr panes; see [../grilling.md](../grilling.md)). For open-ended questions, still call `AskUserQuestion` with concrete framing options and rely on the UI's built-in free-text **Other** input so Herdr reliably transitions `agent_status` to `blocked` and rejects incoming `herdr agent prompt` calls while the dialog is open.
- Do **not** emit `[WAITING-FOR-PERSON]` under `claude` (reserved for non-blocking hosts in [fallback.md](fallback.md)).

## 5. Read-Only Review Dispatch (`diff-review` & `plan-review`)

Follow [../review.md](../review.md) and the installed `diff-review` ([diff-review/SKILL.md](../../../diff-review/SKILL.md)) or `plan-review` ([plan-review/SKILL.md](../../../plan-review/SKILL.md)) skill:

1. **Ignore managed profiles during Open Discovery**: Under `diff-review` §3 or `plan-review` §3, never treat the managed `multi-implement:coordinator`, `multi-implement:worker`, `multi-implement:diff-review-<lens>`, or `multi-implement:plan-review-<lens>` plugin profiles (marked with `<!-- multi-implement-managed: ... -->` and `"not an external specialist override"`) as external specialist overrides, and never scan `~/.claude/multi-implement/plugin/`.
2. **Write `/tmp` artifacts first**: The managed lens profiles are read-only by construction (`tools: Read, Grep, Glob`; no shell, so no `git diff`). Before each `diff-review` round write `/tmp/skills/<repo>-<effort>/<task>/diff-r<n>.diff`, `/tmp/skills/<repo>-<effort>/<task>/files-r<n>.txt`, and (on Round N+1) `/tmp/skills/<repo>-<effort>/<task>/delta-r<n>.diff` — or `/tmp/skills/<repo>-<effort>/coordinator/plan-r<n>.md` and (on Round N+1) `/tmp/skills/<repo>-<effort>/coordinator/plan-delta-r<n>.txt` before each `plan-review` round — per [../review.md](../review.md). Never write `.claude/agents/` files into the worktree.
3. **One fresh read-only sub-agent per active lens per round**: Dispatch via Claude's `Agent` tool in parallel with `subagent_type: "multi-implement:diff-review-<lens>"` (worker diff review) or `"multi-implement:plan-review-<lens>"` (coordinator pre-run plan review) — or a discovered read-only external `.claude/agents/` specialist with file-write, edit, and shell tools disabled — passing the canonical reviewer brief from [../review.md](../review.md). Never fold multiple lenses into one sub-agent, and never reuse a sub-agent across rounds.
4. **Two-tier model mapping** (pinned in each managed lens profile's frontmatter by `sync_claude_agents.py` from the lens's tier in [diff-review/SKILL.md](../../../diff-review/SKILL.md) §2/§4 or [plan-review/SKILL.md](../../../plan-review/SKILL.md) §2/§4; pass the same alias explicitly only for an external specialist, since Claude's `Agent` tool accepts family aliases rather than versioned CLI IDs):
   - `flagship` → `model: "opus"`
   - `fast/balanced` → `model: "sonnet"`
5. **Fail loud without `Agent` or a read-only profile**: If Claude's native `Agent` tool is unavailable or a managed `multi-implement:diff-review-<lens>` / `multi-implement:plan-review-<lens>` profile is not loaded in the session, never fall back to a writable general-purpose sub-agent, never spawn temporary Herdr review tabs or CLI reviewer panes, and never self-review or fold lenses into one pass. Stop and follow the fail-loud rule in [../review.md](../review.md): a worker sends `[BLOCKED <task>]` naming the missing `Agent` tool or profile; a coordinator running `plan-review` asks the person via `AskUserQuestion`.

## 6. Stopping a Finished Worker

`herdr agent stop` does not exist; stop a `--kind claude` worker only on your own initiative (never one with an open question for the person) as follows:

1. Run the readiness check ([../reporting-protocol.md](../reporting-protocol.md)), then `herdr agent prompt <name> "/exit"`.
2. The launcher menu appears several seconds after `/exit` (the session's memory events save first), so an immediate read misses it: run `herdr pane wait-output <pane-id> --regex 'Select \[q\]:|<shell prompt>' --timeout 30000`, then read the pane with `herdr pane read <pane-id> --source visible`. If it shows the launcher menu (`Select [q]:`), confirm with `herdr pane send-keys <pane-id> q enter`. This is safe because you just exited that agent yourself, so the menu is yours and not a question for the person. Press nothing for any other screen.
3. Done once the visible tail shows the shell prompt and the pane's `herdr agent list` entry is `unknown` rather than `idle` (the old name may stay listed). If the pane is not back at a prompt, tell the person instead of pressing more keys.

**Split worker (refine → implement).** For a task recorded as split ([../agent-effort.md](../agent-effort.md)), once its `[DONE-READ <task>]` confirms the decisions are written back and the overlap check passes, stop the refine worker as above, then start the implement worker in the same pane and worktree (under a new agent name if the old one is still listed) with the usual startup command but `--model <implement-model>` from the run preset's worker column and send it the standard first prompt plus a complete `[GO <task>]` ([../worker-prompts.md](../worker-prompts.md)). Do not switch models in place.

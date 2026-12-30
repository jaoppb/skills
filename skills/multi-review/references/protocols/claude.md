# Claude Code Protocol (`--kind claude`)

Host-specific mechanics for coordinators and workers running under `--kind claude`. Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "claude"`.

## 1. Preflight, Startup & Model Flags

Coordinators and workers run as scoped Claude Code agent profiles so each turn carries only the role's tools and no inherited MCP servers (except `ai-memory`, added back below). [../../scripts/sync_claude_agents.py](../../scripts/sync_claude_agents.py) renders them (`coordinator`, `worker`, and one read-only `diff-review-<lens>` wrapper per lens, from [../claude-agents/coordinator.md](../claude-agents/coordinator.md), [../claude-agents/worker.md](../claude-agents/worker.md), [../claude-agents/diff-review-lens.md](../claude-agents/diff-review-lens.md)) as a session-only plugin named `multi-review` in `~/.claude/multi-review/plugin/`. Nothing is written to `~/.claude/agents/` or into a worktree, so every task worktree stays `git status -sb` clean for [../cleanup.md](../cleanup.md) and no other Claude session sees the profiles.

| Profile | `tools` allowlist |
|---------|-------------------|
| `multi-review:coordinator` | `Read`, `Grep`, `Glob`, `Bash`, `Monitor`, `Write`, `Skill`, `AskUserQuestion`, `ToolSearch` (no `Edit`, no `Agent`) |
| `multi-review:worker` | `Read`, `Bash`, `Monitor`, `Grep`, `Glob`, `Skill`, `AskUserQuestion`, `ToolSearch`, `Agent` (no `Edit` or `Write`: PR worktrees are strictly read-only) |
| `multi-review:diff-review-<lens>` | `Read`, `Grep`, `Glob` (read-only; tier model pinned: `flagship` → `opus`, `fast/balanced` → `sonnet`) |

**Coordinator self-check (fail loud).** A `--kind claude` coordinator first confirms it is running as its managed profile:

```bash
ps -o args= -p $PPID | grep -- '--agent multi-review:coordinator'
```

If that prints nothing and your system prompt does not name you the managed `multi-review:coordinator` profile, stop: do not triage, spawn, or prompt anything. Run the preflight below, then ask the person via `AskUserQuestion` to relaunch the coordinator with the launch entry point (a session cannot re-scope itself):

```bash
python3 <skill-dir>/scripts/launch.py [--preset N]
```

[../../scripts/launch.py](../../scripts/launch.py) requires `HERDR_ENV=1`, syncs the profiles (installing `missing` and refreshing `stale` files, stopping on hand edits, never `--force`), takes model and `--effort` from the coordinator column of [../agent-effort.md](../agent-effort.md) (`--preset 1`–`4`, default 2; `--model` and `--effort` win), and runs `claude` with any extra arguments. It runs the binary directly, so to keep a shell function or alias around `claude`, let it print the arguments instead and stop on failure: `args=$(python3 <skill-dir>/scripts/launch.py --print-args) || return; claude ${=args}` (zsh).

**Preflight.** Before spawning any `--kind claude` reviewer workers, the coordinator runs:

```bash
python3 <skill-dir>/scripts/sync_claude_agents.py --check
```

Handle the exit code strictly:
- **Exit `0`**: All managed files are present, unedited, and current.
- **Exit `1` (`missing` or `stale` files)**: Run `python3 <skill-dir>/scripts/sync_claude_agents.py` once to install or refresh untouched managed files automatically. If that run fails, stop and ask the person via `AskUserQuestion`.
- **Exit `1` (`error:` — invalid machine-local config, missing opted-in MCP config file, or missing companion `diff-review` skill) or Exit `2` (hand-edited/unmanaged file, or unsafe symlink/non-directory/non-regular target)**: **Never** pass `--force` silently. Report the exact error to the person and ask via `AskUserQuestion` how to proceed.

**Startup.** Look up `<model-id>` and `<effort>` for the role in [../agent-effort.md](../agent-effort.md) (the profiles pin no model) and pass the role's printed flags plus both after `--`:

```bash
herdr agent start <name> --kind claude --pane <pane-id> -- $(python3 <skill-dir>/scripts/sync_claude_agents.py --print-start-args worker) --model <model-id> --effort <effort>
```

`--print-start-args <role>` refuses an unsynced plugin and prints `--plugin-dir <plugin-dir> --agent multi-review:<role> --strict-mcp-config` on one line (plus `--mcp-config <path>...` for an opted-in role). Use the command substitution directly, never through an unquoted variable (zsh does not word-split `$var`).

**ai-memory by default.** Coordinator and worker profiles get the person's user-scope `ai-memory` server (`mcpServers.ai-memory` in `~/.claude.json`) with all its tools (`mcp__ai-memory__*`). The sync copies that entry to `plugin/mcp/ai-memory.json`, readable by the owner only, and the startup flags pass it with `--mcp-config`. Review lenses do not get it: pass them the relevant decisions in the prompt. An `ai-memory` server already listed in a role's `mcp_config` wins over the detected one. `"ai_memory": false` in the host config turns this off; with no entry to copy, the sync prints one warning and agents start without ai-memory.

**Machine-local opt-in.** `--strict-mcp-config` drops every MCP server the person has configured. To give a role extra tools or MCP servers without hand-editing managed files, configure `~/.claude/multi-review.json` (or `--config <path>`):

```json
{
  "extra_tools": {"shared": [], "coordinator": ["mcp__tracker__get_issue"], "worker": []},
  "mcp_config": {"shared": [], "coordinator": ["~/.claude/mcp/tracker.json"], "worker": []}
}
```

`extra_tools` are exact tool names appended to the role's allowlist (built-ins such as `WebSearch`, or `mcp__<server>__<tool>`; no patterns or wildcards). `mcp_config` are paths to MCP JSON files the person maintains; the script only checks that they exist and passes them through as `--mcp-config`, never reading or copying server definitions. Read-only lens profiles never receive extras.

On first launch in a newly created worktree, Claude Code shows a blocking workspace trust prompt (for the worktree path, with `Yes, I trust this folder` / `No, exit`), so `herdr agent start` fails with `agent_not_ready`. Follow the guarded trust confirmation in [../topology.md](../topology.md); never re-run `herdr agent start` and never press a key outside that procedure.

When `herdr agent start` fails with `agent_pane_busy` because the pane's shell is still loading its environment (for example after `direnv allow` or `nix print-dev-env`), use the `Monitor` tool with an `until` loop rather than a foreground `Bash` `sleep` loop to wait for the shell prompt to return before retrying `herdr agent start`.

## 2. Session Identity

- Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).
- Claude's native session UUID in `agent_session.value` is internal; never pass a UUID as a `herdr agent` target.

## 3. Skill Invocation

- Invoke `/diff-review` directly when registered as a slash command, or read `diff-review`'s `SKILL.md` (`../../../diff-review/SKILL.md`) and `herdr`'s `SKILL.md` directly and follow their workflows inline.

## 4. Asking the Person (`AskUserQuestion` Only)

- **Always** use Claude's blocking `AskUserQuestion` tool for every question and confirmation with the person in your pane (including queue confirmation and formal GitHub PR review submission confirmation), placing the recommended option first prefixed with `(Recommended)`.
- **Never ask the person a question in plain prose.** Do **not** emit `[WAITING-FOR-PERSON]` under `claude`.

## 5. Read-Only `diff-review` Dispatch

Follow [../worker-review.md](../worker-review.md) and `diff-review` ([diff-review/SKILL.md](../../../diff-review/SKILL.md)):

1. **Ignore managed profiles during Open Discovery**: Under `diff-review` §3, never treat the managed `multi-review:coordinator`, `multi-review:worker`, or `multi-review:diff-review-<lens>` plugin profiles (marked with `<!-- multi-review-managed: ... -->` and `"not an external specialist override"`) as external specialist overrides, and never scan `~/.claude/multi-review/plugin/`.
2. **One fresh read-only sub-agent per active lens**: The managed lens profiles are read-only by construction (`tools: Read, Grep, Glob`; no shell, so no `git diff`) and already embed the lens guide and `diff-review`'s [reviewer-contract.md](../../../diff-review/references/reviewer-contract.md). Write `/tmp/skills/<repo>-<effort>/pr-<N>/diff-r1.diff` and `/tmp/skills/<repo>-<effort>/pr-<N>/files-r1.txt` first, then dispatch via Claude's `Agent` tool with `subagent_type: "multi-review:diff-review-<lens>"` (or a discovered read-only external `.claude/agents/` specialist with file-write, edit, and shell tools disabled), passing the PR context and artifact paths. Never combine lenses or reuse sub-agents.
3. **Two-tier model mapping** (pinned in each managed lens profile by `sync_claude_agents.py` from `diff-review/SKILL.md` §2/§4; pass the alias explicitly only for an external specialist):
   - `flagship` → `model: "opus"`
   - `fast/balanced` → `model: "sonnet"`
4. **Fail loud without `Agent` or a read-only profile**: If `Agent` is unavailable or a managed `multi-review:diff-review-<lens>` profile is not loaded in the session, never fall back to a writable general-purpose sub-agent, never spawn temporary Herdr review tabs or CLI reviewer panes, and never self-review or fold lenses into one pass. Stop and send `[BLOCKED <pr>]` naming the missing `Agent` tool or profile ([../worker-review.md](../worker-review.md) §3).

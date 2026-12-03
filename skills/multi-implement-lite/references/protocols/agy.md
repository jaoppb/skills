# Antigravity Protocol (`--kind agy`)

Host-specific mechanics for coordinators and workers running under `--kind agy` (Antigravity CLI). Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "agy"`.

## 1. Startup & Model Flags

Look up `<model-id>` for the role in [../agent-effort.md](../agent-effort.md). Antigravity's `agy models` catalog encodes effort inside `<model-id>` (for example `gemini-4-neon-medium` for Top, `gemini-4-argon-medium` for Middle, and `gemini-4-hydrogen-medium` for Fast — inspect live IDs with `agy models`), so pass `--model` alone after `--`:

```bash
herdr agent start <name> --kind agy --pane <pane-id> -- --model <model-id>
```

`agy` also exposes an optional `--effort` flag (`low|medium|high|xhigh|max`); omit it for standard preset starts and use it only when explicitly overriding the effort suffix on a run.

On first launch in a newly created worktree, Antigravity shows a blocking workspace trust prompt (`Do you trust the contents of this project?` for the worktree path, with `Yes, I trust this folder` / `No, exit`), so `herdr agent start` fails with `agent_not_ready`. Follow the guarded trust confirmation in [../topology.md](../topology.md); never re-run `herdr agent start` and never press a key outside that procedure.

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

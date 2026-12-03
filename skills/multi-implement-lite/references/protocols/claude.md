# Claude Code Protocol (`--kind claude`)

Host-specific mechanics for coordinators and workers running under `--kind claude`. Loaded only when the entry for `$HERDR_PANE_ID` in `herdr agent list` has `agent == "claude"`.

## 1. Startup & Model Flags

Look up `<model-id>` and `<effort>` for the role in [../agent-effort.md](../agent-effort.md) and pass both after `--`:

```bash
herdr agent start <name> --kind claude --pane <pane-id> -- --model <model-id> --effort <effort>
```

On first launch in a newly created worktree, Claude Code shows a blocking workspace trust prompt (for the worktree path, with `Yes, I trust this folder` / `No, exit`), so `herdr agent start` fails with `agent_not_ready`. Follow the guarded trust confirmation in [../topology.md](../topology.md); never re-run `herdr agent start` and never press a key outside that procedure.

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

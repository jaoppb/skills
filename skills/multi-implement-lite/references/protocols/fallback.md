# Fallback Protocol (Other Herdr Kinds)

Host mechanics for any Herdr `--kind` without a dedicated protocol file (`codex`, `gemini`, `opencode`, `cursor`, `copilot`, etc.).

## 1. Startup & Model Flags

Start the agent with no model or effort flags unless the person explicitly requested native CLI arguments ([../agent-effort.md](../agent-effort.md)):

```bash
herdr agent start <name> --kind <kind> --pane <pane-id>
```

If the person specified explicit native flags for `<kind>`, pass them after `--`. Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).

## 2. Skill Invocation

Read each skill's `SKILL.md` file directly from disk (`grill-me`, `herdr`) and execute its workflow inline.

## 3. Asking the Person (`[WAITING-FOR-PERSON]` Sentinel)

Prose-only CLI hosts finish a question turn in `agent_status == idle` or `done` rather than `blocked`. Whenever a coordinator or worker on `fallback.md` asks the person a question or requests decision confirmation:

1. Ask **one** concrete question at a time (list options with `(Recommended)` first when enumerable).
2. Place the literal sentinel `[WAITING-FOR-PERSON]` **on its own final line** at the very end of the message, then stop immediately with no trailing text.
3. Never emit `[WAITING-FOR-PERSON]` on non-question turns. Any peer checking `--source visible` ([../reporting-protocol.md](../reporting-protocol.md)) treats a latest turn ending in `[WAITING-FOR-PERSON]` as blocked on the person.

## 4. Stopping a Finished Worker

`herdr agent stop` does not exist, and this host's exit behaviour is not verified. Stop a worker on this host only on your own initiative (never one with an open question for the person) as follows:

1. Run the readiness check ([../reporting-protocol.md](../reporting-protocol.md)), then `herdr agent prompt <name> "<the CLI's own exit command>"`.
2. Read the pane: `herdr pane read <pane-id> --source visible`.
3. Done once the visible tail shows the shell prompt and the pane's `herdr agent list` entry is `unknown` rather than `idle`. If the pane shows a menu or any other screen, do not press keys: tell the person which pane needs an answer.

**Split worker.** Unsupported on this host: it has no model flag, so a task is never recorded as split here ([../agent-effort.md](../agent-effort.md)).

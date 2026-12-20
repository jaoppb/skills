# Fallback Protocol (Other Herdr Kinds)

Host mechanics for any Herdr `--kind` without a dedicated protocol file (`codex`, `gemini`, `opencode`, `cursor`, `copilot`, etc.).

## 1. Startup & Model Flags

Start the agent with no model or effort flags unless the person explicitly requested native CLI arguments ([../agent-effort.md](../agent-effort.md)):

```bash
herdr agent start <name> --kind <kind> --pane <pane-id>
```

Use Herdr live agent names and pane IDs for all `herdr agent` commands ([../topology.md](../topology.md)).

## 2. Skill Invocation

Read `diff-review/SKILL.md` (`../../../diff-review/SKILL.md`) and `herdr/SKILL.md` directly from disk and execute their workflows inline.

## 3. Asking the Person (`[WAITING-FOR-PERSON]` Sentinel)

Prose-only CLI hosts finish a question turn in `agent_status == idle` or `done` rather than `blocked`. Whenever a coordinator or worker on `fallback.md` asks the person a question or requests confirmation (queue confirmation or formal GitHub PR review submission):

1. Ask **one** concrete question at a time (list options with `(Recommended)` first when enumerable).
2. Place `[WAITING-FOR-PERSON]` **on its own final line** at the very end of the message, then stop immediately with no trailing text.
3. Never emit `[WAITING-FOR-PERSON]` on non-question turns.

## 4. Read-Only `diff-review` Dispatch

Follow [../worker-review.md](../worker-review.md) and `diff-review` ([diff-review/SKILL.md](../../../diff-review/SKILL.md)):

1. **Use the host's native read-only sub-agent tool**: Dispatch one fresh read-only sub-agent per active lens in parallel, passing the lens guide, PR context, diff/files artifacts, and `diff-review`'s [reviewer-contract.md](../../../diff-review/references/reviewer-contract.md). Never combine lenses or reuse sub-agents. Map `flagship` vs `fast/balanced` lenses to the tool's capability tiers when it supports them; otherwise inherit the host default ([../agent-effort.md](../agent-effort.md)).
2. **Write `/tmp` artifacts when git is sandboxed**: Write `/tmp/skills/<repo>-<effort>/pr-<N>/diff-r1.diff` and `/tmp/skills/<repo>-<effort>/pr-<N>/files-r1.txt` before dispatching.
3. **Verify read-only integrity**: The host's sub-agent tool may not enforce read-only execution structurally. Record `git rev-parse HEAD` and `git status --porcelain` before dispatching and re-check both after; if any reviewer modified files, do not accept its findings, restore clean state (or send `[BLOCKED <pr>]` if ambiguous), and re-run that lens cleanly.
4. **Fail loud without a native read-only sub-agent tool**: If the host has none, never spawn temporary Herdr review tabs or CLI reviewer panes, and never self-review or fold lenses into one pass. Stop and send `[BLOCKED <pr>]` naming the missing sub-agent tool ([../worker-review.md](../worker-review.md) §3).

# Agent and effort map

Single source of truth for coordinator and worker model tiers and selectable presets. Pair the chosen preset row with your host protocol ([protocols/claude.md](protocols/claude.md), [protocols/agy.md](protocols/agy.md), [protocols/kiro.md](protocols/kiro.md), or [protocols/fallback.md](protocols/fallback.md)) in [topology.md](topology.md) when starting agents.

[../scripts/launch.py](../scripts/launch.py) starts a `claude` or `agy` coordinator from the preset table below (`--preset`, default 2). It carries the same coordinator values, and `scripts/test_launch.py` fails when they disagree.

## Default (Preset 2: Coordinator = Middle, Worker = Fast)

| Role | Family (`--kind`) | Agent | Effort | Protocol |
|------|-------------------|-------|--------|----------|
| Coordinator | `claude` | Claude Opus 5.6 (`claude-opus-5-6`) | medium | [protocols/claude.md](protocols/claude.md) |
| Coordinator | `agy` | Gemini 4 Neon (`gemini-4-neon-medium`) | medium | [protocols/agy.md](protocols/agy.md) |
| Coordinator | `kiro` | Claude Sonnet (`<sonnet-id>` via `kiro-cli`) | medium | [protocols/kiro.md](protocols/kiro.md) |
| Worker | `claude` | Claude Sonnet 5.6 (`claude-sonnet-5-6`) | medium | [protocols/claude.md](protocols/claude.md) |
| Worker | `agy` | Gemini Helium (`gemini-helium-medium`) | medium | [protocols/agy.md](protocols/agy.md) |
| Worker | `kiro` | Claude Sonnet (`<sonnet-id>` via `kiro-cli`) | medium | [protocols/kiro.md](protocols/kiro.md) |
| Coordinator / Worker | other `--kind` | Host default (bare start) | host default | [protocols/fallback.md](protocols/fallback.md) |

## Tier hierarchy and selectable presets

Model tiers from highest to lowest (every preset runs at `medium` effort by default, and `agy` encodes it in the model ID; `<opus-id>` and `<sonnet-id>` on `kiro` are the newest `claude-opus-*` and `claude-sonnet-*` slugs resolved from `kiro-cli chat --list-models --format json` via `sync_kiro_agents.py --print-models`):

- **Top:** `Claude Fable 5.2` (`claude-fable-5-2`) / `Gemini 4 Argon` (`gemini-4-argon-medium`) / Kiro `claude-opus-*` (`<opus-id>`)
- **Middle:** `Claude Opus 5.6` (`claude-opus-5-6`) / `Gemini 4 Neon` (`gemini-4-neon-medium`) / Kiro `claude-sonnet-*` (`<sonnet-id>`)
- **Fast:** `Claude Sonnet 5.6` (`claude-sonnet-5-6`) / `Gemini Helium` (`gemini-helium-medium`) / Kiro `claude-sonnet-*` (`<sonnet-id>`, never Haiku for workers)

The Top `agy` model, `gemini-4-argon-medium`, is not available to every account: when `agy models` does not list it, `launch.py` refuses to start and `--model` picks another listed model. Agents started with `herdr agent start` are not checked: confirm the ID with `agy models` first.

The person can pick any preset below; **Preset 2** is the default. **Top is opt-in**: pick Preset 3 only for hard tasks such as large refactors or unclear designs, and say so in the worker's first prompt:

| Preset | Coordinator -> Worker | `claude` (Coordinator / Worker) | `agy` (Coordinator / Worker) | `kiro` (Coordinator / Worker) |
|--------|-----------------------|---------------------------------|------------------------------|-------------------------------|
| 1 | Top -> Middle | `claude-fable-5-2` / `claude-opus-5-6` (`--effort medium`) | `gemini-4-argon-medium` / `gemini-4-neon-medium` | `<opus-id>` / `<sonnet-id>` (`--effort medium`) |
| **2 (default)** | Middle -> Fast | `claude-opus-5-6` / `claude-sonnet-5-6` (`--effort medium`) | `gemini-4-neon-medium` / `gemini-helium-medium` | `<sonnet-id>` / `<sonnet-id>` (`--effort medium`) |
| 3 (opt-in Top) | Middle -> Top | `claude-opus-5-6` / `claude-fable-5-2` (`--effort medium`) | `gemini-4-neon-medium` / `gemini-4-argon-medium` | `<sonnet-id>` / `<opus-id>` (`--effort medium`) |
| 4 (asymmetric) | `claude`: Top -> Middle; `agy`/`kiro`: Middle -> Fast | `claude-fable-5-2` / `claude-opus-5-6` (`--effort medium`) | `gemini-4-neon-medium` / `gemini-helium-medium` | `<sonnet-id>` / `<sonnet-id>` (`--effort medium`) |

- Coordinator and worker are different roles: by default (Preset 2), the coordinator plans the dependency graph, overlap and merges on the middle tier (`Opus 5.6`, `Argon`, or Kiro `<sonnet-id>`), and each worker implements one task on the fast tier (`Sonnet 5.6`, `Helium`, or Kiro `<sonnet-id>`). Every preset runs coordinators and workers at `medium` effort. The synced Kiro `multi-implement-worker` profile pins `<sonnet-id>`; an opt-in Top worker passes `--model <opus-id>` at start.
- A worker is always of the same family as its coordinator: take the worker row whose `--kind` matches the coordinator's ([topology.md](topology.md)).
- **Two-tier `diff-review` & `plan-review` mapping**: Reviewers are always native in-process read-only sub-agents, never CLI review panes started with `herdr agent start`. `flagship` / `fast/balanced` lenses map to `"opus"` / `"sonnet"` in [protocols/claude.md](protocols/claude.md), `"pro"` / `"flash"` in [protocols/agy.md](protocols/agy.md), and synced `~/.kiro/agents/diff-review-<lens>.md` / `~/.kiro/agents/plan-review-<lens>.md` profiles (`<opus-id>` / `<sonnet-id>` in frontmatter, inheriting session effort) in [protocols/kiro.md](protocols/kiro.md). Other `--kind` families map the two tiers to their native sub-agent tool's capability tiers when it supports them and otherwise inherit the host default ([protocols/fallback.md](protocols/fallback.md)).
- Host-specific `--` flag syntax (`sync_claude_agents.py --print-start-args <role>` flags + `--model` + `--effort` on `claude`, `sync_agy_agents.py --print-start-args <role>` flag + `--model` on `agy`, `chat` + `--agent` + `--model` + `--effort` on `kiro`, bare start on other kinds) lives in [protocols/claude.md](protocols/claude.md), [protocols/agy.md](protocols/agy.md), [protocols/kiro.md](protocols/kiro.md), and [protocols/fallback.md](protocols/fallback.md).
- Review sub-agents dispatched by a worker stay in the worker's agent family unless the person explicitly overrides it.
- The person can override the preset (1–4) or any individual row; say so in the first prompt so the worker does not assume the default.
- **Split (refine → implement), per task, opt-in:** a task can grill on the Top tier and implement on the run preset's worker tier, without touching the person's default model. The refine worker starts at the Top row of its host kind (`claude-fable-5-2` / `gemini-4-argon-medium` / `<opus-id>`) and, once its decisions are written back and `[DONE-READ <task>]` is accepted, is stopped and replaced by a fresh implement worker in the same pane and worktree started with `--model <implement-model>` from the run preset's worker column (procedure: "Split worker" in the host's "Stopping a Finished Worker" section of `protocols/<kind>.md`). Never switch models in place with `/model` (it opens a blocking dialog and can save the new model as the person's default). Hosts with no model flag ([protocols/fallback.md](protocols/fallback.md)) do not support the split. The default is no split.

<div align="center">

<!-- Badges -->
![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Standard](https://img.shields.io/badge/Standard-agentskills.io-blue.svg)
![Claude Code](https://img.shields.io/badge/Agent-Claude_Code-D97706.svg)
![Gemini CLI / Antigravity](https://img.shields.io/badge/Agent-Gemini_CLI-4285F4.svg)
![Kiro CLI](https://img.shields.io/badge/Agent-Kiro_CLI-7C3AED.svg)

<h3>jaoppb Agent Skills</h3>
<p>Modular, versioned Agent Skills following the <a href="https://agentskills.io">agentskills.io</a> specification.</p>

</div>

---

## Overview

This repository hosts a curated collection of agent skills designed to enhance autonomous coding agents (Claude Code, Gemini CLI / Antigravity, Kiro CLI, GitHub Copilot, Cursor, and more).

### Design Principles

1. **Progressive Disclosure**: Lean root `SKILL.md` documents that load procedural guidelines and detailed heuristics on demand from `references/`.
2. **Explicit Negative Bounds**: Precise semantic triggers with strict negative guardrails to prevent accidental activation.
3. **Agent Portability**: Universal procedural descriptions avoiding vendor-locked tool names.

---

## Installation

Install directly via the community [skills CLI](https://skills.sh) (`npx skills`):

### Install all skills globally

```bash
npx skills add jaoppb/skills -g
```

### Install a specific skill

```bash
# Install multi-implement (Herdr multi-agent coordination; also install companion skills: herdr, grill-me, diff-review, plan-review)
npx skills add jaoppb/skills --skill multi-implement -g

# Install multi-implement-lite (lightweight Herdr multi-agent coordination without diff-review/plan-review; also install companion skills: herdr, grill-me)
npx skills add jaoppb/skills --skill multi-implement-lite -g

# Install multi-review (Herdr parallel PR review coordination; also install companion skills: herdr, diff-review)
npx skills add jaoppb/skills --skill multi-review -g

# Install single-issue end-to-end implementation (also install companion skills: grill-me, diff-review, plan-review)
npx skills add jaoppb/skills --skill implement -g

# Install lightweight single-issue implementation without diff-review/plan-review (also install companion skill: grill-me)
npx skills add jaoppb/skills --skill implement-lite -g

# Install grill-me interrogation
npx skills add jaoppb/skills --skill grill-me -g

# Install herdr CLI integration
npx skills add jaoppb/skills --skill herdr -g

# Install multi-lens diff review (code, docs, and mixed diffs/PRs)
npx skills add jaoppb/skills --skill diff-review -g

# Install multi-lens plan review (issue breakdowns, refinements, epics, plans, RFCs)
npx skills add jaoppb/skills --skill plan-review -g

# Install codebase audit
npx skills add jaoppb/skills --skill codebase-audit -g

# Install SPDD bootstrap (generates project-tailored spdd-* skills)
npx skills add jaoppb/skills --skill spdd-bootstrap -g
```

---

## Skills Catalog

| Skill | Description & Primary Trigger | Structure |
| :--- | :--- | :--- |
| [`multi-implement`](./skills/multi-implement/SKILL.md) | Coordinates multiple agents in parallel across separate Git worktrees using [Herdr](https://herdr.dev). Enforces dependency-graph planning, optional pre-run `plan-review`, mandatory initial grilling (`grill-me`), multi-lens `diff-review` loops, per-host protocols, and automated PR creation. | Root `SKILL.md` + 12 workflow runbooks under `references/` + 4 host protocols under `references/protocols/` + Claude, Antigravity, and Kiro agent templates under `references/claude-agents/`, `references/agy-agents/`, and `references/kiro-agents/` + `scripts/sync_claude_agents.py`, `scripts/sync_agy_agents.py`, and `scripts/sync_kiro_agents.py`, plus the `scripts/launch.py` entry point. |
| [`multi-implement-lite`](./skills/multi-implement-lite/SKILL.md) | Lightweight multi-agent coordination across separate Git worktrees using [Herdr](https://herdr.dev) without `diff-review` or `plan-review` gates. Enforces dependency-graph planning with batching of small tasks, mandatory initial grilling (`grill-me`), local checks/tests, per-host protocols, and automated PR creation, with context limits that keep token use down on Claude. | Root `SKILL.md` + 11 workflow runbooks under `references/` + 4 host protocols under `references/protocols/` + Claude, Antigravity, and Kiro agent templates under `references/claude-agents/`, `references/agy-agents/`, and `references/kiro-agents/` + `scripts/sync_claude_agents.py`, `scripts/sync_agy_agents.py`, and `scripts/sync_kiro_agents.py`, plus the `scripts/context_guard.py` hooks and the `scripts/launch.py` entry point. |
| [`multi-review`](./skills/multi-review/SKILL.md) | Coordinates multiple agents in parallel across isolated read-only Git worktrees using [Herdr](https://herdr.dev) to review pull requests: intake/triage, optional person-confirmed split of one large PR across 2 to 4 shard workers aggregated into a single review, single-pass multi-lens `diff-review`, person-confirmed formal GitHub PR reviews with inline comments, per-host protocols, and consolidated merge-readiness reporting. | Root `SKILL.md` + 7 workflow runbooks under `references/` + 4 host protocols under `references/protocols/` + Claude and Antigravity agent templates under `references/claude-agents/` and `references/agy-agents/` + `scripts/sync_claude_agents.py` and `scripts/sync_agy_agents.py`, plus the `scripts/launch.py` entry point. |
| [`herdr`](./skills/herdr/SKILL.md) | Inspects and controls panes, tabs, workspaces, and agents running under the Herdr workspace manager via the `herdr` CLI. | Standalone `SKILL.md`. |
| [`implement`](./skills/implement/SKILL.md) | Implements a single issue, spec, or task end-to-end in one session: branch/worktree setup, mandatory `grill-me`, optional `plan-review`, checks/tests, multi-lens `diff-review` loop, and PR creation without Herdr or multi-agent overhead. | `SKILL.md` + `references/dod-ledger.md`, `references/ui-verification.md`, `references/hci-checklist.md`, `references/agent-effort.md`, session and review-lens templates under `references/claude-agents/` and `references/agy-agents/` + `scripts/launch.py`, `scripts/sync_claude_agents.py`, and `scripts/sync_agy_agents.py`. |
| [`implement-lite`](./skills/implement-lite/SKILL.md) | Lightweight single-session end-to-end implementation workflow: branch/worktree setup, mandatory `grill-me`, local checks/tests, and PR creation without `diff-review`, `plan-review`, or sub-agent requirements. | `SKILL.md` + `references/dod-ledger.md`, `references/ui-verification.md`, `references/hci-checklist.md`, `references/agent-effort.md`, session templates under `references/claude-agents/` and `references/agy-agents/` + `scripts/launch.py`, `scripts/sync_claude_agents.py`, and `scripts/sync_agy_agents.py`. |
| [`grill-me`](./skills/grill-me/SKILL.md) | Interrogates a spec, plan, or design one hard question at a time to expose gaps and undecided trade-offs, then writes the decisions back. Used by every `multi-implement` worker at startup. | Standalone `SKILL.md`. |
| [`diff-review`](./skills/diff-review/SKILL.md) | Multi-lens, read-only diff/branch/PR review with content-aware baseline (`code-quality` for code, `docs-quality` for docs-only, or both for mixed substantial docs), 11 conditional specialist lenses (`testing`, `security`, `data`, `devops`, `observability`, `frontend`, `seo`, `product-owner`, `product-manager`, `performance`, `api-docs`), open discovery of external specialists, and smart delta re-runs. | Root `SKILL.md` + shared `references/reviewer-contract.md` + 13 lens guides under `references/lenses/`. |
| [`plan-review`](./skills/plan-review/SKILL.md) | Multi-lens, read-only pre-implementation review of issue breakdowns, refinement tickets, epics, implementation plans, and RFCs/ADRs with mandatory `plan-quality` baseline, 4 conditional specialist lenses (`feasibility`, `slicing-and-dependencies`, `risk`, `product-alignment`), open discovery of external specialists, and revision-snapshot delta re-runs. | Root `SKILL.md` + shared `references/reviewer-contract.md` + 5 lens guides under `references/lenses/`. |
| [`codebase-audit`](./skills/codebase-audit/SKILL.md) | Audits a whole repository for smells, architecture, testing, security and tooling gaps by fanning work out to subagents, then produces a prioritized, issue-ready report. | Root `SKILL.md` + `references/` guides (generic, Rust, TypeScript/Next.js/React) + `scripts/`. |
| [`spdd-bootstrap`](./skills/spdd-bootstrap/SKILL.md) | Generates, once per repository, SPDD skills (`spdd-analysis`, `spdd-reasons-canvas`, `spdd-generate`, `spdd-prompt-update`, plus `spdd-sync` when canvases are committed) tailored to that project's rules, architecture, check command and tracker. | Root `SKILL.md` + `references/` (profile, decisions, rendering, Cosmo worked example, `templates/`) + `scripts/render.py`. |

## Launching managed profiles

`multi-implement`, `multi-implement-lite`, `multi-review`, `implement`, and `implement-lite` each ship `scripts/launch.py`. It syncs the skill's scoped agent profile (stopping on hand edits), resolves the preset's model and effort, and starts `claude` (default) or `agy` (`--host agy`):

```bash
python3 <skill-dir>/scripts/launch.py [--host agy] [--preset P] [--model ID] [--effort LEVEL] [host arguments...]
```

`P` is `1`–`4` (default `2`) for `multi-implement` and `multi-review` and `1`–`5` (default `5`) for `multi-implement-lite`, which all require `HERDR_ENV=1`, and `top|middle|fast` (default `middle`) for `implement` and `implement-lite`. With `--print-args` it prints the arguments on one line instead of running the host, for a shell function that wraps it:

```bash
args=$(python3 <skill-dir>/scripts/launch.py --print-args) || return
claude ${=args} "$@"    # zsh; bash: claude $args "$@"
```

## Optional companion: `tools agents`

`multi-implement` and `multi-implement-lite` use the `tools agents` CLI from [jaoppb/tools](https://github.com/jaoppb/tools) (**v0.8.0 or newer**, built with the `agents` feature) for spawning, tagged messages, run state, pushing, PR checks, merging, overlap and cleanup. It is optional: without it they follow the manual steps in `references/manual.md` and say so. `multi-review` does not use it.

This repository's dev shell provides it: `nix develop`, or `direnv allow` to load it on entering the directory.

---

## Structure

```text
skills/
├── codebase-audit/
│   ├── SKILL.md
│   ├── references/
│   └── scripts/
├── diff-review/
│   ├── SKILL.md
│   └── references/
│       ├── reviewer-contract.md
│       └── lenses/
│           ├── api-docs.md
│           ├── code-quality.md
│           ├── data.md
│           ├── devops.md
│           ├── docs-quality.md
│           ├── frontend.md
│           ├── observability.md
│           ├── performance.md
│           ├── product-manager.md
│           ├── product-owner.md
│           ├── security.md
│           ├── seo.md
│           └── testing.md
├── grill-me/
│   └── SKILL.md
├── herdr/
│   └── SKILL.md
├── implement/
│   ├── SKILL.md
│   ├── scripts/
│   │   ├── launch.py
│   │   ├── sync_agy_agents.py
│   │   ├── sync_claude_agents.py
│   │   ├── test_launch.py
│   │   ├── test_sync_agy_agents.py
│   │   └── test_sync_claude_agents.py
│   └── references/
│       ├── agent-effort.md
│       ├── agy-agents/
│       │   ├── diff-review-lens.md
│       │   ├── plan-review-lens.md
│       │   └── session.md
│       ├── claude-agents/
│       │   ├── diff-review-lens.md
│       │   ├── plan-review-lens.md
│       │   └── session.md
│       ├── dod-ledger.md
│       ├── hci-checklist.md
│       └── ui-verification.md
├── implement-lite/
│   ├── SKILL.md
│   ├── scripts/
│   │   ├── launch.py
│   │   ├── sync_agy_agents.py
│   │   ├── sync_claude_agents.py
│   │   ├── test_launch.py
│   │   ├── test_sync_agy_agents.py
│   │   └── test_sync_claude_agents.py
│   └── references/
│       ├── agent-effort.md
│       ├── agy-agents/
│       │   └── session.md
│       ├── claude-agents/
│       │   └── session.md
│       ├── dod-ledger.md
│       ├── hci-checklist.md
│       └── ui-verification.md
├── multi-implement/
│   ├── SKILL.md
│   ├── scripts/
│   │   ├── launch.py
│   │   ├── sync_agy_agents.py
│   │   ├── sync_claude_agents.py
│   │   ├── sync_kiro_agents.py
│   │   ├── test_launch.py
│   │   ├── test_sync_agy_agents.py
│   │   ├── test_sync_claude_agents.py
│   │   └── test_sync_kiro_agents.py
│   └── references/
│       ├── agent-effort.md
│       ├── agy-agents/
│       │   ├── coordinator.md
│       │   ├── diff-review-lens.md
│       │   ├── plan-review-lens.md
│       │   └── worker.md
│       ├── claude-agents/
│       │   ├── coordinator.md
│       │   ├── diff-review-lens.md
│       │   ├── plan-review-lens.md
│       │   └── worker.md
│       ├── cleanup.md
│       ├── coordinator-rules.md
│       ├── dependency-graph.md
│       ├── dod-ledger.md
│       ├── grilling.md
│       ├── kiro-agents/
│       │   ├── diff-review-lens.md
│       │   ├── multi-implement-coordinator.md
│       │   ├── multi-implement-worker.md
│       │   └── plan-review-lens.md
│       ├── manual.md
│       ├── protocols/
│       │   ├── agy.md
│       │   ├── claude.md
│       │   ├── fallback.md
│       │   └── kiro.md
│       ├── hci-checklist.md
│       ├── reporting-protocol.md
│       ├── review.md
│       ├── topology.md
│       ├── ui-verification.md
│       └── worker-prompts.md
├── multi-implement-lite/
│   ├── SKILL.md
│   ├── scripts/
│   │   ├── context_guard.py
│   │   ├── launch.py
│   │   ├── sync_agy_agents.py
│   │   ├── sync_claude_agents.py
│   │   ├── sync_kiro_agents.py
│   │   ├── test_context_guard.py
│   │   ├── test_launch.py
│   │   ├── test_sync_agy_agents.py
│   │   ├── test_sync_claude_agents.py
│   │   └── test_sync_kiro_agents.py
│   └── references/
│       ├── agent-effort.md
│       ├── agy-agents/
│       │   ├── coordinator.md
│       │   └── worker.md
│       ├── claude-agents/
│       │   ├── bulk-reader.md
│       │   ├── coordinator.md
│       │   └── worker.md
│       ├── cleanup.md
│       ├── coordinator-rules.md
│       ├── dependency-graph.md
│       ├── dod-ledger.md
│       ├── grilling.md
│       ├── kiro-agents/
│       │   ├── multi-implement-lite-coordinator.md
│       │   └── multi-implement-lite-worker.md
│       ├── manual.md
│       ├── protocols/
│       │   ├── agy.md
│       │   ├── claude.md
│       │   ├── fallback.md
│       │   └── kiro.md
│       ├── hci-checklist.md
│       ├── reporting-protocol.md
│       ├── topology.md
│       ├── ui-verification.md
│       └── worker-prompts.md
├── multi-review/
│   ├── SKILL.md
│   ├── scripts/
│   │   ├── launch.py
│   │   ├── sync_agy_agents.py
│   │   ├── sync_claude_agents.py
│   │   ├── test_launch.py
│   │   ├── test_sync_agy_agents.py
│   │   └── test_sync_claude_agents.py
│   └── references/
│       ├── agent-effort.md
│       ├── agy-agents/
│       │   ├── coordinator.md
│       │   ├── diff-review-lens.md
│       │   └── worker.md
│       ├── claude-agents/
│       │   ├── coordinator.md
│       │   ├── diff-review-lens.md
│       │   └── worker.md
│       ├── cleanup.md
│       ├── coordinator-rules.md
│       ├── intake-and-triage.md
│       ├── protocols/
│       │   ├── agy.md
│       │   ├── claude.md
│       │   ├── fallback.md
│       │   └── kiro.md
│       ├── reporting-protocol.md
│       ├── topology.md
│       └── worker-review.md
├── plan-review/
│   ├── SKILL.md
│   └── references/
│       ├── reviewer-contract.md
│       └── lenses/
│           ├── feasibility.md
│           ├── plan-quality.md
│           ├── product-alignment.md
│           ├── risk.md
│           └── slicing-and-dependencies.md
├── spdd-bootstrap/
│   ├── SKILL.md
│   ├── scripts/
│   │   ├── render.py
│   │   └── test_render.py
│   └── references/
│       ├── decisions.md
│       ├── example-cosmo.md
│       ├── profile.md
│       ├── rendering.md
│       └── templates/
│           ├── spdd-analysis.md
│           ├── spdd-generate.md
│           ├── spdd-prompt-update.md
│           ├── spdd-reasons-canvas.md
│           └── spdd-sync.md
```

---

## License

Distributed under the [MIT License](./LICENSE).

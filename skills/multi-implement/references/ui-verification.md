# UI & runtime verification ladder

Compilation, type checks, and unit tests do not verify rendered layout, window mapping, focus and keybinds, overflow clipping, or live startup. When a change touches UI or runtime-visible behavior, verify it with the highest tier the session can run, and disclose honestly what it could not. This ladder is stack-agnostic: the repository owns its concrete commands (in `AGENTS.md` or repo scripts); the examples below only illustrate the kind of tool each tier uses.

## HCI pass for design and UI changes

Every design or UI change, including design-file-only work such as Figma screens, also runs [hci-checklist.md](hci-checklist.md) before any screen is shown for approval, and lists its findings in the PR body.

## Discover the harness at intake

Alongside the test and runtime conventions, find the repository's UI/state test harness (for example Compose test rules or screenshot tests, `egui_kittest`, `iced` state/simulator tests, Testing Library or Playwright, compositor IPC state tests) and its documented launch/inspect commands, from `AGENTS.md` and the codebase. If the task touches UI or windowing and no harness is documented, ask the person one targeted question during `grill-me` to agree the verification target: headless UI tests, live launch plus inspection, or build/unit tests plus manual visual sign-off.

## Tier 1: headless UI / state / snapshot tests (CI-safe floor)

Whenever UI or runtime behavior changes, add or update tests at the repository's UI/state layer, not only at the unit layer. These run without a display and belong in the normal check/test commands.

## Tier 2: live launch and native inspection (when runnable in the session)

Follow `Start -> Drive/Interact -> Inspect state and visuals -> Clean exit` using what the repository or host provides:

- **State / IPC / accessibility probe:** compositor or window-manager IPC (for example `hyprctl clients -j` / `hyprctl layers -j` for mapped window, geometry, layer rules, focus, title/class), an accessibility or semantics tree, or the DOM.
- **Visual inspection:** capture a screenshot (a Tier 1 temp artifact) or framework frame dump and look at it for blank surfaces, clipped controls, broken icons or fonts, and overlaps.
- **Process hygiene:** no unexpected panics or stderr errors, and clean teardown with no orphan background processes.

## Tier 3: honest unverified boundary (fail loud)

- `cargo check`, `gradle build`, other compile-only or lint-only runs, and `curl`/HTTP-only smoke checks are never UI verification; do not claim them as such.
- When live visual or compositor verification cannot run in the agent environment, state it plainly and add an **Unverified manually** section to the PR body and the final handoff listing the exact unverified surfaces and the manual steps to verify each. Omit the section when nothing is unverified or the change has no UI/runtime surface.

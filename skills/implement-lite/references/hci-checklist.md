# HCI checklist (design and UI changes)

Run this pass on every design or UI change (Figma or other mockups, and implemented UI), whether or not an approval is asked. Run it **before** showing a screen for approval, on the screens you actually changed.

## Look at the real screen

Inspect a screenshot of each changed screen, and the node properties (size, position, spacing) when the design tool exposes them. Code or a layer list alone is not evidence.

## Checks

| Principle | Check |
|-----------|-------|
| Nielsen's ten heuristics | System status is visible; wording matches the user's world; the user can undo, cancel, or leave; patterns are consistent; errors are prevented; options are recognised, not recalled; frequent actions have shortcuts or accelerators where useful; nothing irrelevant competes for attention; error messages say what happened and how to recover; help is available where needed |
| Gestalt grouping and proximity | Related items (a label and its value, a row and its actions) sit visibly closer than unrelated ones |
| Alignment and balance | Elements share alignment edges; the available width is used, with no large dead space beside a fixed column |
| Fitts's law, WCAG 2.2 target size | Pointer and touch targets are at least 24 × 24 CSS px (or spaced as the WCAG 2.2 AA exception allows); frequent actions are large and close to where the user is |
| Visual hierarchy | One primary action per view |
| Narrow screens | Text is readable and inputs are large enough to use (16 px input text avoids mobile zoom); nothing clips or scrolls sideways |
| Error prevention and recovery | A destructive action is confirmed or undoable, and the confirmation says when it cannot be undone |
| Languages and themes | Check the longer of the supported languages and both light and dark themes, where the product has them |

## Report the findings

One entry per finding, with all of:

- **Principle** from the table (name the heuristic for Nielsen).
- **Evidence:** the node id or a screenshot of the concrete screen.
- **Severity:** `blocker` (the user cannot finish the task or can lose data), `material` (slows or misleads the user, or breaks a rule above), or `nitpick`.

Fix each finding, or leave it open with a reason. State every unfixed finding in the approval question when you ask one. List the findings (fixed and open) in an **HCI pass** section of the PR body, or in the handoff when there is no PR; write "no findings" and the screens checked when there are none. If a screen cannot be inspected, say so there instead of claiming the pass.

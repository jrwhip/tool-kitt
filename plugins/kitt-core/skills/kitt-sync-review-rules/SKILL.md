---
name: kitt-sync-review-rules
description: Write or refresh the stack review rules that automated code review reads, in each repository's REVIEW.md (only the block kitt owns; the rest of the file stays the user's) and in .github/instructions/ for Copilot code review. Works on one repository or on every member repository of a workspace root. Use when syncing stack review rules into REVIEW.md, making automated code review check our stack conventions, or refreshing review rules after a stack pack changed.
---

<objective>
Give the generic automated reviewers the same stack rules the kitt perfectionist reviewers enforce. Claude Code review reads `REVIEW.md` at a repository's root (from the default branch) plus `CLAUDE.md`; Copilot code review reads `.github/instructions/*.instructions.md`, each scoped by an `applyTo` glob. Neither reads a plugin, so the rules have to live in each repository. A project here is usually several repositories (front end, back end, tests) under a workspace root that is not itself a repository; each member repository gets the rules for its own stack.

The `write_review_rules` tool does the work deterministically. This skill resolves the target, shows the plan, writes on confirmation, and tells the operator what is left to do.
</objective>

<what_gets_written>
Per repository, for each kitt stack pack that applies (Angular, Python, Turbo JAM):

- `REVIEW.md`: one block between `<!-- kitt:review-rules:begin -->` and `<!-- kitt:review-rules:end -->`, holding every applicable pack's rules inline. kitt rewrites only that block. Text above and below it is the user's own and is never changed. A repository with no `REVIEW.md` gets one with a short header for the user's own rules, then the block. Rules are inline, not `@` includes, because includes resolve only when the default branch is protected.
- `.github/instructions/kitt-<pack>-review.instructions.md`: one file per pack, with the pack's `applyTo` globs. These files are wholly generated; the next sync overwrites them. A generated file for a pack that no longer applies is removed.

Never written: a workspace root (it is not a repository, and it has no stack), a directory that is not a repository root, a stack no kitt pack covers (Java, Go, React and so on: reported, not guessed).

The rules are the checkable subset. Deep review stays with each pack's perfectionist reviewer agent.
</what_gets_written>

<procedure>
1. **Resolve the target from the operator's current context**: the repository root, or the workspace root whose `kitt.yml` has a `workspace` key. If the operator did not name one, ask. Print `Syncing review rules for <absolute path>.` before anything else, and stop if that is the wrong directory.

2. **Plan.** Call `mcp__plugin_kitt-core_kitt__write_review_rules` with `target_path` set to that absolute path and `dry_run: true`. Nothing is written.

3. **Show the plan** from the JSON:
   - Mode (`single` or `workspace`). In workspace mode, say the root is not written and why (`root.reason`).
   - Per repository: its path, the packs that apply, and each file with its action (`create`, `update`, `unchanged`, `delete`) and size.
   - Repositories `skipped` (not a repository root, missing on disk, no pack applies) and any `error`. An error means nothing is written to that repository: broken kitt markers in `REVIEW.md`, or a file that would pass the 150,000-byte or 64-link limit code review enforces. Tell the operator what to fix by hand.
   - `uncovered_stacks`: stacks kitt has no pack or rules for. Say so plainly, and point at `/kitt-doctor`, whose recommendations cover those stacks (an upstream plugin or skill where one exists). If detection missed a stack that a kitt pack does cover, the operator can name it and you re-plan with `packs` (for example `packs: "python"`).
   - If every file is `unchanged`, say the rules are current and stop.
   - Ask: "Confirm with `yes` to write these files."

4. **Write.** Only on an explicit yes, call `mcp__plugin_kitt-core_kitt__write_review_rules` again with the same `target_path`, the same `packs` if any, and `dry_run: false`. Report each file written.

5. **Tell the operator what still has to happen.** These files do nothing until they are committed in each repository and merged:
   - `REVIEW.md` takes effect only once it is on the repository's default branch; Claude Code review never reads it from the pull request's own changes. Protecting the default branch lets the review honor severity changes and exclusions in it.
   - Commit inside each member repository, not at the workspace root.
   - The rules feed `/code-review` on this harness and the GitHub review services. The stack packs' perfectionist reviewer agents remain the deep review.
</procedure>

<when_to_run>
- During project setup (`/kitt-init-project` runs this as a step).
- After installing or updating a kitt stack pack, or when a repository gains a stack (a Python service added beside an Angular app).
- When automated code review is flagging generic issues and missing the house rules.
</when_to_run>

<role_boundaries>
You MAY:
- Call `mcp__plugin_kitt-core_kitt__write_review_rules` with `dry_run: true` as often as needed, and with `dry_run: false` after the operator confirms.
- Read `REVIEW.md` and the generated files to answer questions about them.

You MAY NOT:
- Write anything before the operator confirms the plan.
- Edit text outside the kitt block in `REVIEW.md`, or hand-edit the generated block or instruction files (re-run the tool instead).
- Write review rules at a workspace root, or invent rules for a stack no kitt pack covers.
- Commit, push, or merge on the operator's behalf unless asked.
</role_boundaries>

---
name: kitt-create-agent-instructions
description: Write the KITT block of a project's AGENTS.md (read kitt.yml and the specs first; at a workspace root, the members table and the one-home-member-per-REQ rule), plus optional per-CLI pointer files. Preview-then-confirm; never writes without operator approval. Companion to `/kitt-create-yml`; run this AFTER `kitt.yml` exists. Use when scaffolding AGENTS.md, writing per-CLI pointer files, or generating agent instructions from the detected stack.
---

<objective>
Write the part of a project's `AGENTS.md` that only KITT knows: read `kitt.yml` and the specs before any work, and, at a workspace root, how the member repos fit together. Claude Code and Copilot CLI both read `AGENTS.md` natively, so one file serves both.

General codebase notes (build, test, lint, layout) are not KITT's job. On this harness: No verified built-in on Copilot CLI; draft that section from the detected stack and the build files. This skill adds the KITT block to whatever that produced, or writes a short project section itself from `detect_stack` when nothing exists yet.

`AGENTS.md` tells the AI:
- Where `kitt.yml` and the specs live, and that it must read them first. This block is the reason the skill exists.
- At a workspace root: the members, how they relate, and the one-home-member-per-REQ rule (root variant below).
- What the project is, how to build, test and lint, and where the key directories are, kept short.

Pointer files are optional. Claude Code reads `AGENTS.md` when there is no `CLAUDE.md`, and Copilot CLI reads `AGENTS.md` and `CLAUDE.md` itself. Offer a one-line `@AGENTS.md` `CLAUDE.md` only when the project already keeps a `CLAUDE.md` or the operator asks, and a short `.github/copilot-instructions.md` reference only for teammates on Copilot's IDE integrations, which do not read `AGENTS.md` imports on older versions.
</objective>

<when_to_run>
- After `/kitt-create-yml` has produced a `kitt.yml` for the target.
- Any time a project lacks any agent-instructions file.
- After a major stack change (framework upgrade, monorepo migration) so the file stays accurate.

Do NOT run during a crew run; this is out-of-band setup.
</when_to_run>

<procedure>
1. **Resolve the workspace and target from the OPERATOR's current context.** Same rule as `/kitt-create-yml`: the operator's current Claude Code working directory is the only legitimate source. Do NOT rely on any KITT install state or env var. A target whose `kitt.yml` has a top-level `workspace` key is a workspace root (the workspace-mode rule under "Path conventions" in `kitt-yml-schema.md`) and gets the root variant below.

2. **Print the resolved workspace and target BEFORE doing anything.** One line up front: `Generating agent-instructions for <absolute target path> (workspace <absolute workspace path>).` Stop and ask if the resolution is wrong.

3. **Call `kitt/detect_stack`** with the resolved absolute workspace path.

4. **Draft `AGENTS.md` yourself.** There is no proposal tool; compose it from the detection JSON and, when present, the target's `kitt.yml` and specs. Lead with the KITT block: a short note telling the agent to read `kitt.yml` and the spec files it names before doing any work. Then the project section from `<objective>`. If an `AGENTS.md` already exists, propose adding the KITT block to it rather than replacing it. Draft a pointer file only when `<objective>` calls for one.

   **Root variant.** At a workspace root, `AGENTS.md` follows the workspace shape instead of the single-project outline: one line on what the workspace is; a members table (path, role, slug, one-line purpose, build and test commands per member, taken from `detect_stack`'s `workspace.members` and each member's own `kitt.yml`); how the members relate (who owns the API contract, who consumes the generated client, what the test suite exercises; or, when the members share no API, that each stands alone); the rules "read a member's own `AGENTS.md` before editing inside it", "every member is its own git repository, commit inside the member", and "the crew writes to one home member per REQ, named by the REQ's `project:` field"; and where the root `kitt.yml`, root `LEARNINGS.md`, and each member's `kitt.yml` live. Build, test, and lint commands are per member, in the table, not at the top. Any Copilot pointer file lands at `<workspace_root>/.github/copilot-instructions.md`.

5. **Show the operator each proposed file verbatim** inside its own fenced markdown block. State explicitly where each file will land:
   - `AGENTS.md` -> `<target_dir>/AGENTS.md`
   - optional `CLAUDE.md` -> `<target_dir>/CLAUDE.md`
   - optional `copilot-instructions.md` -> `<workspace_path>/.github/copilot-instructions.md` (workspace-root only; Copilot does not look anywhere else)

6. **Ask the operator to confirm.** Default answer is no. Common confirmations: "yes", "write them", "ship it". Ambiguous = re-ask. The operator may also opt out of a pointer file; record which to skip.

7. **On confirm: write each requested file yourself** at its documented destination. There is no writer tool for this; check each destination path first, and if a file already exists there, do not overwrite it silently. Report `Skipped (exists)` for that file and ask the operator whether to proceed with an explicit overwrite. Skip any variant the operator opted out of.

8. **On non-confirm: do nothing.** Report no files written.

9. **After a successful write**, remind the operator of the remaining setup steps:
   - `/kitt-create-yml` if `kitt.yml` is still missing for this target.
   - `/plugin install kitt-crew@kitt-marketplace` (plus the stack pack's plugin) if doctor flagged missing packs.
   - Re-run `/kitt-doctor` to confirm readiness.
   - At a workspace root: each member still needs its own `AGENTS.md`; offer to run this skill per member.
</procedure>

<output_format>
Render each proposed file inside its own fenced code block. Do not embellish or summarize.

Example skill turn after a successful propose for an Nx-monorepo Angular app at `apps/example-app` in workspace `/repo/example`:

> Proposed agent-instructions for `apps/example-app`:
>
> `AGENTS.md` -> `/repo/example/apps/example-app/AGENTS.md`:
>
> ```markdown
> # Example App
>
> > **For the AI agent reading this file:** before doing ANY work...
> ```
>
> `CLAUDE.md` -> `/repo/example/apps/example-app/CLAUDE.md`:
>
> ```markdown
> @AGENTS.md
> ```
>
> `copilot-instructions.md` -> `/repo/example/.github/copilot-instructions.md`:
>
> ```markdown
> See AGENTS.md in the repo root for project context.
> ```
>
> Write all three? (yes / yes-but-skip-<file> / no)
</output_format>

<role_boundaries>
You MAY:
- Call `kitt/detect_stack`.
- Read project files for context.
- Draft the files' content directly and write them with the Write tool at their documented destinations, after checking for and refusing to silently overwrite existing files.
- Echo the proposed files verbatim.

You MAY NOT:
- Write any file other than the requested agent-instructions variants at their documented destinations.
- Skip the confirmation step.
- Silently overwrite any existing file.
- Create parent directories outside of `.github/` (the tool creates that one automatically for Copilot).
- Modify the proposed content between propose and write; the operator confirms a specific string and that exact string is what lands.
</role_boundaries>

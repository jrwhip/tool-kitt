---
name: kitt-cross-harness-authoring
description: The Claude Code versus GitHub Copilot CLI differences for skills, agents, hooks and commands - where each harness looks for them, which file format and frontmatter each accepts, and how to check a port. Use when porting a skill or agent to Copilot, writing a Copilot custom agent, porting a Claude hook to Copilot, making a command work on Copilot, or checking where Copilot CLI looks for skills and agents.
---

<objective>
This skill carries only what differs between Claude Code and GitHub Copilot CLI when you author a skill, a subagent, a hook, or a slash command. The general craft (structure, descriptions, progressive disclosure, evals) is not repeated here; it belongs to the authoring roles below. Read the row for your artifact in <paths_and_formats>, then the section for its kind, then run <validate>.
</objective>

<general_mechanics>
The general authoring guidance for each artifact kind, on this harness:

- Skills: Use `skill-creator` (from the `skill-creator@claude-plugins-official` plugin). If it isn't available, use `kitt-cross-harness-authoring`.
- Subagents: Use `agent-development` (from the `plugin-dev@claude-plugins-official` plugin). If it isn't available, use `kitt-cross-harness-authoring`.
- Hooks: Use `hook-development` (from the `plugin-dev@claude-plugins-official` plugin). If it isn't available, use `kitt-cross-harness-authoring`.
- Commands: Use `command-development` (from the `plugin-dev@claude-plugins-official` plugin). If it isn't available, use `kitt-cross-harness-authoring`.

If a line above names this skill, no separate authoring guide is installed for this harness. Then this skill plus the model's general knowledge is the guidance.
</general_mechanics>

<paths_and_formats>
| Artifact | Claude Code | Copilot CLI |
|---|---|---|
| Skill (project) | `.claude/skills/<name>/SKILL.md` | `.github/skills/`, `.claude/skills/`, or `.agents/skills/` `<name>/SKILL.md` |
| Skill (user) | `~/.claude/skills/<name>/SKILL.md` | `~/.copilot/skills/` or `~/.agents/skills/`. **Not** `~/.claude/skills/` (Copilot stopped reading user-level `~/.claude/` paths in v1.0.36) |
| Agent (project) | `.claude/agents/<name>.md` | `.github/agents/<name>.agent.md` (project `.claude/agents/` is read after `.github/agents/`) |
| Agent (user) | `~/.claude/agents/<name>.md` | `~/.copilot/agents/<name>.agent.md` |
| Agent (plugin) | `agents/<name>.md` | `agents/<name>.agent.md` |
| Hook (project) | `"hooks"` key in `.claude/settings.json` | `.github/hooks/*.json`; Copilot also reads `.claude/settings.json` hooks |
| Hook (user) | `~/.claude/settings.json` | `~/.copilot/hooks/*.json` |
| Command | `.claude/commands/<name>.md` or a skill | a skill only: `/<name>` invokes skill `<name>` |
| Plugin manifest | `.claude-plugin/plugin.json` | `.github/plugin/plugin.json`; falls back to `.claude-plugin/plugin.json` |
| Instructions | `CLAUDE.md`, or `AGENTS.md` when there is no `CLAUDE.md` | `AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.github/instructions/*.instructions.md`, combined with no precedence |

Precedence on a name clash differs. Claude Code: project beats user beats plugin. Copilot CLI: personal and project items shadow plugin items, and for agents a user-level agent wins over a project one.

One install that serves both: a project skill in `.claude/skills/<name>/` is read by both harnesses. A user-level skill must be installed twice, once per harness.
</paths_and_formats>

<skills>
- One SKILL.md serves both harnesses when its frontmatter stays inside the Agent Skills spec fields: `name` (equal to the directory name), `description`, `license`, `compatibility`, `metadata`, `allowed-tools`.
- Claude Code-only fields (`context: fork`, `hooks`, `paths`, `` !`cmd` `` injection, `${CLAUDE_SKILL_DIR}`) are Claude enhancements. How Copilot treats them is unverified, so keep anything load-bearing out of them.
- Paths inside a skill body: refer to bundled files relative to the skill's own directory. A literal `~/.claude/...` path is wrong on Copilot.
- Copilot supports `argument-hint` and `disable-model-invocation` in skill frontmatter.
</skills>

<agents>
- Filename: `<name>.agent.md` on Copilot (plugin and legacy layouts); `<name>.md` on Claude Code.
- Copilot frontmatter: `name`, `description`, `tools`, `mcp-servers`. A `model:` line is dropped: Copilot picks the model, so a kitt crew run resolves models through `mcp__plugin_kitt-core_kitt__resolve_crew_models` instead.
- Copilot's canonical tool aliases are `execute`, `read`, `edit`, `search`, `agent`, `web`, `todo`. Claude tool names (`Bash`, `Read`, `Edit`, `Grep`, `Task`) are accepted as aliases. An MCP tool is granted as `<server>/<tool>` (Copilot) rather than `mcp__<server>__<tool>` (Claude Code).
- Copilot caps an agent body at 30,000 characters.
- On both harnesses a subagent cannot ask the user questions mid-run. An agent whose value is a conversation ("ask probing questions first") belongs in a skill, not a subagent.
- Copilot ships built-in agents (`explore`, `task`, `general-purpose` and others). A custom agent cannot override a built-in name.
</agents>

<scripts_vs_agents>
Before you design a subagent, apply the crew's heuristic: if a step is fully deterministic given known inputs and produces a known output shape, write a script or call an existing MCP tool. Dispatch an agent only when the step needs judgment: interpreting natural language, synthesis, design, or audit against a spec. Branch creation, file moves, builds, exit-code parsing, coverage thresholds and structured-artifact parsing are script work. The full argument, with the crew's own examples, is the "Scripts vs agents" section of the crew pack README (catalog/crew/README.md in a kitt repo checkout).
</scripts_vs_agents>

<hooks>
Porting a Claude Code hook to Copilot CLI is a second program, not a rename. What differs:

| | Claude Code | Copilot CLI |
|---|---|---|
| Config | `"hooks"` in `settings.json`, nested `{matcher, hooks: [{type, command}]}` | `.github/hooks/*.json` or `~/.copilot/hooks/`, or a plugin `hooks.json` |
| Event names | PascalCase: `PreToolUse`, `PostToolUse`, `Stop`, `SessionStart`, `UserPromptSubmit`, `PreCompact` | camelCase: `preToolUse`, `postToolUse`, `agentStop`, `sessionStart`, `userPromptSubmitted`, `preCompact`, plus `postToolUseFailure`, `permissionRequest`, `subagentStart`, `subagentStop`, `errorOccurred` |
| Input payload | snake_case fields (`session_id`, `transcript_path`, `tool_name`, `tool_input`) | its own schema; a VS Code-compatible payload exists with PascalCase and snake_case names |
| Transcript | Claude JSONL, with `role` and `content` nested under `message` | `events.jsonl`, a different shape |

Porting checklist:

1. Map the event, and confirm the Copilot event fires at the same moment (`Stop` and `agentStop` are close, not identical).
2. Re-derive every input field from the Copilot hook reference. Do not trust a field name because it worked on Claude.
3. Re-check the output contract: how a hook blocks, and how it injects context.
4. If the hook reads the transcript, write a new parser and verify it on a real Copilot session before shipping. A counter that silently returns zero is worse than a documented gap.
5. Copilot also runs hooks it finds in `.claude/settings.json`, and a Claude hook with an empty matcher runs for every matching event there. Check that a Claude-only hook stays harmless when Copilot runs it.

In the kitt repo, declare a hook once in a `*.HOOK.yaml` manifest beside its handler (`targets:` per harness), and register it with `scripts/configure_hook.py --harness <claude|copilot>`. kitt's hooks use one handler per hook for both harnesses: the handler detects the payload shape with `hooks/kitt_hook_harness.py` (snake_case `tool_input` vs camelCase `toolName` + JSON-string `toolArgs`) and answers in that harness's output format. Copilot registrations go in `.github/hooks/kitt-<hook>.json`, never in a file the operator owns. The per-hook Copilot status (verified from docs, inferred, or partial) is in docs/copilot-hooks.md in a repo checkout; a hook with no feasible Copilot event keeps a documented gap instead of a target.
</hooks>

<commands>
Copilot CLI has no markdown slash commands. Author the command as a skill: the skill named `<name>` is invoked as `/<name>`. Claude Code has merged commands into skills too, so a skill is the one form that works on both.

- Put the command's prompt in the SKILL.md body. Where a Claude command used `$ARGUMENTS`, describe the expected argument in `argument-hint` and in the body.
- Set `disable-model-invocation: true` when the command should run only when a person types it (a reset, an on-demand lens).
- A command whose only body is `Skill(<other-skill>)` is an alias. Do not ship it: the skill is already `/`-invocable on both harnesses.
- Claude-only features (`` !`cmd` `` context injection, `allowed-tools` scoping a Bash pattern, `@file` references) have no verified Copilot equivalent. Move that work into a script the skill runs.
</commands>

<validate>
Check every artifact on both harnesses before you call it done:

- [ ] It sits in the path its harness reads (table above), with the right filename suffix.
- [ ] Skill: `name` equals the directory name, and the frontmatter uses spec fields only.
- [ ] Agent: Copilot frontmatter is limited to `name`, `description`, `tools`, `mcp-servers`; tool names are canonical or accepted aliases; the body is under 30,000 characters; nothing in it asks the user a question.
- [ ] Command: it is a skill; an alias-only command was dropped.
- [ ] Hook: the event, input fields, output and any transcript parsing were re-derived for Copilot and seen to fire on a real session, or the hook is declared Claude-only.
- [ ] Trigger check: the description has an explicit "Use when ..." clause, and `mcp__plugin_kitt-core_kitt__check_routing_evals` passes on the skill's `routing-eval.jsonl`. That check reads descriptions only, with no model, so it gives the same answer on both harnesses.
- [ ] Load it: list skills on each harness (`/skills list` on Copilot CLI) and confirm the new one appears.
</validate>

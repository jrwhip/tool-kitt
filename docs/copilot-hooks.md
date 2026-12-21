# kitt hooks on GitHub Copilot CLI

kitt ships five hooks: git-branch-guard, approval-guard, prompt-log,
capture-skill-trigger and token-usage. Each one runs on Claude Code and on GitHub Copilot CLI
from the same handler. The `kitt-configure-*` commands ship to Copilot as
skills of the same name, so `/kitt-configure-git-guard` works on both.

This page sets out what Copilot's hook system provides (with sources), how
each kitt hook uses it, and what is still a gap. Each fact is marked:

- **[doc]** stated in GitHub's documentation (sources below).
- **[inferred]** not stated by GitHub. Taken from GitHub examples,
  third-party parsers, or reasoning from the documented behavior.
- **[untested]** none of this has been run on a live Copilot CLI session
  yet. The handlers are tested against payloads built from the documented
  schemas (`tests/fixtures/hook_payloads/`), not against captured ones.

## Status per hook

| Hook | Copilot event | Status | Why |
|---|---|---|---|
| git-branch-guard | `preToolUse` | **Works** (bash only) | The payload and the deny output are documented. A command `preToolUse` hook fails closed. The handler is a bash + `jq` script, so it registers no `powershell` command, and native Windows sessions do not run it. |
| approval-guard | `preToolUse` | **Works** (file tool arguments inferred) | The payload and the deny output are documented, and so are the tool names `create`, `edit`, `str_replace_editor` and `apply_patch`. Their argument names are not, so the handler reads both Claude's and the likely Copilot spellings. It catches its own errors and allows the call, because a crash would deny every tool call. |
| capture-skill-trigger | `postToolUse` | **Works** | `postToolUse` documents a top-level `additionalContext`, which does not block. The handler counts calls itself, so it reads no transcript. |
| prompt-log | `agentStop` | **Partial** (best effort) | `transcriptPath` is documented, but the transcript's format is not. The handler reads the `events.jsonl` shape that third-party parsers describe, and writes nothing if the shape does not match. |
| token-usage | `postToolUse` | **Partial** | Copilot's hook payloads carry no token counts. The handler records per-tool calls (exact) and result sizes (exact characters, tokens estimated). Session totals are stored as `null`, never as zero. |

## Copilot CLI hook system: the facts kitt relies on

### Where hooks are loaded from

- Repository: `.github/hooks/*.json`, read when the CLI starts. **[doc]**
  [use-hooks], [hooks-ref]
- User: `~/.copilot/hooks/*.json`, or `$COPILOT_HOME/hooks/` if that is
  set. **[doc]** [use-hooks], [hooks-ref]
- Copilot also reads `.claude/settings.json` and
  `.claude/settings.local.json` in the repository. **[doc]** [hooks-ref]
- Plugins: a plugin's `hooks.json` or `hooks/hooks.json` is loaded from
  its install directory. Legacy plugins can also point `plugin.json`'s
  `hooks` field at a file. **[doc]** [hooks-ref], [plugin-ref]
- Marketplace plugins install under
  `~/.copilot/installed-plugins/<marketplace>/<plugin>`. **[doc]**
  [plugin-ref]
- Hook configuration changes take effect when the CLI next starts.
  **[doc]** [use-hooks]

kitt writes one file per hook: `.github/hooks/kitt-<hook>.json`, or
`~/.copilot/hooks/kitt-<hook>.json` with `--scope user`. It never edits a
hook file the operator owns. If another file in that directory already
registers the same handler (matched by file name), that entry is updated
where it is rather than duplicated.

kitt does **not** ship a plugin `hooks.json`. Copilot would load it for
every project once the plugin is installed. kitt hooks are opt-in per
project, the same as on Claude Code.

### File schema

```json
{
  "version": 1,
  "hooks": {
    "preToolUse": [
      { "type": "command", "bash": "...", "powershell": "...", "cwd": "...", "env": {}, "timeoutSec": 30 }
    ]
  }
}
```

**[doc]** [hooks-ref], [use-hooks]. `command` is a cross-platform
fallback, `timeout` is an alias for `timeoutSec`, and the default timeout
is 30 seconds. kitt writes `type`, `bash` and, where the handler has a
Windows invocation, `powershell` (`python "<path>"`).

### Events

Copilot CLI's events include `sessionStart`, `sessionEnd`,
`userPromptSubmitted`, `preToolUse`, `postToolUse`, `postToolUseFailure`,
`agentStop`, `subagentStart`, `subagentStop`, `errorOccurred`,
`permissionRequest`, `notification`, `preCompact` and
`userPromptTransformed`. **[doc]** [hooks-ref], [hooks-concepts]

If a hook is registered under a PascalCase name (for example
`PreToolUse`, as Claude Code and Open Plugins write it), Copilot sends it
the snake_case "VS Code compatible" payload instead. **[doc]** [hooks-ref]

### Payloads (camelCase, native)

Every event has `sessionId`, `timestamp` (Unix ms) and `cwd`. **[doc]**
for `sessionStart` and `userPromptSubmitted` [hooks-ref]. **[inferred]**
for the other events, because the reference shows these common fields in
full only on those two.

| Event | Fields kitt reads | Source |
|---|---|---|
| `preToolUse` | `toolName`, `toolArgs` | **[doc]** [hooks-ref]. The reference types `toolArgs` as `unknown`. The tutorial says "Because `toolArgs` is a JSON string, your script must parse it", and its debugging example passes `"toolArgs":"{\"command\":\"ls\"}"` [tutorial], [use-hooks]. kitt accepts both a string and an object. |
| `postToolUse` | `toolName`, `toolArgs`, `toolResult.resultType`, `toolResult.textResultForLlm` | **[doc]** [hooks-ref] |
| `agentStop` | `transcriptPath`, `stopReason` (`"end_turn"`), `stop_hook_active` | **[doc]** [hooks-ref] |
| `userPromptSubmitted` | `prompt` | **[doc]** [hooks-ref] (kitt does not use it) |

The shell tool is called `bash`. **[doc]** [hooks-ref]: PascalCase
payloads rename Copilot's tool names to Claude's (`bash` becomes `Bash`,
`view` becomes `Read`, `task` becomes `Agent`), so the native name is
`bash`. On Windows the shell tool is presumably `powershell`.
**[inferred]**

The VS Code-compatible payload uses `hook_event_name`, `session_id`,
`tool_name`, `tool_input` (parsed from the JSON string when possible),
`tool_result.text_result_for_llm` and `transcript_path`. **[doc]**
[hooks-ref]

### Output (stdout, one JSON object)

- After stripping progress lines, Copilot joins the remaining stdout and
  parses it with one `JSON.parse`. If the result is empty or does not
  parse, the default behavior applies. **[doc]** [hooks-ref]. The
  troubleshooting table also asks for single-line output. [use-hooks]
- **`preToolUse`**: `permissionDecision` is `"allow"`, `"deny"` or
  `"ask"`. `permissionDecisionReason` is required with `deny`.
  `modifiedArgs` is optional. **[doc]** [hooks-ref]. The deny example is
  `{"permissionDecision":"deny","permissionDecisionReason":"..."}` with
  exit 0. [tutorial]
- Command `preToolUse` hooks **fail closed**: a crash or any non-zero
  exit, including exit 2, denies the tool call. Timeouts **fail open**.
  **[doc]** [hooks-ref]
- **`postToolUse`**: `additionalContext` (joined across hooks with a blank
  line, capped at 10 KB) and `modifiedResult`. **[doc]** [hooks-ref]
- **`agentStop`**: `decision` (`"block"` or `"allow"`) and `reason`.
  `"block"` forces another agent turn, using `reason` as the prompt.
  After 8 consecutive blocks the CLI ends the turn anyway. There is no
  `additionalContext` for `agentStop`. **[doc]** [hooks-ref]
- **`userPromptSubmitted`**: command hooks' output is dropped. **[doc]**
  [hooks-ref]
- Copilot does not document whether it honors Claude's nested
  `hookSpecificOutput` for hooks registered from `.claude/settings.json`.
  **[inferred: unknown]**

### Transcript and usage data

- The only transcript fact GitHub documents is the `transcriptPath`
  field on `agentStop` (and `subagentStart`). The file format is not
  documented. [hooks-ref]
- Third-party parsers describe `~/.copilot/session-state/<id>/events.jsonl`
  as one `{"type": ..., "data": {...}}` object per line, with event types
  including `user.message`, `assistant.message` (`data.content`,
  `data.toolRequests`, sometimes `data.outputTokens`),
  `tool.execution_start` and `tool.execution_complete`. Per-model usage
  appears in `session.shutdown` under `data.modelMetrics[*].usage`
  (`inputTokens`, `outputTokens`, `cacheReadTokens`, `cacheWriteTokens`).
  **[inferred]** [tokei], [obol], [gh-aw-spec]. Another parser reads a
  different, flat `tool_use`/`tool_result` layout from the same
  directory [rskim]. That disagreement is why kitt does not build token
  accounting on this file.

## How each kitt hook uses this

All four Python handlers import `hooks/kitt_hook_harness.py`, which sits
beside them. It detects the harness from the payload: `hook_event_name`
means the Claude or VS Code-compatible shape, and camelCase keys such as
`toolName`, `sessionId` or `transcriptPath` mean Copilot's native shape.
It then normalizes the fields and builds the output document for that
harness. `git-branch-guard.sh` does the same detection with `jq`. On
Claude Code, each handler behaves as before, apart from the fixes listed
under "Claude Code changes".

### git-branch-guard (preToolUse, works)

- The handler acts only when `toolName == "bash"`. Copilot documents no
  matcher for camelCase `preToolUse`, so the script filters itself.
- It parses `toolArgs` as a JSON string, or uses it directly if it is an
  object, then reads `.command`. If `toolArgs` does not parse, the script
  stays silent, so the default behavior applies.
- Its decision is `{"permissionDecision":"deny"|"allow","permissionDecisionReason":"..."}`
  on one line, with exit 0.
- Fail closed: if the script crashes (for example, `jq` is missing),
  Copilot denies the call. A timeout (30 s by default) lets the call
  through. **[doc]**
- Gap: the guard is bash only, so its manifest declares `shells: [bash]`
  and no `powershell` command is registered. Native Windows Copilot
  sessions do not run the guard. WSL and Git Bash sessions are
  **[inferred]** to work.

### approval-guard (preToolUse, works)

- The handler filters tool names itself: `bash` and `powershell`, and the
  file tools `edit`, `str_replace_editor`, `create` and `apply_patch`.
  GitHub's hooks reference lists those names and maps them to Claude's
  `Bash`, `Edit` and `Write` in PascalCase payloads. **[doc]** [hooks-ref]
- GitHub does not document the file tools' arguments, so the handler
  reads `path` or `file_path`, `old_str` or `old_string`, `new_str` or
  `new_string`, `file_text` or `content`, and `str_replace_editor`'s
  `command` (`create`, `str_replace`, `insert` with `insert_line`).
  **[inferred]** Each call is applied to the file on disk and the
  frontmatter `approved` value compared before and after. An
  `apply_patch` body in the `*** Begin Patch` format has its hunks
  applied the same way; any other patch text is checked on its added
  lines.
- A `powershell` command (its `command` argument) is read with
  PowerShell's quoting and checked like a `bash` one, plus the cmdlets
  that write a file (`Set-Content`, `Add-Content`, `Out-File`,
  `New-Item -Value`, `Copy-Item`, `Move-Item`) and the call operator
  `&`. **[inferred]**
- A deny is `{"permissionDecision":"deny","permissionDecisionReason":"..."}`
  on one line, with exit 0. An allowed call prints nothing.
- Fails open by design: the handler catches its own errors, allows the
  call and writes a one-line warning to stderr. Copilot denies a call
  whose `preToolUse` hook crashes, and an approval guard that blocks every
  shell command on a bug costs more than the second layer it adds.

### capture-skill-trigger (postToolUse, works)

- `agentStop` can only force another turn, so a nudge there would push
  the agent into a new turn every time the threshold is crossed. Instead
  the hook runs on `postToolUse`: each call adds one to a per-session
  counter in `.github/.capture-skill-hook-state.json`. That file sits next
  to `.github/hooks/`, not inside it, because Copilot loads every
  `.github/hooks/*.json`. When the counter reaches the threshold, the hook
  prints `{"additionalContext": "<nudge>"}` and resets the counter.
- It looks for the capture skill in the `.claude/skills` folders (project
  and user), `.github/skills`, `~/.copilot/skills`, every
  `~/.copilot/installed-plugins/*/*/skills`, and its own plugin
  (`kitt-core` ships `kitt-capture-skill`).

### prompt-log (agentStop, partial)

- The hook reads `transcriptPath` and takes the last `user.message` and
  the last non-empty `assistant.message` (`data.content`). The log entry's
  `msg <n>` is the assistant line's index in that file.
- A transcript in any other shape produces no entry. The hook does not
  guess.
- Why partial: the transcript format is **[inferred]**. Logging the prompt
  alone from `userPromptSubmitted` would rest on documented fields only,
  but the one-line response summary needs the response text, and only the
  transcript has it.

### token-usage (postToolUse, partial)

- Feasible, all from documented fields: `calls` (one per `postToolUse`)
  and `result_chars` (the length of `toolResult.textResultForLlm`), plus
  `result_tokens_est` (characters / 4, the same estimate used on Claude).
- Not feasible: `gen_output_tokens` and the session totals (`input`,
  `output`, `cache_*`, `thinking`). No documented hook payload carries
  token counts. `sessionEnd` has no `transcriptPath`. The only per-turn
  usage source, `events.jsonl`, is undocumented, and its third-party
  readers disagree. A wrong exact-looking number is worse than an honest
  gap, so the session entry records `"harness": "copilot"` and
  `"totals": null`. `token-usage-report.py` adds such sessions to the
  per-tool table and reports "Sessions without token totals: N" instead
  of counting them as zero.

## Registering on Copilot

| Hook | Command-skill | Script |
|---|---|---|
| git-branch-guard | `/kitt-configure-git-guard` | `scripts/configure_git_guard.py --harness copilot` |
| prompt-log | `/kitt-configure-prompt-log` | `scripts/configure_prompt_log.py --harness copilot` |
| capture-skill-trigger | `/kitt-configure-capture-skill-hook` | `scripts/configure_hook.py --hook capture-skill-trigger --harness copilot [--scope user]` |
| token-usage | `/kitt-configure-token-usage-hook` | `scripts/configure_hook.py --hook token-usage --harness copilot [--scope user]` |

The command-skills find the plugin at
`${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core`.
For a direct install, they take the directory two levels above their own
`SKILL.md`. Skills cannot rely on `${PLUGIN_ROOT}`: Copilot documents it
only for MCP server and agent configuration [plugin-ref].

**Using both CLIs in one project:** Copilot also runs the hooks in
`.claude/settings.json` [hooks-ref]. A project that registers a kitt hook
for both harnesses therefore runs it twice on Copilot: once from
`.github/hooks/` with the native payload, and once from
`.claude/settings.json` with the VS Code-compatible payload. The handlers
recognize both payloads. For the second run, whether Copilot honors the
Claude-format output is **[inferred: unknown]**. If you use both CLIs,
register each hook for Claude Code only and rely on the `.claude/` path,
or accept the duplicate run.

## Claude Code changes made along the way

- `git-branch-guard.sh` used to answer `"permissionDecision":"block"`.
  Claude Code's valid values are `allow`, `deny`, `ask` and `defer`
  [claude-hooks], so the guard now answers `"deny"`.
- `BRANCH_GUARD_PATTERN="feature/*|fix/*"`, the documented example, never
  matched: an unquoted `|` inside `[[ ]]` is not alternation. The pattern
  is now split on `|` and each part is matched in turn.
- `prompt-log-hook.py` read `role` and `content` only at the top level of
  each transcript line, but real Claude Code transcripts nest them under
  `message`. `capture-skill-trigger-hook.py` already records this finding.
  The hook now reads both shapes.

## Sources

- [hooks-ref]: GitHub Copilot hooks reference,
  https://docs.github.com/en/copilot/reference/hooks-reference
- [use-hooks]: Using hooks with GitHub Copilot CLI,
  https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/use-hooks
- [tutorial]: Rolling out Copilot CLI hooks for your teams,
  https://docs.github.com/en/copilot/tutorials/copilot-cli-hooks
- [hooks-concepts]: Hooks for GitHub Copilot,
  https://docs.github.com/en/copilot/concepts/customizations/hooks
- [plugin-ref]: GitHub Copilot CLI plugin reference,
  https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference
- [claude-hooks]: Claude Code hooks reference, https://code.claude.com/docs/en/hooks
- [tokei]: llm-tokei Copilot CLI source (third party),
  https://docs.rs/crate/llm-tokei/latest/source/src/sources/copilot_cli.rs
- [obol]: obol-core Copilot transcript parser (third party),
  https://docs.rs/obol-core/0.4.1/src/obol_core/transcript/copilot.rs.html
- [rskim]: rskim Copilot session parser (third party),
  https://docs.rs/crate/rskim/2.3.1/source/src/cmd/session/copilot.rs
- [gh-aw-spec]: Unified Agent Session Specification (GitHub Next),
  https://github.github.com/gh-aw/specs/unified-agent-session-specification/

The documentation was read through cached copies dated October and
November 2026.

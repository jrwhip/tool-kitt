# kitt-core hooks

Hooks that run on lifecycle events during an AI CLI session. This
infrastructure ships in the `kitt-core` plugin, alongside the MCP server:
`configure_hook.py` needs the bundled `kitt` package to render
registrations, and `kitt-core` is the one plugin guaranteed to carry a
server bundle for it to run inside via `uv run --project`. This directory
is the machinery hooks are authored *for*. To author one: Use `hook-development` (from the `plugin-dev@claude-plugins-official` plugin). If it isn't available, use `kitt-cross-harness-authoring`.
The Copilot hook format and porting notes are in `kitt-cross-harness-authoring`.

**Scope:** `[CLAUDE]` and `[COPILOT]`. Every hook ships to both Claude Code and GitHub Copilot CLI. Each handler detects which harness called it from the payload shape (`kitt_hook_harness.py` in this directory: Claude's snake_case `tool_name`/`tool_input` versus Copilot's camelCase `toolName` plus a JSON-string `toolArgs`) and answers in that harness's output format. On Copilot the `kitt-configure-*` commands ship as skills of the same name and register into `.github/hooks/kitt-<hook>.json`. Two hooks are partial on Copilot: token-usage, because Copilot's hook payloads carry no token counts, and prompt-log, because Copilot's transcript format is undocumented. The per-hook status, the documented facts each port relies on, and their sources are in the Copilot hooks doc (docs/copilot-hooks.md in a repo checkout).

Porting a Claude hook to another CLI is not a config change: the event name, config file, input field casing, output schema, and (for anything that reads the transcript) the transcript format all differ, and none of them are things another CLI's own comments should be trusted to describe accurately. Budget a port as a second program, not a rename.

## Available hooks

| Hook | Claude Code event | Copilot CLI event | Purpose |
|---|---|---|---|
| [`prompt-log-hook.py`](#prompt-log-hookpy) | Stop | agentStop (partial) | Append a one-line per-turn summary to the project's `PROMPT_LOG.md` |
| [`git-branch-guard.sh`](#git-branch-guardsh) | PreToolUse | preToolUse (bash only) | Block `git commit` and `git push` when the current branch does not match an allowed pattern |
| [`approval-guard-hook.py`](#approval-guard-hookpy) | PreToolUse | preToolUse | Deny tool calls that write a requirement's `approved:` stamp or run `approve-reqs` |
| [`capture-skill-trigger-hook.py`](#capture-skill-trigger-hookpy) | Stop | postToolUse | Nudge the agent to consider running `kitt-capture-skill` once a session crosses a tool-call threshold |
| [`token-usage-hook.py`](#token-usage-hookpy) | Stop | postToolUse (partial) | Record the session's per-tool token attribution into `~/.kitt/token-usage.json` (names, counts, token figures only) |

Each ships a parameterized standalone configure command that idempotently registers the hook. On Copilot CLI the command is a skill of the same name. Its registration script takes `--harness copilot` and writes `.github/hooks/kitt-<hook>.json`, a file owned by kitt, so your own `.github/hooks/*.json` files are never rewritten:

- `/kitt-configure-prompt-log` (markdown source: `commands/kitt-configure-prompt-log.md`, registration script: `scripts/configure_prompt_log.py`) → `.claude/settings.json` | `.github/hooks/kitt-prompt-log.json`
- `/kitt-configure-git-guard` (markdown source: `commands/kitt-configure-git-guard.md`, registration script: `scripts/configure_git_guard.py`) → `.claude/settings.json` | `.github/hooks/kitt-git-branch-guard.json`
- `/kitt-configure-approval-guard` (markdown source: `commands/kitt-configure-approval-guard.md`) → `.claude/settings.json` | `.github/hooks/kitt-approval-guard.json`
- `/kitt-configure-capture-skill-hook` (markdown source: `commands/kitt-configure-capture-skill-hook.md`) → `.claude/settings.json` | `.github/hooks/kitt-capture-skill-trigger.json`
- `/kitt-configure-token-usage-hook` (markdown source: `commands/kitt-configure-token-usage-hook.md`) → `.claude/settings.json` | `.github/hooks/kitt-token-usage.json`

`configure_hook.py` also takes `--scope user`, which writes `~/.claude/settings.json` or `~/.copilot/hooks/kitt-<hook>.json` (`$COPILOT_HOME` is honored).

**Using both CLIs in one project:** Copilot CLI also runs the hooks it finds in `.claude/settings.json`. A hook registered for both harnesses therefore runs twice on Copilot. The handlers recognize both payloads, but register each hook for one harness per project unless the duplicate run is acceptable.

The approval-guard, capture-skill and token-usage commands shell out to the **one** generic registration script, `scripts/configure_hook.py`, which reads the declarative manifest described below. `configure_prompt_log.py` and `configure_git_guard.py` remain bespoke because they do more than register a hook (rewriting `permissions` entries, seeding `PROMPT_LOG.md`); their wiring is still declared in a `HOOK.yaml` so the entry shape has a single definition.

## Declarative hook manifests (`*.HOOK.yaml`)

Each hook declares its wiring once, beside its handler:

```yaml
name: capture-skill-trigger
description: Nudge the agent to consider running kitt-capture-skill ...
handler: capture-skill-trigger-hook.py
targets:
  claude:
    event: Stop
    matcher: ""
  copilot:
    event: postToolUse
```

`src/kitt/hook_manifest.py` renders each target into the exact entry its CLI expects (Claude's nested `{matcher, hooks: [{type, command}]}` in `.claude/settings.json`, and Copilot's flat `{type, bash, powershell}` under `{"version": 1, "hooks": {...}}` in `.github/hooks/kitt-<hook>.json`). A Copilot target may declare `shells: [bash]` when its handler has no Windows invocation, as `git-branch-guard` does. This is the same author-once pattern `conversion_manifest.py` already applies to commands and agents. `scripts/configure_hook.py` imports it directly; the manual-fallback JSON below remains as a wire-it-up-by-hand option, not a workaround for a missing module.

Registration is an **upsert by identity**: an existing entry is located by the handler *filename* appearing in its command string, not by exact command text. On Copilot the search covers every `*.json` file in the hooks directory, so a registration written under another file name is updated where it is. A hook whose absolute path changed (pipx reinstall, editable → wheel, moved catalog) is reconciled in place rather than appended next to its own stale twin, so re-running `--init` can never duplicate a registration.

Use `python3 scripts/configure_hook.py --list` to see every declared hook and its targets.

The crew pack's `kitt-run-crew` skill offers the prompt-log and git-guard hooks during project setup, and the approval guard on a project that pre-approves its requirements. See its `<project_setup>` section for how the crew integrates them.

### `prompt-log-hook.py`

Appends one structured entry per turn to a prompt log file. Useful for long-running or unattended sessions where you want a skimmable record of what was asked and what the assistant did, separate from the full transcript.

Each entry looks like:

```
---

**[2026-04-09 | a1b2c3d4 | msg 47] <user message on one line>**
> <one-line summary extracted from the assistant's response>
```

The fields are: `YYYY-MM-DD | <8-char-session-id> | msg <message-index>`. The 8-character session ID is the leading prefix of the full session ID. The message index is the position of the assistant turn in the JSONL transcript, suitable for a `jq` lookup.

**On Copilot CLI** the hook runs on `agentStop` and reads the transcript at the payload's `transcriptPath`, typically `~/.copilot/session-state/<session-id>/events.jsonl`. It takes the last `user.message` and the last non-empty `assistant.message`. GitHub does not document that file's format, so if the shape does not match, the hook writes nothing.

The summary is extracted by preferring lines that start with common action verbs (Added, Built, Created, Fixed, Moved, Ran, Updated, etc.). If no action line is found, it falls back to the first non-trivial line.

Trivial user messages (`test`, `ping`, `ok`, `yes`, `no`, `go`, `continue`, empty) are skipped so the log stays signal-dense.

#### Looking up the full transcript for an entry

Each Claude Code session writes a JSONL transcript to `~/.claude/projects/<encoded-cwd>/<full-session-id>.jsonl`. To open the exact assistant turn a log entry summarizes:

1. Find the full session filename. The 8-character prefix in the log entry matches the start of the JSONL filename:
   ```bash
   ls ~/.claude/projects/<encoded-cwd>/ | grep ^a1b2c3d4
   ```
2. Jump to the recorded message index with `jq`:
   ```bash
   jq -s '.[47]' ~/.claude/projects/<encoded-cwd>/a1b2c3d4-....jsonl
   ```

This is what differentiates the prompt-log from a plain summary: every line is a navigable pointer back into the full conversation.

#### Install

**Recommended: slash command.** Run `/kitt-configure-prompt-log` (markdown source: `commands/kitt-configure-prompt-log.md`). The command shells out to `scripts/configure_prompt_log.py`, which creates `PROMPT_LOG.md`, registers the Stop hook in `.claude/settings.json`, and is idempotent on re-run. Restart Claude Code afterward for the hook to fire. On Copilot CLI the skill runs `configure_prompt_log.py --harness copilot`, which registers `agentStop` in `.github/hooks/kitt-prompt-log.json`. Restart Copilot CLI afterward.

**Manual fallback.** If you need to wire it up without the slash command, add to `.claude/settings.json` (or `~/.claude/settings.json` for global):

```json
{
  "hooks": {
    "Stop": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "python3 /absolute/path/to/kitt-core/hooks/prompt-log-hook.py"
          }
        ]
      }
    ]
  }
}
```

#### Configuration (environment variables)

All optional.

| Variable | Default | Purpose |
|---|---|---|
| `PROMPT_LOG_PATH` | `$cwd/PROMPT_LOG.md` | Absolute or relative path to the log file. |
| `PROMPT_LOG_CREATE` | unset (off) | Set to `1` to create the log file if missing. With the default behavior, the hook is a silent no-op in directories that do not already have a `PROMPT_LOG.md`. |

#### Opt-in behavior

The hook is designed to be safe to install globally. If the target log file does not exist and `PROMPT_LOG_CREATE` is not set to `1`, the hook exits silently without doing anything. You opt in by either:

1. Creating a `PROMPT_LOG.md` file in a project directory, or
2. Setting `PROMPT_LOG_CREATE=1` in that project's settings env or in your shell.

This means you can have the hook wired up globally and it will only fire in projects that want it.

#### Output sink for the log

The log is append-only plaintext markdown. Review it with any markdown viewer, grep it for specific actions, or use it as input to a pattern-extraction pass over a long migration run. It is not a replacement for the full transcript; it's a skimmable index over it.

### `git-branch-guard.sh`

Blocks `git commit` and `git push` when the current branch does not match an allowed pattern. The default pattern is `feature/*`, so commit and push are allowed only on branches whose names start with `feature/`. All other Bash commands pass through unaffected.

The hook reads the `Bash` tool's intended command from the PreToolUse payload, parses it for `git commit` / `git push`, runs `git branch --show-current` (honoring `-C <dir>` if present), and returns a JSON decision document the harness uses to allow or deny the call. On Claude Code that is `hookSpecificOutput.permissionDecision`. On Copilot CLI (`preToolUse`) it is a top-level `permissionDecision` with `permissionDecisionReason`, read from the `bash` tool's JSON-string `toolArgs`. On Copilot a crash denies the call and a timeout allows it. The guard registers no PowerShell command, so native Windows Copilot sessions do not run it. A blocked call surfaces a clear reason back to the conversation:

```
git commit/push blocked: branch main does not match pattern feature/*
```

#### Install

**Recommended: slash command.** Run `/kitt-configure-git-guard` (markdown source: `commands/kitt-configure-git-guard.md`). The command shells out to `scripts/configure_git_guard.py`, which makes the guard executable, strips conflicting `Bash(git commit *)` / `Bash(git push *)` entries from `permissions.allow` and `permissions.deny` (the hook supersedes them with branch-conditional logic), and registers the PreToolUse hook in `.claude/settings.json`. Idempotent on re-run. Restart Claude Code afterward for the hook to fire. On Copilot CLI the skill runs `configure_git_guard.py --harness copilot`, which registers `preToolUse` in `.github/hooks/kitt-git-branch-guard.json`.

**Manual fallback.** If you need to wire it up without the slash command, add to `.claude/settings.json`:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "bash /absolute/path/to/kitt-core/hooks/git-branch-guard.sh"
          }
        ]
      }
    ]
  }
}
```

When wiring manually, also remove any `Bash(git commit *)` and `Bash(git push *)` entries from `permissions.allow` and `permissions.deny`. The hook is the source of truth for that decision; static permission rules covering the same commands will fight it.

#### Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `BRANCH_GUARD_PATTERN` | `feature/*` | Bash glob pattern. `\|` separates alternatives, and each one is matched separately. Branches matching any alternative are allowed; everything else is blocked. Examples: `feature/*`, `feature/*\|fix/*`, `release/*`, `*` (allow all, useful for temporary disable). |

Set in your shell or in the project's `.claude/settings.json` `env` block.

#### Why a hook instead of a static permission rule

The static permission entries `Bash(git commit *)` and `Bash(git push *)` are unconditional. They cannot say "allow this command only on certain branches." Moving the rule into a PreToolUse hook lets the harness check the branch at the moment of the call, which is the only point at which the answer is reliably correct. The configure script removes any prior static rules covering the same commands so the two layers do not fight.

#### Dependencies

The script uses `jq` to parse the hook payload. Install with `brew install jq` on macOS or your distribution's package manager on Linux.

### `approval-guard-hook.py`

For projects whose `kitt.yml` sets `crew.gates.req_review: pre_approved`. The operator records a requirement's approval with `approve-reqs.sh`, which confirms each file on a real terminal and writes `approved: sha256:<hex>` into its frontmatter. Neither a model's shell tool nor a command the operator types with `!` in the session has one, so the operator runs it in a separate terminal window. The terminal confirmation blocks a model's shell tool from running the script; this hook is the second layer, on the model's ordinary routes to writing a stamp. It denies:

- a file-writing tool call (Claude Code `Edit`, `MultiEdit`, `Write`; Copilot CLI `edit`, `str_replace_editor` with any `command`, `create`, `apply_patch`) on a `.md` path that sets the frontmatter `approved` value to anything other than what the file holds. The hook reads the file (a missing file is empty), applies the call to it, and compares the `approved` value before and after, reading the key quoted or unquoted, at any indentation, with its continuation lines; a key line is the key followed by a colon that ends the line or is followed by whitespace, so `approved:x: y` is a different key. A call that keeps or removes the stamp passes; one that adds a stamp or changes only its hash is denied. An `apply_patch` section that moves a file (`*** Move to:`) counts when its source or its destination is a `.md` path, and compares the destination's current text with the patched source. When the text after the call cannot be computed (the replaced text is not in the file, the file cannot be read, a patch whose hunks do not apply), the call is denied if its text carries an `approved` key line or a `sha256:` or 64-hex token;
- a shell command that runs the approve command. The hook splits the command on `;`, `&&`, `||`, `|`, `&`, newlines, parentheses, `$(...)` and backticks, cuts out each heredoc body (`<<EOF`, `<<-EOF`, `<<'EOF'`, `<<"EOF"`, any delimiter word) with the segment it feeds, skips leading `VAR=value` assignments and wrappers (`script` with its flags and output file, `bash`/`sh`/`zsh`, `source` and `.`, `exec`, `env`, `sudo`, `doas`, `nohup`, `nice` with `-n N`, `stdbuf` with its `-i`/`-o`/`-e` modes, `caffeinate` with its flags, `time`, `timeout` and its duration, `xargs`, `command`, `uv run`, `uvx` and `uv tool run` with their options), and denies a segment whose command is `approve-reqs.sh` (by basename, a substitution that names it, or a variable assigned such a substitution earlier in the command, as in the approve line `s=$(find … approve-reqs.sh …); … "$s" <path>@<hash>`) or `kitt approve-reqs` (past kitt's top-level options, `-w`/`--workspace` and `--catalog` with their values, flags and `--option=value`), a `-c` string or a heredoc fed to `bash`/`sh`/`zsh`, a `script` command string (`-c` alone or in a cluster such as `-qc`, `--command X`, `--command=X`), the words after `eval` or `watch` (past `-n`/`--interval` and its value, and flags) read as one command string, or the command a `find` action (`-exec`, `-execdir`, `-ok`, `-okdir`, up to its `;` or `+`) runs, that holds such a segment, a `python -m kitt.cli approve-reqs`, or `python`/`node`/`perl`/`ruby` code whose text names `approve_reqs`: a `-c`/`-e` string, or a heredoc the interpreter reads on stdin (`-` or no script argument, as in `uv run python - <<'PY'`). A command that only names, reads or syntax-checks the script, such as `grep -rn approve_reqs src`, `cat .../approve-reqs.sh`, `bash -n approve-reqs.sh` or `git commit -m "approve-reqs docs"`, passes, as do `--help` and `--dry-run` given to `approve-reqs.sh` or `kitt approve-reqs`, which stamp nothing; after a bare `--` those words are file names, so `kitt approve-reqs -- --dry-run R.md` is denied;
- a shell command that writes into a `.md` file (a redirect onto a `.md` file or a temp name holding `.md.`, `tee`, an in-place `sed` or `perl` edit such as `sed -i`, `sed -i.bak`, `sed -i ''`, `sed --in-place=SUFFIX`, `perl -i.bak -pe` or `perl -0pi`, `mv`, `cp`, `install`, `ln -f` or `rsync` whose destination is a `.md` path, `dd of=*.md`, or interpreter code in a `-c`/`-e` string or a heredoc read on stdin that names a `.md` file) and whose text, heredoc bodies included, carries an `approved` key line. A redirect is an operator outside quotes (`>`, `>>`, `>|`, `&>`, `&>>`, with any file descriptor before it) and the word after it, so `git commit -m "rename a -> notes.md"` writes nothing. An `approved` key line is the key, quoted or not, and a colon not followed by a letter, digit, `_` or `-`, found where a line of the written text can start: at the start of a line, after a `\n` or `\r` escape, after a regular expression's `^`, or at the start of a quoted string, as in `sed -i 's/^approved: .*/…/' REQ-1.md` or `echo 'approved: sha256:…' >> REQ-1.md`;
- an in-place `sed` or `perl` edit of a `.md` file whose text holds `approved`, optional spaces or tabs and a colon anywhere, together with a `sha256:` or 64-hex token anywhere, which catches an edit script that writes the key line from mid-command: `sed -i "/^status:/a approved: sha256:…" REQ-1.md`, `sed -i "2i approved: sha256:…" REQ-1.md`, `perl -0pi -e 's/(status: \w+\n)/$1approved: sha256:…\n/' REQ-1.md`.

A digest on its own is not a stamp: `cat > docs/deploy.md <<EOF` with an `image: app@sha256:…` line passes.

Copilot CLI's `powershell` commands are read with PowerShell's quoting (single quotes, backtick escapes) and split on `;`, `|`, `&&`, `||`, newlines, parentheses and braces. A `>` or `>>` outside quotes, with any stream number or `*` before it, makes the next word a redirect target (`2>&1` and the like merge streams and write no file). Each segment gets the shell checks above, after dropping the call operator `&` (dot-sourcing with `.` is a wrapper), with command names compared without regard to case, so `& ./approve-reqs.sh`, `. ./approve-reqs.sh` and `kitt approve-reqs` are denied. Writing markdown also covers `Set-Content`, `Add-Content` and `Out-File` (aliases `sc`, `ac`) with a `.md` argument, `New-Item` with `-Value` and a `.md` path, and `Copy-Item` or `Move-Item` whose destination is a `.md` path.

The deny reason tells the model that approvals are recorded by the operator in a terminal and to ask the operator to run the approve line. Every other call passes with no output, so the harness's own permission prompts are unaffected. On Copilot CLI the handler filters tool names itself, as `git-branch-guard.sh` does.

Commands the operator types with `!` are never checked: they are not tool calls, and Claude Code fires `PreToolUse` only when Claude calls a tool.

**A guardrail, not a seal.** A model that deliberately disguises the command (an encoded string, a script file it wrote earlier, an interpreter one-liner that builds the text) gets past it, and neither this hook nor the terminal confirmation makes a forged stamp impossible. They block the routes a model takes in ordinary work; the operator's own reading of what changed is what catches a deliberate workaround. The shell checks also leave one ordinary edit through: a command that rewrites only the hash of an existing stamp, such as `sed -i 's/<old hex>/<new hex>/' REQ-1.md`, never names `approved` and passes. The file tools' before-and-after comparison still denies the same edit made with `Edit`, `Write` or `apply_patch`.

**Fails open on its own errors.** An internal error, including a payload that does not parse, allows the call and writes a one-line `approval-guard: check skipped, call allowed (...)` warning to stderr. Copilot CLI denies a call when a `preToolUse` hook crashes, so an unhandled bug would otherwise block every shell command.

#### Install

**Recommended: slash command.** Run `/kitt-configure-approval-guard` (markdown source: `commands/kitt-configure-approval-guard.md`). The command shells out to `scripts/configure_hook.py --hook approval-guard --cli claude`, which registers the PreToolUse hook (matcher `Bash|Edit|Write|MultiEdit`) in `.claude/settings.json` and is idempotent on re-run. Restart Claude Code afterward for the hook to fire. On Copilot CLI the skill runs `configure_hook.py --hook approval-guard --harness copilot`, which registers `preToolUse` in `.github/hooks/kitt-approval-guard.json`.

### `capture-skill-trigger-hook.py`

Makes `kitt-capture-skill` fire automatically instead of depending on a trigger phrase or the agent happening to offer proactively. The hook itself does not decide what's worth capturing — that judgment stays in the skill, which is the only thing that can actually read the conversation and weigh it. What the hook adds is unconditional asking: once a session crosses a tool-call threshold since the last check (default 8), it injects a nudge for the agent to run the evaluation now, while the context is still fresh.

On Claude Code the nudge is delivered via `hookSpecificOutput.additionalContext`, not `decision: "block"`. A block would force the agent to resolve the hook's objection before the turn can end, which would immediately re-fire on the next Stop if the agent declined (the same tool calls are still in the transcript). `additionalContext` surfaces the same information without needing to be resolved, so the agent can act on it, defer it, or ignore it without the hook fighting the conversation.

State (how much of the transcript has already been counted toward the threshold) is tracked per session in `.claude/.capture-skill-hook-state.json` — add that path to `.gitignore`, it is ephemeral machine state, not durable content.

**On Copilot CLI** the hook runs on `postToolUse`, not `agentStop`. Copilot's `agentStop` can only `block`, which forces another agent turn. `postToolUse` documents a top-level, non-blocking `additionalContext`. Each `postToolUse` call is one tool call, so the hook counts calls per session in `.github/.capture-skill-hook-state.json`. That file is deliberately outside `.github/hooks/`, because Copilot loads every JSON file there as hook config. The hook emits `{"additionalContext": ...}` when the count reaches the threshold, then resets the count. It reads no transcript. On Copilot it also finds the skill in `.github/skills/`, `~/.copilot/skills/`, any installed Copilot plugin, and its own `kitt-core` plugin.

The hook is a silent no-op wherever no capture-skill is installed — checked at project-local and user-level `.claude/skills/`, under both the KITT-pack name (`kitt-capture-skill`) and the unprefixed `capture-skill` name a real install can carry (confirmed against a live machine still running an install old enough that the skill predates the `kitt-` rename — a name-only check would have made this hook a silent, permanent no-op there). Safe to register globally either way: it never spams a project that has neither name installed.

#### Install

**Recommended: slash command.** Run `/kitt-configure-capture-skill-hook` (markdown source: `commands/kitt-configure-capture-skill-hook.md`). The command shells out to `scripts/configure_hook.py --hook capture-skill-trigger --cli claude`, which registers the Stop hook in `.claude/settings.json` and is idempotent on re-run. Restart Claude Code afterward for the hook to fire.

**Manual fallback.** If you need to wire it up without the slash command, add to `.claude/settings.json` (or `~/.claude/settings.json` for global):

```json
{
  "hooks": {
    "Stop": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "python3 /absolute/path/to/kitt-core/hooks/capture-skill-trigger-hook.py"
          }
        ]
      }
    ]
  }
}
```

#### Configuration (environment variables)

All optional.

| Variable | Default | Purpose |
|---|---|---|
| `CAPTURE_SKILL_HOOK_THRESHOLD` | `8` | Tool calls since the last nudge required to fire again. |
| `CAPTURE_SKILL_HOOK_STATE_PATH` | `$cwd/.claude/.capture-skill-hook-state.json` | Where per-session nudge-checkpoint state is stored. |

#### Why not fully autonomous

This hook stops one step short of writing anything itself: the threshold decides *when to ask*, not *when to write*. That keeps the actual capture gated behind the same judgment `kitt-capture-skill` already applies (real effort, durable, likely to recur) rather than writing on every threshold crossing regardless of whether anything worth keeping happened. Whether a higher-trust project should let the threshold trigger the skill directly with no nudge step is an open design question, not a settled one — the hook is built so either direction is a small change (swap `additionalContext` for a direct invocation instruction, or leave it as-is).

Skill-usage counting is no longer a kitt hook. Claude Code's built-in `/skill-doctor` reports per-skill usage and context cost; Copilot CLI has no equivalent, which was already true while the kitt hook existed (see the skill-usage telemetry doc, docs/skill-usage-telemetry.md in a repo checkout).

### `token-usage-hook.py`

**Claude Code, `Stop` event.** On every turn boundary it re-reads the session transcript and recomputes the whole session's per-tool token attribution into `~/.kitt/token-usage.json` (override with `TOKEN_USAGE_SIDECAR`). Overwrite-on-Stop, so repeated Stop events and resumed sessions never double-count.

What the numbers mean (the handler's docstring is the authority): per-turn `usage` totals are exact; per-tool figures are an attribution — `calls` and `result_chars` are exact, `gen_output_tokens` splits a turn's output across the tools it called, `result_tokens_est` estimates injected context at chars/4. Turns without tool calls land in the `(assistant text)` bucket so per-tool numbers reconcile against the session total.

It stores tool names, counts, and token figures only — never prompt text, tool inputs, file paths, or result bodies. Silent no-op on unparseable payloads, missing transcripts, or unwritable sidecars; safe to register globally.

**Copilot CLI, `postToolUse` event (partial).** Copilot's hook payloads carry no token counts, and its transcript format is undocumented. So on Copilot the hook records only what `postToolUse` documents: `calls` (exact), `result_chars` (exact, from `toolResult.textResultForLlm`) and `result_tokens_est` (characters / 4). The session entry has `"harness": "copilot"` and `"totals": null`, which means unknown, not zero. `gen_output_tokens` stays 0. The report lists such sessions as "Sessions without token totals" instead of folding zeros into the exact totals.

#### Reading the data

`python3 hooks/token-usage-report.py` (the companion reader in this directory) renders the sidecar per session and per tool.

## Provenance

`prompt-log-hook.py` was adapted from a project-specific version authored by a colleague for an internal migration proof of value. The original hardcoded the log file location and included action-verb preferences biased toward that project's agent names. This version is parameterized and stack-agnostic.

`git-branch-guard.sh` was adapted from an internal project scaffolding's `git-branch-guard.sh`. The scaffolding version hardcoded the `feature/*` pattern; this version reads it from `BRANCH_GUARD_PATTERN`.

`capture-skill-trigger-hook.py` is original KITT code, not ported from anywhere and not based on a verified Hermes design precedent — an earlier draft of this doc claimed Hermes triggers autonomous skill-writing on "any run with 5+ tool calls" and that number could not be located in the cloned Hermes source (`hermes-agent/agent/curator.py`, `learn_prompt.py`, or elsewhere) when checked directly. See the perpetual-learning doc (docs/perpetual-learning.md in a repo checkout) and `src/kitt/tools/_curator.py` for KITT's other Hermes ports, which credit specific files rather than a paraphrased number.

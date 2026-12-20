---
description: Register the prompt-log hook (per-turn entries in PROMPT_LOG.md) in this project
---

Register the KITT prompt-log hook in this project. Idempotent; safe to re-run.

{{harness:claude}}
The hook appends one entry to `PROMPT_LOG.md` after every Claude Code response (`Stop` event). Each entry includes the date, an 8-character session ID, the message index in the JSONL transcript, the user prompt collapsed to one line, and a one-line summary of the response. See `hooks/README.md` for full hook documentation.

**Preview without making changes:**

```
! uv run "${CLAUDE_PLUGIN_ROOT}/scripts/configure_prompt_log.py" --dry-run
```

**Apply:**

```
! uv run "${CLAUDE_PLUGIN_ROOT}/scripts/configure_prompt_log.py"
```

**Target a project other than the current directory:**

```
! uv run "${CLAUDE_PLUGIN_ROOT}/scripts/configure_prompt_log.py" --project-root /path/to/project
```

**After running:** Restart Claude Code for the Stop hook to take effect.

**What it does:**

1. Creates `PROMPT_LOG.md` at the project root if missing, with a header that explains the entry format and how to look up the full JSONL transcript for any entry.
2. Reads `.claude/settings.json` (creates it if missing), checks for duplicate hook registration, then appends the Stop hook entry. Existing settings and other hooks are preserved.
{{/harness}}
{{harness:copilot}}
The hook appends one entry to `PROMPT_LOG.md` after every Copilot CLI response (`agentStop` event). Each entry includes the date, an 8-character session ID, the line index of the response in the session transcript, the user prompt collapsed to one line, and a one-line summary of the response.

**Best effort on Copilot:** GitHub documents the `transcriptPath` the hook receives but not that file's format. The hook reads the `events.jsonl` shape (`user.message` / `assistant.message` events); if a Copilot release changes it, the hook writes nothing rather than something wrong.

The registration script lives in the installed `kitt-core` plugin, by default `${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core`. If that directory does not exist (a direct install), the plugin root is the directory two levels above this skill's `SKILL.md`; locate it with `find "${COPILOT_HOME:-$HOME/.copilot}/installed-plugins" -path '*kitt-core/scripts/configure_prompt_log.py'` and substitute it for `KITT_CORE` below.

Run each step with the shell tool, from the project root.

**Preview without making changes:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run "$KITT_CORE/scripts/configure_prompt_log.py" --harness copilot --dry-run
```

**Apply:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run "$KITT_CORE/scripts/configure_prompt_log.py" --harness copilot
```

**Target a project other than the current directory:** append `--project-root /path/to/project`.

**After running:** restart Copilot CLI; hook files are loaded when it starts.

**What it does:**

1. Creates `PROMPT_LOG.md` at the project root if missing, with a header that explains the entry format.
2. Writes (or reconciles) the `agentStop` entry in `.github/hooks/kitt-prompt-log.json`. That file is kitt's own; your other `.github/hooks/*.json` files are never rewritten.

**Do not also register it for Claude Code in the same project if you use both CLIs there:** Copilot CLI also reads hooks from `.claude/settings.json`, so each response would be logged twice on Copilot.
{{/harness}}

**Idempotent.** Re-running is safe. Already-completed steps are skipped and reported as `ok`.

**Required:** [uv](https://docs.astral.sh/uv/) on PATH; `configure_prompt_log.py` is stdlib-only, so `uv run` executes it directly with no project or dependency resolution needed.

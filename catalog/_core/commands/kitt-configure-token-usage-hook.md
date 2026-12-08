---
description: Register the token-usage telemetry hook (per-tool usage into ~/.kitt/token-usage.json) in this project
---

Register the KITT token-usage hook in this project. Idempotent; safe to re-run.

It records tool **names, counts, and token figures only** — never prompt text, tool inputs, file paths, or result bodies — into `~/.kitt/token-usage.json` (override with `TOKEN_USAGE_SIDECAR`).

**Why you need it:** cost per crew run is otherwise a guess. Token usage is reported per model turn, never per tool; this hook joins turns to tool calls so "which tools burned the tokens" is answerable from data instead of estimated after the fact.

{{harness:claude}}
The hook fires at the end of every turn (`Stop`), reads Claude Code's own transcript, and recomputes the session's per-tool token attribution. Per-turn usage totals are exact; per-tool figures are an attribution (a turn's tokens are shared by everything in it), with the estimation rules documented in the handler's docstring. The companion reader renders the sidecar: `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/token-usage-report.py"`.

**Preview without making changes:**

```
! uv run --project "${CLAUDE_PLUGIN_ROOT}/server" python "${CLAUDE_PLUGIN_ROOT}/scripts/configure_hook.py" --hook token-usage --cli claude --dry-run
```

**Apply:**

```
! uv run --project "${CLAUDE_PLUGIN_ROOT}/server" python "${CLAUDE_PLUGIN_ROOT}/scripts/configure_hook.py" --hook token-usage --cli claude
```

After applying, restart the session (hooks load at startup). Verify with `/hooks` or by checking `.claude/settings.json` for the `token-usage-hook.py` entry.
{{/harness}}
{{harness:copilot}}
**Partial on Copilot CLI, by necessity.** Copilot's documented hook payloads carry no token counts, and the transcript format is undocumented, so the hook cannot read per-turn usage there. It runs on `postToolUse` and records what that event documents: per-tool **calls** (exact) and **result size** (exact characters; `result_tokens_est` = characters / 4). Session token totals are stored as `null` (unknown), never as zero, and the report states how many sessions lack them. For exact Copilot totals, use Copilot's own session usage display.

The registration script lives in the installed `kitt-core` plugin, by default `${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core`. If that directory does not exist (a direct install), the plugin root is the directory two levels above this skill's `SKILL.md`; locate it with `find "${COPILOT_HOME:-$HOME/.copilot}/installed-plugins" -path '*kitt-core/scripts/configure_hook.py'` and substitute it for `KITT_CORE` below.

Run each step with the shell tool, from the project root.

**Preview without making changes:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run --project "$KITT_CORE/server" python "$KITT_CORE/scripts/configure_hook.py" --hook token-usage --harness copilot --dry-run
```

**Apply:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run --project "$KITT_CORE/server" python "$KITT_CORE/scripts/configure_hook.py" --hook token-usage --harness copilot
```

**Target a project other than the current directory:** append `--project-root /path/to/project`. **For every project (user level):** append `--scope user` to write `~/.copilot/hooks/kitt-token-usage.json` instead.

After applying, restart Copilot CLI (hook files load at startup) and check `.github/hooks/kitt-token-usage.json`. Read the data with `python3 "$KITT_CORE/hooks/token-usage-report.py"`.
{{/harness}}

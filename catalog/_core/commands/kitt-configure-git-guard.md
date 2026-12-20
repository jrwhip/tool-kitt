---
description: Register the git-branch-guard hook (blocks git commit/push off allowed branches) in this project
---

Register the KITT git-branch-guard hook in this project. Idempotent; safe to re-run.

{{harness:claude}}
The hook runs on `PreToolUse` and intercepts every `Bash` tool call. If the command is `git commit` or `git push` and the current branch does not match the configured pattern (default: `feature/*`), it denies the call with an error message that surfaces back to Claude. All other Bash commands pass through.

**Preview without making changes:**

```
! uv run "${CLAUDE_PLUGIN_ROOT}/scripts/configure_git_guard.py" --dry-run
```

**Apply:**

```
! uv run "${CLAUDE_PLUGIN_ROOT}/scripts/configure_git_guard.py"
```

**Target a project other than the current directory:**

```
! uv run "${CLAUDE_PLUGIN_ROOT}/scripts/configure_git_guard.py" --project-root /path/to/project
```

**After running:** Restart Claude Code for the PreToolUse hook to take effect.

**What it does:**

1. Makes the guard script (`hooks/git-branch-guard.sh`) executable.
2. Reads `.claude/settings.json` (creates it if missing), removes any conflicting `Bash(git commit *)` or `Bash(git push *)` entries from `permissions.allow` / `permissions.deny` (the hook supersedes them with branch-conditional logic), then appends the PreToolUse hook entry. All other settings and hooks are preserved.
{{/harness}}
{{harness:copilot}}
The hook runs on Copilot CLI's `preToolUse` event and inspects every `bash` tool call. If the command is `git commit` or `git push` and the current branch does not match the configured pattern (default: `feature/*`), it answers `{"permissionDecision":"deny","permissionDecisionReason":...}` and Copilot refuses the call. All other tool calls pass through.

The registration script lives in the installed `kitt-core` plugin, by default `${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core`. If that directory does not exist (a direct install), the plugin root is the directory two levels above this skill's `SKILL.md`; locate it with `find "${COPILOT_HOME:-$HOME/.copilot}/installed-plugins" -path '*kitt-core/scripts/configure_git_guard.py'` and substitute it for `KITT_CORE` below.

Run each step with the shell tool, from the project root.

**Preview without making changes:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run "$KITT_CORE/scripts/configure_git_guard.py" --harness copilot --dry-run
```

**Apply:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run "$KITT_CORE/scripts/configure_git_guard.py" --harness copilot
```

**Target a project other than the current directory:** append `--project-root /path/to/project`.

**After running:** restart Copilot CLI; hook files are loaded when it starts.

**What it does:**

1. Makes the guard script (`hooks/git-branch-guard.sh`) executable.
2. Writes (or reconciles) the `preToolUse` entry in `.github/hooks/kitt-git-branch-guard.json`. That file is kitt's own; your other `.github/hooks/*.json` files are never rewritten. If an older registration of the guard exists in another file there, it is updated in place instead of duplicated.

**Not covered on Copilot:** the guard is a bash + `jq` script, so it registers a `bash` command only. Native Windows sessions (PowerShell) do not run it. A `preToolUse` hook that exceeds its timeout (30 s default) is allowed through, per Copilot's documented fail-open timeout behavior.

**Do not also register it for Claude Code in the same project if you use both CLIs there:** Copilot CLI also reads hooks from `.claude/settings.json`, so the guard would run twice on Copilot.
{{/harness}}

**Branch rule (default):**

| Branch | `git commit` | `git push` |
|---|---|---|
| `feature/*` | allowed | allowed |
| anything else | blocked | blocked |

**Customizing the pattern:** the hook honors the `BRANCH_GUARD_PATTERN` environment variable. Set it in your shell profile to allow additional branches. Examples: `feature/*`, `feature/*|fix/*`, `release/*`.

**Idempotent.** Re-running is safe. Already-completed steps are skipped and reported as `ok`.

**Required:** [uv](https://docs.astral.sh/uv/) on PATH; `configure_git_guard.py` is stdlib-only, so `uv run` executes it directly with no project or dependency resolution needed. The guard script itself uses `jq`; install it with `brew install jq` on macOS or your distribution's package manager on Linux.

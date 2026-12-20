---
name: kitt-configure-capture-skill-hook
description: Register the capture-skill-trigger hook (nudges toward skill capture
  after a run of tool calls) in this project
disable-model-invocation: true
---

Register the KITT capture-skill-trigger hook in this project. Idempotent; safe to re-run.

The hook fires after every tool call (Copilot CLI's `postToolUse`). It counts calls per session, and once a threshold is crossed since the last nudge (default 8) it returns an `additionalContext` nudge asking the agent to consider running `kitt-capture-skill` if the stretch of work produced a genuinely hard-won, reusable lesson. It does not capture anything itself and never blocks: Copilot's `agentStop` could only force another turn, so the hook uses `postToolUse`, whose `additionalContext` is non-blocking. It is a silent no-op wherever the capture skill is not installed (the `kitt-core` plugin, `.github/skills/`, `~/.copilot/skills/`, or the `.claude/skills/` folders Copilot also reads).

The registration script lives in the installed `kitt-core` plugin, by default `${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core`. If that directory does not exist (a direct install), the plugin root is the directory two levels above this skill's `SKILL.md`; locate it with `find "${COPILOT_HOME:-$HOME/.copilot}/installed-plugins" -path '*kitt-core/scripts/configure_hook.py'` and substitute it for `KITT_CORE` below.

Run each step with the shell tool, from the project root.

**Preview without making changes:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run --project "$KITT_CORE/server" python "$KITT_CORE/scripts/configure_hook.py" --hook capture-skill-trigger --harness copilot --dry-run
```

**Apply:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run --project "$KITT_CORE/server" python "$KITT_CORE/scripts/configure_hook.py" --hook capture-skill-trigger --harness copilot
```

**Target a project other than the current directory:** append `--project-root /path/to/project`. **For every project (user level):** append `--scope user` to write `~/.copilot/hooks/kitt-capture-skill-trigger.json` instead.

**After running:** restart Copilot CLI; hook files are loaded when it starts.

**What it does:** writes (or reconciles) the `postToolUse` entry in `.github/hooks/kitt-capture-skill-trigger.json`. That file is kitt's own; your other hook files are never rewritten. Per-session counts are kept in `.github/.capture-skill-hook-state.json` (add it to `.gitignore`).

**Customizing the threshold:** the hook honors the `CAPTURE_SKILL_HOOK_THRESHOLD` environment variable (tool calls since the last nudge required to fire again; default 8). Set it in your shell profile.

**Idempotent.** Re-running is safe. Already-registered hooks are reported as unchanged.

**Required:** [uv](https://docs.astral.sh/uv/) on PATH. This command runs `configure_hook.py` inside the `kitt-core` plugin's bundled server environment via `uv run --project`, which resolves the `kitt` package (for `kitt.hook_manifest`) the same way the MCP server itself does; nothing needs to be pip-installed separately.

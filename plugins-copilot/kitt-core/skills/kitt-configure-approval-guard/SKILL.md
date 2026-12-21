---
name: kitt-configure-approval-guard
description: Register the approval-guard hook (denies tool calls that write a requirement
  approval or run approve-reqs) in this project
disable-model-invocation: true
---

Register the KITT approval-guard hook in this project. Idempotent; safe to re-run.

For projects whose `kitt.yml` sets `crew.gates.req_review: pre_approved`. The operator records each requirement's approval with `approve-reqs.sh`, which confirms on the terminal and writes `approved: sha256:<hex>` into the file. The terminal confirmation blocks a model's shell tool from running that script; this hook adds a second layer on the model's ordinary routes to a stamp. It denies a file-writing tool call that adds or changes an `approved` line in a `.md` file, and a shell command that names `approve-reqs` or carries both `approved` and `sha256:`, telling the model to ask the operator to run the approve line. Everything else passes untouched.

It is a guardrail, not a seal: a model that deliberately disguises the write (an encoded command, a script file, an interpreter one-liner that builds the text) gets past it, and neither layer makes a forged stamp impossible. If the guard itself fails, it allows the call and prints a one-line warning, so a bug in it never blocks every shell command.

The hook fires before every tool call (Copilot CLI's `preToolUse`) and checks only the shell tools (`bash`, `powershell`) and the file tools (`edit`, `str_replace_editor`, `create`, `apply_patch`).

The registration script lives in the installed `kitt-core` plugin, by default `${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core`. If that directory does not exist (a direct install), the plugin root is the directory two levels above this skill's `SKILL.md`; locate it with `find "${COPILOT_HOME:-$HOME/.copilot}/installed-plugins" -path '*kitt-core/scripts/configure_hook.py'` and substitute it for `KITT_CORE` below.

Run each step with the shell tool, from the project root.

**Preview without making changes:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run --project "$KITT_CORE/server" python "$KITT_CORE/scripts/configure_hook.py" --hook approval-guard --harness copilot --dry-run
```

**Apply:**

```bash
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; uv run --project "$KITT_CORE/server" python "$KITT_CORE/scripts/configure_hook.py" --hook approval-guard --harness copilot
```

**Target a project other than the current directory:** append `--project-root /path/to/project`. **For every project (user level):** append `--scope user` to write `~/.copilot/hooks/kitt-approval-guard.json` instead.

**After running:** restart Copilot CLI; hook files are loaded when it starts.

**What it does:** writes (or reconciles) the `preToolUse` entry in `.github/hooks/kitt-approval-guard.json`. That file is kitt's own; your other hook files are never rewritten.

**Idempotent.** Re-running is safe. Already-registered hooks are reported as unchanged.

**Required:** [uv](https://docs.astral.sh/uv/) on PATH. This command runs `configure_hook.py` inside the `kitt-core` plugin's bundled server environment via `uv run --project`, which resolves the `kitt` package (for `kitt.hook_manifest`) the same way the MCP server itself does; nothing needs to be pip-installed separately.

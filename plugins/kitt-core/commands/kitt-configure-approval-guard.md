---
description: Register the approval-guard hook (denies tool calls that write a requirement approval or run approve-reqs) in this project
---

Register the KITT approval-guard hook in this project. Idempotent; safe to re-run.

For projects whose `kitt.yml` sets `crew.gates.req_review: pre_approved`. The operator records each requirement's approval with `approve-reqs.sh`, which confirms on the terminal and writes `approved: sha256:<hex>` into the file. The terminal confirmation blocks a model's shell tool from running that script; this hook adds a second layer on the model's ordinary routes to a stamp. It denies a file-writing tool call that adds or changes an `approved` line in a `.md` file, and a shell command that names `approve-reqs` or carries both `approved` and `sha256:`, telling the model to ask the operator to run the approve line. Everything else passes untouched.

It is a guardrail, not a seal: a model that deliberately disguises the write (an encoded command, a script file, an interpreter one-liner that builds the text) gets past it, and neither layer makes a forged stamp impossible. If the guard itself fails, it allows the call and prints a one-line warning, so a bug in it never blocks every shell command.

The hook fires before every `Bash`, `Edit`, `Write` and `MultiEdit` call (`PreToolUse`). A command you type yourself with `!` is not a tool call, so the hook never checks it.

**Preview without making changes:**

```
! uv run --project "${CLAUDE_PLUGIN_ROOT}/server" python "${CLAUDE_PLUGIN_ROOT}/scripts/configure_hook.py" --hook approval-guard --cli claude --dry-run
```

**Apply:**

```
! uv run --project "${CLAUDE_PLUGIN_ROOT}/server" python "${CLAUDE_PLUGIN_ROOT}/scripts/configure_hook.py" --hook approval-guard --cli claude
```

**Target a project other than the current directory:**

```
! uv run --project "${CLAUDE_PLUGIN_ROOT}/server" python "${CLAUDE_PLUGIN_ROOT}/scripts/configure_hook.py" --hook approval-guard --cli claude --project-root /path/to/project
```

**After running:** Restart Claude Code for the PreToolUse hook to take effect.

**What it does:** reads `.claude/settings.json` (creates it if missing) and adds the PreToolUse hook entry. All other settings and hooks are preserved.

**Idempotent.** Re-running is safe. Already-registered hooks are reported as unchanged.

**Required:** [uv](https://docs.astral.sh/uv/) on PATH. This command runs `configure_hook.py` inside the `kitt-core` plugin's bundled server environment via `uv run --project`, which resolves the `kitt` package (for `kitt.hook_manifest`) the same way the MCP server itself does; nothing needs to be pip-installed separately.

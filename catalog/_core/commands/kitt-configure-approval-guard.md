---
description: Register the approval-guard hook (denies tool calls that write a requirement approval or run approve-reqs) in this project
---

Register the KITT approval-guard hook in this project. Idempotent; safe to re-run.

For projects whose `kitt.yml` sets `crew.gates.req_review: pre_approved`. The operator records each requirement's approval with `approve-reqs.sh`, which confirms on a real terminal and writes `approved: sha256:<hex>` into the file; the operator runs it in a terminal window outside the session, since neither the session's `!` commands nor a model's shell tool have a terminal. The terminal confirmation blocks a model's shell tool from running that script; this hook adds a second layer on the model's ordinary routes to a stamp. It denies four kinds of call, telling the model to ask the operator to run the approve line:

- a file-writing tool call on a `.md` file (an `apply_patch` move onto or off a `.md` path included) that adds a frontmatter `approved` stamp or changes it. The hook compares the `approved` value before and after the call, so one that keeps or removes the stamp passes;
- a shell command that runs the approve command: `approve-reqs.sh` or `kitt approve-reqs`, behind wrappers (`uv run`, `uvx`, `uv tool run`, `env`, `sudo`, `source`, `nice`, `eval`, `watch` and the like), `find -exec`, `-c` strings, `script` command strings, command substitutions and heredocs fed to a shell, or `python`/`node`/`perl`/`ruby` code that names `approve_reqs`, in a `-c`/`-e` string or a heredoc read on stdin. A command that only names, reads or syntax-checks the script passes, as do `--help` and `--dry-run` before any bare `--`;
- a shell command that writes into a `.md` file (a redirect outside quotes, also onto a `.md.` temp name, `tee`, an in-place `sed` or `perl` edit, `mv`/`cp`/`install`/`ln -f`/`rsync` onto a `.md` path, `dd of=`, interpreter code that names a `.md` file) and whose text carries an `approved` key line, such as `'approved: sha256:…'`;
- an in-place `sed` or `perl` edit of a `.md` file (`sed -i`, `perl -pi`, `perl -0pi` and the like) whose text holds `approved:` anywhere together with a `sha256:` or 64-hex token, such as `sed -i "/^status:/a approved: sha256:…" REQ-1.md`.

A digest on its own is not a stamp.

On Copilot CLI, `powershell` commands get the same checks, plus `Set-Content`, `Add-Content`, `Out-File`, `New-Item -Value`, `Copy-Item` and `Move-Item` onto a `.md` path, and the approve command run through `&` or `.`.

Everything else passes untouched.

It is a guardrail, not a seal: a model that deliberately disguises the write (an encoded command, a script file, an interpreter one-liner that builds the text) gets past it, and neither layer makes a forged stamp impossible. A shell command that rewrites only the hash of an existing stamp also passes; the same edit through the file tools is denied. If the guard itself fails, it allows the call and prints a one-line warning, so a bug in it never blocks every shell command.

{{harness:claude}}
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
{{/harness}}
{{harness:copilot}}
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
{{/harness}}

**Idempotent.** Re-running is safe. Already-registered hooks are reported as unchanged.

**Required:** [uv](https://docs.astral.sh/uv/) on PATH. This command runs `configure_hook.py` inside the `kitt-core` plugin's bundled server environment via `uv run --project`, which resolves the `kitt` package (for `kitt.hook_manifest`) the same way the MCP server itself does; nothing needs to be pip-installed separately.

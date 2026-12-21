# crew scripts

Orchestration scripts for the crew pack. These are not agents or skills; they are deterministic infrastructure that does mechanical work the crew relies on. **Scripts cost zero tokens.** Whenever a step in `kitt-run-crew` is fully deterministic given known inputs and produces a known output shape, it belongs here rather than as an agent dispatch. See "Scripts vs agents" in the crew pack README for the heuristic.

## Inventory

| Script | Purpose | When to use |
|---|---|---|
| `autorun.sh` | Unattended-run loop for long AI CLI sessions. Detects rate-limit exits, waits for the reset window, and resumes automatically; stops on questions, crew escalations, BLOCKED verdicts, and backlog completion. CLI-agnostic via environment-variable overrides. | Multi-hour crew runs that outlast a single rate-limit window; overnight runs. |

A migration-specific pack is not part of KITT; one that composes on top of this pack would carry its own script inventory.

## `autorun.sh`

Unattended-run loop for long AI CLI sessions. Detects rate-limit exits, waits for the reset window, and resumes automatically. Stops and notifies when the CLI is asking for human input, when the crew escalates to a person, when the auditor blocks a gate, or when a backlog run finishes. Otherwise exits with an informative code for supervised review.

CLI-agnostic by design. Defaults target Claude Code (`claude --resume -y`, Claude Code's rate-limit and question phrasing), but every CLI-specific value is overridable via an environment variable. Point it at any CLI that supports resumable sessions and produces matchable rate-limit output.

### When to use it

- Multi-hour agent crews that outlast a single rate-limit window (scout to coder to tester to auditor loops)
- Overnight runs where you want the crew to progress while you sleep
- Any workflow where you know the work is long and the only expected blocker is rate limits

### When NOT to use it

- Short interactive work where you want to see every prompt before it runs
- Sessions where the CLI might legitimately need to ask questions about every step (the script stops on detected questions, but false negatives will cause unattended progress you didn't review)
- Work requiring tight supervision (reviews, architecture decisions, anything with irreversible consequences)

### Required environment variables

| Variable | Purpose |
|---|---|
| `WORK_DIR` | Absolute path to the project the agents are working on. The script `cd`s here before launching the CLI. |

### Optional environment variables (CLI invocation)

| Variable | Default | Purpose |
|---|---|---|
| `CLI_RESUME_CMD` | `claude --resume -y` | The command to run each iteration. The resume message is piped to this command on stdin. |
| `RESUME_MESSAGE` | `continue` | Text piped to `CLI_RESUME_CMD` on each iteration to kick the agent back into motion. |

### Optional environment variables (output matching)

| Variable | Default | Purpose |
|---|---|---|
| `RATE_LIMIT_PATTERN` | `You've hit your limit\|resets [0-9]+[ap]m` | Extended regex applied to the last 100 lines of session output to detect rate-limit exits. |
| `RESET_TIME_PATTERN` | `[0-9]+[ap]m` | Extended regex matching the reset-time token itself. Used to compute an accurate wait window. |
| `NEEDS_INPUT_PATTERN` | see script | Extended regex matching phrases the CLI uses when it needs human direction. Rate-limit detection takes precedence. |
| `VERDICT_LINE_PATTERN` | `^(## )?PR Readiness Verdict: *(UN)?BLOCKED *$` | Extended regex selecting audit verdict lines in the session output. The default matches the crew auditor's verdict heading as a whole line. Only the last matching line, the latest verdict, is tested against `BLOCKED_PATTERN`. |
| `BLOCKED_PATTERN` | `Verdict: *BLOCKED *$` | Extended regex applied to the latest verdict line to detect a BLOCKED audit verdict. On match the script exits `3` instead of resuming. The default matches a BLOCKED verdict without matching `UNBLOCKED`. Checked before `ESCALATION_PATTERN`. Skipped when `BLOCKED_STOPS` is `false`. |
| `ESCALATION_PATTERN` | `^(## )?Crew Escalation:` | Extended regex detecting the crew orchestrator stopping for a person (`## Crew Escalation: <REQ-ID or backlog> — <reason>`). On match the script exits `4`. |
| `COMPLETE_PATTERN` | `^(## )?Crew Backlog Complete` | Extended regex detecting the end of a backlog run. On match the script exits `5` instead of resuming into a finished backlog. Checked before the verdict. |

The four crew patterns are matched line by line against the whole session output, case-sensitively, after carriage returns are stripped. Each default is anchored to the start of the line and takes an optional `## ` heading marker, so a marker line matches whether or not the CLI renders the heading, and prose that mentions a marker mid-sentence never matches. An override keeps that behavior only if it keeps the `^` anchor.

### Optional environment variables (gate behavior)

| Variable | Default | Purpose |
|---|---|---|
| `BLOCKED_STOPS` | `true` | Whether a `BLOCKED_PATTERN` match stops the loop (exit `3`). Set to `false` for projects with `crew.gates.blocker_triage: orchestrator` in `kitt.yml`: there a BLOCKED verdict is routed to fixing agents and the session keeps working, so the escalation line is the stop signal. Any value other than `false` keeps the check on. Leaving it `true` on an orchestrator-triage project only stops early, which is safe; setting it `false` on any other project would resume past a closed gate. |

### Optional environment variables (paths)

| Variable | Default | Purpose |
|---|---|---|
| `SCRIPT_DIR` | `$WORK_DIR/.autorun` | Where run artifacts land (log file, last session output, etc). |
| `LOG_FILE` | `$SCRIPT_DIR/autorun_YYYYMMDD.log` | Combined stdout/stderr log for the autorun loop. |
| `SESSION_OUTPUT` | `$SCRIPT_DIR/.last_session_output.txt` | Captures the output of the most recent session, used by every output-matching check. The rate-limit and user-input checks read its last 100 and 50 lines; the crew marker checks read all of it. |
| `PROMPT_LOG` | empty (disabled) | Optional path to a prompt log file. When set, lifecycle events (session resumed, rate limit hit, paused for input, escalation, BLOCKED verdict) get appended here. Works alongside `prompt-log-hook.py` in `_core/hooks/`. |

### Optional environment variables (timing)

| Variable | Default | Purpose |
|---|---|---|
| `WAIT_TIME` | `18000` | Fallback wait in seconds when the reset time could not be parsed. 5 hours. |

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Manual Ctrl+C during a session. Clean exit. |
| `1` | Session ended for an unknown reason (task complete, error, or something the heuristics didn't classify). Review the output. |
| `2` | CLI explicitly asked for human input. The script paused. Review the session output and respond manually. |
| `3` | Audit gate BLOCKED. The latest verdict line matched `BLOCKED_PATTERN` (with `BLOCKED_STOPS` on), so the script stopped instead of resuming past the auditor's verdict. Resolve the blockers and resume manually. |
| `4` | Crew escalation. The session output matched `ESCALATION_PATTERN`, so the orchestrator stopped for a person. Read the reason on the escalation line, act on it, and resume manually. |
| `5` | Backlog complete. The session output matched `COMPLETE_PATTERN`; there is nothing left to resume into. |
| `64` | Usage error. `WORK_DIR` was not set or does not point at a directory. |

### Usage

Minimal (defaults to Claude Code):

```sh
WORK_DIR=/Users/you/Projects/my-migration ./autorun.sh
```

Integrated with the core pack's prompt log hook:

```sh
WORK_DIR=/Users/you/Projects/my-migration \
PROMPT_LOG=/Users/you/Projects/my-migration/PROMPT_LOG.md \
./autorun.sh
```

Custom wait and resume message:

```sh
WORK_DIR=/Users/you/Projects/my-migration \
WAIT_TIME=3600 \
RESUME_MESSAGE="proceed with the next task" \
./autorun.sh
```

Pointed at a different CLI (hypothetical example; adjust to whatever your CLI actually uses for resume):

```sh
WORK_DIR=/Users/you/Projects/my-migration \
CLI_RESUME_CMD="some-other-cli --resume" \
RATE_LIMIT_PATTERN="rate limit hit|try again in" \
RESET_TIME_PATTERN="[0-9]+ ?[ap]m" \
./autorun.sh
```

Backlog run on a project with `crew.gates.blocker_triage: orchestrator` (a BLOCKED verdict is routed rather than final, so the escalation line is the stop signal):

```sh
WORK_DIR=/Users/you/Projects/my-migration \
BLOCKED_STOPS=false \
./autorun.sh
```

### Heuristics used for control flow

**Rate-limit detection:** greps the last 100 lines of session output against `RATE_LIMIT_PATTERN`. If it matches, the script extracts the reset time using `RESET_TIME_PATTERN`, computes a wait window from it (plus a 5-minute buffer), and sleeps before resuming. Defaults match Claude Code's output format (`You've hit your limit ... resets Xam|pm`).

**User-input detection:** greps the last 50 lines of session output against `NEEDS_INPUT_PATTERN`. Defaults match common question phrases used by Claude Code. Rate-limit detection takes precedence; a rate-limit exit is never treated as a question.

Checks run in this order after each session: Ctrl+C, backlog complete, BLOCKED verdict (when `BLOCKED_STOPS` is on), escalation, rate limit, user input; anything else is "reason unclear".

**Backlog-complete detection:** greps the whole session output against `COMPLETE_PATTERN`. On match the script exits `5` instead of resuming into a finished backlog. It is the first check after Ctrl+C: a finished run is over whatever an earlier audit in the session said.

**Blocked-verdict detection:** takes the last line in the whole session output matching `VERDICT_LINE_PATTERN`, the latest verdict, and tests it against `BLOCKED_PATTERN`, unless `BLOCKED_STOPS` is `false`. On match the script exits `3` rather than piping `RESUME_MESSAGE` back in, so the loop never resumes past a gate the crew auditor closed. However long the report after the verdict heading, and whatever prose follows it, the heading still decides; a BLOCKED verdict followed by an UNBLOCKED re-audit heading does not stop the loop. It runs before escalation detection: under operator triage the orchestrator follows a BLOCKED verdict with an escalation line, and the stop still reads as exit `3`.

**Escalation detection:** greps the whole session output against `ESCALATION_PATTERN`. On match the script exits `4`. With `BLOCKED_STOPS=false` a BLOCKED verdict is routed rather than final, and this is the check that stops the loop when the orchestrator escalates.

Note: `RESET_TIME_PATTERN` must match a token that ends in `am`/`pm` (the parser extracts the hour and an `[ap]m` suffix to compute the wait window). A pattern like `[0-9]+:[0-9]+` matches, but the parse of its result fails; keep the `[ap]m` token in any override.

These heuristics are intentionally narrow to avoid false positives. False negatives will happen. Use this script only on work where you are comfortable with the agent making progress between your checks.

### Platform notes

- Script targets zsh and uses `((...))` arithmetic. Test before running on other shells.
- macOS notifications via `osascript` are best-effort. On non-macOS platforms, the notification call is a silent no-op.
- The "next attempt at" timestamp tries the BSD `date -v` flavor first and falls back to the GNU `date -d` flavor, so it should print correctly on both macOS and Linux.

## Provenance

Adapted from a project-specific version authored by a colleague for an internal migration proof of value. The original hardcoded working directory paths, the prompt log file location, and the CLI invocation (`claude --resume -y`). This version accepts all three via environment variables, disables prompt-log integration by default (so callers opt in rather than opt out), and parameterizes the rate-limit and user-input detection regexes so the script works with any CLI that has resumable sessions.

# crew scripts

Orchestration scripts for the crew pack. These are not agents or skills; they are deterministic infrastructure that does mechanical work the crew relies on. **Scripts cost zero tokens.** Whenever a step in `kitt-run-crew` is fully deterministic given known inputs and produces a known output shape, it belongs here rather than as an agent dispatch. See "Scripts vs agents" in the crew pack README for the heuristic.

## Inventory

| Script | Purpose | When to use |
|---|---|---|
| `autorun.sh` | Unattended-run loop for long AI CLI sessions. Detects rate-limit exits, waits for the reset window, and resumes automatically; stops on the crew's recorded stops (BLOCKED audit, escalation, backlog complete), BLOCKED verdicts in the session output (outside orchestrator blocker triage), and questions. CLI-agnostic via environment-variable overrides. | Multi-hour crew runs that outlast a single rate-limit window; overnight runs. |

A migration-specific pack is not part of KITT; one that composes on top of this pack would carry its own script inventory.

## `autorun.sh`

Unattended-run loop for long AI CLI sessions. Detects rate-limit exits, waits for the reset window, and resumes automatically. Stops and notifies when the crew has recorded a stop (a BLOCKED audit, an escalation to a person, or a finished backlog), when a session ends with the auditor's BLOCKED verdict in its output (unless the project's `kitt.yml` sets `blocker_triage: orchestrator`), or when the CLI is asking for human input. Otherwise exits with an informative code for supervised review.

CLI-agnostic by design. Defaults target Claude Code (its command line, rate-limit messages, and question phrasing), but every CLI-specific value is overridable via an environment variable. Point it at any CLI that supports resumable sessions and produces matchable rate-limit output.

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
| `WORK_DIR` | Path to the project the agents are working on; a relative path resolves against the directory autorun starts in. The script `cd`s here before launching the CLI. |

### Optional environment variables (CLI invocation)

| Variable | Default | Purpose |
|---|---|---|
| `CLI_RESUME_CMD` | `claude --continue --print --permission-mode auto --permission-prompts none` | The command to run each iteration. The resume message is piped to this command on stdin. |
| `RESUME_MESSAGE` | `continue` | Text piped to `CLI_RESUME_CMD` on each iteration to kick the agent back into motion. |

`--continue` picks the most recent conversation in `WORK_DIR`. To pin a specific session, or when other sessions run in that directory, override the command with `claude --resume <session-id> --print --permission-mode auto --permission-prompts none`.

In auto mode a classifier reviews actions. With `--permission-prompts none`, anything that would still prompt is denied and the run continues.

### Optional environment variables (output matching)

| Variable | Default | Purpose |
|---|---|---|
| `RATE_LIMIT_PATTERN` | `You've hit your ([A-Za-z]+ )?limit\|You've hit your .*resets .*[0-9]+(:[0-9]{2})?[ap]m` | Extended regex applied to the last 100 lines of session output, ignoring case, to detect rate-limit exits. |
| `RESET_TIME_PATTERN` | `[0-9]+(:[0-9]{2})?[ap]m` | Extended regex matching the reset-time token itself; the last match is used. Used to compute an accurate wait window. |
| `NEEDS_INPUT_PATTERN` | see script | Extended regex matching phrases the CLI uses when it needs human direction. Rate-limit detection takes precedence. |
| `BLOCKED_PATTERN` | `PR Readiness Verdict: *BLOCKED` | Extended regex applied to the last 100 lines of session output to detect a BLOCKED audit verdict. On match the script exits `3` instead of resuming, before rate-limit detection runs. Skipped under orchestrator blocker triage (see "Blocked-verdict detection" below). The default matches the crew auditor's verdict line without matching `UNBLOCKED`. |

### Optional environment variables (paths)

| Variable | Default | Purpose |
|---|---|---|
| `SCRIPT_DIR` | `$WORK_DIR/.autorun` | Where run artifacts land (log file, last session output, etc). |
| `LOG_FILE` | `$SCRIPT_DIR/autorun_YYYYMMDD.log` | Combined stdout/stderr log for the autorun loop. |
| `SESSION_OUTPUT` | `$SCRIPT_DIR/.last_session_output.txt` | Captures the output of the most recent session, used by the rate-limit, BLOCKED-verdict, and user-input checks. |
| `CREW_STOP_FILE` | `$WORK_DIR/.kitt/crew-stop.json` | The crew's stop record (see "Crew stop record" below). The script never deletes it. Override it only for an orchestrator that records its stops elsewhere. |
| `KITT_YML` | `$WORK_DIR/kitt.yml` | The project's `kitt.yml`, read once at start to decide whether the `BLOCKED_PATTERN` check runs (see "Blocked-verdict detection" below). |
| `PROMPT_LOG` | empty (disabled) | Optional path to a prompt log file. When set, lifecycle events (session resumed, rate limit hit, paused for input, crew stop, BLOCKED verdict) get appended here. Works alongside `prompt-log-hook.py` in `_core/hooks/`. |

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
| `3` | Audit gate BLOCKED. The stop record's state is `blocked`, or the session output matched `BLOCKED_PATTERN` outside orchestrator blocker triage, so the script stopped instead of resuming past the auditor's verdict. Resolve the blockers in the session, then rerun. |
| `4` | Crew escalation. The stop record's state is `escalated`, so the orchestrator stopped for a person. Read the reason in the stop record or on the `## Crew Escalation:` line, answer the crew in the session, then rerun. A stop record whose state is unreadable or unknown also exits `4`. |
| `5` | Backlog complete. The stop record's state is `complete`; there is nothing left to resume into. |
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

Backlog run: start the crew on the backlog in a session launched in the project and answer its intake, then hand the session to autorun. It resumes across rate-limit windows and exits on the stop the crew records (`3`, `4`, or `5`). Answer the crew in the session, which clears the record when the crew resumes, then run the same line again:

```sh
WORK_DIR=/Users/you/Projects/my-migration ./autorun.sh
```

### Crew stop record

When the crew orchestrator stops for a person or finishes a backlog, it calls the `record_crew_stop` MCP tool with the directory the session was launched in, before printing its `## Crew Escalation:` or `## Crew Backlog Complete` line. The tool writes `<that directory>/.kitt/crew-stop.json`:

```json
{
  "state": "escalated",
  "req_id": "REQ-042",
  "reason": "acceptance criteria contradict the spec",
  "recorded_at": "2026-12-20T09:00:00+00:00"
}
```

`state` is `blocked` (a BLOCKED audit stopping for operator triage), `escalated` (any other stop for a person), or `complete` (the backlog is done). The script never deletes the file. It checks for it before each session and after each one, and while it exists reads `state` and exits `3`, `4`, or `5`, logging `crew is stopped: <state> <req> <reason>; resolve it in the session, then rerun`; before a session that means no session starts. A record whose state it cannot read, or does not know, exits `4`: the crew stopped, so a person looks. The crew calls the `clear_crew_stop` MCP tool, which deletes the file, at session start and whenever it resumes work after the operator answers an escalation, so the next autorun run goes ahead. The printed lines are for the operator; the script reads the file, not the output, so a session that merely mentions an escalation is never taken for one. The CLI runs in `WORK_DIR`, so that is the launch directory the crew records into; in workspace mode `WORK_DIR` is the workspace root.

`record_crew_stop` writes `.kitt/.gitignore` holding `*` when that file is missing, so nothing in `.kitt/` is committed. The project's own `.gitignore` is never touched.

### Heuristics used for control flow

**Rate-limit detection:** greps the last 100 lines of session output against `RATE_LIMIT_PATTERN`. If it matches, the script extracts the reset time using `RESET_TIME_PATTERN`, computes a wait window from it (plus a 5-minute buffer, kept between 5 minutes and 6 hours), and sleeps before resuming. With no parsable reset time it sleeps `WAIT_TIME`. Defaults match Claude Code's limit messages:

```text
You've hit your session limit · resets 3:45pm
You've hit your weekly limit · resets Mon 12:00am
You've hit your Opus limit · resets 3:45pm
You've hit your monthly spend limit · your session limit resets 3:45pm
```

The day in a weekly reset is not read: the script resumes at the computed time or after 6 hours, whichever is sooner, and waits again if the limit still holds. Two messages do not match, because waiting is not the answer to either: a spend limit with no reset time (`You've hit your monthly spend limit · raise it at https://...`) and a usage warning (`You've used 85% of your session limit · resets 3:45pm`).

**User-input detection:** greps the last 50 lines of session output against `NEEDS_INPUT_PATTERN`. Defaults match common question phrases used by Claude Code. Rate-limit detection takes precedence; a rate-limit exit is never treated as a question.

Checks run in this order after each session: Ctrl+C, the crew stop record, BLOCKED verdict (skipped under orchestrator blocker triage), rate limit, user input; anything else is "reason unclear".

**Blocked-verdict detection:** greps the last 100 lines of session output against `BLOCKED_PATTERN` (case-sensitive) when there is no crew stop record. On match the script exits `3` rather than piping `RESUME_MESSAGE` back in, so the loop never resumes past a gate the crew auditor closed. It runs before rate-limit detection, so a verdict in a rate-limited session's output stops the loop rather than waiting it out, and it takes precedence over user-input handling.

The check is skipped when `KITT_YML` has a line matching `^[[:space:]]*blocker_triage:[[:space:]]*orchestrator([[:space:]]|#|$)`. Under orchestrator triage the orchestrator routes a BLOCKED verdict back to the crew and keeps working, and the crew records every stop that needs a person in the crew stop record, which is read first; a verdict in the output is routine there, so a rate-limited session with one waits and resumes. Any other value, a missing file, or a workspace-root `kitt.yml` (which carries no crew gates) keeps the check.

Note: a `RESET_TIME_PATTERN` override must match text containing a 12-hour time with a lowercase `am` or `pm`, such as `3pm`, `3 pm`, or `3:45pm`. The parser takes the first number in the match as the hour, the digits after the first colon (if any) as the minutes, and the first `am` or `pm`, so keep dates and other numbers out of the match. When the match has no `am` or `pm`, as with `[0-9]+:[0-9]+`, the script waits `WAIT_TIME`.

These heuristics are intentionally narrow to avoid false positives. False negatives will happen. Use this script only on work where you are comfortable with the agent making progress between your checks.

### Platform notes

- Script targets zsh and uses `((...))` arithmetic. Test before running on other shells.
- macOS notifications via `osascript` are best-effort. On non-macOS platforms, the notification call is a silent no-op.
- The "next attempt at" timestamp tries the BSD `date -v` flavor first and falls back to the GNU `date -d` flavor, so it should print correctly on both macOS and Linux.

## Provenance

Adapted from a project-specific version authored by a colleague for an internal migration proof of value. The original hardcoded working directory paths, the prompt log file location, and the CLI invocation. This version accepts all three via environment variables, disables prompt-log integration by default (so callers opt in rather than opt out), and parameterizes the rate-limit and user-input detection regexes so the script works with any CLI that has resumable sessions.

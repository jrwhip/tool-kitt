#!/bin/zsh
# autorun.sh
#
# Unattended-run loop for long AI CLI sessions. Detects rate-limit exits,
# waits for the reset window, and resumes automatically. Stops and notifies
# when the crew has recorded a stop (a BLOCKED audit, an escalation to a
# person, or a finished backlog), when a session ends with the auditor's
# BLOCKED verdict in its output (unless the project's kitt.yml sets
# orchestrator blocker triage), or when the CLI is asking for human input.
# Otherwise exits with an informative code for supervised review.
#
# Primary use case: long-running migration crews (legacy-migration pack's
# scout to coder to tester to auditor loop, or any other multi-hour agent
# workflow) that outlast a single rate-limit window.
#
# CLI-agnostic by design. Default values target Claude Code (its command line,
# rate-limit messages, and question phrasing), but every CLI-specific value is
# overridable via an environment variable. Point it at any CLI that supports
# resumable sessions and produces matchable rate-limit output.
#
# ------------------------------------------------------------------------------
# Required environment variables
# ------------------------------------------------------------------------------
#   WORK_DIR        Path to the project the agents are working on. A relative
#                   path is resolved against the directory autorun starts in.
#                   The script will cd into this directory before launching
#                   the CLI.
#
# ------------------------------------------------------------------------------
# Optional environment variables (CLI invocation)
# ------------------------------------------------------------------------------
#   CLI_RESUME_CMD  The command to run each iteration. The resume message is
#                   piped to this command on stdin.
#                   Default: "claude --continue --print --permission-mode auto
#                   --permission-prompts none"
#                   --continue picks the most recent conversation in WORK_DIR.
#                   To pin a session, or when other sessions run in that
#                   directory, use "claude --resume <session-id> --print ...".
#                   In auto mode a classifier reviews actions; with
#                   --permission-prompts none, anything that would still
#                   prompt is denied and the run continues.
#                   Example for another CLI: CLI_RESUME_CMD="gemini --continue"
#
#   RESUME_MESSAGE  Text piped to CLI_RESUME_CMD on stdin at each iteration to
#                   kick the agent back into motion.
#                   Default: "continue"
#
# ------------------------------------------------------------------------------
# Optional environment variables (output matching)
# ------------------------------------------------------------------------------
#   RATE_LIMIT_PATTERN  Extended regex applied to the last 100 lines of
#                       SESSION_OUTPUT, ignoring case, to detect rate-limit
#                       exits. The default matches Claude Code's limit
#                       messages ("You've hit your session limit · resets
#                       3:45pm"). It does not match a spend limit with no
#                       reset time or a "You've used 85% of ..." warning.
#                       Default: "You've hit your ([A-Za-z]+ )?limit|You've
#                       hit your .*resets .*[0-9]+(:[0-9]{2})?[ap]m"
#
#   RESET_TIME_PATTERN  Extended regex matching the reset-time token itself.
#                       Used to compute an accurate wait window. The last
#                       match in the last 100 lines is used. It must contain
#                       a 12-hour time with a lowercase am or pm; minutes are
#                       optional ("3pm", "3:45pm").
#                       Default: "[0-9]+(:[0-9]{2})?[ap]m"
#
#   NEEDS_INPUT_PATTERN Extended regex matching phrases the CLI uses when it
#                       is asking for human direction. Rate-limit detection
#                       takes precedence.
#                       Default matches Claude Code's common question phrases.
#
#   BLOCKED_PATTERN     Extended regex applied to the last 100 lines of
#                       SESSION_OUTPUT to detect a BLOCKED audit verdict. On
#                       match the script exits 3 instead of resuming, so the
#                       loop never plows past a gate the auditor closed. The
#                       check runs before rate-limit detection. It is skipped
#                       when KITT_YML sets crew.gates.blocker_triage to
#                       "orchestrator": there the orchestrator routes a
#                       BLOCKED verdict back to the crew and keeps working,
#                       and the crew records every stop that needs a person
#                       in CREW_STOP_FILE. The default matches the crew
#                       auditor's verdict line ("## PR Readiness Verdict:
#                       BLOCKED") without matching UNBLOCKED.
#                       Default: "PR Readiness Verdict: *BLOCKED"
#
# ------------------------------------------------------------------------------
# Optional environment variables (paths)
# ------------------------------------------------------------------------------
#   SCRIPT_DIR      Directory for run artifacts (log file, last-session-output,
#                   etc). Default: $WORK_DIR/.autorun
#
#   LOG_FILE        Combined stdout/stderr log for the autorun loop.
#                   Default: $SCRIPT_DIR/autorun_YYYYMMDD.log
#
#   SESSION_OUTPUT  File that captures the output of the most recent session,
#                   used by the output-matching checks (rate limit, BLOCKED
#                   verdict, needs input).
#                   Default: $SCRIPT_DIR/.last_session_output.txt
#
#   CREW_STOP_FILE  The crew's stop record. The crew orchestrator writes it
#                   (the record_crew_stop tool) when it stops for a person or
#                   finishes a backlog, as JSON whose "state" is blocked,
#                   escalated, or complete, and deletes it (clear_crew_stop)
#                   when it takes up work again. The script never deletes
#                   it: while it exists, autorun exits on it before starting
#                   a session and after each one. Override it only for an
#                   orchestrator that records its stops elsewhere.
#                   Default: $WORK_DIR/.kitt/crew-stop.json
#
#   KITT_YML        The project's kitt.yml, read once at start. A
#                   crew.gates.blocker_triage of exactly "orchestrator"
#                   turns off the BLOCKED_PATTERN check. Any other value, a
#                   missing or malformed file, or a workspace-root kitt.yml
#                   (which carries no crew gates) keeps the check. The file
#                   is read as YAML with python3 and PyYAML, or PyYAML
#                   through uv; with neither, a line
#                   "blocker_triage: orchestrator" (any indentation, the
#                   value bare or quoted, an optional trailing comment)
#                   turns the check off.
#                   Default: $WORK_DIR/kitt.yml
#
#   PROMPT_LOG      Optional prompt log file to append lifecycle entries to
#                   (session resume, rate-limit, paused-for-input, crew stop,
#                   etc).
#                   When unset or empty, lifecycle logging is skipped.
#                   Default: empty (disabled). Set to
#                   "$WORK_DIR/PROMPT_LOG.md" to integrate with the
#                   prompt-log-hook.py hook in kitt-core.
#
# ------------------------------------------------------------------------------
# Optional environment variables (timing)
# ------------------------------------------------------------------------------
#   WAIT_TIME       Fallback wait in seconds when a reset time could not be
#                   parsed from the session output. Default: 18000 (5 hours).
#
# ------------------------------------------------------------------------------
# Exit codes
# ------------------------------------------------------------------------------
#   0   Manual Ctrl+C during a session
#   1   Session ended for an unknown reason (task complete, error, or
#       something the heuristics didn't classify)
#   2   CLI explicitly asked for human input; autorun paused, review
#       the session output and respond manually
#   3   Audit gate BLOCKED; the stop record's state is "blocked", or session
#       output matched BLOCKED_PATTERN outside orchestrator triage, so autorun
#       stopped instead of resuming past the auditor's verdict
#   4   Crew escalation; the stop record's state is "escalated", so the
#       orchestrator stopped for a person. Read the reason in CREW_STOP_FILE
#       or on the "## Crew Escalation:" line. A stop record whose state is
#       unreadable or unknown also exits 4
#   5   Backlog complete; the stop record's state is "complete"
#   64  Usage error (WORK_DIR missing or not a directory)
#
# A stop record that exists before a session exits 3, 4, or 5 without
# starting one: answer the crew in the session, which clears the record when
# it resumes, then rerun autorun. After each session the checks run in this
# order, and the first that applies decides the exit: Ctrl+C (0), the crew
# stop record (3, 4, or 5), BLOCKED verdict in the output (3, skipped under
# orchestrator triage), rate limit (wait and resume), needs input (2),
# otherwise unclear (1).
#
# ------------------------------------------------------------------------------
# Usage
# ------------------------------------------------------------------------------
#   WORK_DIR=/path/to/project ./autorun.sh
#
# With prompt-log integration:
#   WORK_DIR=/path/to/project \
#   PROMPT_LOG=/path/to/project/PROMPT_LOG.md \
#   ./autorun.sh
#
# Pointed at a different CLI:
#   WORK_DIR=/path/to/project \
#   CLI_RESUME_CMD="some-other-cli --resume" \
#   RATE_LIMIT_PATTERN="rate limit hit|try again in" \
#   ./autorun.sh
#
# Backlog run: start the crew on the backlog in a session launched in the
# project, answer its intake, then run the line below. It exits on the stop
# the crew records (3, 4, or 5); after answering the crew in the session,
# run it again:
#   WORK_DIR=/path/to/project ./autorun.sh
#
# ------------------------------------------------------------------------------

set -u
# pipefail so $? after the resume pipeline reflects the CLI's exit status,
# not the trailing tee's (which always succeeds and would hide Ctrl+C's 130).
set -o pipefail

# ---- Required variable check -------------------------------------------------

if [ -z "${WORK_DIR:-}" ]; then
    echo "autorun.sh: WORK_DIR is required." >&2
    echo "  Set WORK_DIR to the path of the project the agents will work on." >&2
    echo "  Example: WORK_DIR=/Users/you/Projects/my-migration ./autorun.sh" >&2
    exit 64
fi

if [ ! -d "$WORK_DIR" ]; then
    echo "autorun.sh: WORK_DIR does not exist or is not a directory: $WORK_DIR" >&2
    exit 64
fi

# Absolute from here on: every default below is derived from WORK_DIR, and the
# script cds into it before the session runs.
WORK_DIR="$(CDPATH= cd -- "$WORK_DIR" >/dev/null && pwd)"

# ---- Defaults for optional variables -----------------------------------------

SCRIPT_DIR="${SCRIPT_DIR:-$WORK_DIR/.autorun}"
mkdir -p "$SCRIPT_DIR"

LOG_FILE="${LOG_FILE:-$SCRIPT_DIR/autorun_$(date +%Y%m%d).log}"
SESSION_OUTPUT="${SESSION_OUTPUT:-$SCRIPT_DIR/.last_session_output.txt}"
PROMPT_LOG="${PROMPT_LOG:-}"
WAIT_TIME="${WAIT_TIME:-18000}"
RESUME_MESSAGE="${RESUME_MESSAGE:-continue}"

CLI_RESUME_CMD="${CLI_RESUME_CMD:-claude --continue --print --permission-mode auto --permission-prompts none}"
# Pattern defaults kept in plain assignments: inside a double-quoted ${VAR:-...}
# word, an apostrophe opens a quote in bash and breaks the parse (zsh tolerates
# it), and the } of a {2} interval ends the expansion in both shells.
DEFAULT_RATE_LIMIT_PATTERN="You've hit your ([A-Za-z]+ )?limit|You've hit your .*resets .*[0-9]+(:[0-9]{2})?[ap]m"
DEFAULT_RESET_TIME_PATTERN="[0-9]+(:[0-9]{2})?[ap]m"
RATE_LIMIT_PATTERN="${RATE_LIMIT_PATTERN:-$DEFAULT_RATE_LIMIT_PATTERN}"
RESET_TIME_PATTERN="${RESET_TIME_PATTERN:-$DEFAULT_RESET_TIME_PATTERN}"
NEEDS_INPUT_PATTERN="${NEEDS_INPUT_PATTERN:-(what would you like|do you want me to|should I |how would you like|want me to proceed|shall I |please (clarify|provide|confirm|let me know)|which option|waiting for your|need your input)}"
BLOCKED_PATTERN="${BLOCKED_PATTERN:-PR Readiness Verdict: *BLOCKED}"
CREW_STOP_FILE="${CREW_STOP_FILE:-$WORK_DIR/.kitt/crew-stop.json}"
KITT_YML="${KITT_YML:-$WORK_DIR/kitt.yml}"

# Under orchestrator blocker triage a BLOCKED verdict in the output is routed
# back to the crew, not a stop; the crew records every stop that needs a
# person, so the output check is off. Anything else keeps it on.
#
# crew.gates.blocker_triage is read with a YAML parser: python3 with PyYAML,
# or else PyYAML through uv. The script prints the value, or nothing when the
# file is malformed or has no such key. With neither available, a
# line "blocker_triage: orchestrator" (the value bare or quoted) anywhere in
# the file stands in for it.
READ_BLOCKER_TRIAGE='
import sys
import yaml
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        data = yaml.safe_load(f)
except Exception:
    data = None
crew = data.get("crew") if isinstance(data, dict) else None
gates = crew.get("gates") if isinstance(crew, dict) else None
value = gates.get("blocker_triage") if isinstance(gates, dict) else None
print(value if isinstance(value, str) else "")
'
blocker_triage() {
    if command -v python3 >/dev/null 2>&1 && python3 -c 'import yaml' >/dev/null 2>&1; then
        python3 -c "$READ_BLOCKER_TRIAGE" "$KITT_YML" 2>/dev/null
    elif command -v uv >/dev/null 2>&1; then
        uv run --quiet --no-project --with pyyaml python -c "$READ_BLOCKER_TRIAGE" "$KITT_YML" 2>/dev/null
    else
        return 1
    fi
}
if [ ! -f "$KITT_YML" ]; then
    CHECK_BLOCKED_OUTPUT=1
elif BLOCKER_TRIAGE="$(blocker_triage)"; then
    if [ "$BLOCKER_TRIAGE" = "orchestrator" ]; then
        CHECK_BLOCKED_OUTPUT=0
    else
        CHECK_BLOCKED_OUTPUT=1
    fi
elif grep -qE "^[[:space:]]*blocker_triage:[[:space:]]*(orchestrator|'orchestrator'|\"orchestrator\")([[:space:]]|#|\$)" "$KITT_YML" 2>/dev/null; then
    CHECK_BLOCKED_OUTPUT=0
else
    CHECK_BLOCKED_OUTPUT=1
fi

cd "$WORK_DIR" || { echo "Failed to cd to $WORK_DIR" >&2; exit 1; }

# ---- Helpers -----------------------------------------------------------------

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') | $1" | tee -a "$LOG_FILE"
}

log "======================================"
log "autorun.sh started"
log "Working Directory: $WORK_DIR"
log "Script Directory:  $SCRIPT_DIR"
log "Log File:          $LOG_FILE"
log "Prompt Log:        ${PROMPT_LOG:-(disabled)}"
log "CLI Resume Cmd:    $CLI_RESUME_CMD"
log "Resume Message:    \"$RESUME_MESSAGE\""
log "Fallback Wait:     ${WAIT_TIME}s"
log "Crew Stop File:    $CREW_STOP_FILE"
log "kitt.yml:          $KITT_YML"
if [ $CHECK_BLOCKED_OUTPUT -eq 1 ]; then
    log "BLOCKED Output:    stops the loop"
else
    log "BLOCKED Output:    ignored (orchestrator blocker triage)"
fi
log "======================================"

# Detect rate limit from the last session's output
check_rate_limited() {
    local last_lines=$(tail -100 "$SESSION_OUTPUT" 2>/dev/null)
    if echo "$last_lines" | grep -qiE "$RATE_LIMIT_PATTERN"; then
        return 0
    fi
    return 1
}

# Calculate seconds to wait until the reset time plus a 5-minute buffer, or
# WAIT_TIME when the output has no parsable reset time. Numbers that may be
# zero-padded are read with 10# so 08 and 09 are not taken as octal.
calculate_wait_time() {
    local last_lines=$(tail -100 "$SESSION_OUTPUT" 2>/dev/null)
    local reset_time=$(echo "$last_lines" | grep -oE "$RESET_TIME_PATTERN" | tail -1)

    local hour=$(echo "$reset_time" | grep -oE "[0-9]+" | head -1)
    local minute=$(echo "$reset_time" | grep -oE ":[0-9]+" | head -1 | tr -d ":")
    local ampm=$(echo "$reset_time" | grep -oE "[ap]m" | head -1)

    if [ -n "$hour" ] && [ -n "$ampm" ]; then
        hour=$((10#$hour))
        minute=$((10#${minute:-0}))

        if [ "$ampm" = "pm" ] && [ "$hour" -ne 12 ]; then
            hour=$((hour + 12))
        elif [ "$ampm" = "am" ] && [ "$hour" -eq 12 ]; then
            hour=0
        fi

        local current_hour=$(date +%H)
        local current_min=$(date +%M)

        local target_seconds=$((hour * 3600 + minute * 60 + 300))   # reset time + 5 min buffer
        local current_seconds=$((10#$current_hour * 3600 + 10#$current_min * 60))
        local wait=$((target_seconds - current_seconds))

        if [ $wait -lt 0 ]; then
            wait=$((wait + 86400))  # reset is tomorrow
        fi

        # Clamp: minimum 5 minutes, maximum 6 hours
        if [ $wait -lt 300 ]; then
            wait=300
        elif [ $wait -gt 21600 ]; then
            wait=21600
        fi

        echo $wait
        return
    fi

    echo $WAIT_TIME  # fallback
}

# The "state" value of the crew stop record, or nothing when the file has no
# readable lowercase state. grep and sed, not jq, so the script needs nothing
# beyond a POSIX userland.
crew_stop_state() {
    grep -o '"state": *"[a-z]*"' "$CREW_STOP_FILE" 2>/dev/null | head -1 | sed 's/.*"\([a-z]*\)"$/\1/'
}

# One string field of the crew stop record as written (JSON escapes kept), or
# nothing when it is absent.
crew_stop_field() {
    sed -nE 's/.*"'"$1"'": *"(([^"\\]|\\.)*)".*/\1/p' "$CREW_STOP_FILE" 2>/dev/null | head -1
}

# Detect a BLOCKED audit verdict in the last session's output. Resuming past
# a closed gate would let the loop keep working on a PR the auditor rejected.
# Case-sensitive on purpose: the verdict token is uppercase, and a loose match
# would trip on prose that merely mentions being blocked.
check_blocked() {
    local last_lines=$(tail -100 "$SESSION_OUTPUT" 2>/dev/null)
    if echo "$last_lines" | grep -qE "$BLOCKED_PATTERN"; then
        return 0
    fi
    return 1
}

# Detect explicit requests for human input. Rate-limit exits are excluded
# first so they take precedence over the question heuristic.
check_needs_user_input() {
    local last_lines=$(tail -50 "$SESSION_OUTPUT" 2>/dev/null)

    if check_rate_limited; then
        return 1  # rate limit takes precedence, not a question
    fi

    if echo "$last_lines" | grep -qiE "$NEEDS_INPUT_PATTERN"; then
        return 0  # CLI is asking for human direction
    fi
    return 1
}

# Append a structured entry to the optional prompt log
update_prompt_log() {
    local event="$1"
    local session_num=$2
    local timestamp=$(date '+%Y-%m-%d %H:%M')

    if [ -z "$PROMPT_LOG" ]; then
        return
    fi

    cat >> "$PROMPT_LOG" << EOF

---

**[AUTO-SESSION $session_num - $event] $timestamp**
> $event via autorun.sh.

EOF
    log "Updated prompt log: $event (session $session_num)"
}

# macOS notification (silent no-op on other platforms)
notify() {
    osascript -e "display notification \"$1\" with title \"autorun.sh\" sound name \"Ping\"" 2>/dev/null
}

# Exit when the crew stop record exists; otherwise return. The record's state
# picks the exit: blocked 3, complete 5, escalated 4. A record without a known
# state still means the crew stopped, so it fails closed as an escalation (4):
# a person looks. The record stays where it is; the crew clears it when it
# takes up work again.
exit_on_crew_stop() {
    [ -e "$CREW_STOP_FILE" ] || return 0
    local state=$(crew_stop_state)
    local req=$(crew_stop_field req_id)
    local reason=$(crew_stop_field reason)
    local summary="${state:-unreadable} ${req:-backlog}"
    if [ -n "$reason" ]; then
        summary="$summary $reason"
    fi
    log "crew is stopped: $summary; resolve it in the session, then rerun"
    log "Stop record: $CREW_STOP_FILE"
    case "$state" in
        blocked)
            update_prompt_log "Crew stop recorded (blocked), autorun stopped" $SESSION_COUNT
            notify "Audit gate BLOCKED. Autorun stopped."
            exit 3
            ;;
        complete)
            update_prompt_log "Crew stop recorded (complete), autorun stopped" $SESSION_COUNT
            notify "Crew backlog complete."
            exit 5
            ;;
        *)
            update_prompt_log "Crew stop recorded (escalated), autorun stopped" $SESSION_COUNT
            notify "Crew escalated. Autorun stopped."
            exit 4
            ;;
    esac
}

# ---- Main loop ---------------------------------------------------------------

SESSION_COUNT=0

while true; do
    # A stop the crew recorded and has not cleared: never start a session
    # past it.
    exit_on_crew_stop

    ((SESSION_COUNT++))
    log ""
    log "-------- Session $SESSION_COUNT Start --------"

    # Log resume to the prompt log at the start of every resumed session
    if [ $SESSION_COUNT -gt 1 ]; then
        update_prompt_log "Session resumed after rate limit reset" $SESSION_COUNT
    fi

    # Clear previous session output
    > "$SESSION_OUTPUT"

    # Pipe the resume message on stdin so the CLI continues working
    # autonomously after resume. The CLI must run without a terminal and never
    # wait on a permission prompt; the default CLI_RESUME_CMD does this with
    # --print and --permission-prompts none.
    echo "$RESUME_MESSAGE" | eval "$CLI_RESUME_CMD" 2>&1 | tee -a "$LOG_FILE" | tee "$SESSION_OUTPUT"

    # pipefail makes this the CLI's (eval element's) status, not the last tee's.
    EXIT_CODE=$?
    log "Session ended with exit code: $EXIT_CODE"

    # Ctrl+C means clean exit
    if [ $EXIT_CODE -eq 130 ]; then
        log "Manually interrupted. Exiting."
        exit 0
    fi

    # The crew recorded why it stopped; never resume past a recorded stop.
    exit_on_crew_stop

    # BLOCKED audit verdict means stop; never resume past a closed gate.
    # Checked before the rate limit, so a verdict in a rate-limited session's
    # output stops the loop rather than waiting it out.
    if [ $CHECK_BLOCKED_OUTPUT -eq 1 ] && check_blocked; then
        log "BLOCKED: session output matched BLOCKED_PATTERN (\"$BLOCKED_PATTERN\")."
        log "The audit gate is closed. Resolve the blockers, then resume manually."
        update_prompt_log "BLOCKED audit verdict detected, autorun stopped" $SESSION_COUNT
        notify "Audit gate BLOCKED. Autorun stopped."
        exit 3
    fi

    # Rate limit means wait and loop
    if check_rate_limited; then
        DYNAMIC_WAIT=$(calculate_wait_time)
        WAIT_HOURS=$(echo "scale=1; $DYNAMIC_WAIT / 3600" | bc)

        log "Rate limit detected. Waiting ~${WAIT_HOURS}h for reset."
        update_prompt_log "Rate limit hit, waiting ${WAIT_HOURS}h for reset" $SESSION_COUNT
        log "Next attempt at: $(date -v+${DYNAMIC_WAIT}S '+%Y-%m-%d %H:%M:%S' 2>/dev/null || date -d "+${DYNAMIC_WAIT} seconds" '+%Y-%m-%d %H:%M:%S' 2>/dev/null)"
        notify "Rate limited. Resuming in ${WAIT_HOURS}h"
        sleep $DYNAMIC_WAIT
        continue
    fi

    # CLI is asking for human direction; stop and notify
    if check_needs_user_input; then
        log "PAUSED: CLI is waiting for user input or clarification."
        log "Review the output and respond manually."
        update_prompt_log "PAUSED, CLI needs user input, manual response required" $SESSION_COUNT
        notify "CLI needs your input!"
        exit 2
    fi

    # Session ended for an unknown reason (task complete, error, etc.)
    log "Session ended, reason unclear (possibly completed or error)."
    log "Review output and decide whether to resume manually."
    update_prompt_log "Session ended, reason unclear, review needed" $SESSION_COUNT
    notify "Session ended, review needed"
    exit 1
done

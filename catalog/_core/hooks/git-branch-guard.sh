#!/bin/bash
# git-branch-guard.sh
# PreToolUse hook for Claude Code and preToolUse hook for GitHub Copilot CLI.
# Blocks `git commit` and `git push` when the current branch does not match
# a configurable pattern (default: feature/*). Prints one JSON decision
# document on stdout in the format of the harness that called it.
#
# Harness detection (see docs/copilot-hooks.md for citations):
#   Claude Code, and Copilot's VS Code-compatible payload (hooks registered
#   under the PascalCase `PreToolUse`, e.g. from .claude/settings.json):
#     {"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"..."}}
#     -> {"hookSpecificOutput":{"hookEventName":"PreToolUse",
#          "permissionDecision":"allow"|"deny","permissionDecisionReason":"..."}}
#   Copilot CLI native (camelCase `preToolUse` in .github/hooks/*.json):
#     {"toolName":"bash","toolArgs":"{\"command\":\"...\"}", ...}
#     (`toolArgs` is documented as a JSON *string*)
#     -> {"permissionDecision":"allow"|"deny","permissionDecisionReason":"..."}
#   Copilot's camelCase preToolUse has no documented matcher, so this script
#   filters on toolName itself: only the `bash` shell tool is inspected.
#
# Configuration (env var):
#   BRANCH_GUARD_PATTERN  Glob pattern for allowed branches. Default: feature/*
#                         Examples: "feature/*", "feature/*|fix/*",
#                         "release/*", "*"
#
# Install: configure_git_guard.py registers it idempotently
# (--harness claude -> .claude/settings.json,
#  --harness copilot -> .github/hooks/kitt-git-branch-guard.json).

set -euo pipefail

PATTERN="${BRANCH_GUARD_PATTERN:-feature/*}"

INPUT=$(cat)

# Copilot-native payloads carry camelCase toolName and no hook_event_name.
HARNESS=$(printf '%s' "$INPUT" | jq -r 'if has("hook_event_name") then "claude" elif has("toolName") then "copilot" else "claude" end')

if [ "$HARNESS" = "copilot" ]; then
  TOOL=$(printf '%s' "$INPUT" | jq -r '.toolName // ""')
  if [ "$TOOL" != "bash" ]; then
    exit 0
  fi
  # toolArgs is a JSON string per the docs; tolerate an object as well.
  CMD=$(printf '%s' "$INPUT" | jq -r '(.toolArgs // "") | (if type == "string" then (try fromjson catch {}) else . end) | if type == "object" then (.command // "") else "" end')
else
  CMD=$(printf '%s' "$INPUT" | jq -r '.tool_input.command // ""')
fi

# Only act on git commit or git push. Exit silently for everything else.
if ! printf '%s' "$CMD" | grep -qE '^git( -C [^ ]+)? (commit|push)'; then
  exit 0
fi

# Extract -C <dir> if the command targets a specific repo (macOS-compatible).
DIR=$(printf '%s' "$CMD" | sed -n 's/.*-C \([^ ]*\).*/\1/p' | head -1)

if [ -n "$DIR" ]; then
  BRANCH=$(git -C "$DIR" branch --show-current 2>/dev/null || echo "")
else
  BRANCH=$(git branch --show-current 2>/dev/null || echo "")
fi

# Bash glob match against the configured pattern. `|` separates
# alternatives ("feature/*|fix/*"): inside [[ ]] an unquoted `|` is not
# alternation without extglob, so each alternative is matched in turn.
MATCHED=0
IFS='|' read -r -a ALTERNATIVES <<< "$PATTERN"
for ALT in "${ALTERNATIVES[@]}"; do
  # shellcheck disable=SC2053
  if [[ "$BRANCH" == $ALT ]]; then
    MATCHED=1
    break
  fi
done

if [ "$MATCHED" = 1 ]; then
  DECISION="allow"
  REASON="Branch $BRANCH matches pattern $PATTERN; commit/push allowed"
else
  DECISION="deny"
  REASON="git commit/push blocked: branch $BRANCH does not match pattern $PATTERN"
fi

if [ "$HARNESS" = "copilot" ]; then
  jq -cn --arg d "$DECISION" --arg r "$REASON" \
    '{permissionDecision: $d, permissionDecisionReason: $r}'
else
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"%s","permissionDecisionReason":"%s"}}\n' "$DECISION" "$REASON"
fi

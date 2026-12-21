#!/usr/bin/env bash
# approve-reqs.sh
#
# Record the operator's approval of one or more requirement files, for
# projects whose kitt.yml sets `crew.gates.req_review: pre_approved`.
#
# The operator runs this in a terminal window of their own, outside the agent
# session. Every file is printed on the controlling terminal (/dev/tty; the
# console on Windows) and stamped only after the operator answers
# `Approve <id>? [y/N]` there with y. A process with no terminal gets every
# file refused: a model's shell tool as it ordinarily runs, and a command the
# operator types with `!` in a Claude Code session, which cannot open
# /dev/tty either.
#
# The stamp records the operator's approval. The terminal confirmation, and
# the approval-guard hook where a project registers it, block a model's
# ordinary routes to writing one; neither makes a forged stamp impossible for
# a model that deliberately works around them (by wrapping this script in a
# pseudo-terminal, or by writing the line into the file itself).
#
#   approve-reqs.sh requirements/REQ-AUTH-1.md
#   approve-reqs.sh requirements/REQ-AUTH-1.md@sha256:<hash>
#
# `path@hash` is refused without asking when the file's current hash no
# longer matches the one the operator was shown (`check_req_approval`
# reports it), so an edit made after the showing is never approved.
# Arguments are passed to `kitt approve-reqs` unchanged; see
# `kitt approve-reqs --help`.

set -euo pipefail

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" >/dev/null && pwd)"
plugin_root="$(dirname "$script_dir")"

if ! command -v uv >/dev/null 2>&1; then
  echo "approve-reqs: uv was not found on PATH; install it (https://docs.astral.sh/uv/) and retry." >&2
  exit 1
fi

exec uv run --quiet --project "$plugin_root/server" kitt approve-reqs "$@"

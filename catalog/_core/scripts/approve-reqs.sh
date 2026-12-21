#!/usr/bin/env bash
# approve-reqs.sh
#
# Record the operator's approval of one or more requirement files, for
# projects whose kitt.yml sets `crew.gates.req_review: pre_approved`.
#
# The operator runs this, never a model: type it with `!` in the session,
# or run it in a terminal. The crew has no tool that writes an approval.
#
#   approve-reqs.sh requirements/REQ-AUTH-1.md
#   approve-reqs.sh requirements/REQ-AUTH-1.md@sha256:<hash>
#
# `path@hash` stamps the file only if its current hash still matches the
# one the operator was shown (`check_req_approval` reports it), so an edit
# made after the showing is never approved; it never asks. A bare `path`
# prints the file and asks `Approve <id>? [y/N]` when run in a terminal,
# and is refused when stdin is not one (as under `!`), with the
# `path@hash` argument to pass instead. Arguments are passed to
# `kitt approve-reqs` unchanged; see `kitt approve-reqs --help`.

set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
plugin_root="$(dirname "$script_dir")"

if ! command -v uv >/dev/null 2>&1; then
  echo "approve-reqs: uv was not found on PATH; install it (https://docs.astral.sh/uv/) and retry." >&2
  exit 1
fi

exec uv run --quiet --project "$plugin_root/server" kitt approve-reqs "$@"

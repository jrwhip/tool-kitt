#!/usr/bin/env bash
# Copy the golden-REQ-3 workspace to a scratch directory and make each
# member its own git repository, so the auditor's write-scope check
# (`git status --porcelain` per member) has a clean baseline to compare to.
#
# Usage: evals/golden-req-3/prepare-run.sh <scratch-dir>
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 <scratch-dir>" >&2
  exit 2
fi

src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fixture"
dest="$1"

if [[ -e "$dest" ]]; then
  echo "refusing to overwrite existing $dest" >&2
  exit 1
fi

mkdir -p "$dest"
# Everything except local install state.
tar -C "$src" \
  --exclude=node_modules --exclude=.venv --exclude=__pycache__ \
  --exclude=.pytest_cache --exclude=.ruff_cache --exclude=coverage \
  --exclude=.coverage \
  -cf - . | tar -C "$dest" -xf -

for member in backend frontend; do
  (
    cd "$dest/$member"
    git init -q -b feature/golden-req-3
    printf '.venv/\n__pycache__/\n.pytest_cache/\n.ruff_cache/\n.coverage\nnode_modules/\ncoverage/\n' > .gitignore
    git add -A
    git -c user.name=kitt-eval -c user.email=kitt-eval@localhost commit -q -m "golden-REQ-3 fixture baseline"
  )
done

(cd "$dest/frontend" && npm ci --no-audit --no-fund --silent)

echo "ready: $dest"
echo "launch the crew from $dest (workspace mode); Phase A targets REQ-GOLD-3A as a blocker fix."

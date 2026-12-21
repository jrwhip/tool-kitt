"""Idempotent ``.gitignore`` maintenance for KITT-managed files.

KITT writes two kinds of machine-local file into a project that must
NOT land in source control:

* The embeddings sidecar (``LEARNINGS.embeddings.npz``), a binary of
  ~130KB to several MB of dense vectors keyed by the local embedding
  model's version. Committing it produces noisy diffs and merge
  conflicts on something every developer regenerates locally anyway.
  KITT generates it transparently whenever a search runs and the
  markdown corpus has changed.
* The crew stop record (``.kitt/crew-stop.json``), which the crew
  orchestrator writes when it stops for a person and ``autorun.sh``
  reads to decide its exit. It describes one session on one machine.

The operator should never have to think about either. This module
makes sure each is ``.gitignore``-d without the operator having to
know it exists.

Idempotent: a fresh project gets a ``.gitignore`` holding a labelled
KITT section with the entry; a project that already gitignores the
file is a no-op; a project whose ``.gitignore`` already has the KITT
section gets the entry added inside it, footer or not; any other ``.gitignore`` gets
the KITT section appended, so the operator can see what KITT added
and why.

Failures here are logged at WARNING and swallowed. The write that
called this helper already succeeded; the gitignore not being updated
is recoverable on the next call and not worth bubbling an error up to
the caller.
"""

from __future__ import annotations

import logging
from pathlib import Path

from ..product import LOGGER_NAME
from ._embeddings import EMBEDDINGS_SIDECAR_FILENAME

logger = logging.getLogger(LOGGER_NAME)

# Section markers around the entries KITT writes. Matched on read, so a
# later entry joins the existing section rather than starting a second.
_KITT_GITIGNORE_HEADER = "# KITT (do not edit between markers)"
_KITT_GITIGNORE_FOOTER = "# /KITT"


def _gitignore_has_entry(text: str, entry: str) -> bool:
    """Return True if ``entry`` already appears as a stand-alone line in *text*.

    Tolerates leading ``/`` (anchored paths), trailing whitespace, and
    comment lines. Does NOT do glob matching; an entry like ``*.npz``
    in the gitignore would not be detected as covering
    ``LEARNINGS.embeddings.npz``, so KITT would append the literal entry
    redundantly. The current corpus is too small for that to matter;
    revisit if a project actually carries an ``*.npz`` glob.
    """
    target = entry.strip().lstrip("/")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lstrip("/") == target:
            return True
    return False


def _with_entry(existing: str, entry: str) -> str:
    """``existing`` with ``entry`` inside the KITT section, adding the section if absent.

    The entry goes just above the section's footer. A section whose
    footer is missing (an operator deleted it) ends at its last line
    before a blank line or the end of the file, and the entry goes after
    that line; a second header is never written.
    """
    lines = existing.splitlines(keepends=True)
    stripped = [line.strip() for line in lines]
    if _KITT_GITIGNORE_HEADER in stripped:
        start = stripped.index(_KITT_GITIGNORE_HEADER)
        if _KITT_GITIGNORE_FOOTER in stripped[start:]:
            end = stripped.index(_KITT_GITIGNORE_FOOTER, start)
        else:
            end = start + 1
            while end < len(lines) and stripped[end]:
                end += 1
        before = "".join(lines[:end])
        if not before.endswith("\n"):
            before += "\n"
        return before + f"{entry}\n" + "".join(lines[end:])

    section = f"{_KITT_GITIGNORE_HEADER}\n{entry}\n{_KITT_GITIGNORE_FOOTER}\n"
    if not existing:
        return section
    # Leading blank line so the section sits visibly apart from the
    # operator's content.
    if not existing.endswith("\n"):
        existing += "\n"
    return existing + "\n" + section


def ensure_gitignored(workspace: Path, entry: str) -> None:
    """Make sure ``<workspace>/.gitignore`` lists ``entry``.

    - If ``<workspace>/.gitignore`` does not exist, create it with a
      KITT-labelled section containing the entry.
    - If the file already lists the entry (literal line), no-op.
    - If the file has the KITT section, add the entry inside it.
    - Otherwise append the KITT-labelled section.

    All filesystem errors are logged at WARNING and swallowed.
    """
    gitignore = workspace / ".gitignore"

    try:
        existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    except OSError as e:
        logger.warning(
            "Cannot read %s to check for the `%s` entry (%s); skipping "
            ".gitignore update. The file may end up tracked by git if the "
            "operator commits without noticing.",
            gitignore,
            entry,
            e,
        )
        return

    if _gitignore_has_entry(existing, entry):
        return

    try:
        gitignore.write_text(_with_entry(existing, entry), encoding="utf-8")
    except OSError as e:
        logger.warning(
            "Cannot write %s to add the `%s` entry (%s); the file may end "
            "up tracked by git if the operator commits without noticing.",
            gitignore,
            entry,
            e,
        )
        return

    logger.info(
        "Added `%s` to %s. The file is machine-specific and should not be committed.",
        entry,
        gitignore,
    )


def ensure_sidecar_gitignored(workspace: Path) -> None:
    """Make sure the workspace's ``.gitignore`` lists the embeddings sidecar.

    Workspace mode only. Called from
    :func:`learnings.append_learnings` and
    :func:`learnings.seed_learnings` after the first write to the
    workspace's LEARNINGS.md. Outside-workspace mode skips this
    helper entirely because there is no project repo to gitignore in
    (the global LEARNINGS.md and sidecar live under ``~/.kitt/``).
    """
    ensure_gitignored(workspace, EMBEDDINGS_SIDECAR_FILENAME)

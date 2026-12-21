"""Requirement approval, backlog order, and stop records for unattended crew runs.

The crew's REQ review gate shows the operator each requirement before
an agent works from it. With ``crew.gates.req_review: pre_approved``
(see :mod:`kitt.tools._crew_gates`) the operator reads and approves a
batch of requirements ahead of time, and a run proceeds on any
requirement whose approval still matches what the operator read. These
functions keep that check deterministic:

* :func:`requirement_hash` covers the whole file as written except the
  values of ``status`` and ``approved``, and a ``status`` or
  ``approved`` line that holds nothing but its value: frontmatter
  comments, key order and layout included. A status change, the first
  ``status`` line included, or a re-stamp never voids an approval; any
  other edit does.
* :func:`check_req_approval` reports whether one requirement's stamp
  is ``approved``, ``stale`` (edited since), or ``missing``, and the
  requirement's current hash.
* :func:`approve_reqs` stamps ``approved: sha256:<hex>`` into each
  requirement's frontmatter, but only when the file still hashes to the
  value :func:`check_req_approval` returned when it was shown, so the
  stamp covers exactly the text the operator approved. The stamp
  records the operator's approval, given through ``kitt approve-reqs``
  (the ``kitt-core`` plugin's ``scripts/approve-reqs.sh``), which
  confirms each file on the terminal; :func:`register` does not expose
  this function to the MCP server. That confirmation, and the
  ``approval-guard`` hook where a project registers it, block a model's
  ordinary routes to writing a stamp. Neither makes a forged stamp
  impossible for a model that deliberately works around them.
* :func:`set_req_status` records ``status:`` in the frontmatter; the
  orchestrator writes ``done`` when the audit returns UNBLOCKED and
  ``cancelled`` when the operator cancels a requirement at review.
* :func:`next_ready_req` picks the next requirement a backlog run
  should take: ``status: pending``, every ``depends_on`` entry
  ``done``, approved when the project pre-approves, lowest
  ``priority`` first. Every other requirement is accounted for in its
  result.
* :func:`record_crew_stop` writes ``.kitt/crew-stop.json`` in the
  session's launch directory when the orchestrator stops for a person
  or finishes a backlog, so ``autorun.sh`` reads why the session ended
  from a file rather than from the session's output.
  :func:`clear_crew_stop` deletes it when the crew takes up work again,
  which is what lets ``autorun.sh`` run the next session.

Both requirement writers rewrite the value of one top-level frontmatter
field and keep everything else as written: the key, a comment after the
value, every other line, the delimiter lines, a leading byte order mark,
and the file's own line endings byte for byte. They find the value from
the parsed YAML, exactly as :func:`requirement_hash` finds the values it
leaves out, so what a writer replaces is what the hash ignores. They
parse the text they built before writing it: the file is written only
when the field reads back as the value just set and every other field
and the body read back unchanged, and only when the file on disk is
still the one they read. A field the writers cannot rewrite on its own
(flow-style frontmatter, a duplicated key), a file changed while being
updated, and a write the filesystem refuses are reported and the file
left as it was.

Only local requirement files carry frontmatter. With
``requirements.source: jira`` there is nothing to stamp; the REQ
review gate runs per requirement whatever the gate setting says, and
:func:`next_ready_req` reports that as an error.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from .._atomic_write import atomic_write_bytes
from ._crew_gates import REQ_REVIEW_PRE_APPROVED, parse_gates
from .crew_contracts import _split_frontmatter

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

HASH_PREFIX = "sha256:"
STATUS_VALUES: tuple[str, ...] = ("pending", "in_progress", "done", "cancelled")
UNHASHED_FIELDS: tuple[str, ...] = ("approved", "status")
DEFAULT_REQUIREMENTS_DIR = "requirements"

APPROVAL_APPROVED = "approved"
APPROVAL_STALE = "stale"
APPROVAL_MISSING = "missing"

CREW_STOP_FILE = ".kitt/crew-stop.json"
KITT_DIR_GITIGNORE = ".kitt/.gitignore"
CREW_STOP_STATES: tuple[str, ...] = ("blocked", "escalated", "complete")


def _normalized(text: str) -> str:
    """``text`` with ``\\n`` line endings and no trailing spaces or tabs on any line."""
    return "\n".join(line.rstrip(" \t") for line in text.replace("\r\n", "\n").split("\n"))


# What an unhashed value hashes as, and an unhashed entry that is
# nothing but its key and that value on one line.
_VALUE_PLACEHOLDER = "<value>"
_BARE_ENTRY = re.compile(r"""[ \t]*(["']?)(?:approved|status)\1[ \t]*: <value>""")


def requirement_hash(frontmatter_text: str, body: str) -> str:
    """The approval hash of a requirement.

    Covers the whole file as written except the values of ``status``
    and ``approved``. Each top-level ``status`` and ``approved`` entry
    the YAML parser reads (see :func:`_fields`) keeps its key, its
    comments and every line it spans; only its value is replaced by a
    fixed placeholder, an empty value included. A ``status`` or
    ``approved`` entry that is nothing but the key and its value on one
    line, with no comment, is left out altogether, so a file with no
    ``status`` or ``approved`` line hashes the same as the file once
    :func:`set_req_status` or :func:`approve_reqs` has written one:
    each appends exactly such a line. The rest of the frontmatter,
    comments, key order and layout included, and the body are hashed as
    written. Line endings count as ``\\n``, and trailing spaces and tabs
    on a line and blank lines at either end of the body are ignored, so
    re-saving the file in another editor does not void an approval.
    Every other change does.

    Raises ``yaml.YAMLError`` or ``ValueError`` when the frontmatter is
    not a YAML mapping.
    """
    line_starts = [0]
    for line in frontmatter_text.splitlines(keepends=True):
        line_starts.append(line_starts[-1] + len(line))
    pieces: list[str] = []
    position = 0
    for field in _fields(frontmatter_text):
        if field.key not in UNHASHED_FIELDS:
            continue
        start, end = field.value_span
        first, last = line_starts[field.start], line_starts[field.end]
        entry = frontmatter_text[first:start] + field.replacement(_VALUE_PLACEHOLDER)
        entry += frontmatter_text[end:last]
        if _BARE_ENTRY.fullmatch(entry.rstrip()):
            start, end, replacement = first, last, ""
        else:
            replacement = field.replacement(_VALUE_PLACEHOLDER)
        pieces += [frontmatter_text[position:start], replacement]
        position = end
    pieces.append(frontmatter_text[position:])
    frontmatter = _normalized("".join(pieces))
    body_text = _normalized(body).strip("\n")
    payload = f"{frontmatter}\n---\n{body_text}"
    return HASH_PREFIX + hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Req:
    """A requirement file read into its parts.

    ``text`` is the whole file as read, and is exactly ``bom +
    opening + frontmatter_text + closing + body``: ``bom`` is any byte
    order mark before the opening ``---`` line, and ``opening`` and
    ``closing`` are the two delimiter lines as written, line endings
    included.
    """

    frontmatter: dict[str, Any]
    frontmatter_text: str
    body: str
    newline: str
    text: str
    bom: str
    opening: str
    closing: str


@dataclass(frozen=True)
class _ReqError:
    """Why a requirement file cannot be used.

    ``reason`` is the problem on its own, for the ``invalid`` entry of a
    backlog file; ``message`` names the file as well.
    """

    path: Path
    reason: str

    @property
    def message(self) -> str:
        return f"requirement {self.path}: {self.reason}"


def _newline(text: str) -> str:
    """The line ending of ``text``'s first line: ``\\r\\n`` or ``\\n``."""
    first, _, _ = text.partition("\n")
    return "\r\n" if first.endswith("\r") else "\n"


def _parse_req(path: Path, text: str) -> _Req | _ReqError:
    frontmatter_text, body = _split_frontmatter(text)
    if frontmatter_text is None:
        first = text.lstrip("\ufeff").partition("\n")[0]
        if first.strip() == "---":
            return _ReqError(path, "frontmatter opened by `---` is never closed by `---`")
        return _ReqError(path, "no YAML frontmatter (the file must start with a `---` line)")
    try:
        parsed = yaml.safe_load(frontmatter_text)
    except yaml.YAMLError as e:
        return _ReqError(path, f"malformed frontmatter: {e}")
    if not isinstance(parsed, dict):
        return _ReqError(path, "frontmatter is not a mapping")
    # _split_frontmatter cuts the same lines: the BOM, the opening line,
    # the frontmatter, the closing line, then the body.
    stripped = text.lstrip("\ufeff")
    bom = text[: len(text) - len(stripped)]
    opening = stripped.splitlines(keepends=True)[0]
    closing = stripped[len(opening) + len(frontmatter_text) : len(stripped) - len(body)]
    return _Req(parsed, frontmatter_text, body, _newline(text), text, bom, opening, closing)


def _read_req(path: Path) -> _Req | _ReqError:
    if not path.is_absolute():
        return _ReqError(path, "path must be absolute")
    if not path.is_file():
        return _ReqError(path, "not found")
    try:
        data = path.read_bytes()
    except OSError as e:
        return _ReqError(path, f"cannot read: {e}")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        return _ReqError(path, f"not valid UTF-8: {e}")
    return _parse_req(path, text)


@dataclass(frozen=True)
class _Field:
    """A top-level frontmatter entry whose lines hold nothing else.

    ``start`` is the key's line and ``end`` the line after the value's
    last (both 0-based, ``[start, end)``), as the YAML parser places
    them. ``value_span`` is the value's text as character offsets
    ``[start, end)`` into the frontmatter, without the line break or
    blank space after it. ``inline`` says the value starts on the key's
    line; its span then begins right after the colon, taking the blank
    space before the value with it.
    """

    key: str
    start: int
    end: int
    value_span: tuple[int, int]
    inline: bool

    def replacement(self, value: str) -> str:
        """The text that puts ``value`` in place of the value span."""
        return f" {value}" if self.inline else value


def _fields(frontmatter_text: str) -> list[_Field]:
    """The top-level entries of the frontmatter that sit on lines of their own.

    Each entry runs from its key's line through the line its value ends
    on; a value that ends at the start of a later line (a block scalar)
    ends on the line before. A comment line under an entry belongs to
    it only when it falls inside that range. An entry whose key is not a
    scalar, or that shares a line with another entry (flow-style
    frontmatter, ``{id: R, status: pending}``), is left out, so its
    lines are hashed and never rewritten.

    Raises ``yaml.YAMLError`` when the text does not parse and
    ``ValueError`` when it is not a mapping.
    """
    root = yaml.compose(frontmatter_text, Loader=yaml.SafeLoader)
    if not isinstance(root, yaml.MappingNode):
        raise ValueError("frontmatter is not a mapping")
    spans: list[tuple[Any, int, int, tuple[int, int], bool]] = []
    for key, value in root.value:
        start = key.start_mark.line
        end_line, end_column = value.end_mark.line, value.end_mark.column
        end = end_line if end_column == 0 and end_line > start else end_line + 1
        value_start, value_end = value.start_mark.index, value.end_mark.index
        while value_end > value_start and frontmatter_text[value_end - 1] in " \t\r\n":
            value_end -= 1
        before = frontmatter_text[:value_start].rstrip(" \t")
        inline = before.endswith(":")
        if inline:
            value_start = len(before)
        spans.append((key, start, end, (value_start, value_end), inline))
    return [
        _Field(key.value, start, end, value_span, inline)
        for i, (key, start, end, value_span, inline) in enumerate(spans)
        if isinstance(key, yaml.ScalarNode)
        and not any(s < end and start < e for j, (_, s, e, _, _) in enumerate(spans) if j != i)
    ]


def _set_field(frontmatter_text: str, key: str, value: str, newline: str) -> tuple[str, bool]:
    """Set one top-level frontmatter field, keeping everything but its value as written.

    The field's value (see :func:`_fields`) becomes ``value``; the key,
    a comment after the old value (``status: done  # pending | done``)
    and every other line stay as they were. A field the frontmatter
    does not hold is appended as a ``key: value`` line. Returns the new
    text and whether the field's value was replaced; a key that appears
    more than once is not replaced, and the text comes back unchanged.
    """
    matches = [f for f in _fields(frontmatter_text) if f.key == key]
    if not matches:
        if frontmatter_text and not frontmatter_text.endswith("\n"):
            frontmatter_text += newline
        return frontmatter_text + f"{key}: {value}{newline}", False
    if len(matches) > 1:
        return frontmatter_text, False
    field = matches[0]
    start, end = field.value_span
    return frontmatter_text[:start] + field.replacement(value) + frontmatter_text[end:], True


def _write_field(path: Path, req: _Req, key: str, value: str) -> str | None:
    """Write ``key: value`` into the requirement's frontmatter, or say why not.

    The rewritten text keeps the file's byte order mark and delimiter
    lines as read, and is encoded to the exact bytes that will land on
    disk; those bytes are decoded and parsed again before the write.
    They land only when the field reads back as ``value`` and every
    other field and the body read back as they were. A field the
    frontmatter already has must be rewritten in place: when its value
    was not replaced (a duplicated key, a key sharing a line with
    another, a value the frontmatter holds only through a ``<<`` merge),
    an appended line would sit beside the original, so the rewrite is
    refused. Just before writing, the file is read again,
    and a file that no longer holds the bytes ``req`` was read from is
    refused rather than overwritten. A refused rewrite or a failed write
    leaves the file untouched and returns the error.
    """
    frontmatter_text, replaced = _set_field(req.frontmatter_text, key, value, req.newline)
    data = f"{req.bom}{req.opening}{frontmatter_text}{req.closing}{req.body}".encode()
    reread = _parse_req(path, data.decode("utf-8"))
    if (
        (key in req.frontmatter and not replaced)
        or not isinstance(reread, _Req)
        or reread.frontmatter != {**req.frontmatter, key: value}
        or reread.body != req.body
    ):
        return f"requirement {path}: could not rewrite {key} safely; edit the file by hand"
    try:
        if path.read_bytes() != req.text.encode("utf-8"):
            return f"requirement {path} changed while being updated; retry"
        atomic_write_bytes(path, data)
    except OSError as e:
        return f"requirement {path}: could not write {key}: {e}"
    return None


def _approval_state(frontmatter: dict[str, Any], digest: str) -> str:
    recorded = frontmatter.get("approved")
    if not isinstance(recorded, str) or not recorded.startswith(HASH_PREFIX):
        return APPROVAL_MISSING
    return APPROVAL_APPROVED if recorded == digest else APPROVAL_STALE


def approve_reqs(reqs: list[dict[str, str]]) -> str:
    """Record the operator's approval of each requirement as it was shown.

    Call this only after the operator has read each requirement in full
    and said to approve it. Each entry carries the hash
    :func:`check_req_approval` returned when the requirement was shown;
    a file whose current hash differs has changed since the operator
    read it and is not stamped. A matching file gets
    ``approved: sha256:<hex>`` in its frontmatter, replacing any earlier
    stamp.

    Args:
        reqs: One ``{"path": <absolute path>, "expected_hash": <hash>}``
            entry per local requirement file the operator approved.

    Returns:
        JSON: ``{"ok": bool, "approved": [{"path", "id", "hash"}],
        "errors": [...]}``. A malformed entry, a file that cannot be
        read or has no mapping frontmatter, a file changed since it was
        shown, a file whose frontmatter cannot be rewritten safely, and
        a file the filesystem refuses to write are reported in
        ``errors`` and left untouched; the others are still stamped.
    """
    approved: list[dict[str, str]] = []
    errors: list[str] = []
    for entry in reqs:
        raw = entry.get("path") if isinstance(entry, dict) else None
        expected = entry.get("expected_hash") if isinstance(entry, dict) else None
        if not isinstance(raw, str) or not raw or not isinstance(expected, str) or not expected:
            errors.append(f"each entry needs a `path` and an `expected_hash`, got {entry!r}")
            continue
        path = Path(raw).expanduser()
        req = _read_req(path)
        if isinstance(req, _ReqError):
            errors.append(req.message)
            continue
        digest = requirement_hash(req.frontmatter_text, req.body)
        if digest != expected:
            errors.append(
                f"requirement {path} changed since it was shown "
                f"(shown {expected}, now {digest}); show it again before approving"
            )
            continue
        failure = _write_field(path, req, "approved", digest)
        if failure:
            errors.append(failure)
            continue
        approved.append(
            {"path": str(path), "id": str(req.frontmatter.get("id") or path.stem), "hash": digest}
        )
    return json.dumps({"ok": not errors, "approved": approved, "errors": errors}, indent=2)


def check_req_approval(req_path: str) -> str:
    """Report a requirement's current hash and whether its approval matches it.

    Args:
        req_path: Absolute path of a local requirement file.

    Returns:
        JSON: ``{"ok": bool, "path", "id", "state": "approved" | "stale"
        | "missing", "hash", "errors": [...]}``. ``hash`` is the
        requirement's current hash: the operator approves this text by
        running ``approve-reqs.sh <path>@<hash>`` in a terminal window
        outside the agent session, which asks there and stamps the file
        only if it still hashes to this value.
        ``stale`` means the requirement changed after approval; the REQ
        review gate runs again before any dispatch. Read-only.
    """
    path = Path(req_path).expanduser()
    req = _read_req(path)
    if isinstance(req, _ReqError):
        return json.dumps(
            {
                "ok": False,
                "path": str(path),
                "id": path.stem,
                "state": None,
                "hash": None,
                "errors": [req.message],
            },
            indent=2,
        )
    digest = requirement_hash(req.frontmatter_text, req.body)
    return json.dumps(
        {
            "ok": True,
            "path": str(path),
            "id": str(req.frontmatter.get("id") or path.stem),
            "state": _approval_state(req.frontmatter, digest),
            "hash": digest,
            "errors": [],
        },
        indent=2,
    )


def set_req_status(req_path: str, status: str) -> str:
    """Record a requirement's ``status:`` in its frontmatter.

    The approval stamp is unaffected, because the hash leaves out the
    ``status`` value, and a ``status`` line this appends altogether.

    Args:
        req_path: Absolute path of a local requirement file.
        status: One of ``pending``, ``in_progress``, ``done``,
            ``cancelled``.

    Returns:
        JSON: ``{"ok": bool, "path", "status", "errors": [...]}``. A
        file that cannot be read, has no mapping frontmatter, whose
        frontmatter cannot be rewritten safely, or that the filesystem
        refuses to write is reported in ``errors`` and left untouched.
    """
    path = Path(req_path).expanduser()
    value = status.strip()
    if value not in STATUS_VALUES:
        return json.dumps(
            {
                "ok": False,
                "path": str(path),
                "status": None,
                "errors": [f"status must be one of {', '.join(STATUS_VALUES)}, got {status!r}"],
            },
            indent=2,
        )
    req = _read_req(path)
    if isinstance(req, _ReqError):
        failure: str | None = req.message
    else:
        failure = _write_field(path, req, "status", value)
    if failure:
        return json.dumps(
            {"ok": False, "path": str(path), "status": None, "errors": [failure]}, indent=2
        )
    return json.dumps({"ok": True, "path": str(path), "status": value, "errors": []}, indent=2)


def _is_priority(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _natural_key(text: str) -> list[str | int]:
    """``text`` split into text and number runs, so ``REQ-2`` sorts before ``REQ-10``.

    ``re.split`` with a capture group alternates text and digits starting
    with text, so two keys compare position by position, str with str
    and int with int.
    """
    return [int(part) if i % 2 else part for i, part in enumerate(re.split(r"(\d+)", text))]


def _priority_key(entry: dict[str, Any]) -> tuple[int, int, list[str | int]]:
    priority = entry["priority"]
    if not _is_priority(priority):
        return (1, 0, _natural_key(entry["id"]))
    return (0, priority, _natural_key(entry["id"]))


def _requirements_dir(
    kitt_yml: Path, requirements: dict[str, Any], errors: list[str]
) -> Path | None:
    """The local requirements directory ``kitt.yml`` names, or None after an error."""
    local = requirements.get("local")
    if local is None:
        local = {}
    if not isinstance(local, dict):
        errors.append(f"kitt.yml `requirements.local` must be a mapping, got {local!r}")
        return None
    rel: Any = local.get("path")
    if rel is None or (isinstance(rel, str) and not rel.strip()):
        rel = DEFAULT_REQUIREMENTS_DIR
    if not isinstance(rel, str):
        errors.append(f"kitt.yml `requirements.local.path` must be a string, got {rel!r}")
        return None
    return kitt_yml.parent / rel.strip()


def _is_ignored(path: Path) -> bool:
    """Whether a ``.md`` file in the requirements directory is not a requirement.

    ``README.md`` (any case) and any file whose name starts with ``_``
    (a template, a note) are not requirements. Every other one is.
    """
    return path.name.lower() == "readme.md" or path.name.startswith("_")


def _invalid_reason(path: Path, frontmatter: dict[str, Any]) -> str | None:
    """Why a parsed requirement file cannot be run, or None when it can."""
    req_id = frontmatter.get("id")
    if req_id is None:
        return "no `id` (the key is lowercase `id:`)"
    if not isinstance(req_id, str) or not req_id.strip():
        return f"`id` must be a non-empty string, got {req_id!r}"
    if req_id != path.stem:
        return (
            f"file is named {path.name} but its id is {req_id!r}; the crew resolves a "
            f"requirement as <requirements.local.path>/<id>.md, so the id must be "
            f"{path.stem!r} or the file renamed {req_id}.md"
        )
    status = frontmatter.get("status")
    if status is None:
        return "no `status`"
    if not isinstance(status, str) or status not in STATUS_VALUES:
        return f"unrecognized status {status!r}; expected one of {', '.join(STATUS_VALUES)}"
    return None


def next_ready_req(kitt_yml_path: str) -> str:
    """Pick the next requirement a backlog crew run should take.

    Every file directly under the project's ``requirements.local.path``
    (default ``requirements``) whose extension is ``.md`` in any case is
    a requirement, except ``README.md`` (any case) and files whose name
    starts with ``_`` (templates, notes), which are listed in
    ``ignored``. A requirement file must end in a lowercase ``.md``, be
    UTF-8, open and close its frontmatter with ``---`` lines, have
    frontmatter that parses to a mapping, carry an ``id`` that is a
    non-empty string equal to the filename stem (the crew resolves a
    requirement as ``<id>.md``), and a ``status`` of exactly
    ``pending``, ``in_progress``, ``done``, or ``cancelled``. A file that
    fails any of these goes to ``invalid`` under its filename stem with
    the reason, and is never ``next``.

    A requirement is ready when its ``status`` is ``pending``, every id
    in its ``depends_on`` is ``done``, and, when
    ``crew.gates.req_review`` is ``pre_approved``, its approval stamp
    is current. A ``cancelled`` requirement satisfies no dependency. The
    lowest ``priority`` wins; ties and missing priorities fall back to
    a natural sort on the id (``REQ-2`` before ``REQ-10``). ``warnings``
    carries the notes that do not block a requirement: a ``priority``
    that is not an integer (it sorts as missing) and a ``depends_on``
    entry naming no requirement file (it is never done, so the
    requirement stays blocked).

    A ``requirements`` section that is not a mapping, or a
    ``requirements.local`` that is not a mapping, is an error.

    Args:
        kitt_yml_path: Absolute path of the project's ``kitt.yml`` (the
            home member's file in workspace mode).

    Returns:
        JSON::

            {
              "ok": bool,
              "gates": {"req_review": ..., "blocker_triage": ...},
              "next": {"id", "path", "title", "priority"} | null,
              "done": [ids],
              "in_progress": [ids],
              "cancelled": [ids],
              "blocked": [{"id", "waiting_on": [ids]}],
              "awaiting_approval": [{"id", "path", "state"}],
              "invalid": [{"id", "path", "reason"}],
              "ignored": [paths],
              "errors": [...],
              "warnings": [...]
            }

        ``next`` is null when nothing is ready; every pending
        requirement is then in ``blocked`` or ``awaiting_approval``.
        Read-only.
    """
    errors: list[str] = []
    warnings: list[str] = []
    result: dict[str, Any] = {
        "ok": False,
        "gates": None,
        "next": None,
        "done": [],
        "in_progress": [],
        "cancelled": [],
        "blocked": [],
        "awaiting_approval": [],
        "invalid": [],
        "ignored": [],
        "errors": errors,
        "warnings": warnings,
    }
    kitt_yml = Path(kitt_yml_path).expanduser()
    if not kitt_yml.is_absolute():
        errors.append(f"kitt_yml_path must be absolute, got {kitt_yml_path}")
        return json.dumps(result, indent=2)
    try:
        data = yaml.safe_load(kitt_yml.read_text(encoding="utf-8"))
    except OSError as e:
        errors.append(f"cannot read {kitt_yml}: {e}")
        return json.dumps(result, indent=2)
    except yaml.YAMLError as e:
        errors.append(f"cannot parse {kitt_yml}: {e}")
        return json.dumps(result, indent=2)
    if not isinstance(data, dict):
        errors.append(f"{kitt_yml} is not a mapping")
        return json.dumps(result, indent=2)

    crew = data.get("crew")
    if crew is None:
        crew = {}
    if not isinstance(crew, dict):
        errors.append("kitt.yml `crew` must be a mapping")
        crew = {}
    gates = parse_gates(crew, errors)
    result["gates"] = gates

    requirements = data.get("requirements")
    if requirements is None:
        requirements = {}
    if not isinstance(requirements, dict):
        errors.append(f"kitt.yml `requirements` must be a mapping, got {requirements!r}")
        return json.dumps(result, indent=2)
    source = requirements.get("source") or "local"
    if source != "local":
        errors.append(
            f"requirements.source is {source!r}; next_ready_req reads local REQ files, "
            "so the operator names each REQ for this source"
        )
        return json.dumps(result, indent=2)
    req_dir = _requirements_dir(kitt_yml, requirements, errors)
    if req_dir is None:
        return json.dumps(result, indent=2)
    if not req_dir.is_dir():
        errors.append(f"requirements directory not found: {req_dir}")
        return json.dumps(result, indent=2)

    entries: list[dict[str, Any]] = []
    invalid: list[dict[str, str]] = result["invalid"]
    for path in sorted(p for p in req_dir.iterdir() if p.suffix.lower() == ".md"):
        if _is_ignored(path):
            result["ignored"].append(str(path))
            continue
        if path.suffix != ".md":
            reason = f"named {path.name}; a requirement file is named <id>.md, with a lowercase .md"
            invalid.append({"id": path.stem, "path": str(path), "reason": reason})
            continue
        req = _read_req(path)
        if isinstance(req, _ReqError):
            invalid.append({"id": path.stem, "path": str(path), "reason": req.reason})
            continue
        reason = _invalid_reason(path, req.frontmatter)
        if reason:
            invalid.append({"id": path.stem, "path": str(path), "reason": reason})
            continue
        frontmatter = req.frontmatter
        req_id = path.stem
        priority = frontmatter.get("priority")
        if priority is not None and not _is_priority(priority):
            warnings.append(
                f"{req_id}: priority {priority!r} is not an integer; it sorts as missing"
            )
        depends = frontmatter.get("depends_on") or []
        if not isinstance(depends, list):
            depends = [depends]
        entries.append(
            {
                "id": req_id,
                "path": str(path),
                "title": frontmatter.get("title"),
                "priority": priority,
                "status": frontmatter["status"],
                "depends_on": [str(d) for d in depends],
                "approval": _approval_state(
                    frontmatter, requirement_hash(req.frontmatter_text, req.body)
                ),
            }
        )

    known = {e["id"] for e in entries} | {i["id"] for i in invalid}
    for status in ("done", "in_progress", "cancelled"):
        result[status] = sorted(e["id"] for e in entries if e["status"] == status)
    done = set(result["done"])
    ready: list[dict[str, Any]] = []
    for entry in sorted(entries, key=_priority_key):
        if entry["status"] != "pending":
            continue
        unknown = [d for d in entry["depends_on"] if d not in known]
        if unknown:
            warnings.append(f"{entry['id']}: depends_on names unknown REQ(s) {', '.join(unknown)}")
        waiting = [d for d in entry["depends_on"] if d not in done]
        if waiting:
            result["blocked"].append({"id": entry["id"], "waiting_on": waiting})
            continue
        if (
            gates["req_review"] == REQ_REVIEW_PRE_APPROVED
            and entry["approval"] != APPROVAL_APPROVED
        ):
            result["awaiting_approval"].append(
                {"id": entry["id"], "path": entry["path"], "state": entry["approval"]}
            )
            continue
        ready.append(entry)

    if ready:
        first = ready[0]
        result["next"] = {
            "id": first["id"],
            "path": first["path"],
            "title": first["title"],
            "priority": first["priority"],
        }
    result["ok"] = not errors
    return json.dumps(result, indent=2)


def record_crew_stop(directory: str, state: str, req_id: str = "", reason: str = "") -> str:
    """Record why the crew orchestrator stopped, for ``autorun.sh`` to read.

    Call this immediately before printing the ``## Crew Escalation:``
    or ``## Crew Backlog Complete`` line. ``autorun.sh`` never deletes
    the file: it stops on the recorded state, after the session that
    wrote it and before any later session while the file is there.
    ``blocked`` exits 3, ``escalated`` 4, ``complete`` 5.
    :func:`clear_crew_stop` deletes it once the crew takes up work again.

    Writes ``<directory>/.kitt/crew-stop.json`` atomically as
    ``{"state", "req_id", "reason", "recorded_at"}`` (``recorded_at``
    is an ISO 8601 UTC timestamp), creating ``.kitt/`` when it is
    missing, and a ``.kitt/.gitignore`` holding ``*`` when there is
    none, so nothing in ``.kitt/`` is committed. The project's own
    ``.gitignore`` is never touched.

    Args:
        directory: Absolute path of the directory the session was
            launched in (autorun's ``WORK_DIR``).
        state: ``blocked`` (a BLOCKED audit stopping for operator
            triage), ``escalated`` (any other stop for a person), or
            ``complete`` (the backlog run finished).
        req_id: The REQ the stop concerns; empty for the backlog.
        reason: The one-line reason printed on the escalation line.

    Returns:
        JSON: ``{"ok": bool, "path", "errors": [...]}``. A relative
        ``directory``, a missing directory, an unknown ``state``, and a
        write the filesystem refuses are errors, and nothing is written.
    """
    root, errors = _launch_directory(directory)
    target = root / CREW_STOP_FILE
    if state not in CREW_STOP_STATES:
        errors.append(f"state must be one of {', '.join(CREW_STOP_STATES)}, got {state!r}")
    if not errors:
        record = {
            "state": state,
            "req_id": req_id,
            "reason": reason,
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        data = (json.dumps(record, indent=2) + "\n").encode("utf-8")
        ignore = root / KITT_DIR_GITIGNORE
        try:
            target.parent.mkdir(exist_ok=True)
            if not ignore.exists():
                atomic_write_bytes(ignore, b"*\n")
            atomic_write_bytes(target, data)
        except OSError as e:
            errors.append(f"could not write {target}: {e}")
    return json.dumps({"ok": not errors, "path": str(target), "errors": errors}, indent=2)


def clear_crew_stop(directory: str) -> str:
    """Delete the crew stop record, so ``autorun.sh`` runs the next session.

    Call this at session start, and whenever the crew resumes work after
    the operator answers an escalation. While the record exists
    ``autorun.sh`` exits on it before starting a session.

    Args:
        directory: Absolute path of the directory the session was
            launched in (autorun's ``WORK_DIR``).

    Returns:
        JSON: ``{"ok": bool, "path", "cleared": bool, "errors": [...]}``.
        ``cleared`` is true when a record was deleted and false when
        there was none, which is not an error. A relative or missing
        ``directory`` and a delete the filesystem refuses are errors.
    """
    root, errors = _launch_directory(directory)
    target = root / CREW_STOP_FILE
    cleared = False
    if not errors:
        try:
            target.unlink()
            cleared = True
        except FileNotFoundError:
            pass
        except OSError as e:
            errors.append(f"could not delete {target}: {e}")
    return json.dumps(
        {"ok": not errors, "path": str(target), "cleared": cleared, "errors": errors}, indent=2
    )


def _launch_directory(directory: str) -> tuple[Path, list[str]]:
    """``directory`` as a path, with an error unless it is an existing absolute directory."""
    root = Path(directory).expanduser()
    errors: list[str] = []
    if not root.is_absolute():
        errors.append(f"directory must be absolute, got {directory!r}")
    elif not root.is_dir():
        errors.append(f"directory not found: {root}")
    return root, errors


def register(mcp: FastMCP) -> None:
    """Register the requirement approval-check, backlog, and stop-record tools.

    :func:`approve_reqs` is not registered: the operator records approval
    through ``kitt approve-reqs``.
    """
    mcp.tool()(check_req_approval)
    mcp.tool()(set_req_status)
    mcp.tool()(next_ready_req)
    mcp.tool()(record_crew_stop)
    mcp.tool()(clear_crew_stop)

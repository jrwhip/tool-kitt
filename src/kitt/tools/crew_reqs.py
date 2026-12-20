"""Requirement approval and backlog order for unattended crew runs.

The crew's REQ review gate shows the operator each requirement before
an agent works from it. With ``crew.gates.req_review: pre_approved``
(see :mod:`kitt.tools._crew_gates`) the operator reads and approves a
batch of requirements ahead of time instead, and a run proceeds on any
requirement whose approval still matches its text. These tools keep
that check deterministic:

* :func:`approve_reqs` stamps ``approved: sha256:<hex>`` into each
  requirement's frontmatter. The hash covers the text below the
  frontmatter, so status changes never void an approval and any edit
  to the requirement itself does.
* :func:`check_req_approval` reports whether one requirement's stamp
  is ``approved``, ``stale`` (edited since), or ``missing``.
* :func:`set_req_status` records ``status:`` in the frontmatter; the
  orchestrator writes ``done`` when the audit returns UNBLOCKED.
* :func:`next_ready_req` picks the next requirement a backlog run
  should take: ``status: pending``, every ``depends_on`` entry
  ``done``, approved when the project pre-approves, lowest
  ``priority`` first.

Only local requirement files carry frontmatter. With
``requirements.source: jira`` there is nothing to stamp; the REQ
review gate runs per requirement whatever the gate setting says, and
:func:`next_ready_req` reports that as an error.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from .._atomic_write import atomic_write_text
from ._crew_gates import REQ_REVIEW_PRE_APPROVED, parse_gates
from .crew_contracts import _split_frontmatter

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

HASH_PREFIX = "sha256:"
STATUS_VALUES: tuple[str, ...] = ("pending", "in_progress", "done")

APPROVAL_APPROVED = "approved"
APPROVAL_STALE = "stale"
APPROVAL_MISSING = "missing"


def requirement_hash(body: str) -> str:
    """The approval hash of a requirement body.

    Trailing whitespace on each line and blank lines at either end are
    ignored, so re-saving the file in another editor does not void an
    approval. Every other change does.
    """
    lines = [line.rstrip() for line in body.splitlines()]
    normalized = "\n".join(lines).strip("\n")
    return HASH_PREFIX + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _read_req(path: Path) -> tuple[dict[str, Any], str, str] | str:
    """``(frontmatter, frontmatter_text, body)`` of a requirement, or an error string."""
    if not path.is_absolute():
        return f"requirement path must be absolute, got {path}"
    if not path.is_file():
        return f"requirement not found: {path}"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        return f"cannot read requirement {path}: {e}"
    frontmatter_text, body = _split_frontmatter(text)
    if frontmatter_text is None:
        return f"requirement {path} has no YAML frontmatter"
    try:
        parsed = yaml.safe_load(frontmatter_text)
    except yaml.YAMLError as e:
        return f"requirement {path} has malformed frontmatter: {e}"
    return (parsed if isinstance(parsed, dict) else {}), frontmatter_text, body


def _set_field(frontmatter_text: str, key: str, value: str) -> str:
    """Set one top-level frontmatter field, keeping every other line as written."""
    pattern = re.compile(rf"^{re.escape(key)}:.*$", re.MULTILINE)
    replacement = f"{key}: {value}"
    if pattern.search(frontmatter_text):
        return pattern.sub(replacement, frontmatter_text, count=1)
    if frontmatter_text and not frontmatter_text.endswith("\n"):
        frontmatter_text += "\n"
    return frontmatter_text + replacement + "\n"


def _write_req(path: Path, frontmatter_text: str, body: str) -> None:
    atomic_write_text(path, f"---\n{frontmatter_text}---\n{body}")


def _approval_state(frontmatter: dict[str, Any], body: str) -> str:
    recorded = frontmatter.get("approved")
    if not isinstance(recorded, str) or not recorded.startswith(HASH_PREFIX):
        return APPROVAL_MISSING
    return APPROVAL_APPROVED if recorded == requirement_hash(body) else APPROVAL_STALE


def approve_reqs(req_paths: list[str]) -> str:
    """Record the operator's approval of each requirement's current text.

    Call this only after the operator has read each requirement in full
    and said to approve it. Writes ``approved: sha256:<hex>`` into each
    file's frontmatter, replacing any earlier stamp.

    Args:
        req_paths: Absolute paths of local requirement files.

    Returns:
        JSON: ``{"ok": bool, "approved": [{"path", "id", "hash"}],
        "errors": [...]}``. A file that cannot be read or has no
        frontmatter is reported in ``errors`` and left untouched; the
        others are still stamped.
    """
    approved: list[dict[str, str]] = []
    errors: list[str] = []
    for raw in req_paths:
        path = Path(raw).expanduser()
        read = _read_req(path)
        if isinstance(read, str):
            errors.append(read)
            continue
        frontmatter, frontmatter_text, body = read
        digest = requirement_hash(body)
        _write_req(path, _set_field(frontmatter_text, "approved", digest), body)
        approved.append(
            {"path": str(path), "id": str(frontmatter.get("id") or path.stem), "hash": digest}
        )
    return json.dumps({"ok": not errors, "approved": approved, "errors": errors}, indent=2)


def check_req_approval(req_path: str) -> str:
    """Report whether a requirement's recorded approval matches its current text.

    Args:
        req_path: Absolute path of a local requirement file.

    Returns:
        JSON: ``{"ok": bool, "path", "id", "state": "approved" | "stale"
        | "missing", "errors": [...]}``. ``stale`` means the text changed
        after approval; the REQ review gate runs again before any
        dispatch. Read-only.
    """
    path = Path(req_path).expanduser()
    read = _read_req(path)
    if isinstance(read, str):
        return json.dumps(
            {"ok": False, "path": str(path), "id": path.stem, "state": None, "errors": [read]},
            indent=2,
        )
    frontmatter, _, body = read
    return json.dumps(
        {
            "ok": True,
            "path": str(path),
            "id": str(frontmatter.get("id") or path.stem),
            "state": _approval_state(frontmatter, body),
            "errors": [],
        },
        indent=2,
    )


def set_req_status(req_path: str, status: str) -> str:
    """Record a requirement's ``status:`` in its frontmatter.

    The approval stamp is unaffected, because the hash covers only the
    text below the frontmatter.

    Args:
        req_path: Absolute path of a local requirement file.
        status: One of ``pending``, ``in_progress``, ``done``.

    Returns:
        JSON: ``{"ok": bool, "path", "status", "errors": [...]}``.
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
    read = _read_req(path)
    if isinstance(read, str):
        return json.dumps(
            {"ok": False, "path": str(path), "status": None, "errors": [read]}, indent=2
        )
    _, frontmatter_text, body = read
    _write_req(path, _set_field(frontmatter_text, "status", value), body)
    return json.dumps({"ok": True, "path": str(path), "status": value, "errors": []}, indent=2)


def _priority_key(entry: dict[str, Any]) -> tuple[int, int, str]:
    priority = entry["priority"]
    if isinstance(priority, bool) or not isinstance(priority, int):
        return (1, 0, entry["id"])
    return (0, priority, entry["id"])


def next_ready_req(kitt_yml_path: str) -> str:
    """Pick the next requirement a backlog crew run should take.

    Reads every ``<REQ-ID>.md`` under the project's
    ``requirements.local.path``. A requirement is ready when its
    ``status`` is ``pending``, every id in its ``depends_on`` is
    ``done``, and, when ``crew.gates.req_review`` is ``pre_approved``,
    its approval stamp matches its text. The lowest ``priority`` wins;
    ties and missing priorities fall back to id order.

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
              "blocked": [{"id", "waiting_on": [ids]}],
              "awaiting_approval": [{"id", "path", "state"}],
              "errors": [...],
              "warnings": [...]
            }

        ``next`` is null when nothing is ready; ``blocked`` and
        ``awaiting_approval`` say why. Read-only.
    """
    errors: list[str] = []
    warnings: list[str] = []
    result: dict[str, Any] = {
        "ok": False,
        "gates": None,
        "next": None,
        "done": [],
        "blocked": [],
        "awaiting_approval": [],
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

    crew = data.get("crew") or {}
    if not isinstance(crew, dict):
        errors.append("kitt.yml `crew` must be a mapping")
        crew = {}
    gates = parse_gates(crew, errors)
    result["gates"] = gates

    requirements = data.get("requirements") or {}
    if not isinstance(requirements, dict):
        requirements = {}
    source = requirements.get("source", "local")
    if source != "local":
        errors.append(
            f"requirements.source is {source!r}; next_ready_req reads local REQ files, "
            "so the operator names each REQ for this source"
        )
        return json.dumps(result, indent=2)
    local = requirements.get("local") or {}
    rel = local.get("path", "requirements") if isinstance(local, dict) else "requirements"
    req_dir = kitt_yml.parent / str(rel)
    if not req_dir.is_dir():
        errors.append(f"requirements directory not found: {req_dir}")
        return json.dumps(result, indent=2)

    entries: list[dict[str, Any]] = []
    for path in sorted(req_dir.glob("*.md")):
        read = _read_req(path)
        if isinstance(read, str):
            warnings.append(f"skipped: {read}")
            continue
        frontmatter, _, body = read
        depends = frontmatter.get("depends_on") or []
        if not isinstance(depends, list):
            depends = [depends]
        entries.append(
            {
                "id": str(frontmatter.get("id") or path.stem),
                "path": str(path),
                "title": frontmatter.get("title"),
                "priority": frontmatter.get("priority"),
                "status": str(frontmatter.get("status") or "pending").strip(),
                "depends_on": [str(d) for d in depends],
                "approval": _approval_state(frontmatter, body),
            }
        )

    by_id = {e["id"]: e for e in entries}
    done = {e["id"] for e in entries if e["status"] == "done"}
    result["done"] = sorted(done)
    ready: list[dict[str, Any]] = []
    for entry in sorted(entries, key=_priority_key):
        if entry["status"] != "pending":
            continue
        unknown = [d for d in entry["depends_on"] if d not in by_id]
        if unknown:
            warnings.append(f"{entry['id']}: depends_on names unknown REQ(s) {', '.join(unknown)}")
        waiting = [d for d in entry["depends_on"] if d not in done]
        if waiting:
            result["blocked"].append({"id": entry["id"], "waiting_on": waiting})
            continue
        if gates["req_review"] == REQ_REVIEW_PRE_APPROVED and entry["approval"] != APPROVAL_APPROVED:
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


def register(mcp: FastMCP) -> None:
    """Register the requirement approval and backlog tools with the KITT MCP server."""
    mcp.tool()(approve_reqs)
    mcp.tool()(check_req_approval)
    mcp.tool()(set_req_status)
    mcp.tool()(next_ready_req)

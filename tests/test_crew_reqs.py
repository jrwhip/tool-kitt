"""Tests for requirement approval, status, and backlog order.

These pin the contract the crew orchestrator relies on when the
project pre-approves requirements:

* An approval stamp covers the text below the frontmatter: a status
  change keeps it, an edit to the requirement voids it, and editor
  whitespace noise does not.
* Writing a field keeps every other frontmatter line as written,
  comments included.
* ``next_ready_req`` takes the lowest-priority pending requirement
  whose dependencies are done, and under ``pre_approved`` only one
  with a current approval.
* ``crew.gates`` accepts only the documented values; anything else is
  an error and the attended default stands.
"""

from __future__ import annotations

import json
from pathlib import Path

from kitt.tools._crew_gates import DEFAULT_GATES, parse_gates
from kitt.tools.crew_reqs import (
    approve_reqs,
    check_req_approval,
    next_ready_req,
    requirement_hash,
    set_req_status,
)


def _req(
    req_dir: Path,
    req_id: str,
    *,
    priority: int = 1,
    status: str = "pending",
    depends_on: str = "[]",
    body: str = "## Requirement\nDo the thing.\n",
) -> Path:
    req_dir.mkdir(parents=True, exist_ok=True)
    path = req_dir / f"{req_id}.md"
    path.write_text(
        "---\n"
        f"id: {req_id}\n"
        f"title: {req_id} title\n"
        f"priority: {priority}\n"
        f"depends_on: {depends_on}\n"
        f"status: {status}\n"
        "complexity: medium              # optional: low | medium | high\n"
        "---\n\n"
        f"{body}",
        encoding="utf-8",
    )
    return path


def _kitt_yml(tmp_path: Path, crew_block: str = "") -> Path:
    path = tmp_path / "kitt.yml"
    path.write_text(
        "project:\n  slug: demo\n  name: Demo\n"
        "requirements:\n  source: local\n  local:\n    path: requirements\n" + crew_block,
        encoding="utf-8",
    )
    return path


PRE_APPROVED = "crew:\n  gates:\n    req_review: pre_approved\n"


class TestApproval:
    def test_approve_then_check_reports_approved(self, tmp_path):
        path = _req(tmp_path / "requirements", "REQ-A-1")
        result = json.loads(approve_reqs([str(path)]))
        assert result["ok"] is True
        assert result["approved"][0]["id"] == "REQ-A-1"
        assert json.loads(check_req_approval(str(path)))["state"] == "approved"

    def test_unstamped_requirement_is_missing(self, tmp_path):
        path = _req(tmp_path / "requirements", "REQ-A-1")
        assert json.loads(check_req_approval(str(path)))["state"] == "missing"

    def test_editing_the_body_makes_the_approval_stale(self, tmp_path):
        path = _req(tmp_path / "requirements", "REQ-A-1")
        approve_reqs([str(path)])
        path.write_text(
            path.read_text(encoding="utf-8").replace("Do the thing.", "Do another thing."),
            encoding="utf-8",
        )
        assert json.loads(check_req_approval(str(path)))["state"] == "stale"

    def test_status_change_keeps_the_approval(self, tmp_path):
        path = _req(tmp_path / "requirements", "REQ-A-1")
        approve_reqs([str(path)])
        assert json.loads(set_req_status(str(path), "done"))["ok"] is True
        assert json.loads(check_req_approval(str(path)))["state"] == "approved"

    def test_trailing_whitespace_does_not_change_the_hash(self):
        assert requirement_hash("a\nb\n") == requirement_hash("a  \nb\n\n\n")
        assert requirement_hash("a\nb\n") != requirement_hash("a\nc\n")

    def test_reapproval_replaces_the_stamp(self, tmp_path):
        path = _req(tmp_path / "requirements", "REQ-A-1")
        approve_reqs([str(path)])
        path.write_text(
            path.read_text(encoding="utf-8").replace("Do the thing.", "Changed."),
            encoding="utf-8",
        )
        approve_reqs([str(path)])
        text = path.read_text(encoding="utf-8")
        assert text.count("approved:") == 1
        assert json.loads(check_req_approval(str(path)))["state"] == "approved"

    def test_missing_file_is_an_error_and_others_are_still_stamped(self, tmp_path):
        good = _req(tmp_path / "requirements", "REQ-A-1")
        result = json.loads(approve_reqs([str(tmp_path / "nope.md"), str(good)]))
        assert result["ok"] is False
        assert len(result["errors"]) == 1
        assert [a["id"] for a in result["approved"]] == ["REQ-A-1"]

    def test_file_without_frontmatter_is_an_error(self, tmp_path):
        path = tmp_path / "REQ-X.md"
        path.write_text("## Requirement\nNo frontmatter.\n", encoding="utf-8")
        result = json.loads(approve_reqs([str(path)]))
        assert result["ok"] is False
        assert path.read_text(encoding="utf-8") == "## Requirement\nNo frontmatter.\n"


class TestSetStatus:
    def test_keeps_other_lines_and_comments(self, tmp_path):
        path = _req(tmp_path / "requirements", "REQ-A-1")
        set_req_status(str(path), "done")
        text = path.read_text(encoding="utf-8")
        assert "status: done\n" in text
        assert "complexity: medium              # optional: low | medium | high\n" in text
        assert text.endswith("## Requirement\nDo the thing.\n")

    def test_rejects_unknown_status(self, tmp_path):
        path = _req(tmp_path / "requirements", "REQ-A-1")
        result = json.loads(set_req_status(str(path), "finished"))
        assert result["ok"] is False
        assert "status: pending" in path.read_text(encoding="utf-8")


class TestNextReadyReq:
    def test_lowest_priority_pending_wins(self, tmp_path):
        req_dir = tmp_path / "requirements"
        _req(req_dir, "REQ-A-2", priority=2)
        _req(req_dir, "REQ-A-1", priority=1)
        result = json.loads(next_ready_req(str(_kitt_yml(tmp_path))))
        assert result["ok"] is True
        assert result["next"]["id"] == "REQ-A-1"
        assert result["gates"] == DEFAULT_GATES

    def test_unmet_dependency_blocks(self, tmp_path):
        req_dir = tmp_path / "requirements"
        _req(req_dir, "REQ-A-1", priority=2)
        _req(req_dir, "REQ-A-2", priority=1, depends_on="[REQ-A-1]")
        result = json.loads(next_ready_req(str(_kitt_yml(tmp_path))))
        assert result["next"]["id"] == "REQ-A-1"
        assert result["blocked"] == [{"id": "REQ-A-2", "waiting_on": ["REQ-A-1"]}]

    def test_done_dependency_unblocks(self, tmp_path):
        req_dir = tmp_path / "requirements"
        _req(req_dir, "REQ-A-1", status="done")
        _req(req_dir, "REQ-A-2", priority=2, depends_on="[REQ-A-1]")
        result = json.loads(next_ready_req(str(_kitt_yml(tmp_path))))
        assert result["next"]["id"] == "REQ-A-2"
        assert result["done"] == ["REQ-A-1"]

    def test_everything_done_returns_null(self, tmp_path):
        _req(tmp_path / "requirements", "REQ-A-1", status="done")
        result = json.loads(next_ready_req(str(_kitt_yml(tmp_path))))
        assert result["ok"] is True
        assert result["next"] is None

    def test_pre_approved_skips_unapproved_and_stale(self, tmp_path):
        req_dir = tmp_path / "requirements"
        _req(req_dir, "REQ-A-1", priority=1)
        stale = _req(req_dir, "REQ-A-2", priority=2)
        approved = _req(req_dir, "REQ-A-3", priority=3)
        approve_reqs([str(stale), str(approved)])
        stale.write_text(
            stale.read_text(encoding="utf-8").replace("Do the thing.", "Edited."),
            encoding="utf-8",
        )
        result = json.loads(next_ready_req(str(_kitt_yml(tmp_path, PRE_APPROVED))))
        assert result["next"]["id"] == "REQ-A-3"
        assert [(a["id"], a["state"]) for a in result["awaiting_approval"]] == [
            ("REQ-A-1", "missing"),
            ("REQ-A-2", "stale"),
        ]

    def test_per_run_ignores_approval(self, tmp_path):
        _req(tmp_path / "requirements", "REQ-A-1")
        result = json.loads(next_ready_req(str(_kitt_yml(tmp_path))))
        assert result["next"]["id"] == "REQ-A-1"
        assert result["awaiting_approval"] == []

    def test_jira_source_is_an_error(self, tmp_path):
        path = tmp_path / "kitt.yml"
        path.write_text("project:\n  slug: demo\nrequirements:\n  source: jira\n", encoding="utf-8")
        result = json.loads(next_ready_req(str(path)))
        assert result["ok"] is False
        assert "jira" in result["errors"][0]

    def test_bad_gate_value_is_an_error(self, tmp_path):
        _req(tmp_path / "requirements", "REQ-A-1")
        block = "crew:\n  gates:\n    req_review: skip\n"
        result = json.loads(next_ready_req(str(_kitt_yml(tmp_path, block))))
        assert result["ok"] is False
        assert result["gates"]["req_review"] == "per_run"

    def test_unknown_dependency_is_a_warning_and_blocks(self, tmp_path):
        _req(tmp_path / "requirements", "REQ-A-1", depends_on="[REQ-Z-9]")
        result = json.loads(next_ready_req(str(_kitt_yml(tmp_path))))
        assert result["next"] is None
        assert any("REQ-Z-9" in w for w in result["warnings"])


class TestParseGates:
    def test_absent_section_is_attended(self):
        errors: list[str] = []
        assert parse_gates({}, errors) == DEFAULT_GATES
        assert errors == []

    def test_valid_values_are_taken(self):
        errors: list[str] = []
        gates = parse_gates(
            {"gates": {"req_review": "pre_approved", "blocker_triage": "orchestrator"}}, errors
        )
        assert gates == {"req_review": "pre_approved", "blocker_triage": "orchestrator"}
        assert errors == []

    def test_unknown_gate_is_an_error(self):
        errors: list[str] = []
        parse_gates({"gates": {"designer_baselines": "auto"}}, errors)
        assert errors and "unknown gate" in errors[0]

    def test_non_mapping_is_an_error(self):
        errors: list[str] = []
        assert parse_gates({"gates": "off"}, errors) == DEFAULT_GATES
        assert errors

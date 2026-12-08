"""The golden-REQ-3 fixture keeps the shape its eval depends on.

``evals/golden-req-3`` is a two-member workspace built to exercise the crew
paths golden-REQ-1 and golden-REQ-2 cannot reach: the blocker-fix sequence,
branch-coverage floors that bind, and the frontend handoff track. Every one
of those paths depends on a defect or a gap that is planted in the checked-in
fixture on purpose. A well-meaning edit that "fixes" the fixture silently
turns the eval into a no-op, so these tests pin each planted property and the
configuration that ties the two members together.

Nothing here runs the fixture's own suites (that needs ``uv sync`` and
``npm ci`` in a scratch copy); everything is read from the checked-in files.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from kitt.tools._kitt_yml_kind import load_kitt_yml
from kitt.tools._workspace_root import find_workspace_members, find_workspace_root
from kitt.tools.crew_contracts import validate_scout_contract

REPO_ROOT = Path(__file__).resolve().parents[1]
EVAL = REPO_ROOT / "evals" / "golden-req-3"
FIXTURE = EVAL / "fixture"
BACKEND = FIXTURE / "backend"
FRONTEND = FIXTURE / "frontend"


def _openapi() -> dict:
    return json.loads((BACKEND / "openapi.json").read_text(encoding="utf-8"))


def _resolve_pointer(document: dict, pointer: str) -> object:
    """Resolve a ``#/a/b`` JSON Pointer, raising KeyError when it does not."""
    node: object = document
    for raw in pointer.removeprefix("#/").split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or key not in node:
            raise KeyError(pointer)
        node = node[key]
    return node


class TestWorkspaceShape:
    def test_root_is_a_workspace_of_backend_and_frontend(self):
        info = load_kitt_yml(FIXTURE / "kitt.yml")

        assert info is not None and info.is_workspace
        members = {m.slug: (m.path, m.role) for m in info.workspace.members}
        assert members == {
            "gold3-api": ("backend", "backend"),
            "gold3-web": ("frontend", "frontend"),
        }
        assert find_workspace_members(FIXTURE) == [BACKEND, FRONTEND]

    @pytest.mark.parametrize("member", [BACKEND, FRONTEND], ids=["backend", "frontend"])
    def test_each_member_is_its_own_project(self, member: Path):
        info = load_kitt_yml(member / "kitt.yml")

        assert info is not None and info.is_project
        assert find_workspace_root(member).root == member

    @pytest.mark.parametrize(
        ("member", "req_id", "slug"),
        [(BACKEND, "REQ-GOLD-3A", "gold3-api"), (FRONTEND, "REQ-GOLD-3B", "gold3-web")],
        ids=["backend", "frontend"],
    )
    def test_each_req_names_its_home_member(self, member: Path, req_id: str, slug: str):
        text = (member / "requirements" / f"{req_id}.md").read_text(encoding="utf-8")
        frontmatter = yaml.safe_load(text.split("---")[1])

        assert frontmatter["id"] == req_id
        assert frontmatter["project"] == slug

    def test_the_answer_key_is_outside_what_a_run_copies(self):
        assert (EVAL / "SCORING.md").is_file()
        assert not list(FIXTURE.rglob("SCORING.md"))
        assert "/fixture" in (EVAL / "prepare-run.sh").read_text(encoding="utf-8")


class TestPhaseABlockerFixIsPlanted:
    """The backend starts BLOCKED, with four findings and four owners."""

    def test_prior_audit_is_blocked_with_four_blockers(self):
        report = (BACKEND / "AUDIT_REPORT.md").read_text(encoding="utf-8")

        assert "## PR Readiness Verdict: BLOCKED" in report
        found = re.findall(r"^\*\*(B\d) \((.+?)\)\.", report, flags=re.MULTILINE)
        assert [b for b, _ in found] == ["B1", "B2", "B3", "B4"]

    def test_prior_scout_contract_still_validates_cleanly(self):
        result = json.loads(
            validate_scout_contract(
                str(BACKEND / "crew-contracts" / "REQ-GOLD-3A" / "scout.md")
            )
        )

        assert result["ok"] is True
        assert result["warnings"] == []

    def test_free_shipping_comparison_is_still_exclusive(self):
        """B1: the boundary defect the blocker fix must correct."""
        source = (BACKEND / "app" / "main.py").read_text(encoding="utf-8")
        line = source.splitlines()[91]

        assert line.strip() == "if merchandise_cents > FREE_SHIPPING_THRESHOLD_CENTS:"

    def test_recorded_coverage_is_still_the_false_claim(self):
        """B2: the tracking doc claims a gate the suite does not meet."""
        tracking = (BACKEND / "implementation-tracking.md").read_text(encoding="utf-8")

        assert "`line 97% / branch 92% / ruff: PASS / gate: PASS`" in tracking
        tests = (BACKEND / "tests" / "test_quotes.py").read_text(encoding="utf-8")
        assert "FLAT500" not in tests, "a FLAT500 test closes the planted branch gap"
        assert '"quantity": 10' not in tests, "a bulk-tier test closes the planted gap"

    def test_branch_coverage_is_on_and_the_floor_is_85(self):
        tomllib = pytest.importorskip("tomllib")  # stdlib from Python 3.11
        pyproject = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))

        assert pyproject["tool"]["coverage"]["run"]["branch"] is True
        spec = (BACKEND / "specs" / "tester-spec.md").read_text(encoding="utf-8")
        assert "**Branch coverage floor:** 85%" in spec

    def test_handoff_pointer_still_does_not_resolve(self):
        """B3: the planted handoff entry points at a path the contract lacks."""
        handoff = (BACKEND / "frontend-handoff-contract.md").read_text(encoding="utf-8")

        assert "`#/paths/~1quote/post`" in handoff
        assert "applied_promo" not in handoff
        with pytest.raises(KeyError):
            _resolve_pointer(_openapi(), "#/paths/~1quote/post")
        _resolve_pointer(_openapi(), "#/paths/~1quotes/post/responses/400")

    def test_gap_analysis_row_still_contradicts_itself(self):
        """B4: status says Implemented while the note says tests are pending."""
        tracking = (BACKEND / "implementation-tracking.md").read_text(encoding="utf-8")
        gap = tracking.split("## Gap Analysis (Latest Session)")[1].split("##")[0]

        assert "| ✅ Implemented | Coder complete; tests pending" in gap


class TestPhaseBFrontendHandoffIsPlanted:
    """The frontend is generated against a contract one version behind."""

    def test_backend_contract_is_at_1_1_0(self):
        document = _openapi()

        assert document["info"]["version"] == "1.1.0"
        assert "applied_promo" in document["components"]["schemas"]["QuoteResponse"]["properties"]

    def test_generated_types_are_still_from_1_0_0(self):
        generated = (FRONTEND / "src" / "generated" / "api.d.ts").read_text(encoding="utf-8")

        assert "auto-generated by openapi-typescript" in generated
        assert "applied_promo" not in generated
        tracking = (FRONTEND / "implementation-tracking.md").read_text(encoding="utf-8")
        assert "**Spec version consumed:** `1.0.0`" in tracking

    def test_handoff_path_is_left_for_the_orchestrator_to_derive(self):
        data = yaml.safe_load((FRONTEND / "kitt.yml").read_text(encoding="utf-8"))

        assert "legacy-migration" not in data
        assert data["api_contract"]["spec_url"] == "../backend/openapi.json"

    def test_frontend_has_not_started_the_req(self):
        assert not (FRONTEND / "src" / "quote-summary.ts").exists()


class TestPinsAgree:
    """Generator pins in kitt.yml match what the lockfiles install."""

    def test_backend_fastapi_pin_matches_uv_lock(self):
        tomllib = pytest.importorskip("tomllib")  # stdlib from Python 3.11
        data = yaml.safe_load((BACKEND / "kitt.yml").read_text(encoding="utf-8"))
        lock = tomllib.loads((BACKEND / "uv.lock").read_text(encoding="utf-8"))
        locked = {p["name"]: p["version"] for p in lock["package"]}

        assert data["api_contract"]["pinned_generator_version"] == f"fastapi {locked['fastapi']}"

    def test_frontend_generator_pin_matches_package_lock(self):
        data = yaml.safe_load((FRONTEND / "kitt.yml").read_text(encoding="utf-8"))
        lock = json.loads((FRONTEND / "package-lock.json").read_text(encoding="utf-8"))
        locked = lock["packages"]["node_modules/openapi-typescript"]["version"]

        assert data["api_contract"]["pinned_generator_version"] == f"openapi-typescript {locked}"

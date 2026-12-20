"""The ``crew.gates`` section of ``kitt.yml``: which operator gates a crew run holds.

Two gates stop a crew run for a person. The REQ review gate shows the
operator a requirement before any agent works from it; blocker triage
has the operator assign each BLOCKER of a failed audit to the agent
that fixes it. Both default to the attended behaviour. A project opts
out of either one in ``kitt.yml``, never in session, so the choice is
committed, reviewable, and out of the orchestrator's reach::

    crew:
      gates:
        req_review: per_run        # per_run | pre_approved
        blocker_triage: operator   # operator | orchestrator

``pre_approved`` moves the reading earlier rather than dropping it: a
run proceeds only on a requirement whose recorded approval hash still
matches its text (see :mod:`kitt.tools.crew_reqs`). ``orchestrator``
routes each BLOCKER by its ``owner`` tag and calls the operator only
when a finding survives two fix cycles.
"""

from __future__ import annotations

from typing import Any

REQ_REVIEW_PER_RUN = "per_run"
REQ_REVIEW_PRE_APPROVED = "pre_approved"
BLOCKER_TRIAGE_OPERATOR = "operator"
BLOCKER_TRIAGE_ORCHESTRATOR = "orchestrator"

GATE_VALUES: dict[str, tuple[str, ...]] = {
    "req_review": (REQ_REVIEW_PER_RUN, REQ_REVIEW_PRE_APPROVED),
    "blocker_triage": (BLOCKER_TRIAGE_OPERATOR, BLOCKER_TRIAGE_ORCHESTRATOR),
}

DEFAULT_GATES: dict[str, str] = {
    "req_review": REQ_REVIEW_PER_RUN,
    "blocker_triage": BLOCKER_TRIAGE_OPERATOR,
}


def parse_gates(section: dict[str, Any], errors: list[str]) -> dict[str, str]:
    """The gate settings of a ``crew`` mapping, laid over the defaults.

    A malformed value is recorded in ``errors`` and the default stands,
    so a typo can only ever leave a gate on.
    """
    gates = dict(DEFAULT_GATES)
    raw = section.get("gates")
    if raw is None:
        return gates
    if not isinstance(raw, dict):
        errors.append("kitt.yml `crew.gates` must be a mapping")
        return gates
    for key, value in raw.items():
        allowed = GATE_VALUES.get(key)
        if allowed is None:
            errors.append(
                f"kitt.yml `crew.gates.{key}`: unknown gate; expected one of "
                f"{', '.join(GATE_VALUES)}"
            )
            continue
        if not isinstance(value, str) or value.strip() not in allowed:
            errors.append(
                f"kitt.yml `crew.gates.{key}` must be one of {', '.join(allowed)}, "
                f"got {value!r}"
            )
            continue
        gates[key] = value.strip()
    return gates

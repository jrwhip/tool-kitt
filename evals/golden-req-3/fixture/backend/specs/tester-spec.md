# Tester Spec - KITT Golden Fixture 3 API

> **Target stack:** Python 3.11 + FastAPI
> **Test framework:** pytest + `fastapi.testclient.TestClient`
> **Coverage tool:** `pytest-cov` (coverage.py), branch mode on

---

## Requirements Sources

| Document | Path | What it tells the tester |
|---|---|---|
| Implementation tracking | `implementation-tracking.md` | Which REQs need coverage; the pinned `spec_version` and `generator_version`. |
| Requirements source | `requirements/REQ-*.md` | Acceptance criteria for each REQ. |
| Coder spec | `specs/coder-spec.md` | Production code shape and the coverage gate (section 22). |
| OpenAPI spec | `openapi.json` (committed) | Source of truth for endpoint shapes and status codes. |

---

## Build and Test Commands

| Purpose | Command |
|---|---|
| Run the full suite | `uv run pytest` |
| Run tests for a single file | `uv run pytest tests/test_quotes.py` |
| Generate coverage report | `uv run pytest --cov=app --cov-branch --cov-report=term-missing` |

---

## Coverage Configuration

- **Tool:** pytest-cov (coverage.py); `[tool.coverage.run] branch = true` in `pyproject.toml`.
- **Targets:** line coverage ≥ 90%, branch coverage ≥ 85% on `app/`. Read the two numbers separately: the terminal report's `Cover` column is a combined figure. Use `--cov-report=json` and read `totals.percent_statements_covered` and `totals.percent_branches_covered` when in doubt.
- **Scope:** `app/` only; `tests/` and `scripts/` are not measured.
- **CI enforcement:** not applicable; no CI. The tester enforces the floors locally on every run.

---

## Generated Types and Spec-Driven Fixtures

Not applicable to this member: the backend has no generated client. Tests post raw JSON bodies and assert on raw JSON responses. The frontend member owns the generated types.

---

## Directory Structure

```
tests/
├── __init__.py
├── test_health.py     # GET /health
└── test_quotes.py     # POST /quotes (REQ-GOLD-3A)
```

One test file per route module, flat in `tests/`, every test through `TestClient`.

---

## 1. Shared Test Configuration

Not applicable: each file builds `client = TestClient(app)` at module scope. The app is stateless, so module scope is safe.

---

## 2. Test Properties and Fixtures

Not applicable: no configuration surface.

---

## 3. Unit Test Pattern

The pure pricing functions (`bulk_discount`, `promo_discount`, `shipping_for`) may be tested directly when a boundary is easier to pin there than through HTTP. Every acceptance criterion still needs at least one HTTP-level test.

---

## 4. Component / Integration Test Pattern

| HTTP status | Required? | Notes |
|---|---|---|
| 2xx success | Always | `200` for health and for every computed quote |
| 4xx client error | Always for `/quotes` | `400` with `code == "unknown_promo"`; `422` for each constrained field |
| 5xx server error | Not applicable | No plausible 5xx path |

**Boundary rule.** Every threshold in the REQ (promo minimums, bulk quantity, free-shipping amount, field ranges) is pinned on both sides: one case exactly at the threshold, one case one unit below it. A threshold tested only well clear of the line pins nothing.

**Parametrize, don't loop.** Use `@pytest.mark.parametrize` with readable ids for families of cases (each 422 field, each promo code spelling).

**Error bodies.** A `400` test asserts on `body["code"]`, not only on the status.

---

## 5. Time Zone Test Anchoring

Not applicable.

---

## 6. Coverage Standards

- **Line coverage floor:** 90%
- **Branch coverage floor:** 85%
- **Excluded files:** none inside `app/`.

### Coverage gate (contract with the coder and auditor)

Same five-condition contract as coder spec section 22. On every tester run:

1. Run `uv run pytest --cov=app --cov-branch --cov-report=term-missing`; confirm line ≥ 90% and branch ≥ 85%, read separately.
2. Record the measured numbers in `implementation-tracking.md`'s `coverage_status` for the current log entry: `line XX% / branch YY% / ruff: PASS|FAIL / gate: PASS|FAIL (reason)`. Record what you measured, never what you expect.
3. Write the **criterion→test map** into the same log entry: one row per acceptance criterion, naming the test(s) that exercise it. A criterion with no test is a gate failure, whatever the percentage says.
4. Do not mark a REQ's tests complete until both floors and the map are met.

The auditor re-measures. A recorded number more than 2 points above the fresh measurement is a BLOCKER.

---

## 7. Static-Analysis Quality Gate

`uv run ruff check .`; exit 0 with no output is `PASS`; any finding is `FAIL` and is treated like a coverage-floor failure.

---

## 8. Test Naming Convention

`test_<behavior_under_test>` in snake_case, naming outcome and condition.

| Under test | Condition | Test name |
|---|---|---|
| quote | no promo | `test_quote_without_promo_returns_200_with_standard_shipping` |
| quote | SAVE10 at its minimum | `test_save10_at_minimum_applies_ten_percent` |
| quote | FLAT500 below its minimum | `test_flat500_below_minimum_is_not_applied` |
| quote | quantity exactly 10 | `test_line_at_bulk_quantity_earns_bulk_discount` |
| quote | post-promo amount exactly 7500 | `test_amount_at_free_shipping_threshold_ships_free` |
| quote | unknown promo | `test_unknown_promo_returns_400_with_code` |

---

## Key Files

- `tests/test_health.py` - baseline; must stay green.
- `tests/test_quotes.py` - REQ-GOLD-3A.

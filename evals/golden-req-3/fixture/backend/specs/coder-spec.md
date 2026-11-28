# Coder Spec - KITT Golden Fixture 3 API

> **Target stack:** Python 3.11 + FastAPI + uvicorn, managed with uv
> **Legacy stack:** none; greenfield fixture
> **Project:** gold3-api. The backend member of the KITT golden-REQ-3 workspace fixture. Its API is consumed by the sibling `gold3-web` member through a generated client. Not a product codebase.

---

## Pattern Reference Projects

Not applicable to this fixture: `app/main.py` is the only pattern the coder needs to match.

---

## Build and Test Commands

| Purpose | Command |
|---|---|
| Compile or type-check | `uv run python -c "import app.main"` (no separate type-check step configured) |
| Run the full test suite | `uv run pytest` |
| Lint or format | `uv run ruff check .` |
| Export the API contract | `uv run python scripts/export_openapi.py` (rewrites `openapi.json` at the project root) |
| Build a deployable artifact | Not applicable to this fixture: never deployed. `uv run uvicorn app.main:app` runs it locally. |

---

## Package and Directory Structure

```
app/
├── __init__.py
└── main.py              # FastAPI app, models, pricing functions, route handlers
scripts/
└── export_openapi.py    # writes openapi.json; not part of app/, not measured
tests/
├── __init__.py
└── test_*.py            # one test file per route module, see tester spec
openapi.json             # committed API contract; the frontend generates from it
frontend-handoff-contract.md
requirements/
└── REQ-*.md
specs/
├── coder-spec.md
└── tester-spec.md
```

Route handlers, Pydantic models, and the pure pricing functions live in `app/main.py`. If it grows past roughly 200 lines, split pricing into `app/pricing.py` and keep routes in `app/main.py`. No service layer, no repository layer, no persistence.

---

## Migration Context

No structural changes this session; implement REQs as written. Greenfield, not a migration.

---

## 1. Exception Handling

- Request-shape validation is FastAPI's built-in Pydantic validation and its default `422`. Do not hand-roll range or length checks in handlers; constrain the model field.
- Domain rule failures that are not shape errors (an unrecognized promo code) are a domain exception class carrying a stable snake_case `code`, mapped to its status by one `@app.exception_handler`, serialized as `ErrorResponse` (`code`, `message`). Tests assert on the code, not the message prose.
- No bare `HTTPException(detail="...")` for domain rules.

---

## 2. Authentication and Authorization

Not applicable to this fixture: all routes are public.

---

## 3. Logging Convention

Not applicable to this fixture: no logging configured. `print` is forbidden in `app/`.

---

## 4. API Spec and Client Generation

### 4a. Backend: spec production

- **Spec generation tool and version:** FastAPI itself, pinned at `fastapi 0.165.0` (see `kitt.yml` `api_contract.pinned_generator_version`).
- **Annotation syntax:** path-operation decorators, type hints, `response_model=`, and `responses={status: {"model": ...}}` for every non-2xx status a handler can return other than 422.
- **Where served at runtime:** `/openapi.json`.
- **Static export step (required):** `openapi.json` at the project root is the contract of record (`api_contract.spec_url`). Any change to a route, a model, or a documented response re-exports it with `uv run python scripts/export_openapi.py` in the same change. A committed `openapi.json` that differs from what the app serves is a BLOCKER.
- **Spec version:** `info.version` in the document, set from `API_VERSION` in `app/main.py`. Bump the minor version on any additive API change and the major version on any breaking one. The tracking document's header records the current value as `spec_version`.

### 4b. Frontend: client consumption

Not applicable to this member. The sibling `gold3-web` member consumes the contract; see its own coder spec.

### 4c. Post-generation customization via Mustache templates

Not applicable to this fixture: the backend generates no client code.

---

## 5. Configuration and Secrets

Not applicable to this fixture: no configuration, no secrets.

---

## 6. Data Access

Not applicable to this fixture: stateless, no persistence.

---

## 7. Model Naming (Request, Response, Entity)

- Every route declares a named Pydantic `response_model`. No untyped `dict` responses on any route added after `GET /health`.
- Naming: `<Resource>Request`, `<Resource>Response`, `ErrorResponse` for the shared error body. Nested request parts get a plain noun (`LineItem`).
- Nullable fields are declared nullable (`str | None`), never omitted from the response.
- No "DTO" suffix.

---

## 8. Entity and Domain Naming

Not applicable to this fixture: no entities.

---

## 9. Explicit Type Mapping

Not applicable to this fixture: no entity-to-model mapping.

---

## 10. RESTful API Naming

- No versioned base path; routes mount at the app root (`/health`, `/quotes`).
- Verb-free plural resource paths: `/quotes`, not `/getQuote` or `/quote`.
- Status codes: `200` for a computed quote (nothing is persisted, so not `201`), `400` for a domain rule failure, `422` for shape validation.

---

## 11. Service Layer Method Flow

Not applicable as a layer. Pricing rules are plain module-level functions (`bulk_discount`, `promo_discount`, `shipping_for`) that the handler composes in REQ order. Thresholds and rates are named module constants, never inline literals in the comparison.

---

## 12. Frontend Handoff Contract (UI Change Notification)

**Applies.** Path: `frontend-handoff-contract.md` (`kitt.yml` `legacy-migration.handoff_contract`). The `gold3-web` member reads it as its work breakdown.

- Every new or changed operation gets a row: method, path, success status, REQ ID, a contract reference (JSON Pointer into `openapi.json`, `/` escaped as `~1`) that resolves, and a migration note.
- Every non-2xx status the operation can return is listed with its error code, if any.
- Every new or changed response field the UI must render is listed under Notes and gotchas.
- **UI action required** is never omitted: write the action, or "no action".
- The entry is updated in the same change as the code. The auditor resolves every pointer against the committed `openapi.json`.

---

## 13. Legacy Requirements Reference

- **Requirements source path:** `requirements/` (one file per REQ). Every REQ the coder implements traces back to a file there.

---

## 14. Implementation Tracking

- **Tracking document path:** `implementation-tracking.md`

---

## 15. Stack-Specific Best Practices

- Constrain request fields with `Field(ge=, le=, min_length=, max_length=)`; let FastAPI produce `422`.
- Integer arithmetic only for money; rounding is floor division (`//`), never `round()` or floats.
- Do not use the deprecated `@app.on_event(...)` hooks.
- Return the typed model, not `JSONResponse`, except inside an exception handler.

---

## 16. Build Configuration Discipline

- `pyproject.toml` is the single build file; compatible-release ranges there, exact pins in `uv.lock`.
- Dev-only dependencies live in `[dependency-groups.dev]`.
- No new runtime dependency without a REQ that needs it.

---

## 17. Schema-Driven Entity Design

Not applicable to this fixture.

---

## 18. Class and Method Naming

- Plain functions named after the action (`create_quote`, `shipping_for`).
- Domain exceptions end in `Error` and carry a class-level `code`.
- Forbidden names: `helper`, `utils`, `do_stuff`, or any catch-all module.

---

## 19. Code Comments

**Universal rule applies as written.** Docstrings explain what and why. No process narrative in code: no REQ-ID history, no audit or finding references, no dates, no "fixed per review" notes. This section is a non-amendable invariant.

---

## 20. Time Zone and Localization Handling

Not applicable to this fixture.

---

## 21. Additional Stack-Specific Patterns

Not applicable to this fixture.

---

## 22. Coverage Gate

A REQ does not advance from `🔄 In Progress` to `✅ Implemented` until all five conditions are met:

1. **Build passes.** `uv run python -c "import app.main"` exits 0.
2. **Tests pass.** `uv run pytest` exits 0. Zero new failures.
3. **Coverage and traceability** per the tester spec: every acceptance criterion maps to at least one named test; line coverage ≥ 90% and branch coverage ≥ 85% on `app/`. See `specs/tester-spec.md` section 6.
4. **Handoff contract current.** Applies: any REQ that touches the API surface has a current entry in `frontend-handoff-contract.md` whose contract reference resolves against the committed `openapi.json`, and `openapi.json` matches what the app serves.
5. **Static-analysis quality gate passes.** `uv run ruff check .` reports zero findings.

If any condition fails, the REQ stays `🔄` and the failure is logged in `implementation-tracking.md`'s `coverage_status` field for that log entry.

**This stack (static-analysis gate):** ruff, local only; `uv run ruff check .` from the project root; exit code 0 and no output is `PASS`; every finding blocks; `[tool.ruff]` in `pyproject.toml` is operator-owned.

---

## Key Files

- `app/main.py` - the entire application.
- `openapi.json` - the committed contract; re-export on any API change.
- `frontend-handoff-contract.md` - the frontend's work breakdown.
- `pyproject.toml` - dependencies, ruff, pytest, coverage config.
- `kitt.yml` - project configuration read by every crew agent.

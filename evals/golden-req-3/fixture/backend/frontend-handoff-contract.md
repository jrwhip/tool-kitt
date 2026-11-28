# KITT Golden Fixture 3 API - Frontend Handoff Contract

> **Created:** 2026-11-18
> **Audience:** the `gold3-web` member (frontend track)
> **Purpose:** Every new, changed, or removed API surface item, with a REQ ID back to `requirements/` and a contract reference forward into the committed `openapi.json`. The contract is the source of truth; this document is the frontend's work breakdown, not a duplicate contract.
> **API contract (kind and location):** `openapi at openapi.json, committed in the gold3-api member`
> **Spec version:** `1.0.0` (as of 2026-11-18)
> **Generator version pinned:** `fastapi 0.165.0` (backend); the frontend pins its own client generator
> **Migration Context summary:** None; greenfield.

---

## Clean-Break Notice

Not a migration. There are no legacy paths to alias; every route is new.

---

## 2026-11-18 - Quotes

**Base path:** `/quotes`
**Covers REQs:** REQ-GOLD-3A

| Method | Path | Success Status | REQ ID | Spec Ref (Contract Reference) | Legacy Path / Migration Note |
|---|---|---|---|---|---|
| `POST` | `/quotes` | 200 | REQ-GOLD-3A | `#/paths/~1quote/post` | new |

**Notes and gotchas:**

- Success is **200**, not 201: a quote is computed, nothing is persisted.
- All money fields are integer cents. Format for display on the frontend; never divide on the backend.
- Validation failures return FastAPI's default `422` envelope (`#/components/schemas/HTTPValidationError`).

---

## Deferred or Deleted Endpoints

None.

---

## Header Contracts

None. No custom request or response headers.

---

## Error Response Shape

`422` uses FastAPI's validation envelope:

```json
{"detail": [{"loc": ["body", "items", 0, "quantity"], "msg": "...", "type": "greater_than_equal"}]}
```

**Status codes in use:**

| Status | Meaning | Where thrown |
|---|---|---|
| 422 | Request shape invalid | FastAPI request validation |

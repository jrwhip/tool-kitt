---
req_id: REQ-GOLD-3A
generated_at: 2026-11-20T15:02:00Z
files_touched:
  - app/main.py
  - tests/test_quotes.py
  - openapi.json
  - scripts/export_openapi.py
  - frontend-handoff-contract.md
class_inventory:
  - name: LineItem
    file: app/main.py
    signature: "class LineItem(BaseModel): sku: str; unit_price_cents: int; quantity: int"
  - name: QuoteRequest
    file: app/main.py
    signature: "class QuoteRequest(BaseModel): items: list[LineItem]; promo_code: str | None"
  - name: QuoteResponse
    file: app/main.py
    signature: "class QuoteResponse(BaseModel): subtotal_cents: int; bulk_discount_cents: int; promo_discount_cents: int; shipping_cents: int; total_cents: int; applied_promo: str | None"
  - name: ErrorResponse
    file: app/main.py
    signature: "class ErrorResponse(BaseModel): code: str; message: str"
  - name: UnknownPromoError
    file: app/main.py
    signature: "class UnknownPromoError(Exception): code = 'unknown_promo'"
package_structure: |
  Flat package. app/main.py holds the FastAPI instance, the request and
  response models, the pure pricing functions (bulk_discount,
  promo_discount, shipping_for), the UnknownPromoError handler, and the
  routes. scripts/export_openapi.py writes the committed openapi.json and
  lives outside app/ so it is not measured for coverage.
---

## Discovery notes

- `GET /health` exists and returns an untyped dict; leave it alone (coder spec section 7 grandfathers it).
- Net-new: everything for `POST /quotes`. No pricing code exists yet.
- `openapi.json` does not exist yet; `scripts/export_openapi.py` is net-new and is how it gets written. The frontend member's `api_contract.spec_url` is `../backend/openapi.json`, so the export is load-bearing for the frontend track.
- Pricing order matters and is easy to get wrong: bulk per line, then the promo against the post-bulk amount, then shipping against the post-promo amount.
- Every threshold is inclusive ("at or above"). Use named constants.
- `frontend-handoff-contract.md` does not exist; the coder creates it from the crew pack's `frontend-handoff-contract.template.md`.

## Contract references

- `#/paths/~1quotes/post` (net-new)
- `#/components/schemas/QuoteRequest`, `#/components/schemas/LineItem`, `#/components/schemas/QuoteResponse`, `#/components/schemas/ErrorResponse` (net-new)
- `#/components/schemas/HTTPValidationError` (FastAPI built-in)

## Cross-member reads

- gold3-web: kitt.yml (to confirm `api_contract.spec_url` points at `../backend/openapi.json`)

## Write scope

home: gold3-api; also_writes: []

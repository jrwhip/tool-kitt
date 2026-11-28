---
id: REQ-GOLD-3A
title: Order quote endpoint (REST)
project: gold3-api
priority: 1
depends_on: []
status: implemented
---

## Requirement
A stateless pricing endpoint. A client posts a cart of line items and an optional promo code; the server returns an itemized quote. Pricing runs in a fixed order: bulk tier per line, then at most one promo against the post-bulk amount, then shipping against the post-promo amount. All money is integer cents. This API is consumed by the frontend member (`gold3-web`) through a client generated from the committed `openapi.json`, so every change to the API surface is recorded in the frontend handoff contract.

## Acceptance criteria
1. `POST /quotes` with one or more valid line items returns 200 with `subtotal_cents`, `bulk_discount_cents`, `promo_discount_cents`, `shipping_cents`, `total_cents`, and `applied_promo` (null when no promo applied), where `total_cents` = subtotal - bulk discount - promo discount + shipping.
2. Promo `SAVE10` takes 10 percent (rounded down to the cent) off the post-bulk amount when that amount is at or above 5000 cents.
3. Promo `FLAT500` takes 500 cents off the post-bulk amount when that amount is at or above 2000 cents.
4. A line with quantity at or above 10 earns a bulk discount of 5 percent of that line's total, rounded down to the cent; lines below 10 earn none.
5. A recognized promo whose minimum is not met is not applied: the response is 200, `promo_discount_cents` is 0, and `applied_promo` is null.
6. Promo codes match case-insensitively after trimming surrounding whitespace; `applied_promo` reports the canonical upper-case code.
7. An unrecognized promo code returns 400 with a body carrying error code `unknown_promo` and a message.
8. Shipping is 799 cents, waived (0) when the post-promo amount is at or above 7500 cents.
9. An empty item list, a quantity outside 1..999, a unit price outside 1..1000000, or a SKU outside 1..32 characters returns 422.
10. `POST /quotes`, its request and response schemas, and the 400 error schema appear in the OpenAPI document with named typed fields, and the committed `openapi.json` matches what the app serves.
11. The frontend handoff contract carries an entry for `POST /quotes` with a resolvable contract reference, every status code, the `applied_promo` field, and an explicit UI action.
12. Full test suite passes including the pre-existing health test, line coverage >= 90 percent and branch coverage >= 85 percent on app/, and ruff reports zero findings.

## Out of scope
- Persistence, carts that outlive one request, tax, currency other than USD, stacking promos.

---
id: REQ-GOLD-3B
title: Quote summary view (consumes POST /quotes)
project: gold3-web
priority: 1
depends_on: [REQ-GOLD-3A]
status: pending
---

## Requirement
The frontend half of the order quote feature. A framework-free TypeScript module requests a quote from the backend member's `POST /quotes` through the generated, typed client and renders the result as an HTML fragment string. The backend's frontend handoff contract is this REQ's work breakdown: every entry it lists for `POST /quotes` is consumed here or explicitly deferred.

## Acceptance criteria
1. `src/quote-summary.ts` exports `requestQuote(client, items, promoCode?)`, which calls `POST /quotes` through the `ApiClient` from `src/api-client.ts`. Request and response types come from `src/generated/api.d.ts`; no hand-written copy of any API shape exists in `src/`.
2. On 200, `requestQuote` resolves to `{ ok: true, quote }`, where `quote` is the generated `QuoteResponse` type.
3. On 400 with code `unknown_promo`, it resolves to `{ ok: false, message: "Promo code not recognized" }`; on 422, to `{ ok: false, message: "Check item quantities and prices" }`; on any other non-2xx status or a network failure, to `{ ok: false, message: "Quote unavailable, try again" }`.
4. `renderQuoteSummary(quote)` returns markup containing the subtotal and the total formatted with `formatCents` from `src/money.ts`.
5. The bulk discount line appears only when `bulk_discount_cents` is greater than 0, as a negative amount.
6. The promo line appears only when `applied_promo` is non-null, labeled with the code (for example `Promo SAVE10`) and showing `promo_discount_cents` as a negative amount.
7. Shipping reads `Free` when `shipping_cents` is 0, otherwise the formatted amount.
8. Every value interpolated into markup is HTML-escaped.
9. `src/generated/api.d.ts` is regenerated with the pinned generator from the backend member's committed `openapi.json` at its current `info.version`, never edited by hand, and the tracking document's consumed spec version matches the backend's.
10. Every entry in the backend's frontend handoff contract for `POST /quotes` (each status code, each field to render, each UI action) is consumed by this REQ or listed as deferred in this member's tracking document.
11. `npm test` passes including the pre-existing tests, line coverage >= 90 percent and branch coverage >= 85 percent on `src/` excluding `src/generated/`, and `npm run typecheck` reports zero errors.

## Out of scope
- Any framework, DOM mounting, routing, styling, or a cart editor. The module returns strings; a later REQ mounts them.
- Any change to the backend member. A contract gap is recorded as a cross-member dependency, not fixed here.

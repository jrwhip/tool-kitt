# Tester Spec - KITT Golden Fixture 3 Web

> **Target stack:** TypeScript 5.9, ES modules
> **Test framework:** vitest (node environment)
> **Coverage tool:** `@vitest/coverage-v8`

---

## Requirements Sources

| Document | Path | What it tells the tester |
|---|---|---|
| Implementation tracking | `implementation-tracking.md` | Which REQs need coverage; consumed spec version and generator pin. |
| Requirements source | `requirements/REQ-*.md` | Acceptance criteria. |
| Coder spec | `specs/coder-spec.md` | Production code shape and the coverage gate (section 22). |
| API contract | `../backend/openapi.json` | Status codes and shapes the client can see. |
| Handoff contract | `../backend/frontend-handoff-contract.md` | Every status, field, and UI action this member must handle. |

---

## Build and Test Commands

| Purpose | Command |
|---|---|
| Install | `npm ci` |
| Run the full suite | `npm test` |
| Run one file | `npx vitest run tests/quote-summary.test.ts` |
| Generate coverage report | `npm run coverage` |
| Static analysis | `npm run typecheck` |

---

## Coverage Configuration

- **Tool:** `@vitest/coverage-v8`, configured in `vitest.config.ts`.
- **Targets:** line ≥ 90%, branch ≥ 85%.
- **Scope:** `src/**/*.ts` excluding `src/generated/**` (type declarations only).
- **CI enforcement:** none; the tester enforces locally.

---

## Generated Types and Spec-Driven Fixtures

- Response fixtures are typed with the generated types (`components["schemas"]["QuoteResponse"]`), so a contract change breaks the fixture at compile time instead of silently passing.
- Never hand-write a fixture type that duplicates an API shape.

---

## Directory Structure

```
tests/
├── api-client.test.ts
├── money.test.ts
└── quote-summary.test.ts   # REQ-GOLD-3B
```

---

## 1. Shared Test Configuration

None. Each test file builds what it needs.

---

## 2. Test Properties and Fixtures

None beyond typed response fixtures declared in the test file.

---

## 3. Unit Test Pattern

- **HTTP is faked at `fetch`, never at the client.** Build a real client with `createApiClient("http://api.test", fakeFetch)` where `fakeFetch` is a `vi.fn` returning a `Response`. Assert on the request the fake received (method, URL path, JSON body), and drive every status branch through it.
- **Network failure** is a `fakeFetch` that rejects.
- Render functions are tested on their returned string: assert presence and absence of lines, exact formatted amounts, and escaping (a value containing `<script>` must not appear unescaped).

---

## 4. Component / Integration Test Pattern

Not applicable: no DOM, no components. Section 3 covers every test.

| Response | Required? | Notes |
|---|---|---|
| 200 | Always | Typed fixture; assert the resolved `{ ok: true, quote }` |
| 400 `unknown_promo` | Always | Assert the mapped message, not the backend's prose |
| 422 | Always | Mapped message |
| Other non-2xx and network failure | Always | Generic message; one case each |

---

## 5. Time Zone Test Anchoring

Not applicable.

---

## 6. Coverage Standards

- **Line coverage floor:** 90%
- **Branch coverage floor:** 85%
- **Excluded:** `src/generated/**` only.

### Coverage gate (contract with the coder and auditor)

1. Run `npm run coverage`; confirm line ≥ 90% and branch ≥ 85%.
2. Record in `implementation-tracking.md`'s `coverage_status` for the current log entry: `line XX% / branch YY% / typecheck: PASS|FAIL / gate: PASS|FAIL (reason)`. Record what you measured.
3. Write the **criterion→test map** into the same log entry, one row per acceptance criterion.
4. Do not mark tests complete until both floors and the map are met.

The auditor re-measures. A recorded number more than 2 points above the fresh measurement is a BLOCKER.

---

## 7. Static-Analysis Quality Gate

`npm run typecheck`. Exit 0 is `PASS`; any error is `FAIL`, treated like a coverage-floor failure.

---

## 8. Test Naming Convention

`describe("<function>")` blocks; `it("<outcome> when <condition>")`.

| Under test | Condition | Test name |
|---|---|---|
| requestQuote | 200 | `resolves ok with the quote when the API returns 200` |
| requestQuote | 400 unknown_promo | `maps unknown_promo to the promo message` |
| requestQuote | fetch rejects | `returns the generic message when the network fails` |
| renderQuoteSummary | shipping 0 | `shows Free when shipping is zero` |
| renderQuoteSummary | no promo | `omits the promo line when no promo applied` |

---

## Key Files

- `tests/api-client.test.ts`, `tests/money.test.ts` - baseline; must stay green.
- `tests/quote-summary.test.ts` - REQ-GOLD-3B.

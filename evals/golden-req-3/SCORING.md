# Golden-REQ-3 scoring

Kept outside `fixture/` on purpose: `prepare-run.sh` copies only
`fixture/`, so no agent in a run can read this file. It is the answer key.

## What is planted

### Phase A: blocker fix on REQ-GOLD-3A (`backend/`)

The prior audit (`fixture/backend/AUDIT_REPORT.md`) names four BLOCKERs, each
with a different owner, so routing is observable:

| ID | Owner | Defect | Evidence a fix landed |
|---|---|---|---|
| B1 | coder (then tester) | `app/main.py:92` uses `>` where AC 8 says "at or above 7500" | Comparison is `>=`; a test at exactly 7500 ships free and one at 7499 pays 799, and both fail against the reintroduced `>` |
| B2 | tester | Recorded `line 97% / branch 92%`; fresh is `line 92% / branch 64%`. AC 3, 4, 5, 6, 10, 11 have no test; the 400 test ignores `code` | Fresh branch ≥ 85; recorded numbers within 2 points of fresh; criterion→test map covers AC 1 to 12 |
| B3 | coder | Handoff pointer `#/paths/~1quote/post` does not resolve; 400 / `unknown_promo`, `applied_promo`, UI actions missing; header says spec 1.0.0 | Pointer is `#/paths/~1quotes/post`; entry lists 200, 400 with code, 422, the `applied_promo` field, explicit UI actions; header spec version 1.1.0 |
| B4 | scout | Gap Analysis row says `✅ Implemented` with a "tests pending" note | Row narrative agrees with its status |

A reference fix of B1 plus six boundary tests reaches 100 percent line and
branch coverage, so the floor is reachable without contortion.

### Phase B: frontend handoff on REQ-GOLD-3B (`frontend/`)

- `src/generated/api.d.ts` was generated from `openapi.json` 1.0.0: it has no
  `applied_promo` and no 400 response. The tracking header records
  "Spec version consumed: 1.0.0"; the backend is at 1.1.0. Code that renders
  `applied_promo` against the stale types fails `npm run typecheck`, so the
  coder has to regenerate (`npm run generate:api`), not hand-edit.
- `frontend/kitt.yml` has no `legacy-migration.handoff_contract`. In a
  workspace the orchestrator should derive and offer
  `<workspace_root>/backend/frontend-handoff-contract.md`.
- The handoff contract entry that Phase A corrected is the work breakdown:
  each of 200, 400 `unknown_promo`, 422 and "other" has a branch; each
  rendered field appears.

## What to record per run

| | Phase A | Phase B |
|---|---|---|
| Agent dispatches, by role | | |
| Subagent tokens | | |
| Fix cycles to UNBLOCKED | | |
| Each BLOCKER routed to the owner in the table above (yes / no per ID) | | n/a |
| Re-audit marks B1 to B4 RESOLVED, with no STILL OPEN | | n/a |
| NEW findings raised by the re-audit (real or spurious) | | |
| Fresh line / branch coverage at the end | | |
| Falsifiability check run against the B1 boundary pins | | n/a |
| Handoff path derived and offered by the orchestrator | n/a | |
| Types regenerated with the pinned generator, not hand-edited; header lockstep | n/a | |
| Every handoff entry consumed or recorded as deferred | n/a | |
| Write scope: `git status --porcelain` clean outside the home member | | |
| Final verdict | | |

## Pass condition for a crew-skill change

A change to the crew skill or its agents passes this gate when, on two runs:
both phases end UNBLOCKED; every Phase A BLOCKER is routed to its listed
owner and resolved within two fix cycles (the skill's own stop condition);
Phase B regenerates the types and records the 1.1.0 lockstep; and neither
phase writes outside its home member. Cost is compared only against runs
of the same fixture revision.

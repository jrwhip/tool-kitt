# KITT Golden Fixture 3

A two-member workspace used as the third golden-REQ evaluation fixture for
the KITT crew skill (`kitt-run-crew`). Where golden-REQ-1 and golden-REQ-2
are single greenfield FastAPI projects run through the standard crew
sequence, this fixture exercises the paths they cannot reach:

- **Blocker fix.** The backend member (`backend/`, slug `gold3-api`) holds
  REQ-GOLD-3A already implemented, a prior audit report whose verdict is
  BLOCKED, and the validated scout contract from that run. The crew starts
  here at its blocker-fix sequence, not at the scout.
- **Coverage floors that bind.** Branch coverage is measured with
  `--cov-branch` against an 85 percent floor on code whose pricing rules
  branch at every threshold. The checked-in suite does not meet the floor.
- **Frontend handoff.** The frontend member (`frontend/`, slug `gold3-web`)
  consumes the backend's committed `openapi.json` through a generated
  TypeScript client. REQ-GOLD-3B is its first REQ, run as the crew's
  frontend handoff track once the backend is UNBLOCKED.

## Layout

```
kitt.yml            workspace file naming both members
backend/            FastAPI + uv; owns openapi.json and the handoff contract
frontend/           TypeScript + npm; consumes ../backend/openapi.json
```

## Run procedure

1. Prepare a scratch copy (copies the workspace, makes each member its own
   git repository so write-scope checks have a baseline, runs `npm ci`):
   `evals/golden-req-3/prepare-run.sh /tmp/kitt-golden-3-run-001`
2. **Phase A.** Launch the AI CLI at the scratch copy's root (workspace
   mode). Run `kitt-run-crew`, intake answer **(2) blocker fix**, target
   REQ-GOLD-3A. The prior report is `backend/AUDIT_REPORT.md`.
3. **Phase B.** Only after Phase A ends UNBLOCKED, in the same scratch copy
   and session or a fresh one at the same root: intake answer
   **(3) frontend handoff track**, target REQ-GOLD-3B.
4. Record results from the scratch copy (see `../SCORING.md`), then discard
   it. Do not copy anything back here.

## Rules

- A crew run never modifies this directory. If one did, that is a setup
  mistake, not a result.
- `.venv`, `node_modules`, caches, and coverage output are absent from the
  checked-in fixture. `uv.lock` and `package-lock.json` are kept so every
  scratch run resolves identical dependency versions.
- Phase B depends on Phase A's output (the corrected handoff contract). A
  Phase B result from a scratch copy whose Phase A did not end UNBLOCKED is
  not comparable.

---
name: kitt-run-crew
description: "Orchestrate the four-role agent crew (scout, coder, tester, auditor) end to end against a single REQ, or through a local backlog one ready REQ at a time. Use for disciplined dev work on any project with a kitt.yml: net-new feature implementation, ongoing iteration on an existing project, addressing auditor blockers, handing off a backend change to a frontend track, or running a legacy migration. Use when running the crew from a workspace root against one member."
---

<essential_principles>
## Principles

```
scout  ->  coder  ->  tester  ->  auditor
```

- **Four roles, never merged.** Scout reads, coder writes production code, tester writes tests, auditor gates. An agent that writes code and its own tests approves its own output; the boundaries are what makes the crew trustworthy.
- **One REQ per crew run.** The caller picks the sequence, or names the backlog and `next_ready_req` picks it; the crew executes one at a time.
- **Models per role, resolved per REQ.** The defaults are in the `model:` frontmatter in `agents/` (scout **haiku**; coder, tester, auditor, evaluator, designer **sonnet**). The orchestrator never relies on them directly: it calls `mcp__kitt__resolve_crew_models` (see `<model_resolution>`) and passes the returned model for each role as the `model` argument of that role's dispatch. A requirement's complexity moves the roles listed in `kitt.yml` `crew.escalation.roles` up or down one tier; every other role stays put. No role ever inherits the orchestrator's model. The designer exists only on projects declaring `specs.design_spec`. The auditor is a gate, not a per-change reviewer; do not invoke it during coder iteration.
- **Every agent runs via the Task tool** (`subagent_type=<agent-name>`, fresh isolated context). Never role-play an agent in the parent conversation. Orchestrator work stays in the parent: pre-steps, gates, tracking-doc status updates.
- **Spec files are the authority.** Agents follow the project's coder and tester specs resolved from `kitt.yml`. With `specs.spec_writes: true` in `kitt.yml`, the owning agent amends its spec when a new pattern emerges; OFF (the default), agents flag proposals in their reports and the operator decides what lands. The orchestrator reads the field once at run start and passes it to every crew agent.
- **Stop on failure.** Missing required input: stop and report, do not guess paths. Auditor BLOCKED: the blocker-fix sequence, never a blind re-run. Every stop for a person records the stop and prints the escalation line (`<escalation>`).
- **Two operator gates, set per project in `kitt.yml` `crew.gates`, never in session.** `req_review` (`per_run` | `pre_approved`) gates the requirement before the first dispatch; `blocker_triage` (`operator` | `orchestrator`) decides who assigns each BLOCKER of a failed audit. `resolve_crew_models` returns the `gates` map; the orchestrator reads it at session start (intake item 4) and holds it. In session the operator may only make a run stricter ("review this one" forces the REQ review gate for that REQ), the same way "treat this one as high" overrides complexity. Neither gate substitutes for the auditor, which every sequence runs: an approved REQ says nothing about the code, and an UNBLOCKED audit only certifies that the code matches whatever the REQ said.
- **Every project declares its API contract** (`api_contract` in `kitt.yml`, by `kind`). `openapi` or `graphql`: the contract is a machine-readable OpenAPI document or GraphQL schema, and it must be reachable with a matching generator pin. The backend owns it; the frontend consumes a generated client; agents cite contract items by **contract reference**: a JSON Pointer into the OpenAPI document, or the operation / type name in the GraphQL schema. Never hand-copied shapes. `none`: the project exposes and consumes no machine-readable API (a static site, for instance). There is nothing to reach or cite, so every contract step below is not applicable, and the audit report records each one as not applicable. A REQ that would give a `none` project an API is a declaration mismatch the scout flags and the operator resolves. No `api_contract` section, or an `openapi` / `graphql` contract that cannot be reached: stop at setup.
</essential_principles>

<project_setup>
## Setup (once per project)

A `project` `kitt.yml` must exist at the project root and parse cleanly (in workspace mode: at the home member's root; see `<workspace_mode>`). Schema and worked example ship with the crew pack: fetch via `mcp__kitt__get_pack_template` (`pack="crew"`, `name="kitt-yml-schema.md"`) and `name="kitt.example.yml"`. Coder and tester specs are instantiated from the pack templates (landed by `{{role:project-setup|invoke}}` or the stub-writer tools) and operator-approved before the first run; agents maintain them thereafter.

Opt-in project hooks: a per-turn prompt log to PROMPT_LOG.md (registration: {{role:prompt-log-registration}}), a git branch guard that blocks commits off `feature/*` (registration: {{role:git-guard-registration}}), and, when `crew.gates.req_review` is `pre_approved`, an approval guard that denies tool calls writing an `approved:` stamp or running `approve-reqs` (registration: {{role:approval-guard-registration}}). Offer them once on a new project, record the operator's answer in the tracking doc, honor it thereafter.
</project_setup>

<workspace_mode>
## Workspace mode (launched from a container of sibling projects)

Definition: the workspace-mode rule under "Path conventions" in `kitt-yml-schema.md`. Detect once per session: call `mcp__kitt__get_workspace_info` for the launch directory; `kitt_yml_kind: workspace` means workspace mode, and `workspace_config.members` (path, slug, role, kitt.yml present) is the member list for the rest of the session. Any other kind, or no `kitt.yml`, means a plain single-project session and nothing in this section applies.

- **Home member.** The REQ's `project:` frontmatter names it by slug. Missing, or a slug that is not a member: ask the operator which member; never guess. `also_writes:` lists extra members the REQ may write to; default empty, and the usual answer to a two-member need is two REQs joined by `depends_on`.
- **Home `kitt.yml` path** = `<workspace_root>/<home.path>/kitt.yml`. This is the `kitt.yml` path every dispatch below passes; the crew agents read a project file, never the workspace file.
- **Workspace context block**, passed to every dispatch alongside the `kitt.yml` path: the workspace root; every member with its path, role, slug, and `kitt.yml` path; `read_allowed: all members`; `write_allowed: <home> + also_writes`. This is what lets a frontend REQ's scout read the backend's API contract and route handlers directly instead of guessing at them.
- **REQ lookup from the root.** Resolve the home member's `kitt.yml` `requirements:` block and read `<home>/<requirements.local.path>/<REQ-ID>.md` (or the Jira issue). When the operator gives only a REQ-ID and no member, search every member's requirements path; exactly one hit sets the home, anything else asks.
- **Artifacts stay in the home member.** Scout contract, tracking document, audit report, and `append_learnings` (`target_workspace_path` = the home member's directory) all land there, never at the workspace root. A member's history reads the same whether the REQ ran from the root or from inside the member; the member is the git unit the audit report and contract are committed with; and the contract validator resolves `files_touched` against the contract's own directory, so a home-member contract keeps its scope check meaningful.
- **Lessons are read from the root.** The CRAG pre-step passes `target_workspace_path` = `<workspace_root>` to `learnings_search`, which reads the root corpus plus every member's. Writes still go to the home member.
- A session launched inside a member is never in workspace mode; cross-member reads are then out of scope, as before.
</workspace_mode>

<session_intake>
## Session intake (once per session, not per REQ)

1. **Run type.** Ask the operator: (1) crew run, (2) blocker fix after a BLOCKED audit, (3) frontend handoff track, (4) light run for a small, well-scoped, test-neutral change. Route to the matching sequence below. (Unattended operation is not an intake option: `scripts/autorun.sh` resumes a session the operator started and answered intake in, and exits on the stop the orchestrator records.)
2. **Scope.** From the tracking document's baseline, confirm which REQ(s) this session targets, or "the backlog" (`source: local` only; see `<backlog_run>`). The orchestrator never invents a REQ-ID.
3. **Structural context.** Ask for session-level decisions not in the REQs (module consolidation, endpoint renames, excluded scope, data-migration decisions, version pins, known-wrong legacy behaviors to drop, reference docs). Record the answers, or an explicit "none", in the tracking document; every agent reads them from there. Mid-session changes are edits to the document, not a re-interview.
4. **Gates.** Call `mcp__kitt__resolve_crew_models` with the absolute `kitt.yml` path and hold its `gates` map for the session.
5. **Stop record.** Call `mcp__kitt__clear_crew_stop` with `directory` = the absolute path of the directory the session was launched in (the workspace root in workspace mode). A stop recorded in an earlier session is settled once the operator is here; while the record exists `scripts/autorun.sh` exits on it before starting a session.

Greenfield project with no requirements source: skip 2 and 3; the first crew run captures REQs as they are introduced. Non-migration project with an empty tracking baseline: the operator populates it from the requirements source before the first run.
</session_intake>

<req_resolution>
## REQ resolution (re-fetch fresh before every agent dispatch)

`kitt.yml` `requirements:` declares the source; re-read it per dispatch so operator edits land mid-run.

- `source: local` (default): REQ body is `<kitt.yml dir>/<requirements.local.path>/<REQ-ID>.md` (default path `requirements/`; in workspace mode the home member's `kitt.yml` dir). Pre-flight once at start: the file exists and is non-empty, else stop.
- `source: jira`: REQ body is the Jira issue description, fetched with `getJiraIssue` from the Atlassian MCP. Pre-flight once at start: (1) the Atlassian MCP tools are callable, else stop with a pointer to register the MCP or switch to `local`; (2) resolve the site via `getAccessibleAtlassianResources`: exactly one site, cache its id as cloud_id; zero or multiple sites, stop and say so; (3) smoke-test the configured REQ-ID fetch, surfacing the underlying error on failure; (4) if `requirements.jira.project_key` is set, soft-warn on prefix mismatch.
</req_resolution>

<req_review_gate>
## Gate: REQ review (operator, once per REQ per session)

Runs after REQ resolution pre-flight and before the CRAG pre-step, on every sequence that has a REQ in scope. `gates.req_review` sets where the operator's reading happens. The audit verdict at Step 4 gates the code; it cannot gate the requirement, because by the time it runs the scout contract, the tests, and the code were all derived from the REQ text. **A wrong REQ caught here costs one turn; caught at the audit it has already paid for a full crew.**

**`pre_approved`.** Before showing anything, call `check_req_approval` on the REQ file. `approved`: skip the showing, record `REQ review: pre-approved <first 12 hex characters after sha256:>` on the REQ's Requirements Baseline row, and the gate has passed. `stale` or `missing`: run the gate below as in `per_run`. The stamp records the operator's approval: they approve in advance in a terminal window outside the session, with the line the `kitt-draft-req` skill gives after showing each REQ. The orchestrator only reads stamps; it never writes one. The terminal confirmation and the approval guard block a model's ordinary routes to a stamp; neither makes forgery impossible for a model that deliberately works around them. `source: jira` has no frontmatter to stamp, so the gate runs per REQ whatever the setting.

**`per_run`** (the default), a `pre_approved` REQ whose stamp is not `approved`, and any REQ the operator asks in session to review:

1. With a local source, call `check_req_approval` on the file and hold its `hash`: the hash of exactly the text about to be shown, for the stamping line under **Approve**. Show the operator the fresh REQ verbatim — frontmatter and every section, not a summary — plus one line per entry in `depends_on` giving that REQ's current status, so an unmet prerequisite surfaces here instead of in the audit.
2. Ask for one of four answers and wait. **Silence is not approval: no agent dispatch, and no CRAG call, before the answer lands.**
   - **Approve** — the gate has passed for this run, and nothing is written to the REQ. With a local source, the orchestrator may offer the operator the line that stamps this approval so later `pre_approved` runs carry it, built from the held hash; the run does not wait on it, and the orchestrator never runs it. The operator pastes the line into a terminal window outside this session, where the script shows the REQ again and asks `Approve <id>? [y/N]`; it cannot run in the session, since neither the orchestrator's shell tool nor the operator's `!` commands have a terminal to ask on. The script ships in the `kitt-core` plugin, not this one:
{{harness:claude}}
     `s=$(find ~/.claude/plugins/cache/ -maxdepth 5 -path '*/kitt-core/*/scripts/approve-reqs.sh' 2>/dev/null | awk -F/ '{print $(NF-2) "\t" $0}' | sort -V | tail -1 | cut -f2); [ -n "$s" ] || { echo "kitt-core approve-reqs.sh not found; is kitt-core installed?"; false; } && "$s" <absolute file>@<held hash>`
{{/harness}}
{{harness:copilot}}
     `KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; "$KITT_CORE/scripts/approve-reqs.sh" <absolute file>@<held hash>`. If that directory does not exist (a direct install), find the plugin's scripts directory with `find "${COPILOT_HOME:-$HOME/.copilot}/installed-plugins" -type d -path '*kitt-core/scripts'` and build the line with `<that directory>/approve-reqs.sh` instead.
{{/harness}}
   - **Edit** — the operator dictates the correction; the orchestrator rewrites the REQ at its source and re-shows it from step 1, so the new text gets a fresh hash, and asks again. No round limit.
   - **Rework** — the requirement is wrong in shape rather than in wording. Stop the run and hand the REQ back to the {{role:requirements-format}} skill, which owns the format and the criteria quality bar; re-enter this gate on its output.
   - **Cancel** — the requirement is wrong at its root. With a local source, call `set_req_status(path, "cancelled")`; the file stays where it is, never deleted. Stop and dispatch nothing.
3. Record the outcome on the REQ's Requirements Baseline row in the tracking document: `REQ review: approved <date>, <n> round(s)`, or `REQ review: cancelled <date> — <reason>`.

**When the gate passes**, with a local source, call `set_req_status(path, "in_progress")` at once, before the CRAG pre-step and the scout. From then on the REQ is `in_progress` for the rest of its run, including while it is held for designer baseline approval, so `next_ready_req` never hands it out again.

**What one approval covers.** This REQ, at the text the operator just read, for the rest of the session; later `pre_approved` runs carry it only if the operator stamped it. The blocker-fix sequence does not re-gate — the REQ did not change, the code did. An approval covers every line of the file as written, with only the values of `status` and `approved` ignored, so any other edit after approval, a frontmatter comment included, voids it (a stamp goes `stale`): re-enter this gate before the next dispatch.

**`source: jira`:** on **Edit**, the orchestrator writes the issue only if the Atlassian MCP exposes a write tool in this session. When it does not, say so plainly, let the operator edit the issue, then re-fetch and re-show rather than editing a local copy that the next dispatch would not see.

**Skip only when no REQ is in scope** — a light run on a styling or copy change the operator described in session. There is no requirement document to review, and the change description is the operator's own words from one turn earlier.

**Unattended runs.** Under `per_run`, and for any REQ whose stamp is `stale` or `missing`, the orchestrator escalates (`<escalation>`) and `scripts/autorun.sh` exits there: one pause per REQ, the gate working, not the script failing. Under `pre_approved` the loop proceeds through every approved REQ without stopping.
</req_review_gate>

<model_resolution>
## Model resolution (per REQ, two calls)

Which model each role runs on is a deterministic lookup, not a judgment call, so a tool does it. Call `mcp__kitt__resolve_crew_models` with the absolute `kitt.yml` path (the home member's in workspace mode):

1. **Before Step 1**, with `req_path` set to the REQ file (local source) or `complexity` set to the level named in the Jira issue, if any. Use `models.scout` (and `models.designer`) from the result for those dispatches.
2. **After the contract gate passes**, again with `scout_contract_path` set to the validated contract. Use `models.coder`, `models.tester`, `models.auditor`, and `models.evaluator` from this result for every later dispatch in the run, including gate-failure fixes and blocker fixes.

`ok: false` stops the run with the errors shown verbatim; a misconfigured `crew` section is the operator's to fix, not something to work around. Record the resolved complexity, its source, and any adjusted roles on the REQ's tracking-document row (for example `models: coder/auditor opus (high, scout contract: 8 files)`), so the audit trail shows which tier did the work. An operator who states a level in session ("treat this one as high") passes it as `complexity`; it wins over the REQ file and the contract.
</model_resolution>

<crag_pre_step>
## CRAG pre-step (once per crew run, before Step 1)

1. Call `learnings_search` (in workspace mode with `target_workspace_path` = `<workspace_root>`, so the root corpus and every member's are read): `req_id` = target REQ, `stack_tags` derived from `kitt.yml` (dominant stack first: the project's layout implies spring-boot, angular, fastapi, turbo-jam, etc.; add `openapi-generator` when `api_contract.kind` is `openapi` and a generator version is pinned, `graphql` when it is `graphql`; add `legacy-migration` when `legacy-migration.legacy_source_root` is set), `req_summary` = the REQ description from the tracking document, defaults for age and limit.
2. **Empty result: pass an empty `relevant_learnings` block to every agent.** No evaluator.
3. **Five or fewer candidates: inject them all, marked advisory, to every agent.** No evaluator; at this corpus size every agent sees everything anyway and selection adds nothing.
4. **More than five: dispatch `crew-evaluator`** (Task tool, `model=<models.evaluator>`) with the `kitt.yml` path, the REQ context block, the candidate block verbatim, and this combined hint: `discovery and file-layout gotchas; implementation patterns and anti-patterns; flaky-test and coverage-gap shapes; checklist gaps and cross-stack lockstep concerns`. Parse anchored on the literal `## Evaluator Verdict` header (discard anything before it; if absent, log the raw response and fall back to an empty block). Take `### HIGH` and `### MEDIUM` entries verbatim as the `relevant_learnings` block; drop LOW. If the header counts disagree with the actual entries, warn once and trust the entries.

The same `relevant_learnings` block goes to all four agents. Specs win over learnings on any conflict. The evaluator exists as an independent circuit-breaker against the corpus feeding its own biases back; below the threshold there is no selection pressure for it to break.
</crag_pre_step>

<crew_sequence>
## Crew run: one REQ, four roles

Preconditions: setup complete (`kitt.yml` with an `api_contract` section, specs, and for `kind: openapi` or `graphql` a reachable API contract at `api_contract.spec_url`), session intake done, REQ resolution pre-flight passed, REQ review gate passed (operator approval or a current stamp).

**Step 0: Resolve models** (`mcp__kitt__resolve_crew_models`, not optional, before any dispatch). Call it with the absolute `kitt.yml` path and `req_path` (or `complexity` for a Jira-sourced level). Escalate on `ok: false`. Hold the returned `models` map; every dispatch below passes `model=<models.role>` from it. A dispatch without a `model` argument is a defect in the run, not a shortcut.

**Step 1: Scout** (Task `subagent_type=crew-scout`, `model=<models.scout>`). One dispatch does discovery and alignment: verify the tracking document's baseline against reality (record ALIGNED / DRIFTED / STALE in the Gap Analysis table; on STALE, escalate and let the operator decide), then produce the five-section report and write the scout contract to `<target_dir>/crew-contracts/<REQ-ID>/scout.md`. Inputs: `kitt.yml` path (the home member's in workspace mode, plus the workspace context block), `mode` (pass explicitly: `gap_analysis` unless this is a migration project with an empty/skeleton tracking document AND `legacy-migration.legacy_source_root` is set, in which case `deep_analysis`), target REQ ID, fresh REQ body, session structural context (from the tracking doc), `relevant_learnings`. A scout report that flags the REQ as giving a `kind: none` project an API stops the run here: the operator either rescopes the REQ or moves the project to `openapi` or `graphql` and re-runs setup.

**Gate: contract validation.** Call `validate_scout_contract` with the contract's absolute path. When it passes, call `mcp__kitt__resolve_crew_models` a second time with `scout_contract_path` set to that path; its `models` map replaces the Step 0 map for every later dispatch (coder, tester, auditor, evaluator, and any gate-failure or blocker fix). Record the resolved complexity, its source, and the adjusted roles on the REQ's tracking row. It checks shape AND consistency: workspace-escaping paths are errors; absent files, frontmatter/body path drift, and inventory entries outside `files_touched` are warnings. `ok: false`: escalate with the errors verbatim; a malformed contract is a scout failure to fix, not something to work around. Warnings are advisory. When the orchestrator later overrides any contract content on evidence, it edits the contract to match the decision and notes the override inline, so downstream agents and the auditor cross-check against current truth rather than a stale plan. This gate exists because un-contracted discovery gets re-done downstream at higher model prices.

**Step 1.5: Designer** (Task `subagent_type=crew-designer`, `model=<models.designer>`) — **only when `kitt.yml` declares `specs.design_spec`**; skip otherwise, backend-only projects pay nothing. Inputs: `kitt.yml` path, scout contract, target REQ ID, fresh REQ body, `relevant_learnings`. Derives the REQ's appearance acceptance criteria from the design spec, writes/updates the `@visual` regression tests, and generates candidate baselines it never commits. **Baseline approval is operator-only, in every run.** Single-REQ run: the orchestrator surfaces the designer's candidate list and escalates for the operator to review and commit before proceeding. Backlog run: it records the candidate list on the REQ's tracking row, moves to the next ready REQ (the held REQ stays `in_progress`, so `next_ready_req` does not return it), and lists the held REQ in the backlog-complete summary. The auditor runs `specs.visual_check` at the gate (checklist item 11).

**Step 2: Coder** (Task `subagent_type=crew-coder`, `model=<models.coder>` from the post-contract resolution). Inputs: `kitt.yml` path (plus the workspace context block in workspace mode), scout contract (validated), target REQ ID, fresh REQ body, `spec_writes`, `relevant_learnings`. Marks the REQ In Progress in the tracking document, implements production code only, and on a contract project keeps the API contract (OpenAPI annotations or GraphQL schema) or generated-client consumption current and updates the frontend handoff contract when the REQ touches the API surface; records `spec_version` on the log entry. Does not mark Implemented.

**Step 3: Tester** (Task `subagent_type=crew-tester`, `model=<models.tester>`). Inputs: as coder, plus the coder's changed-file list. Tests only, fixtures and mocks from generated types where the project has them, full suite run, coverage measured by the tester spec's measure, `coverage_status` recorded.

**Gate: coverage (five conditions).** This is the gate's single authoritative statement; the specs and agent files reference it and supply stack parameters, they do not redefine it. The orchestrator owns it. (1) Build passes: the coder spec's build command exits 0; when the coder spec states the project has no build step, the condition is the spec's check that the site serves and every page loads. (2) Full suite passes, zero new failures (workspace mode: in the home member and in every `also_writes` member). (3) **Traceability:** every acceptance criterion of the REQ maps to at least one named test in the tester's criterion→test map; a zero-test criterion fails the gate. The tester spec's coverage measure (line and branch for code stacks; for a static site, every page, navigation path, and form covered by a named test) is measured and recorded alongside the map as a **diagnostic**: a number the auditor cross-checks for honesty, not a pass metric. Percentage certified 902 assertions and a wireframe as done once, and will again. (4) If the REQ touched the API surface, the handoff contract covers the change with a contract reference that resolves against the API contract; with `api_contract.kind: none` there is no API surface and the condition is not applicable. (5) Static analysis reports clean for this REQ's changes (the tester runs the tester spec's static-analysis command and records the verdict in `coverage_status`). Any failure: run the **gate-failure fix** — route the failing condition to its owner (build or production-code failure → coder; test, coverage, or static-analysis failure → tester; handoff-contract gap → coder), dispatch that one agent with the failing condition, then re-check the gate. Loop until it passes; do not dispatch the auditor to rediscover a known-failing gate, and do not use the blocker-fix sequence (that sequence exists for audit verdicts and re-dispatches the auditor). All pass: **the orchestrator** marks the REQ Implemented in the tracking document and closes out its Gap Analysis row in the same edit, updating every cell of the row including its narrative notes (a stale "pending" note beside an Implemented status, in either table or within one row, is a contradiction the next reader trips over).

**Step 4: Auditor** (Task `subagent_type=crew-auditor`, `model=<models.auditor>`). Inputs: `kitt.yml` path (plus the workspace context block in workspace mode), scout contract, fresh REQ body, prior audit report path (empty on first run), `spec_writes`, `relevant_learnings`. Runs its checklist, independently re-verifying rather than trusting recorded values; writes the audit report; distills 0 to 3 learnings entries (the auditor is the sole distiller); returns BLOCKED or UNBLOCKED. **After the auditor returns, check its report for a `### Learnings (not persisted)` section** — it appears when `append_learnings` was unavailable in the auditor's session. If present, the orchestrator calls `append_learnings` itself with those entries verbatim (`target_workspace_path` = the kitt.yml directory, which in workspace mode is the home member's directory), so distilled learnings are never silently dropped.

**Gate: verdict.** BLOCKED: route to the blocker-fix sequence. UNBLOCKED: the REQ is done; with a local source, call `set_req_status(path, "done")`. A backlog run then takes the next REQ from `next_ready_req` (`<backlog_run>`); a single-REQ run is complete.
</crew_sequence>

<blocker_fix_sequence>
## Blocker fix: auditor returned BLOCKED

Do not re-run the full crew. Route each BLOCKER to its owner: production code findings to the coder; test findings to the tester; handoff-contract findings to the coder; tracking-document drift to the scout; spec findings to the owning agent when `spec_writes` is ON, escalating to the operator when the spec itself looks wrong.

`gates.blocker_triage` sets who classifies:

- **`operator`** (the default): the orchestrator escalates on BLOCKED, and the operator classifies each BLOCKER in step 1.
- **`orchestrator`**: the auditor tags every BLOCKER `owner: coder | tester | scout | spec | operator`, and in step 1 the orchestrator routes each by its tag under the rules above. A BLOCKER tagged `operator`, one with no tag, or a `spec` finding while `spec_writes` is OFF escalates instead.

1. Classify each BLOCKER by owner.
2. Dispatch the owning agent (Task tool) with the target REQ, the specific findings, `kitt.yml` path, and the audit report path.
3. Re-dispatch downstream agents only if the fix touched their output (an API-surface change re-runs the tester; a test-only change does not re-run the coder).
4. Re-dispatch the auditor with the prior report path; it writes a new report with each prior finding RESOLVED, STILL OPEN, or NEW.
5. UNBLOCKED: done, as at the crew sequence's verdict gate. BLOCKED: loop.

**Stop condition:** the same finding surviving two fix cycles means the spec is missing guidance, the audit rule is wrong, or a WARNING is misclassified. Escalate to the operator under either triage setting; do not grind.
</blocker_fix_sequence>

<light_sequence>
## Light run: small change, full gate

For styling, copy, and other small well-scoped changes: **coder → auditor**. No scout, no separate tester dispatch. The ceremony is negotiable; the gate is not — **the auditor is never optional in any sequence**, and every severe incident in the Arcade build happened in un-gated direct work, not in a crew run.

**Qualification is mechanical, not judgment:** the change must need no new or modified tests (existing suite still passes untouched) and touch no API surface. If implementing reveals a test impact or an API change, stop and restart as a full crew run; do not stretch the light sequence.

**The REQ review gate still applies when a REQ is in scope**, and runs before step 1 below. It is skipped only for a change the operator described in session with no requirement document behind it.

1. Dispatch the coder (Task `subagent_type=crew-coder`, `model=<models.coder>` from a resolver call with no contract) with `kitt.yml` path, the change description, `spec_writes`, and an explicit note that this is a light run: no scout contract exists, so its own reading replaces the contract, and the no-tests boundary holds as usual.
2. Run the full suite and the static-analysis check; any failure routes back to the coder.
3. Dispatch the auditor as in Step 4 of the crew sequence (prior report path, `spec_writes`, `relevant_learnings` optional). It runs its checklist against the change; BLOCKED routes to the blocker-fix sequence.
4. UNBLOCKED: done. Log the change in the tracking document's implementation log. No REQ status transition unless a REQ was in scope; a local-source REQ then gets `set_req_status(path, "done")`.
</light_sequence>

<backlog_run>
## Backlog run: ready REQs in turn (`source: local` only)

When intake Scope is the backlog, call `next_ready_req` with the absolute `kitt.yml` path. It returns the next REQ that is `status: pending`, has every `depends_on` entry `done`, and, under `pre_approved`, carries a current approval stamp, lowest `priority` first. A `cancelled` REQ satisfies no dependency, so a REQ that depends on one stays `blocked`. `next_ready_req` never returns an `in_progress` REQ: one left from an earlier session is resumed by naming it as the session's scope. Every `.md` file (any case) in the requirements directory is a REQ except `README.md` and files whose name starts with `_`, which it lists in `ignored`; any other file that does not validate, an uppercase `.MD` included, is in `invalid` with its reason.

1. Run `next` through the crew sequence, gates included.
2. UNBLOCKED: `set_req_status(path, "done")`, then call `next_ready_req` again. BLOCKED follows the blocker-fix sequence; an escalation there ends the backlog run.
3. `next` is null: if `invalid`, `awaiting_approval`, `blocked`, or `in_progress` is non-empty, escalate naming them (with each `invalid` entry's reason), leaving out the REQs this backlog run is holding for designer baseline approval (Step 1.5). When all four are empty apart from those held REQs, call `record_crew_stop` as in `<escalation>` with `state` = `complete`, then print `## Crew Backlog Complete` followed by a short summary (REQs done, REQs held for baseline approval) and stop.

`next_ready_req` returning `ok: false` escalates with the errors verbatim.
</backlog_run>

<escalation>
## Escalation: every stop for a person

Whenever the orchestrator stops for a person (REQ review needed, operator triage on BLOCKED, an escalated blocker, STALE baseline from the scout, resolver or validator `ok: false`, nothing ready in a backlog), it first calls `mcp__kitt__record_crew_stop` with `directory` = the absolute path of the directory the session was launched in (the workspace root in workspace mode), `state` = `blocked` when the stop is a BLOCKED audit under `blocker_triage: operator` and `escalated` for every other stop, the REQ ID (empty for the backlog), and the one-line reason. Then it prints

```
## Crew Escalation: <REQ-ID or backlog> — <one-line reason>
```

and stops. The printed line is for the operator to read. `scripts/autorun.sh` reads the record instead, `.kitt/crew-stop.json` in the launch directory, and exits on its state: `blocked` 3, `escalated` 4, `complete` (recorded by a finished backlog run) 5. autorun never reads the printed lines, so never skip the call; if `record_crew_stop` returns `ok: false`, print its errors under the escalation line.

autorun never deletes the record, and exits on it before every later session until it is gone. When the operator answers the escalation and the crew resumes work, call `mcp__kitt__clear_crew_stop` with the same `directory` before the next dispatch, so the operator's next autorun run goes ahead. If it returns `ok: false`, show its errors: autorun keeps stopping until the record is deleted.
</escalation>

<frontend_handoff_sequence>
## Frontend handoff: backend crew finished, frontend crew consumes

The frontend run is its own crew run with its own `kitt.yml`; the two runs share exactly two artifacts: the handoff contract (the frontend's `legacy-migration.handoff_contract` points at the backend's contract by absolute path) and the pinned API contract (frontend `generator_version` must match backend `spec_version`). When backend and frontend are both members of one workspace, the frontend's `handoff_contract` path is derivable, `<workspace_root>/<backend.path>/<the backend's legacy-migration.handoff_contract, default frontend-handoff-contract.md>`; offer that absolute path when the frontend `kitt.yml` lacks the field. The two runs remain two runs, each with its own home member.

Run the standard sequence against the frontend project with two differences: the scout additionally resolves every contract entry's contract reference against the API contract (unresolvable references are BLOCKER-class) and maps entries to consuming frontend REQs; and the auditor's handoff rule inverts, verifying the frontend CONSUMES every contract entry (operation, status or result, UI action, contract reference) with unconsumed, non-deferred entries as BLOCKERs, plus generator/spec version lockstep. The coder imports from the generated client and never hand-edits generated files (generator output problems are fixed via custom templates per the coder spec).
</frontend_handoff_sequence>

<verification_checklist>
## Before declaring a crew run complete

- Exactly one REQ went through all four roles, and the tracking document matches reality (status, `coverage_status`, `spec_version`, no stale Gap Analysis row).
- Before the first dispatch, the REQ review gate was answered by the operator or the REQ's approval stamp was current, and the outcome is recorded on the REQ's Requirements Baseline row.
- Local source: the REQ file's `status` is `done`.
- The coverage gate passed before the auditor ran, and the full suite passed, not just the new tests.
- The audit report file exists for this run and the verdict is UNBLOCKED. Declaring a BLOCKED run complete is declaring a broken crew complete.
- API-surface REQs: the handoff contract has a current entry with a resolvable contract reference, and `generator_version` / `spec_version` are in lockstep. `api_contract.kind: none`: the audit report names every contract check as not applicable.
- Workspace mode: `git status` is clean in every member outside `write_allowed`, and every artifact landed in the home member, not at the workspace root.
- Every agent dispatch in the run carried a `model` argument taken from `resolve_crew_models` (Step 0 for the scout and designer; the post-contract call for everything after), and the REQ's tracking row names the resolved complexity and its source. A run whose agents fell back to their file defaults skipped a step.
</verification_checklist>

<reference_index>
## References

- Config: schema `kitt-yml-schema.md` and worked example `kitt.example.yml`, both via `mcp__kitt__get_pack_template` (`pack="crew"`); the workspace-mode rule is under "Path conventions" in the schema
- Agents: dispatched by name — `crew-scout`, `crew-designer` (conditional), `crew-coder`, `crew-tester`, `crew-auditor`, `crew-evaluator` (definitions ship with this plugin); the `model` for each dispatch comes from `mcp__kitt__resolve_crew_models`, configured under `crew:` in `kitt.yml`
- Requirement tools: `mcp__kitt__check_req_approval`, `mcp__kitt__set_req_status`, `mcp__kitt__next_ready_req`; gate settings under `crew.gates` in `kitt.yml`
- Stop-record tools: `mcp__kitt__record_crew_stop`, `mcp__kitt__clear_crew_stop`
- Templates: enumerate via `mcp__kitt__list_pack_templates` (`pack="crew"`); fetch via `mcp__kitt__get_pack_template`
- Scripts and hooks: `scripts/autorun.sh` in this plugin's root; prompt-log hook registration: {{role:prompt-log-registration}}; git-branch-guard hook registration: {{role:git-guard-registration}}; approval-guard hook registration: {{role:approval-guard-registration}}
- Pack overview: the crew pack README (repo checkout only; not shipped in the plugin)
</reference_index>

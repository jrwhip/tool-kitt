# `kitt.yml` schema

> **Status:** ported 2026-08-21 into the kitt clean-room repo from the original toolset; field semantics unchanged.

## Purpose

`kitt.yml` is the per-project configuration file that KITT packs read at the start of every agent invocation. It lives at the project root. It carries:

- Project-level facts every KITT workflow pack needs (slug, source roots, build file, base package).
- Cross-pack concerns (spec file paths, API contract kind, location, and pinned generator version, requirements source).
- Pack-specific sections that only the relevant pack reads.

Putting all of these in one file at project root means a project can be served by multiple KITT packs (legacy-migration, java, angular, future workflow packs) without accumulating `.legacy-migration.yml`, `.java.yml`, `.angular.yml`, etc. side by side. Each pack reads the shared sections it needs plus its own pack-specific section.

## File location

- Default: `kitt.yml` at the project root (the directory where the operator opens their Claude Code session).
- Override: callers may pass an absolute path to a config file in a side directory. Useful when a project's root is not the operator's working directory.

## Behavior when absent

If `kitt.yml` is missing at the resolved path, the tool stops and reports an error pointing the operator at `/kitt-create-yml`. It does not fall back to interactive prompts or per-call parameter passing. Operator must produce a config file before dependent tools run.

## Top-level structure

```yaml
project:        # required, pack-agnostic
specs:          # required, pack-agnostic
api_contract:   # required by the crew pack: the project's API contract (OpenAPI, GraphQL, or none)
crew:           # optional, crew pack: per-role models, complexity escalation, operator gates
requirements:   # optional, pack-agnostic; defaults to source: local when absent
learnings:      # optional, pack-agnostic; semantic-search (CRAG) configuration
legacy-migration:   # required only when the legacy-migration pack is in use
# future packs add their own sections without disturbing existing ones
```

A file declares exactly one of `project` or `workspace`. A `project` file (everything above) configures one codebase. A `workspace` file configures a container directory whose children are each their own project; it carries the `workspace` section, optionally `learnings`, and nothing else. Readers tell the two kinds apart by content, never by location; a file with both blocks is invalid.

**Monorepo vs workspace.** A monorepo is one git repository with several apps under `apps/`; each app gets its own `project` `kitt.yml` and the repo root gets none. A workspace is a parent directory of sibling repositories (`backend/`, `frontend/`, `tests/`, each with its own `.git`); each member keeps its own `project` `kitt.yml` and the parent gets a `workspace` `kitt.yml` so a session launched there knows every member.

## Section: `workspace`

Pack-agnostic. Present only in a workspace root's `kitt.yml`; mutually exclusive with `project`. Read by `stack_detect.py` (`project_type: "workspace"`, member list, undeclared and missing children), by `get_workspace_info` (`kitt_yml_kind`, `workspace_config`), and by the learnings read path (a search from the root reads the root corpus plus every member's).

| Field | Required | Type | Notes |
|---|---|---|---|
| `slug` | yes | string | Kebab-case identifier for the workspace as a whole. |
| `name` | optional | string | Human-readable workspace name. |
| `projects` | yes | list | Non-empty. One entry per member, in display order. |
| `projects[].path` | yes | string | Member directory relative to this `kitt.yml`. No `..`, not `.`, not absolute; nested paths such as `apps/api` are fine. Declared more than once: invalid. |
| `projects[].slug` | optional | string | Member identifier; defaults to the kebab-case basename of `path`. REQ files name their home member by this slug. |
| `projects[].role` | optional | `backend` \| `frontend` \| `tests` \| `other` | Default `other`. Hints at how members relate (the backend owns the API contract, the frontend consumes it, tests exercise both). Any other value is invalid. |

Sections that only mean something in a project file (`specs`, `api_contract`, `openapi`, `legacy-migration`, `requirements`) are ignored with a warning beside `workspace`. `learnings` is honored and governs the root corpus. Spec stubs, tracking-doc stubs, and handoff-contract stubs are per-member and refuse to land at a workspace root.


## Section: `project`

Pack-agnostic. Identifies the project and its top-level directory layout. Read by `stack_detect.py`'s `_summarize_kitt_yml` and by the `propose_kitt_yml` generator.

| Field | Required | Type | Notes |
|---|---|---|---|
| `slug` | yes | string | Kebab-case identifier. Used in agent names, file paths, audit reports. Example: `demo-api`. |
| `name` | yes | string | Human-readable project name. Used in audit-report titles and agent introductions. |
| `target_source_root` | yes | string | Path relative to project root. Where production code lives. Example: `src/main/java/com/example/app`. |
| `test_root` | yes | string | Path relative to project root. Where tests live. Example: `src/test/java`. |
| `build_file` | yes | string | Path relative to project root. The primary build config. Example: `pom.xml`, `package.json`, `project.json`. |
| `base_package` | optional | string | Language-dependent. Example: `com.example.app` for Java. Blank or omitted for stacks where the concept does not apply. |

## Section: `specs`

Pack-agnostic. The authoritative documents the agents read on every invocation. Read by `stack_detect.py`'s `_summarize_kitt_yml`.

| Field | Required | Type | Notes |
|---|---|---|---|
| `coder_spec` | yes | string | Path relative to project root. Coding standards document. |
| `tester_spec` | yes | string | Path relative to project root. Testing standards document. |
| `audit_report` | yes | string | Path relative to project root. Where the auditor writes the audit report. |
| `design_spec` | optional | string | Path relative to project root. The project's visual/design spec document. **Presence of this field is what dispatches the `crew-designer` role**; omit it and no crew run pays any appearance cost. Maintained by the designer, approved by the operator. |
| `visual_check` | optional | string | The command that runs the visual-regression suite (e.g. `npx playwright test --grep @visual`). Required when `design_spec` is set; the auditor runs it at the gate and a failing comparison is a BLOCKER. Baselines are committed to the repo and only ever approved by the operator. |
| `spec_writes` | optional | boolean | Default **`false`**. Governs whether crew agents may amend the spec sections they own (coder: pattern rules; tester: coverage shapes; auditor: audit rules). `false`: agents *propose* rules in their reports and the operator decides what lands. `true`: the owning agent amends its spec directly as patterns emerge. Read by the crew orchestrator at run start and passed to every crew agent; not parsed by `stack_detect.py`. Certain invariant sections are never amendable regardless of this flag (see the coder-spec template). |

## Section: `api_contract`

The project's declaration of its API contract: the machine-readable contract crew agents cite instead of hand-copying shapes, or the statement that the project has none. Required by the crew pack: a project file without this section cannot run the crew. Read by `stack_detect.py`'s `_summarize_kitt_yml`.

| Field | Required | Type | Notes |
|---|---|---|---|
| `kind` | no | `openapi` \| `graphql` \| `none` | Default `openapi`. `openapi` and `graphql` decide how agents address contract items: JSON Pointer into the OpenAPI document, or operation / type name in the GraphQL schema. `none` declares that the project exposes and consumes no machine-readable API (a static site, for instance). |
| `spec_url` | `openapi`, `graphql`: yes. `none`: absent | string | URL or path to the contract. OpenAPI: `/v3/api-docs`, `https://api.example.com/v3/api-docs`, `specs/openapi.json`. GraphQL: the schema source, e.g. `amplify/data/resource.ts` (Amplify Gen 2) or `schema.graphql`. |
| `pinned_generator_version` | `openapi`, `graphql`: yes. `none`: absent | string | Format: `<tool> <semver>`. The tool that produces (backend) or consumes (frontend) the contract; used by the auditor for lockstep verification. OpenAPI: `openapi-generator-cli 7.21.0`, `springdoc-openapi 2.7.0`. GraphQL: `aws-amplify 6.20.0`, `graphql-codegen 5.0.0`. |

**`kind: none`.** The section holds that one field. With no contract there is nothing for the crew to reach, cite, or pin: the contract precondition, the coder's contract and pin checks, the auditor's live-contract fetch and lockstep verification, and the handoff-contract gate condition are not applicable, and the audit report records each as not applicable. For `openapi` and `graphql` every one of those checks applies, and an unreachable contract stops the run. The declaration holds only while the project has no API: a requirement that would introduce one (a form posting to a new endpoint the project owns, for instance) is flagged by the scout and stops the run until the operator rescopes it or moves the project to `openapi` or `graphql`.

**Legacy alias.** Before GraphQL projects existed this section was named `openapi:` (same fields, no `kind`). The parser still reads `openapi:` as `api_contract` with `kind: openapi` and flags it (`legacy_section: openapi` in the summary); `api_contract` wins when both are present. New files use `api_contract`.

## Section: `crew`

Crew pack. Optional. Decides which model each crew role runs on, per requirement, without editing the agent files, and which operator gates a crew run holds. Read by the `resolve_crew_models` MCP tool, which the crew orchestrator calls before dispatching agents; the same result carries the gate settings. Absent section: every role runs on the model its agent file names (scout `haiku`; coder, tester, auditor, evaluator, designer `sonnet`), nothing escalates by file count unless the default threshold below is reached, and both gates hold their attended defaults.

| Field | Required | Type | Notes |
|---|---|---|---|
| `models.<role>` | optional | string | One line per role you want to change: `scout`, `designer`, `coder`, `tester`, `auditor`, `evaluator`. Values on the ladder `haiku`, `sonnet`, `opus` can escalate. Any other string (a pinned model id) is passed to the agent as given and never escalated. `inherit` is refused: every role names its own model, so a top-tier orchestrator never fans out to every role. |
| `escalation.roles` | optional | list of roles | The roles that move with complexity. Default `[coder, auditor]`. The scout is never in the default list; add it only on purpose. |
| `escalation.high_at_files` | optional | integer or null | Default `6`. When the validated scout contract's `files_touched` has at least this many entries and nothing else states the complexity, the requirement is `high`. `null` turns the count off. |
| `escalation.low_at_files` | optional | integer or null | Default `null` (off). When the contract names at most this many files and nothing else states the complexity, the requirement is `low`. Must be less than `high_at_files`. |
| `gates.req_review` | optional | `per_run` \| `pre_approved` | Default `per_run`. How the operator reviews each REQ before an agent works from it. |
| `gates.blocker_triage` | optional | `operator` \| `orchestrator` | Default `operator`. Who assigns each BLOCKER of a BLOCKED audit to the agent that fixes it. |

**How complexity is decided.** In order: an explicit level the operator gives the orchestrator; `complexity: low \| medium \| high` in the requirement file's frontmatter; the scout contract's file count against the thresholds; otherwise `medium`. `high` moves each role in `escalation.roles` up one tier on the ladder, capped at `opus`. `low` moves them down one tier, floored at `haiku`. `medium` leaves every role on its default. Roles outside the list never move.

The orchestrator calls the resolver twice per run: once before the scout, with the requirement file, so the scout's own model is known; and once after the contract validates, with the contract path, so the coder, tester, and auditor get the final answer. The tool is deterministic and read-only. A malformed section is an error that stops the run; it never falls back silently.

**Operator gates.** Both are set here, per project, and never in session, so the choice is committed and reviewable. With the defaults every crew run is attended at both points. Only the operator records a REQ approval, in a terminal window outside the agent session with `approve-reqs.sh`, which the `kitt-core` plugin ships (it runs `kitt approve-reqs`); the crew reads approvals and never writes one. The stamp records the operator's approval; it is not a security boundary against a process that can edit the files.

- `req_review: per_run`: the operator approves each REQ when its crew run starts, and the run proceeds; nothing is written to the REQ. The orchestrator may offer the `approve-reqs.sh` line so the operator can stamp the approval for later `pre_approved` runs.
- `req_review: pre_approved`: the operator reads and approves a batch of REQs in advance, and `approve-reqs.sh` writes `approved: sha256:<hex>` into each REQ's frontmatter. The hash covers every line of the file as written, with only the values of `status` and `approved` ignored and a `status:` or `approved:` line that holds nothing but its value left out, so a `status:` change, the first `status:` line included, keeps the approval and any other edit, a frontmatter comment (one on the `status:` line too) or a reordered key included, voids it. For each file the script prints the REQ and its current hash on the controlling terminal and asks `Approve <id>? [y/N]` there, stamping the printed text only on `y`; given `<path>@<hash>`, it refuses without asking a file that no longer hashes to that value, the one `check_req_approval` returned when the operator was shown it. With no terminal to ask on it refuses every file, and neither a model's shell tool, as it ordinarily runs, nor a command typed with `!` in a Claude Code session has one. The stamp records the operator's approval; the terminal confirmation and the optional approval-guard hook (`/kitt-configure-approval-guard`) block a model's ordinary routes to writing one, and neither makes a forged stamp impossible for a model that deliberately works around them. A run proceeds on a REQ whose stamp is current; a stale or missing stamp runs the normal review gate. With `requirements.source: jira` there is no frontmatter to stamp, so the review gate runs per REQ whatever this field says.
- `blocker_triage: operator`: a BLOCKED audit stops for the operator to assign each blocker.
- `blocker_triage: orchestrator`: the orchestrator routes each BLOCKER by the `owner:` tag the auditor gives it (`coder`, `tester`, `scout`, `spec`, `operator`). A BLOCKER tagged `operator`, one with no tag, a `spec` finding while `spec_writes` is off, and a finding that survives two fix cycles all go to the operator.

No setting here turns off designer baseline approval or the audit. A gate key or value outside the lists above is an error that stops the run; the gate keeps its attended default, so a typo never opens one.

## Section: `requirements`

Pack-agnostic. Tells the orchestrator where the active REQ body comes from at crew dispatch. Absent section defaults to `source: local` with `local.path: requirements`, so existing projects predating this field keep working unchanged. A `requirements` section, or a `requirements.local`, that is present but not a mapping is an error. Read by `stack_detect.py`'s `_summarize_kitt_yml`; generated (with the same default) by `propose_kitt_yml`.

| Field | Required | Type | Notes |
|---|---|---|---|
| `source` | optional | string | `local` or `jira`. Defaults to `local` when the whole `requirements` section, or this field, is absent. |
| `local.path` | optional | string | Directory of REQ files, relative to this `kitt.yml`. Every `.md` file (any case) directly in it is a REQ named `<id>.md` with a lowercase `.md`, except `README.md` (any case) and files whose name starts with `_` (templates, notes), which a backlog run ignores. A backlog run reports any other file that does not validate as a REQ as invalid and never runs it. Defaults to `requirements` when `source: local` and the field is omitted or empty; a non-string value is an error. Read only when `source: local`. |
| `jira.project_key` | optional | string | Optional sanity check against the configured Jira project. Read only when `source: jira`. |
| `jira.cloud_id` | not read | string | If present under `jira`, it is silently ignored. The Atlassian site is resolved at runtime via the Atlassian MCP's `getAccessibleAtlassianResources` call, not stored here; it is machine-level state, not project-level. **(not read by current tooling)** |

## Section: `learnings`

Pack-agnostic, optional. Configures the semantic half of the LEARNINGS retrieval path (`learnings_search`). Read by the MCP server's embedding-provider resolution (`src/kitt/tools/_embedding_providers.py`) from the `kitt.yml` in the workspace root that owns the `LEARNINGS.md` corpus. Absent section means the default: `embeddings.provider: local`.

| Field | Required | Type | Notes |
|---|---|---|---|
| `embeddings.provider` | optional | string | Which engine produces entry/query embeddings for semantic search. One of `local` (default; the bundled fastembed + BAAI/bge-small-en-v1.5 model, ~130MB downloaded lazily to `~/.cache/fastembed/` on first use), `bedrock` (Amazon Titan Text Embeddings V2 via AWS Bedrock; requires `pip install 'kitt[bedrock]'` plus AWS credentials and a region — without them, search degrades to the deterministic prefilter, no crash, no AWS call), or `none` (opt-out: semantic search off, the deterministic prefilter is the whole retrieval path). The env var `KITT_EMBEDDING_PROVIDER` overrides this field on any machine where it is set. Switching providers transparently rebuilds the `.npz` sidecars from the markdown corpus on next search. An unrecognized value is logged and treated as unset. |

## Section: `legacy-migration`

Read only by the `legacy-migration` pack namespace. Other packs ignore this section except for a presence check (`stack_detect.py` sets `has_legacy_migration_block: true` when the key exists, without inspecting its contents).

The legacy-migration pack itself (its scout, its `extract_legacy_context.py` pre-flight, its schema-extractor scripts) is not part of this repo. Of the fields below, only `tracking_doc` and `handoff_contract` are actively read by surviving tooling in this repo, via `write_tracking_doc_stub` and `write_handoff_contract_stub` in `src/kitt/tools/stub_writers.py` (each falls back to a default filename when the field is absent). The remaining fields are documented here because the `legacy-migration` section is still read as a yml namespace by surviving tools and a project may carry them for a pack run elsewhere; nothing in this repo currently parses them beyond the presence check above.

| Field | Required | Type | Notes |
|---|---|---|---|
| `legacy_source_root` | yes | string | Absolute path. Points at the legacy backend codebase the scout reads. Example: `/path/to/legacy/api/repo`. **(not read by current tooling)** |
| `legacy_ui_source_root` | optional | string | Absolute path. Points at the legacy frontend codebase. Set when the project has both a legacy backend and a legacy frontend, and the scout's `extract_legacy_context.py` pre-flight should also produce a `ui_api_map.md` summary. Example: `/path/to/legacy/ui/repo`. **(not read by current tooling)** |
| `extracted_requirements` | yes | string | Path relative to project root. Where REQ blocks and the Migration Context section live. Example: `LEGACY_REQUIREMENTS.md`. **(not read by current tooling)** |
| `tracking_doc` | yes | string | Path relative to project root. Implementation-tracking document. Example: `CURRENT_REQUIREMENTS.md`. Read by `write_tracking_doc_stub`; falls back to `implementation-tracking.md` when absent. |
| `legacy_analysis_root` | optional | string | Path relative to project root. Directory where the `extract_legacy_context.py` pre-flight writes its summary files (`endpoint_inventory.md`, `model_catalog.md`, `dao_signatures.md`, `ui_api_map.md`). Default: `legacy-analysis/`. Override only when the project's docs layout requires it. **(not read by current tooling)** |
| `schema_path` | optional | string | Path relative to project root. Legacy schema reference (DDL, ORM mappings). Set only when migrating from a legacy backend with a schema. **(not read by current tooling)** |
| `schema_env_prefix` | optional | string | Project-specific prefix for the schema-extractor scripts' database env vars. Scripts read `${PREFIX}_ORA_DB_PROXY` and `${PREFIX}_ORA_DB_PASSWORD` (Oracle) or `${PREFIX}_PG_DB_USER` and `${PREFIX}_PG_DB_PASSWORD` (PostgreSQL). Example: `DEMO`. Required only if the operator runs the schema extractor scripts directly; not read by the crew agents. **(not read by current tooling)** |
| `handoff_contract` | optional | string | Path relative to project root. Frontend handoff contract. Set only when this project has a frontend track in scope. Read by `write_handoff_contract_stub`; falls back to `frontend-handoff-contract.md` when absent. |
| `parity` | optional | mapping | Parity-harness config, present only when the project runs the parity harness. The pack runbook resolves each field into the `PARITY_*` env var the harness reads. **(not read by current tooling)** |

### `legacy-migration.parity` fields

Each maps 1:1 onto a harness env var:

| Field | Env var | Notes |
|---|---|---|
| `legacy_url` | `PARITY_LEGACY_URL` | Base URL of the legacy app. |
| `angular_url` | `PARITY_ANGULAR_URL` | The modern app under test. The name says "angular" (the reference stack); it is just the modern side. |
| `auth_adapter` | `PARITY_AUTH_ADAPTER` | A shipped reference adapter (`client-openam-oidc` \| `noop`) or your own module. |
| `catalog` | `PARITY_CATALOG` | Route catalog JSON, relative to project root. |
| `legacy_storage` | `PARITY_LEGACY_STORAGE` | Storage-state file for the legacy side. |
| `angular_storage` | `PARITY_ANGULAR_STORAGE` | Storage-state file for the modern side. |
| `test_user_id` | `PARITY_TEST_USER_ID` | Required for parameterized routes; a real id in YOUR data, no default. |
| `test_prog_type` | `PARITY_TEST_PROG_TYPE` | Same. |
| `api_scope_regex` | `PARITY_API_SCOPE_REGEX` | Optional scope of the API surface. |

## Path conventions

- **`<target_dir>`**, wherever it appears in pack documentation (crew agents, orchestrator skill, contracts), means **the directory containing the project's `kitt.yml`** — the project root by default, or the override directory when the operator passes an explicit config path. It is a documentation term resolved from the `kitt.yml` location, not a `kitt.yml` field. Example: the scout contract lands at `<target_dir>/crew-contracts/<REQ-ID>/scout.md`.
- **Workspace mode.** If the directory the operator launched from (or named as the target) holds a `kitt.yml` whose top-level key is `workspace` and which has no `project` key, the session is in workspace mode. **`<workspace_root>`** is that directory. For a member listed in `workspace.projects`, `<target_dir>` is `<workspace_root>/<projects[i].path>`, and that member's `kitt.yml`, specs, `LEARNINGS.md`, `requirements/`, and `crew-contracts/` live there, exactly as they would if the operator had launched inside the member. A session launched inside a member is never in workspace mode, even when a parent directory holds a workspace file. Crew artifacts (scout contract, tracking document, audit report, appended lessons) always land in the REQ's home member, never at the root; a member's history reads the same whichever directory the run started from.
- `workspace.projects[].path` is relative to the workspace root's `kitt.yml`.
- All paths in shared sections (`project`, `specs`) are **relative to project root** unless the field documentation explicitly says otherwise.
- `api_contract.spec_url` accepts a URL OR a relative path; agents detect the form.
- `requirements.local.path` is relative to this `kitt.yml`.
- `legacy-migration.legacy_source_root` and `legacy-migration.legacy_ui_source_root` are **absolute**. The legacy source typically lives outside the project repo (a sibling directory or a separate clone).
- `legacy-migration.extracted_requirements`, `tracking_doc`, `legacy_analysis_root`, `schema_path`, and `handoff_contract` are **relative to project root**.
- `legacy-migration.schema_env_prefix` is a string identifier, not a path. It is appended to canonical env-var suffixes the schema-extractor scripts expect.

## Future packs

A new KITT workflow pack adds its own section to `kitt.yml`. It reads the shared sections (`project`, `specs`, `api_contract` if applicable, `requirements`) plus its own section. It does not modify or read other packs' sections. Adding a new section does not break existing packs.

If a new pack needs a field that already exists in a shared section, it reads from there. If it needs a new shared concern (e.g., a `lint` section that multiple packs would benefit from), the schema gets a new top-level section and this doc updates.

## Example: backend project (`demo-api-poc`)

See `kitt.example.yml` (this directory).

## Example: frontend project (`apps/demo-admin`)

Same example file covers both shapes. Backend uses the `legacy-migration.schema_path` and `legacy-migration.schema_env_prefix` fields; frontend omits them and sets `handoff_contract` to the same path the backend's audit emits.

## Example: workspace root (`myproduct/`)

Example C in `kitt.example.yml`: a `workspace` file at the parent of `backend/`, `frontend/`, and `tests/`. `/kitt-create-yml` proposes it when the target is `.` at a container of sibling projects; `/kitt-init-project` writes it along with the root `AGENTS.md` and `LEARNINGS.md`, then offers each member its own init.

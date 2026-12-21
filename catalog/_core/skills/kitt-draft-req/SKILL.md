---
name: kitt-draft-req
description: "Write executable requirement documents from decided scope, stored as REQ files, Jira issues, or GitHub issues. Use when drafting a new requirement, writing acceptance criteria for a decided feature, adding a REQ to an existing backlog, or choosing where requirements live."
---

<purpose>
Turns decided scope into requirement documents an agent crew can execute and an auditor can verify. Used by kitt-wargame's formalize phase, or standalone to add one REQ to an existing backlog. Scoping decisions are the operator's and arrive already made; this skill owns the format, the quality bar, and where the documents live.
</purpose>

<storage>
Ask once per project, before drafting anything, and record the answer in the tracking document and `kitt.yml`:

| Store | Crew support | Tradeoff |
|---|---|---|
| REQ files in `requirements/` (default) | Native (`requirements.source: local`) | Git-versioned, zero integration, invisible to non-repo stakeholders |
| Jira | Native (`requirements.source: jira`, Atlassian MCP) | Team visibility and workflow; heavy MCP context cost, so defer tool loading |
| GitHub issues | NOT yet a crew source | `gh` CLI is nearly free, but the crew cannot resolve REQs from issues today: pair with exported files, or extend the crew's req_resolution first |

A hybrid is normal: files as the drafting store, published to Jira or GitHub after sign-off (one issue per REQ, body verbatim, key/number recorded back into the file frontmatter as `jira:` or `github:`).

In workspace mode (the session's directory holds a `workspace` `kitt.yml`), ask once per member, not once per workspace: each member has its own `requirements:` source, and a REQ is stored with its home member.
</storage>

<format>
```markdown
---
id: REQ-<KEY>-<n>
title: <short imperative title>
priority: <1..n, unique>
depends_on: [<REQ ids, or empty>]
status: pending                 # pending | in_progress | done | cancelled
complexity: medium              # optional: low | medium | high; moves the crew's escalation roles down or up one model tier
project: <member slug>          # workspace mode only: the one member this REQ writes to
also_writes: []                 # workspace mode only, rare: extra member slugs this REQ may write
---

## Requirement
<2-6 sentences: what, for whom, and the boundary of what this REQ does NOT cover.>

## Acceptance criteria
1. <numbered, mechanically checkable>
```

In Jira or GitHub, the body is identical; frontmatter maps to issue fields (priority, links for depends_on), and the issue key or number is the id.

**Status and approval.** A new REQ is `status: pending`. The crew orchestrator records later states through the `set_req_status` tool: `in_progress` when the REQ passes REQ review at the start of its crew run, `done` when the REQ's audit returns UNBLOCKED, `cancelled` when the operator cancels it at REQ review. A cancelled REQ stays on disk and satisfies no `depends_on`. The file is named `<id>.md` with a lowercase `.md`, the name the crew resolves it by, and `status` holds one of the four values exactly as written above. Every `.md` file (any case) in the requirements directory is read as a REQ except `README.md` and files whose name starts with `_`, so a template or a notes file is named `_<name>.md` (`_TEMPLATE.md`). A backlog run reports any other file that breaks a rule here, or whose frontmatter is not opened and closed by `---` lines or does not parse as YAML (quote a title that contains `: `), as invalid and never runs it. The operator's approval is an `approved: sha256:<hex>` line that the operator's `approve-reqs.sh` writes into the frontmatter (see `<approval>`); nobody writes it by hand. Its hash covers every line of the file as written, with only the values of `status` and `approved` ignored and a `status` or `approved` line that holds nothing but its value left out, so a status change, the first `status` line included, keeps the approval and any other edit voids it, a comment (one on the `status` line too) or a reordered frontmatter key included.

**Complexity.** Optional. The operator sets it when they already know a REQ is a one-line change (`low`) or a cross-cutting one (`high`); leave it out otherwise and the crew reads the scout contract's file count instead. It is a cost dial, not a priority: it decides which model tier the crew's escalation roles run on (`kitt-yml-schema.md`, "Section: `crew`"). Never set it from the code; set it from the ask.

**Workspace mode fields.** `project:` and `also_writes:` name members by `workspace.projects[].slug` from the workspace root's `kitt.yml` (schema: `kitt-yml-schema.md`, "Section: `workspace`" and the workspace-mode rule under "Path conventions"). They matter only when the REQ is drafted or run from a workspace root; a single-project session ignores them. The REQ file lives in the home member's `requirements/` directory, so a session launched inside that member sees it unchanged. Default is one writer. Populate `also_writes` only when the operator has decided the REQ genuinely must land in two members at once; the usual answer to "this needs the backend and the frontend" is two REQs, one per member, joined by `depends_on`. In Jira, the two fields are the labels `kitt-project:<slug>` and `kitt-also-writes:<slug>`; when they are absent the orchestrator asks which member before dispatching.
</format>

<quality_bar>
- Every criterion is mechanically checkable: an auditor verifies it against code, tests, or a live endpoint without judgment calls. Exact status codes, concrete inputs and outputs, named boundaries.
- If two honest reviewers could disagree about whether a criterion is met, rewrite it.
- Boundaries get their own criteria: the exact min, the exact max, one past the max.
- **One concern per REQ.** A REQ that needs "and" between two user-visible behaviors is two REQs.
- **A REQ is one user-meaningful capability — count REQs by capability, not by crew run-sizing.** Do not pre-fragment a capability so each shard fits one crew run; that inflates the count and scatters intent (seventeen REQs where nine capabilities suffice is a spec defect). When a capability is bigger than one run, the operator stages it at execution time with `depends_on`, and every stage names the capability it serves.
- Every REQ ends with the standing criteria: full test suite green including pre-existing tests, and the change visible in the API contract (OpenAPI document or GraphQL schema) when it touches the API surface.
- **Never echo the implementation.** A requirement states the intent the code is measured against; a criterion derived by reading the code — naming a source file, restating what a function already does — is malformed, because it certifies whatever exists. No implementation design: no file names, no schema sketches, no library choices, except constraints the operator explicitly decided.
- **A replatform rewrites the REQs it obsoletes, in the same change.** Frontmatter, `status:`, and `depends_on` must stay true to the new platform; orphaned upstream REQs still reading `pending` are a tracking lie the next session trips over.
</quality_bar>

<approval>
After the REQ set is written, when the project's `kitt.yml` has `crew.gates.req_review: pre_approved` (or the operator asks to approve the set now), take the operator through each REQ in turn: call `check_req_approval` on the file and hold its `hash`, then show the file verbatim, frontmatter and body.

The stamp records the operator's approval, confirmed on their terminal. The terminal confirmation, and the approval-guard hook where the project registers it, block a model's ordinary routes to writing one; neither makes a forged stamp impossible for a model that deliberately works around them, which is why the rule below is yours to keep. Give the operator the exact line to paste into a terminal window outside this session, one `<absolute path>@<held hash>` argument per REQ they have read:

{{harness:claude}}
```
s=$(find ~/.claude/plugins/cache/ -maxdepth 5 -path '*/kitt-core/*/scripts/approve-reqs.sh' 2>/dev/null | awk -F/ '{print $(NF-2) "\t" $0}' | sort -V | tail -1 | cut -f2); [ -n "$s" ] || { echo "kitt-core approve-reqs.sh not found; is kitt-core installed?"; false; } && "$s" /path/to/requirements/REQ-AUTH-1.md@sha256:<hash> /path/to/requirements/REQ-AUTH-2.md@sha256:<hash>
```
{{/harness}}
{{harness:copilot}}
```
KITT_CORE="${COPILOT_HOME:-$HOME/.copilot}/installed-plugins/kitt-marketplace/kitt-core"; "$KITT_CORE/scripts/approve-reqs.sh" /path/to/requirements/REQ-AUTH-1.md@sha256:<hash> /path/to/requirements/REQ-AUTH-2.md@sha256:<hash>
```

If that directory does not exist (a direct install), find the plugin's scripts directory with `find "${COPILOT_HOME:-$HOME/.copilot}/installed-plugins" -type d -path '*kitt-core/scripts'` and build the line with `<that directory>/approve-reqs.sh` instead.
{{/harness}}

The line cannot run inside this session: neither your shell tool nor a command the operator types with `!` has a terminal, and with no terminal to ask on the script refuses every file. In the terminal window it prints each REQ and its current hash and asks `Approve <id>? [y/N]` there, stamping only on `y`; a file that no longer hashes to the value in its argument changed since it was shown and is refused without asking. After the operator runs it, call `check_req_approval` on each file again and report which are `approved`; one that is not was not stamped, so show it again and give a fresh line.

Never run the script yourself and never write `approved:` into a file. Silence is not approval, and neither is approving a summary: a REQ the operator has not seen in full gets no line, and one the operator has not stamped is reviewed by the crew when its run starts. Approval applies to local REQ files only; a Jira issue has no frontmatter to stamp, so its review happens per run.
</approval>

<standalone_use>
When adding a REQ outside a wargame session: read the existing baseline first, take the next id, check dependencies against existing REQs, draft, add the row to the Requirements Baseline table, and present for operator review before any publish step. The approval step above applies to the new REQ the same way.
</standalone_use>

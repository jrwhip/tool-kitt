# KITT

KITT is an agent harness for Claude Code: a stdio MCP server plus a
catalog of skills, agents, and commands, shipped as one Claude Code
plugin per pack. The MCP server ships the deterministic things a model
cannot do for itself (a learnings corpus with retrieval and a curation
gate, the four-role crew's contract and spec-scaffolding substrate,
routing evals, skill and dependency scanning, handoffs). The catalog ships the orchestration contracts and local
opinions that go with them.

The design rule is deltas, not curricula: an artifact earns its place
only if it is post-cutoff knowledge, a genuine local opinion, a
deterministic tool, or an orchestration contract. Anything that
re-teaches the model what it already knows is cut.

## A software factory

KITT includes a software factory: a line that takes an idea to audited,
tested code with the operator at the gates rather than at the keyboard.

1. `/kitt-wargame` turns an idea into a set of requirement (REQ) files,
   and `/kitt-draft-req` adds one to an existing backlog.
2. `/kitt-run-crew` builds one REQ with four agents in turn. The scout
   maps the codebase, the coder writes the production code, the tester
   writes the tests, and the auditor checks the work against the
   project's specs and returns BLOCKED or UNBLOCKED.
3. Pointed at the backlog, the crew takes the next ready REQ (pending,
   dependencies done, lowest `priority` value first), marks it done when the
   audit passes, and moves on to the next.
4. `scripts/autorun.sh` in `kitt-crew` keeps the run going across
   sessions and rate-limit windows, so a backlog can run overnight.

Two operator gates hold the line, and `crew.gates` in `kitt.yml` sets
each one. By default the operator reviews every REQ before the crew
works from it and assigns each BLOCKER of a failed audit. With
`req_review: pre_approved` the operator approves REQs ahead of time,
from a terminal window outside the session
(`kitt-core`'s `scripts/approve-reqs.sh`), and the crew works only from
REQs whose approval still matches their text. With
`blocker_triage: orchestrator` the crew routes each BLOCKER to the agent
that owns it and calls the operator only when a finding survives two
fix cycles. Whatever the settings, the run stops and records why when
it needs a person, and autorun exits on that record.

## Install

This repository is a Claude Code plugin marketplace. Add it once, then
install the packs you want. Install `kitt-core` first: it carries the
MCP server that every other pack's skills call.

```
/plugin marketplace add jrwhip/tool-kitt
/plugin install kitt-core@kitt-marketplace
/plugin install kitt-crew@kitt-marketplace
```

### GitHub Copilot CLI

The same packs ship as Copilot CLI plugins from the `plugins-copilot/`
tree. Commands become Agent Skills with the same names, agents become
`.agent.md` files, and `kitt-core` carries the same MCP server.

```
copilot plugin marketplace add jrwhip/tool-kitt
copilot plugin install kitt-core@kitt-marketplace
```

Plugins can be enabled per project, so a project carries only the packs
its stack needs. `claude plugin details kitt-core@kitt-marketplace`
shows what each pack adds to a session's context.

| Plugin | What it ships |
|--------|---------------|
| `kitt-core` | Foundation tools: project setup (`kitt.yml`, `AGENTS.md`, specs), requirements, handoffs, learnings, skill capture, cross-harness authoring notes, Claude Code hooks, and the MCP server |
| `kitt-crew` | The four-role agent crew (scout, coder, tester, auditor): one REQ per run, API contract declared up front (OpenAPI, GraphQL, or none), spec-files-as-authority |
| `kitt-angular` | Angular development: component patterns, testing, code review |
| `kitt-python` | Python development: FastAPI, AI integrations, testing, packaging |
| `kitt-turbo-jam` | Turbo JAM static sites: plain HTML, CSS, and ES modules with Hotwire Turbo, Playwright page tests, optional Sveltia CMS whose one dependency-free deploy script is the only build step |

### What KITT leaves to the harness

KITT does not re-ship what Claude Code, Copilot CLI, or an official
upstream plugin already does. The catalog names a *role* for each such
job, and the build resolves it per harness (see
`docs/role-registry.md`):

| Job | Claude Code | Copilot CLI |
|-----|-------------|-------------|
| Planning | plan mode (`/plan`) | plan mode (Shift+Tab) |
| Code review | `/code-review` | `/review` |
| Security review | `/security-review` | built-in `security-review` agent |
| Simplify / refactor | `/simplify` | `code-simplifier` agent, vendored in `kitt-core` (Apache-2.0, see `NOTICE.md`) |
| Skill authoring | `skill-creator@claude-plugins-official`, then `kitt-cross-harness-authoring` | `kitt-cross-harness-authoring` |
| Hook, command, agent authoring and audits | `plugin-dev@claude-plugins-official`, then `kitt-cross-harness-authoring` | `kitt-cross-harness-authoring` |
| Skill usage | `/skill-doctor` | no equivalent (a gap that predates this change) |
| Angular framework reference | upstream `angular-developer` (`npx skills add https://github.com/angular/skills`) | the same install (`.claude/skills/` is read by both) |

The official plugins are recommended, never required: `plugin.json`
lists them under `metadata.kitt.recommends`, and every Claude Code chain
ends in a kitt artifact or a built-in, so a missing plugin degrades to
the fallback instead of disabling `kitt-core`.

### Review rules in each repository

The harness reviewers read their instructions from the repository, not
from a plugin: Claude Code review reads `REVIEW.md` at the repository
root on the default branch, and Copilot code review reads
`.github/instructions/*.instructions.md`. `/kitt-sync-review-rules`
(also a step of `/kitt-init-project`) writes each stack pack's review
rules into both, per repository. At a workspace root it writes to every
member repository and never to the root. In `REVIEW.md`, kitt owns only
the block between the `kitt:review-rules` markers, so your own rules sit
beside it. Stacks with no kitt pack (Java, Go, React, ...) are reported
and left alone. The rules are a checkable summary; each pack's
perfectionist reviewer agent is still the deep review. `REVIEW.md`
takes effect once it is merged to the default branch.

`/kitt-doctor` also reports, per role, whether the primary provider is
installed, whether kitt is falling back to its own provider, and the
install command for the primary.

### Prerequisite: uv

`kitt-core` runs its MCP server through [uv](https://docs.astral.sh/uv/).
uv is a static binary, installs into your user profile, needs no admin
rights, and picks a Python the server supports (3.10 through 3.14),
downloading one if none is installed. The server ships a `uv.lock`, so
the first launch installs exactly the pinned versions.

Semantic search for learnings (fastembed) installs everywhere except
Intel Macs and macOS 13 on Python 3.14, and Windows on Arm on Python 3.10,
where onnxruntime ships no wheel; there `learnings_search` falls back to
its deterministic prefilter.

- Windows: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`,
  or `winget install astral-sh.uv`
- macOS: `brew install uv`
- Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`

## Developing

```
uv sync --all-extras
uv run pytest
uv run kitt build-plugins --out plugins --marketplace-root .
```

`catalog/` and `catalog.yaml` are the source. `plugins/`,
`plugins-copilot/`, `.claude-plugin/marketplace.json` and
`.github/plugin/marketplace.json` are generated from them and committed,
so the marketplace can be served straight from git. A test fails when
either committed tree lags the catalog; rerun the build and commit.

## Lineage

KITT began life as `tool-kitt` in 2025, grew into a larger private
toolset, and was then rebuilt clean-room as the plugins-only harness in
this repository. The 2025 tree is preserved under the
`archive/2025-tool-kitt` tag. Nothing client-specific is in this
repository; see `NOTICE.md` for material adapted from other projects.

## License

MIT. See `LICENSE` and `NOTICE.md`.

# Role registry

When one kitt artifact hands work to another ("hand the authoring
mechanics to the skill-authoring skill"), the catalog names a **role**,
not the artifact. The build resolves each role per harness, so a
provider can change in one place and every consumer follows on Claude
Code and on Copilot CLI. If a reference is left dangling, the test
suite fails.

Source files:

- `catalog/roles.yaml`: role id -> ordered provider chain per harness.
  The first provider is the primary. Later providers feed the `|chain`
  form's fallback sentence. `candidates` holds known external
  providers that are not in any chain yet. They are never resolved.
- `catalog/artifacts.yaml`: an append-only ledger of every artifact
  kitt has shipped, with the harnesses it ships to (`ships`) and the
  roles it fills. Each tree receives an artifact only when `ships`
  names that harness.
- `src/kitt/roles.py`: loads both files, validates them against the
  catalog, and resolves tokens.

Generated: each tree's `kitt-core/data/roles.resolved.json`, which
hooks read because hooks cannot hold tokens. Each Claude
`plugin.json` also gets `metadata.kitt.{provides, consumes}`, plus
`recommends` once a chain names a non-kitt plugin.

## Writing a token

```
{{role:<id>}}            display phrase, already formatted: `kitt-whats-next`, `/kitt-configure-git-guard`, `/code-review`
{{role:<id>|invoke}}     what a user types: /kitt-whats-next, /review
{{role:<id>|ref}}        bare identifier (skill, command, or agent dispatch name)
{{role:<id>|ref:skill}}  for Skill(...); the primary must be a skill
{{role:<id>|ref:agent}}  for subagent_type=; the primary must be an agent
{{role:<id>|install}}    install command for the primary's plugin
{{role:<id>|chain}}      "Use X. If it isn't available, use Y."
```

The display form brings its own backticks, so don't wrap it in more.
The other forms are raw, so put backticks around them where the prose
needs them (`` `{{role:plan-execution|invoke}} <path>` ``).

Tokens resolve only in markdown that the build ships: `commands/`,
`agents/`, `skills/`, `hooks/`, `scripts/`, `templates/`, and `data/`
under a pack. Keep them out of these places (T7 enforces this):

- frontmatter `name:` and `description:`, which routing evals read
  raw;
- the raw-served crew templates and learnings seeds, which a wheel
  install serves with no build step;
- pack READMEs, which never ship;
- any non-markdown file.

In those places, write the artifact name raw. T3 still checks that the
name exists.

Only the `{{role:` prefix belongs to the registry. Other `{{...}}`
placeholders, such as the skill templates' `{{FEEDBACK_DATA}}`, pass
through untouched. The build fails on an unknown role, an unknown
form, a form the primary's kind cannot answer, and any malformed
leftover `{{role` text.

## Add a role

1. Add the role to `catalog/roles.yaml` with a `description` and a
   chain for **both** `claude` and `copilot`. Each chain must end in a
   terminal provider: a built-in (`builtin-command`, `builtin-agent`,
   `builtin-mode`), a kitt artifact that ships to that harness
   (`{kind, artifact}`), or `docs` text. If one harness has no
   provider, use a `docs` provider that says so plainly;
   `skill-usage-telemetry` does this on Copilot. Never point a chain at
   something that is missing from that harness's tree.
2. Add the role id to the `roles:` list of every ledger entry the
   chains name. The loader requires the ledger's roles to match the
   chains exactly.
3. Replace the raw references in catalog prose with tokens.
4. Rebuild and run the tests:

   ```
   uv run kitt build-plugins --out plugins --marketplace-root .
   uv run pytest -q
   ```

## Swap a provider

1. In `catalog/roles.yaml`, move the new provider to the front of the
   role's chain for each harness where it applies. Keep a terminal
   provider last. An external plugin item looks like this:
   `{kind: skill, plugin: skill-creator, marketplace:
   claude-plugins-official, name: skill-creator}`. Put its marketplace
   under `marketplaces:` if it is not listed there yet. An external
   provider is never terminal, so a kitt artifact, built-in, or docs
   entry must follow it.
2. Each harness gets its own chain. If the new provider doesn't work on
   Copilot, or nobody has verified that it does, leave the Copilot
   chain's primary as it is. Parity is the owner's requirement.
3. If the old artifact no longer appears in any chain for a harness,
   either retire it there (below) or keep it in the chain as a
   fallback.
4. Rebuild and run the tests. Every consumer now names the new
   provider. T5 fails if catalog prose spells a provider's name raw
   rather than through a token. The `metadata.kitt.recommends` list in
   `plugin.json` picks up the new plugin automatically. No hard
   `dependencies` are emitted, because a missing dependency would
   disable kitt-core and take its MCP server down.

## Retire an artifact

Never delete a ledger entry. T6 compares the ledger with origin/main
and fails if an entry is missing.

1. Take the harness out of the artifact's `ships` list and add a
   `retired` record:

   ```yaml
   <artifact>:
     kind: skill
     pack: _core
     ships: [copilot]        # still ships where no replacement exists yet
     roles: [<role>]
     retired:
       harnesses: [claude]
       date: 2026-12-08
       replaced_by: "role <role> -> <new provider>"
       reason: "<why>"
   ```

   If the artifact is retired everywhere, set `ships: []` and delete
   its files from `catalog/`. If it still ships to some harness, keep
   the files: the build leaves the artifact out of the retired
   harness's tree only.
2. Remove the artifact from the role chains for the retired
   harnesses. Every role must still resolve on every harness.
3. Clean up the hand-maintained tables that name it:
   - `src/kitt/conversion_manifest.py`: the tier rows,
     `SKILL_WRAPPER_COMMANDS`, and `EXPLICIT_INVOCATION_ONLY_COMMANDS`.
     T9 holds the ledger's Copilot `ships` equal to the tiers'
     convertibility.
   - routing-eval fixtures that expect the artifact.
   - tests that hard-code its name.
4. Rebuild and run the tests. T3 lists every raw mention of the
   artifact that is left anywhere in `catalog/`, `src/`, `docs/`,
   `evals/`, or the README. T4 lists every mention left in either
   generated tree.

## Applied flips (2026-12-08)

The overlap-map verdicts are applied. Primaries per harness:

| Role | Claude Code | Copilot CLI |
|------|-------------|-------------|
| `skill-authoring` | `skill-creator@claude-plugins-official`, then `kitt-cross-harness-authoring` | `kitt-cross-harness-authoring` (skill-creator is an unverified candidate) |
| `hook-authoring`, `command-authoring`, `subagent-authoring` | `plugin-dev@claude-plugins-official` (`hook-development`, `command-development`, `agent-development`), then `kitt-cross-harness-authoring` | `kitt-cross-harness-authoring` |
| `skill-audit` | `plugin-dev` agent `skill-reviewer`, then `kitt-cross-harness-authoring` | `kitt-cross-harness-authoring` |
| `command-audit`, `subagent-audit` | `plugin-dev` agent `plugin-validator`, then `kitt-cross-harness-authoring` | `kitt-cross-harness-authoring` |
| `planning`, `plan-execution`, `architecture` | plan mode (`/plan`) | plan mode (Shift+Tab, unverified) |
| `code-review` | `/code-review` | `/review` (unverified) |
| `security-review` | `/security-review` | built-in `security-review` agent |
| `simplify` | `/simplify` | `code-simplifier`, a vendored Apache-2.0 copy that ships to Copilot only (`NOTICE.md`) |
| `skill-usage-telemetry` | `/skill-doctor` | docs: no equivalent (the gap predates the flip) |
| `codebase-instructions` | `/init` | docs: no verified built-in |
| `prompt-log-registration` | `/kitt-configure-prompt-log` | `/kitt-configure-prompt-log` (command-skill; registers `agentStop` in `.github/hooks/kitt-prompt-log.json`) |
| `git-guard-registration` | `/kitt-configure-git-guard` | `/kitt-configure-git-guard` (command-skill; registers `preToolUse` in `.github/hooks/kitt-git-branch-guard.json`) |
| `approval-guard-registration` | `/kitt-configure-approval-guard` | `/kitt-configure-approval-guard` (command-skill; registers `preToolUse` in `.github/hooks/kitt-approval-guard.json`) |
| `meta-prompt-authoring`, `debugging` | docs: the base model | docs: the base model |
| `angular-framework-reference` | docs: upstream `angular-developer` (`npx skills add https://github.com/angular/skills`) | the same |

The `kitt-auditors` and `kitt-meta` plugins are retired whole; the
ledger records every retired artifact and its replacement. External
providers are soft dependencies only: they appear in
`metadata.kitt.recommends`, and every Claude Code chain ends in a kitt
artifact or a built-in.

A license text that must travel with a vendored artifact lives at
`<pack>/data/third-party/<artifact>/`. `kitt.roles` treats that
directory as owned by the artifact, so it ships exactly where the
artifact ships.

## Keeping providers current

Upstream plugins and built-ins get renamed and removed, so a weekly
check compares the registry with the live sources:
`.github/workflows/provider-drift.yml` runs `kitt provider-drift`
every Monday at 13:00 UTC (and on demand from the Actions tab). The
logic is `src/kitt/provider_drift.py`. It checks:

- **Marketplace providers.** For every chain or candidate entry with
  `plugin:` and `marketplace:`, it shallow-clones the marketplace's
  repository (the `repo:` under `marketplaces:` in `roles.yaml`),
  then confirms the plugin is in `.claude-plugin/marketplace.json`
  and that the item is where its kind expects it:
  `skills/<name>/SKILL.md`, `agents/<name>.md`, or
  `commands/<name>.md`. A plugin listed in the marketplace's
  `renames` map is reported as renamed.
- **Built-ins.** Claude Code `invoke` values are checked against the
  command table on code.claude.com/docs/en/commands.md. Copilot CLI
  commands, built-in agents and key bindings (`Shift+Tab` for plan
  mode) are checked against the Copilot CLI command reference (the
  github/docs source, with docs.github.com as a fallback).
- **Possible new overlaps.** An official plugin (Anthropic-authored,
  or kept in an Anthropic-owned marketplace's own tree) that no role
  references is listed when its name and description share at least
  two keywords with a role, one of them from the role id. Built-ins
  are compared only with roles whose primary on that harness is a
  `docs` gap, such as Copilot's `skill-usage-telemetry`.
- **New upstream.** Official plugins and built-ins that are not in
  the committed `catalog/official-snapshot.json`.

The exit code is 0 when everything is clean. It is 1 for drift: a
referenced plugin or item is gone, renamed, or changed kind, or a
built-in is no longer documented. It is 2 when there is only
information: overlaps, new upstream entries, or a source that could
not be fetched. A fetch failure is reported as unknown, never as a
removal. On 1 or 2 the workflow files the report in the open issue
labelled `provider-drift`, or opens one if there is none. On 1 the
run also fails.

Nothing edits `roles.yaml` automatically. To work through the issue:

1. For drift, fix the chain or candidate by hand (Swap a provider,
   above). Never point a Copilot chain at something unverified there.
2. For an overlap or a new entry, decide whether it should become a
   provider or a candidate, or whether it is unrelated.
3. Refresh the snapshot so the reviewed findings stop being counted,
   and commit it:

   ```
   uv run kitt provider-drift --update-snapshot --acknowledge-overlaps
   ```

   `--update-snapshot` alone refreshes only the plugin and built-in
   lists. `--acknowledge-overlaps` also records every current overlap
   as reviewed. Later reports still show those overlaps in a collapsed
   list, but they no longer affect the exit code. A source that cannot
   be fetched keeps its previous section in the snapshot.

A new marketplace in a chain or candidate needs a `repo:` entry under
`marketplaces:`. Without one, the check reports every item from that
marketplace as unknown.

## Runtime check: kitt-doctor "Role providers"

kitt-doctor reads the tree's `kitt-core/data/roles.resolved.json` and
the installed plugin list (`claude plugin list --json` on Claude Code,
`copilot plugin list` on Copilot CLI, plus any skill directories) and
reports each role as `primary` (the primary is present), `fallback`
(a later provider in the chain is filling in) or `missing`, with the
primary's install command. The logic is `src/kitt/role_providers.py`:
standard library only, so the skill runs it straight from the installed
server (`server/src/kitt/role_providers.py`) without the server's
virtual environment. Built-ins and docs providers always count as
present; a kitt artifact counts when its kitt plugin is installed; an
external provider counts when its plugin is installed and enabled, or,
for a skill, when a skill of that name is in a scanned skill directory.

## The `review-rules` role

`review-rules` (provider: `kitt-sync-review-rules` on both harnesses)
puts each stack pack's review rules where the harness reviewers read
them. The rules live in `catalog/<pack>/review-rules/<pack>.md` (with
the Copilot `apply_to` globs in frontmatter), ship in the server's
bundled resources, and are written by the `write_review_rules` MCP tool:
a marked block in each repository's `REVIEW.md` and one
`.github/instructions/kitt-<pack>-review.instructions.md` per pack. The
rules files are served raw by a wheel install, so T7 keeps role tokens
out of them, and T5 keeps official provider names out of them.

## What is not here yet

- **T8.** Routing evals do not run per harness, and their fixtures do
  not use `expected_role` yet. Fixtures may name only skills in the
  catalog. Where a role's Claude Code primary is external, fixtures
  name the kitt artifact in the chain (`kitt-cross-harness-authoring`),
  which is the Copilot primary and the Claude Code fallback.
- **Generated README table.** No generated "Role providers" table
  exists in the Copilot README yet.
- **Copilot hooks: documented gaps.** All four kitt hooks and their
  `kitt-configure-*` commands ship to Copilot CLI (the commands as
  skills; see docs/copilot-hooks.md). What remains a gap: token-usage
  on Copilot records per-tool calls and result sizes only (Copilot's
  hook payloads carry no token counts; session totals are stored as
  unknown), prompt-log on Copilot parses an undocumented transcript
  format, and git-branch-guard registers no PowerShell command (native
  Windows Copilot sessions do not run it). None of the four has been
  seen to fire on a live Copilot CLI session yet.
- **Live Copilot checks.** Copilot plan mode, `/review`, and installing
  `claude-plugins-official` on Copilot are taken from documentation and
  have not been tried on a live Copilot CLI session.

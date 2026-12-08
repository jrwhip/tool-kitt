"""Offline tests for kitt.provider_drift (no network: fixtures only)."""

from __future__ import annotations

import json

import pytest

from kitt import cli
from kitt import provider_drift as pd
from kitt.roles import Provider, Role, RoleRegistry, find_catalog_root, load_registry

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

MARKETPLACE_JSON = json.dumps(
    {
        "name": "claude-plugins-official",
        "owner": {"name": "Anthropic", "email": "support@anthropic.com"},
        "renames": {"old-helper": "new-helper", "dead-plugin": None},
        "plugins": [
            {
                "name": "skill-creator",
                "description": "Create new skills and measure skill performance.",
                "author": {"name": "Anthropic"},
                "source": "./plugins/skill-creator",
            },
            {
                "name": "plugin-dev",
                "description": "Toolkit for developing plugins.",
                "author": {"name": "Anthropic"},
                "source": "./plugins/plugin-dev",
            },
            {
                "name": "session-report",
                "description": "Report skill usage and token cost per session.",
                "author": {"name": "Anthropic"},
                "source": "./plugins/session-report",
            },
            {
                "name": "partner-thing",
                "description": "Skill usage dashboards by a partner.",
                "author": {"name": "Partner Inc"},
                "source": {"source": "url", "url": "https://example.com/x.git"},
            },
            {
                "name": "partner-local",
                "description": "Partner plugin kept in the marketplace tree.",
                "source": "./external_plugins/partner-local",
            },
            {
                "name": "remote-official",
                "description": "Anthropic plugin hosted elsewhere.",
                "author": {"name": "Anthropic"},
                "source": {"source": "git-subdir", "url": "https://example.com/y.git"},
            },
        ],
    }
)

MARKETPLACE_PATHS = [
    ".claude-plugin/marketplace.json",
    "plugins/skill-creator/skills/skill-creator/SKILL.md",
    "plugins/plugin-dev/skills/hook-development/SKILL.md",
    "plugins/plugin-dev/agents/skill-reviewer.md",
    "plugins/plugin-dev/skills/plugin-validator/SKILL.md",
    "plugins/session-report/commands/report.md",
]

CLAUDE_DOCS = """\
# Commands

Run `/init` to generate a starter `CLAUDE.md`.

| Command | Purpose |
| :--- | :--- |
| `/code-review [low\\|high] [pr#]` | **Skill.** Review the diff for bugs. Alias: `/review` |
| `/init` | Initialize project with a `CLAUDE.md` guide |
| `/plan [description]` | Enter plan mode directly from the prompt |
| `/security-review` | Analyze changes for security vulnerabilities |
| `/model`, `/models` | Choose the model |
"""

COPILOT_DOCS = """\
## Global shortcuts in the interactive interface

| Shortcut | Purpose |
|---|---|
| <kbd>Shift</kbd>+<kbd>Tab</kbd>     | Cycle between standard, plan, and autopilot mode. |

## Slash commands in the interactive interface

| Slash command | Purpose |
|---|---|
| `/init [suppress\\|INSTRUCTIONS]` | Set up {% data variables.x %} instructions for this project. |
| `/review [PROMPT]`                | Run the code review agent to analyze changes. |
| `/security-review [PROMPT]`       | Run a focused security review of local changes. |

## Custom agents reference

### Built-in agents

| Agent | Default model | Description |
|-------|--------------|-------------|
| `code-review` | claude-sonnet-4.6 | High signal-to-noise code review. |
| `security-review` | claude-sonnet-4.6 | Security-focused code review. |
| `rubber-duck` | complementary model | Constructive critique of proposals. |

### Other

| `not-an-agent` | x | y |
"""


def ext(kind, plugin, name, marketplace="claude-plugins-official"):
    return Provider(kind=kind, plugin=plugin, marketplace=marketplace, name=name)


def builtin(kind, invoke=None, name=None):
    return Provider(kind=kind, invoke=invoke, name=name)


ART = Provider(kind="skill", artifact="kitt-x")
DOCS = Provider(kind="docs", text="no tool")


def make_registry(roles: dict[str, Role]) -> RoleRegistry:
    return RoleRegistry(
        roles=roles,
        artifacts={},
        marketplaces={"claude-plugins-official": {"repo": "anthropics/claude-plugins-official"}},
        marketplace_name="kitt-marketplace",
    )


def role(rid, desc, claude, copilot, candidates=None):
    return Role(
        id=rid,
        description=desc,
        retirable=True,
        providers={"claude": tuple(claude), "copilot": tuple(copilot)},
        candidates={k: tuple(v) for k, v in (candidates or {}).items()},
    )


@pytest.fixture
def marketplace():
    return pd.parse_marketplace(MARKETPLACE_JSON, MARKETPLACE_PATHS)


@pytest.fixture
def docs():
    return {
        "claude": pd.parse_claude_commands(CLAUDE_DOCS),
        "copilot": pd.parse_copilot_reference(COPILOT_DOCS),
    }


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


class TestParseMarketplace:
    def test_plugins_authors_and_renames(self, marketplace):
        assert marketplace.owner == "Anthropic"
        assert set(marketplace.plugins) >= {"skill-creator", "plugin-dev", "partner-thing"}
        assert marketplace.renames == {"old-helper": "new-helper", "dead-plugin": None}
        assert marketplace.plugins["skill-creator"].local_dir == "plugins/skill-creator"
        assert marketplace.plugins["partner-thing"].local_dir is None

    def test_official_means_anthropic_authored_or_own_tree(self, marketplace):
        official = {
            n for n, e in marketplace.plugins.items() if pd.is_official(e, marketplace)
        }
        assert official == {"skill-creator", "plugin-dev", "session-report", "remote-official"}

    def test_rejects_a_document_without_plugins(self):
        with pytest.raises(ValueError):
            pd.parse_marketplace('{"name": "x"}')

    def test_locate_item_by_kind(self, marketplace):
        paths = marketplace.paths
        assert pd.locate_item(paths, "plugins/plugin-dev", "skill", "hook-development") == "skill"
        assert pd.locate_item(paths, "plugins/plugin-dev", "agent", "skill-reviewer") == "agent"
        assert pd.locate_item(paths, "plugins/plugin-dev", "agent", "plugin-validator") == "skill"
        assert pd.locate_item(paths, "plugins/plugin-dev", "skill", "nope") is None
        # A command may now be a skill.
        assert pd.locate_item(paths, "plugins/session-report", "command", "report") == "command"


class TestParseDocs:
    def test_claude_table_and_aliases(self, docs):
        cmds = docs["claude"].commands
        assert {"/code-review", "/review", "/init", "/plan", "/security-review"} <= set(cmds)
        assert {"/model", "/models"} <= set(cmds)
        assert "bugs" in cmds["/code-review"]
        assert "/CLAUDE.md" not in cmds

    def test_claude_page_without_a_table_is_an_error(self):
        with pytest.raises(ValueError):
            pd.parse_claude_commands("# Commands\n\nNothing here.\n")

    def test_copilot_commands_agents_and_keys(self, docs):
        cop = docs["copilot"]
        assert set(cop.commands) == {"/init", "/review", "/security-review"}
        assert set(cop.agents) == {"code-review", "security-review", "rubber-duck"}
        assert "Shift+Tab" in cop.text

    def test_copilot_page_without_slash_table_is_an_error(self):
        with pytest.raises(ValueError):
            pd.parse_copilot_reference("## Something else\n\ntext\n")


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


def kinds(findings):
    return [f.kind for f in findings]


class TestPluginRefs:
    def check(self, provider, marketplace, harness="claude", where="chain"):
        ref = pd.Reference("r", harness, where, provider)
        return pd.check_plugin_refs([ref], {"claude-plugins-official": marketplace})

    def test_present(self, marketplace):
        out = self.check(ext("skill", "plugin-dev", "hook-development"), marketplace)
        assert kinds(out) == [pd.OK]

    def test_plugin_removed(self, marketplace):
        out = self.check(ext("skill", "gone-plugin", "x"), marketplace)
        assert kinds(out) == [pd.DRIFT] and "not in" in out[0].message

    def test_plugin_renamed(self, marketplace):
        out = self.check(ext("skill", "old-helper", "x"), marketplace)
        assert kinds(out) == [pd.DRIFT] and "renamed to `new-helper`" in out[0].message

    def test_plugin_removed_by_rename_map(self, marketplace):
        out = self.check(ext("skill", "dead-plugin", "x"), marketplace)
        assert kinds(out) == [pd.DRIFT] and "removed" in out[0].message

    def test_item_missing(self, marketplace):
        out = self.check(ext("skill", "plugin-dev", "mcp-integration"), marketplace)
        assert kinds(out) == [pd.DRIFT] and "no skill" in out[0].message

    def test_item_changed_kind(self, marketplace):
        out = self.check(ext("agent", "plugin-dev", "plugin-validator"), marketplace)
        assert kinds(out) == [pd.DRIFT] and "now a skill" in out[0].message

    def test_candidates_are_checked_too(self, marketplace):
        out = self.check(ext("skill", "plugin-dev", "nope"), marketplace, where="candidate")
        assert kinds(out) == [pd.DRIFT] and "candidate" in out[0].message

    def test_remote_plugin_item_is_unknown(self, marketplace):
        out = self.check(ext("skill", "remote-official", "x"), marketplace)
        assert kinds(out) == [pd.UNKNOWN]

    def test_unfetched_marketplace_is_unknown_not_removed(self):
        ref = pd.Reference("r", "claude", "chain", ext("skill", "plugin-dev", "x"))
        out = pd.check_plugin_refs(
            [ref], {"claude-plugins-official": None}, {"claude-plugins-official": "timeout"}
        )
        assert kinds(out) == [pd.UNKNOWN] and "timeout" in out[0].message

    def test_file_list_unavailable_is_unknown(self):
        mkt = pd.parse_marketplace(MARKETPLACE_JSON)  # no paths
        out = self.check(ext("skill", "plugin-dev", "hook-development"), mkt)
        assert kinds(out) == [pd.UNKNOWN]


class TestBuiltinRefs:
    def check(self, provider, docs, harness):
        ref = pd.Reference("r", harness, "chain", provider)
        return pd.check_builtin_refs([ref], docs)

    @pytest.mark.parametrize("invoke", ["/code-review", "/init", "/security-review"])
    def test_claude_commands_present(self, docs, invoke):
        assert kinds(self.check(builtin("builtin-command", invoke), docs, "claude")) == [pd.OK]

    def test_claude_command_missing(self, docs):
        out = self.check(builtin("builtin-command", "/skill-doctor"), docs, "claude")
        assert kinds(out) == [pd.DRIFT]

    def test_mode_by_slash_command(self, docs):
        p = builtin("builtin-mode", "/plan", "plan mode")
        assert kinds(self.check(p, docs, "claude")) == [pd.OK]

    def test_mode_by_key_binding(self, docs):
        p = builtin("builtin-mode", "Shift+Tab", "plan mode")
        assert kinds(self.check(p, docs, "copilot")) == [pd.OK]
        p = builtin("builtin-mode", "Ctrl+P", "plan mode")
        assert kinds(self.check(p, docs, "copilot")) == [pd.DRIFT]

    def test_copilot_agent_and_its_command(self, docs):
        p = builtin("builtin-agent", "/security-review", "security-review")
        assert kinds(self.check(p, docs, "copilot")) == [pd.OK]
        p = builtin("builtin-agent", "/explore", "explore")
        assert kinds(self.check(p, docs, "copilot")) == [pd.DRIFT, pd.DRIFT]

    def test_agent_without_agent_docs_is_unknown(self, docs):
        p = builtin("builtin-agent", None, "some-agent")
        assert kinds(self.check(p, docs, "claude")) == [pd.UNKNOWN]

    def test_failed_fetch_is_unknown(self):
        ref = pd.Reference("r", "copilot", "chain", builtin("builtin-command", "/review"))
        out = pd.check_builtin_refs([ref], {"copilot": None}, {"copilot": "403"})
        assert kinds(out) == [pd.UNKNOWN] and "403" in out[0].message

    def test_plugin_and_artifact_providers_are_skipped(self, docs):
        refs = [
            pd.Reference("r", "claude", "chain", ext("skill", "plugin-dev", "x")),
            pd.Reference("r", "claude", "chain", ART),
        ]
        assert pd.check_builtin_refs(refs, docs) == []


@pytest.fixture
def registry():
    return make_registry(
        {
            "skill-authoring": role(
                "skill-authoring",
                "Author or restructure a SKILL.md.",
                [ext("skill", "skill-creator", "skill-creator"), ART],
                [ART],
            ),
            "skill-usage-telemetry": role(
                "skill-usage-telemetry",
                "Show which skills are used, how often, and what they cost in context.",
                [builtin("builtin-command", "/skill-doctor")],
                [DOCS],
            ),
            "codebase-instructions": role(
                "codebase-instructions",
                "Draft the project section of an instructions file from the codebase.",
                [builtin("builtin-command", "/init")],
                [DOCS],
            ),
        }
    )


class TestCollectReferences:
    def test_skips_artifacts_and_docs(self, registry):
        refs = pd.collect_references(registry)
        assert {(r.role, r.harness) for r in refs} == {
            ("skill-authoring", "claude"),
            ("skill-usage-telemetry", "claude"),
            ("codebase-instructions", "claude"),
        }

    def test_marketplace_repos(self, registry):
        assert pd.marketplace_repos(registry) == {
            "claude-plugins-official": "anthropics/claude-plugins-official"
        }


class TestOverlapScan:
    def test_unreferenced_official_plugin_matching_a_role(self, registry, marketplace, docs):
        out = pd.overlap_scan(registry, {"claude-plugins-official": marketplace}, docs)
        msgs = [f.message for f in out]
        assert any(
            "`session-report@claude-plugins-official`" in m and "`skill-usage-telemetry`" in m
            for m in msgs
        )
        # Referenced and partner plugins are never listed.
        assert not any("skill-creator@" in m for m in msgs)
        assert not any("partner-thing" in m for m in msgs)

    def test_builtins_only_against_docs_gap_roles(self, registry, marketplace, docs):
        out = pd.overlap_scan(registry, {}, docs)
        msgs = [f.message for f in out]
        assert any("copilot built-in `/init`" in m and "codebase-instructions" in m for m in msgs)
        # Claude's /init is referenced, and Claude has no docs-gap role here.
        assert not any(m.startswith("claude built-in") for m in msgs)

    def test_acknowledged_overlaps_do_not_count(self, registry, marketplace, docs):
        acked = {"claude-plugins-official/session-report": ["skill-usage-telemetry"]}
        out = pd.overlap_scan(registry, {"claude-plugins-official": marketplace}, {}, acked)
        hit = [f for f in out if "session-report" in f.message]
        assert hit and all(f.acknowledged for f in hit)

    def test_keywords(self):
        words = pd.keywords("Skills usage, telemetry with the CLI")
        assert words == {"skill", "usage", "telemetry"}

    def test_overlap_key_roundtrip(self, registry, marketplace, docs):
        out = pd.overlap_scan(registry, {"claude-plugins-official": marketplace}, docs)
        keys = {pd.overlap_key(f) for f in out}
        assert ("claude-plugins-official/session-report", "skill-usage-telemetry") in keys
        assert ("copilot:/init", "codebase-instructions") in keys


class TestSnapshot:
    def test_build_and_diff(self, marketplace, docs):
        snap = pd.build_snapshot({"claude-plugins-official": marketplace}, docs)
        assert set(snap["marketplaces"]["claude-plugins-official"]["plugins"]) == {
            "skill-creator", "plugin-dev", "session-report", "remote-official",
        }
        assert "/review" in snap["builtins"]["copilot"]["commands"]
        agents = snap["builtins"]["copilot"]["agents"]
        assert agents == ["code-review", "rubber-duck", "security-review"]
        assert pd.diff_snapshot(snap, {"claude-plugins-official": marketplace}, docs) == []

    def test_new_and_gone(self, marketplace, docs):
        snap = pd.build_snapshot({"claude-plugins-official": marketplace}, docs)
        del snap["marketplaces"]["claude-plugins-official"]["plugins"]["session-report"]
        snap["marketplaces"]["claude-plugins-official"]["plugins"]["retired-one"] = "x"
        snap["builtins"]["claude"]["commands"].remove("/plan")
        snap["builtins"]["copilot"]["agents"].append("old-agent")
        out = pd.diff_snapshot(snap, {"claude-plugins-official": marketplace}, docs)
        msgs = {(f.kind, f.message.split(":")[0]) for f in out}
        assert (pd.NEW, "official plugin `session-report@claude-plugins-official`") in msgs
        gone = "official plugin `retired-one@claude-plugins-official` is no longer listed"
        assert (pd.GONE, gone) in msgs
        assert (pd.NEW, "claude built-in command `/plan`") in msgs
        assert any(k == pd.GONE and "old-agent" in m for k, m in msgs)

    def test_unfetched_source_keeps_previous_section(self, marketplace, docs):
        prev = pd.build_snapshot({"claude-plugins-official": marketplace}, docs)
        snap = pd.build_snapshot(
            {"claude-plugins-official": None}, {"claude": None, "copilot": None}, previous=prev
        )
        assert snap["marketplaces"] == prev["marketplaces"]
        assert snap["builtins"] == prev["builtins"]

    def test_acknowledging_overlaps(self, registry, marketplace, docs):
        overlaps = pd.overlap_scan(registry, {"claude-plugins-official": marketplace}, docs)
        snap = pd.build_snapshot({"claude-plugins-official": marketplace}, docs, overlaps)
        assert snap["acknowledged_overlaps"]["copilot:/init"] == ["codebase-instructions"]


class TestReport:
    def sources(self, marketplace, docs):
        return pd.Sources({"claude-plugins-official": marketplace}, {}, docs, {})

    def test_exit_codes(self, registry, marketplace, docs):
        snap = pd.build_snapshot({"claude-plugins-official": marketplace}, docs)
        # /skill-doctor is missing from the fixture docs: drift.
        report = pd.build_report(registry, self.sources(marketplace, docs), snap)
        assert report.exit_code == 1
        assert report.title.startswith("Provider drift: 1 removed/renamed")

        overlaps = pd.overlap_scan(registry, {"claude-plugins-official": marketplace}, docs)
        snap = pd.build_snapshot({"claude-plugins-official": marketplace}, docs, overlaps)
        registry.roles["skill-usage-telemetry"] = role(
            "skill-usage-telemetry", "Show skill usage.", [DOCS], [DOCS]
        )
        report = pd.build_report(registry, self.sources(marketplace, docs), snap)
        assert report.exit_code == 0, report.to_markdown()

        report = pd.build_report(registry, self.sources(marketplace, docs), None)
        assert report.exit_code == 2

    def test_fetch_failure_is_informational(self, registry, marketplace, docs):
        registry.roles["skill-usage-telemetry"] = role("skill-usage-telemetry", "x", [DOCS], [DOCS])
        snap = pd.build_snapshot({"claude-plugins-official": marketplace}, docs)
        sources = pd.Sources({"claude-plugins-official": None}, {"claude-plugins-official": "boom"},
                             {"claude": None, "copilot": None}, {"claude": "403", "copilot": "403"})
        report = pd.build_report(registry, sources, snap)
        assert report.exit_code == 2
        assert not report.of(pd.DRIFT)

    def test_markdown_sections(self, registry, marketplace, docs):
        report = pd.build_report(registry, self.sources(marketplace, docs), None)
        md = report.to_markdown()
        assert md.splitlines()[0] == f"# {report.title}"
        for heading in ("## Drift", "## Unknown", "## Possible new overlaps", "## New upstream"):
            assert heading in md


class TestFetchFirst:
    def test_falls_through_to_the_next_url(self):
        def fetch(url):
            if url == "a":
                raise OSError("blocked")
            return "text"

        assert pd.fetch_first(["a", "b"], fetch) == ("b", "text")

    def test_all_failing_raises(self):
        def fetch(url):
            raise OSError("blocked")

        with pytest.raises(OSError, match="blocked"):
            pd.fetch_first(["a"], fetch)


# ---------------------------------------------------------------------------
# The real registry and committed snapshot, offline
# ---------------------------------------------------------------------------


class TestRepoData:
    def test_every_plugin_marketplace_has_a_repo(self):
        registry = load_registry(find_catalog_root(), check_catalog=False)
        repos = pd.marketplace_repos(registry)
        assert repos and all(repos.values()), repos

    def test_committed_snapshot_is_well_formed(self):
        path = find_catalog_root() / pd.SNAPSHOT_FILE
        snap = json.loads(path.read_text(encoding="utf-8"))
        assert snap["schema"] == pd.SNAPSHOT_SCHEMA
        assert "claude-plugins-official" in snap["marketplaces"]
        assert {"claude", "copilot"} <= set(snap["builtins"])

    def test_cli_runs_offline_with_stubbed_sources(self, monkeypatch, tmp_path, capsys,
                                                   marketplace, docs):
        sources = pd.Sources({"claude-plugins-official": marketplace,
                              "knowledge-work-plugins": None},
                             {"knowledge-work-plugins": "offline"}, docs, {})
        monkeypatch.setattr(pd, "fetch_sources", lambda registry: sources)
        snap = tmp_path / "snap.json"
        report = tmp_path / "report.md"
        code = cli.main(["provider-drift", "--snapshot", str(snap), "--update-snapshot",
                         "--report", str(report)])
        assert code in (1, 2)
        assert json.loads(snap.read_text())["schema"] == 1
        assert report.read_text().startswith("# Provider drift:")
        assert "# Provider drift:" in capsys.readouterr().out

    def test_acknowledge_needs_update(self, capsys):
        assert cli.main(["provider-drift", "--acknowledge-overlaps"]) == 64


def test_report_lists_sources_and_fixer_note_on_drift():
    from kitt.provider_drift import DRIFT, Finding, Report

    report = Report(
        [Finding(DRIFT, "skill `x` in `p@m` (role `skill-authoring`, claude primary): gone")],
        sources={"marketplace m": "https://github.com/o/m"},
    )
    md = report.to_markdown()
    assert "## For the fixer" in md
    assert "role `skill-authoring`" in md
    assert "## Sources" in md
    assert "- marketplace m: https://github.com/o/m" in md


def test_report_omits_fixer_note_when_clean():
    from kitt.provider_drift import OK, Finding, Report

    md = Report([Finding(OK, "fine")]).to_markdown()
    assert "## For the fixer" not in md
    assert "## Sources" not in md


def test_workflow_labels_issues_for_the_fixer():
    from pathlib import Path

    wf = (Path(__file__).resolve().parents[1] / ".github/workflows/provider-drift.yml").read_text()
    assert "gh label create kitt-drift" in wf
    assert "--label kitt-drift" in wf
    assert "--add-label kitt-drift" in wf

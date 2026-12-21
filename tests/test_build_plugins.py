"""Tests for ``kitt build-plugins``: the marketplace generator.

Four things have to hold, and each one has a class below:

1. **Safety.** The generator wipes its output directory. The marker
   file is the only thing standing between ``--out ~/Work`` and a very
   bad afternoon, so its absence must be fatal.
2. **Shape.** The manifests have to match the documented plugin and
   marketplace schemas, because a shape error surfaces to the user as
   a silently missing plugin rather than an error.
3. **No drift.** The emitted tree is the catalog, minus an explicit
   exclusion list and modulo exactly one declared transformation (the
   MCP tool-name rewrite). A test that only checked "some files were
   written" would not notice a converter quietly rewriting content or a
   pack silently dropping out.
4. **A working server bundle.** The bundle is the runtime projection
   of the package: dependencies pinned to what the server imports,
   no dev-time files, and a shim that actually runs.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from kitt import __version__
from kitt.build_plugins import (
    BUNDLED_RESOURCES,
    CLI_PROG,
    EXCLUDED_FILE_NAMES,
    MARKER_NAME,
    MARKETPLACE_NAME,
    MARKETPLACE_OWNER,
    MCP_SERVER_KEY,
    REWRITTEN_SUFFIXES,
    SERVER_DEPENDENCIES,
    SERVER_ENTRY_POINT,
    SERVER_LOCK_NAME,
    SERVER_REQUIRES_PYTHON,
    SOURCE_TOOL_PREFIX,
    BuildPluginsError,
    BuildResult,
    PluginCollisionError,
    PluginPlan,
    UnsafeOutputDirError,
    build_plugins,
    check_collisions,
    check_skill_descriptions,
    find_repo_root,
    format_build_report,
    plan_plugins,
    plugin_name_for_pack,
    rewrite_tool_names,
    runtime_tool_prefix,
    server_plugin_name,
    to_semver,
)
from kitt.roles import load_registry

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG_ROOT = REPO_ROOT / "catalog"
REGISTRY = load_registry(CATALOG_ROOT)


def _expected_bytes(source: Path) -> bytes:
    """What ``source`` must look like once emitted.

    Everything is copied verbatim except markdown, which carries the two
    declared transformations: role tokens resolved for Claude Code, then
    the MCP tool-name rewrite. Encoding the expectation once, here,
    keeps the drift tests honest without letting them ignore content.
    """
    if source.suffix.lower() not in REWRITTEN_SUFFIXES:
        return source.read_bytes()
    text = REGISTRY.resolve_text(source.read_text(encoding="utf-8"), "claude")
    text = rewrite_tool_names(text)
    return text.encode("utf-8")


def _copilot_resolve(text: str) -> str:
    return REGISTRY.resolve_text(text, "copilot")


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> BuildResult:
    """Generate the real marketplace once for the whole module.

    Module-scoped on purpose: the tree is ~300 files and every shape
    assertion below reads the same tree. Nothing here mutates it.
    """
    out = tmp_path_factory.mktemp("marketplace") / "kitt-plugins"
    return build_plugins(out, REPO_ROOT)


@pytest.fixture(scope="module")
def out_dir(built: BuildResult) -> Path:
    return built.out_dir


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _plugin_dirs(out_dir: Path) -> list[Path]:
    """Plugin directories only: skip the marketplace's own .claude-plugin."""
    return sorted(
        p for p in out_dir.iterdir() if p.is_dir() and not p.name.startswith(".")
    )


class TestOutputDirSafety:
    """The wipe-and-rewrite contract must never touch a foreign directory."""

    def test_creates_a_missing_directory(self, tmp_path: Path):
        out = tmp_path / "nested" / "kitt-plugins"
        build_plugins(out, REPO_ROOT)
        assert (out / MARKER_NAME).is_file()

    def test_accepts_an_existing_empty_directory(self, tmp_path: Path):
        out = tmp_path / "empty"
        out.mkdir()
        build_plugins(out, REPO_ROOT)
        assert (out / MARKER_NAME).is_file()

    def test_refuses_a_non_empty_directory_without_the_marker(self, tmp_path: Path):
        out = tmp_path / "someones-repo"
        out.mkdir()
        precious = out / "precious.txt"
        precious.write_text("do not delete", encoding="utf-8")

        with pytest.raises(UnsafeOutputDirError) as excinfo:
            build_plugins(out, REPO_ROOT)

        assert MARKER_NAME in str(excinfo.value)
        assert str(out) in str(excinfo.value)
        assert precious.read_text(encoding="utf-8") == "do not delete"

    def test_refuses_when_the_path_is_a_file(self, tmp_path: Path):
        out = tmp_path / "a-file"
        out.write_text("", encoding="utf-8")
        with pytest.raises(UnsafeOutputDirError):
            build_plugins(out, REPO_ROOT)

    def test_rewrites_a_marked_directory_and_drops_stale_files(self, tmp_path: Path):
        out = tmp_path / "kitt-plugins"
        build_plugins(out, REPO_ROOT)
        stale_file = out / "kitt-core" / "commands" / "gone-from-catalog.md"
        stale_file.write_text("stale", encoding="utf-8")
        stale_dir = out / "kitt-obsolete"
        stale_dir.mkdir()

        build_plugins(out, REPO_ROOT)

        assert not stale_file.exists()
        assert not stale_dir.exists()
        assert (out / MARKER_NAME).is_file()

    def test_regeneration_is_byte_identical(self, tmp_path: Path):
        """Determinism is what makes the drift test above meaningful."""
        first = tmp_path / "first"
        second = tmp_path / "second"
        build_plugins(first, REPO_ROOT)
        build_plugins(second, REPO_ROOT)

        first_files = {
            p.relative_to(first): p.read_bytes()
            for p in sorted(first.rglob("*"))
            if p.is_file()
        }
        second_files = {
            p.relative_to(second): p.read_bytes()
            for p in sorted(second.rglob("*"))
            if p.is_file()
        }
        assert first_files.keys() == second_files.keys()
        assert first_files == second_files


class TestVersionMapping:
    """``plugin.json`` documents semver; the package uses PEP 440."""

    @pytest.mark.parametrize(
        ("pep440", "semver"),
        [
            ("1.0.0.dev0", "1.0.0-dev.0"),
            ("1.0.0.dev12", "1.0.0-dev.12"),
            ("2.3.4", "2.3.4"),
            ("1.2.0rc1", "1.2.0-rc.1"),
            ("1.2.0a3", "1.2.0-alpha.3"),
            ("1.2.0b2", "1.2.0-beta.2"),
            ("weird-thing", "weird-thing"),
        ],
    )
    def test_maps_pep440_onto_semver(self, pep440: str, semver: str):
        assert to_semver(pep440) == semver

    def test_the_emitted_version_tracks_the_package_version(self, built: BuildResult):
        assert built.version == to_semver(__version__)


class TestPluginNaming:
    def test_core_pack_becomes_kitt_core(self):
        assert plugin_name_for_pack("_core") == "kitt-core"

    def test_meta_authoring_pack_becomes_kitt_meta(self):
        assert plugin_name_for_pack("meta-authoring") == "kitt-meta"

    def test_other_packs_take_the_default_rule(self):
        assert plugin_name_for_pack("angular") == "kitt-angular"
        assert plugin_name_for_pack("crew") == "kitt-crew"


class TestMarketplaceManifest:
    def test_required_fields_are_present(self, out_dir: Path):
        manifest = _read_json(out_dir / ".claude-plugin" / "marketplace.json")
        assert manifest["name"] == MARKETPLACE_NAME
        assert manifest["owner"]["name"] == MARKETPLACE_OWNER
        assert isinstance(manifest["plugins"], list)
        assert manifest["plugins"]

    def test_every_entry_has_a_name_and_a_resolvable_relative_source(
        self, out_dir: Path
    ):
        manifest = _read_json(out_dir / ".claude-plugin" / "marketplace.json")
        for entry in manifest["plugins"]:
            assert entry["name"], entry
            # Relative sources must start with ./ and resolve from the
            # marketplace root, NOT from .claude-plugin/.
            assert entry["source"].startswith("./"), entry
            assert (out_dir / entry["source"][2:]).is_dir(), entry
            assert entry["description"].strip(), entry
            assert entry["version"] == to_semver(__version__), entry

    def test_lists_every_emitted_plugin_and_nothing_else(
        self, out_dir: Path, built: BuildResult
    ):
        manifest = _read_json(out_dir / ".claude-plugin" / "marketplace.json")
        listed = [entry["name"] for entry in manifest["plugins"]]
        on_disk = [p.name for p in _plugin_dirs(out_dir)]
        assert sorted(listed) == on_disk
        assert listed == [plan.name for plan in built.plugins]

    def test_the_expected_five_plugins_are_emitted(self, built: BuildResult):
        # kitt-auditors and kitt-meta were retired on 2026-12-08 (see
        # catalog/artifacts.yaml); their packs left the catalog.
        assert [plan.name for plan in built.plugins] == [
            "kitt-core",
            "kitt-angular",
            "kitt-crew",
            "kitt-python",
            "kitt-turbo-jam",
        ]


class TestPluginManifests:
    def test_each_plugin_has_a_manifest_matching_its_directory(self, out_dir: Path):
        for plugin_dir in _plugin_dirs(out_dir):
            manifest_path = plugin_dir / ".claude-plugin" / "plugin.json"
            assert manifest_path.is_file(), plugin_dir
            manifest = _read_json(manifest_path)
            assert manifest["name"] == plugin_dir.name
            assert manifest["description"].strip()
            assert manifest["version"] == to_semver(__version__)
            assert manifest["author"]["name"] == MARKETPLACE_OWNER
            assert manifest["license"] == "MIT"

    def test_components_sit_at_the_plugin_root_not_under_claude_plugin(
        self, out_dir: Path
    ):
        """Claude Code only scans components at the plugin root."""
        for plugin_dir in _plugin_dirs(out_dir):
            manifest_dir = plugin_dir / ".claude-plugin"
            assert sorted(p.name for p in manifest_dir.iterdir()) == ["plugin.json"]

    def test_only_kitt_core_declares_an_mcp_server(self, out_dir: Path):
        with_mcp = [
            p.name for p in _plugin_dirs(out_dir) if (p / ".mcp.json").is_file()
        ]
        assert with_mcp == ["kitt-core"]

    def test_mcp_config_launches_the_shim_with_the_plugin_root_in_env(
        self, out_dir: Path
    ):
        config = _read_json(out_dir / "kitt-core" / ".mcp.json")
        server = config["mcpServers"]["kitt"]
        assert server["command"] == (
            "${CLAUDE_PLUGIN_ROOT}/scripts/bootstrap-serve.sh"
        )
        assert server["env"] == {"KITT_PLUGIN_ROOT": "${CLAUDE_PLUGIN_ROOT}"}
        assert (out_dir / "kitt-core" / "scripts" / "bootstrap-serve.sh").is_file()


class TestCatalogDrift:
    """The emitted tree IS the catalog, minus a declared exclusion list
    and modulo the declared tool-name rewrite."""

    def _expected_pairs(self, out_dir: Path) -> list[tuple[Path, Path]]:
        pairs: list[tuple[Path, Path]] = []
        for pack_dir in sorted(CATALOG_ROOT.iterdir()):
            if not pack_dir.is_dir():
                continue
            plugin_dir = out_dir / plugin_name_for_pack(pack_dir.name)
            if not plugin_dir.is_dir():
                continue
            for dirname in ("commands", "agents", "skills", "hooks", "scripts",
                            "templates", "data"):
                source_dir = pack_dir / dirname
                if not source_dir.is_dir():
                    continue
                for source in sorted(source_dir.rglob("*")):
                    rel = source.relative_to(pack_dir)
                    if not source.is_file():
                        continue
                    if source.name in EXCLUDED_FILE_NAMES:
                        continue
                    if any(part.startswith(".") for part in rel.parts):
                        continue
                    if "__pycache__" in rel.parts:
                        continue
                    if not REGISTRY.file_ships(pack_dir.name, rel.as_posix(), "claude"):
                        # The ledger keeps it out of the Claude tree (for
                        # example the Copilot-only code-simplifier agent).
                        continue
                    pairs.append((source, plugin_dir / rel))
        return pairs

    def test_every_catalog_file_is_emitted_with_only_the_declared_rewrite(
        self, out_dir: Path
    ):
        pairs = self._expected_pairs(out_dir)
        assert len(pairs) > 80, "catalog scan found suspiciously little"
        missing = [str(dest) for _src, dest in pairs if not dest.is_file()]
        assert not missing, f"not emitted: {missing[:5]}"
        differing = [
            str(dest)
            for src, dest in pairs
            if dest.read_bytes() != _expected_bytes(src)
        ]
        assert not differing, f"content drift: {differing[:5]}"

    def test_non_markdown_is_emitted_byte_identical(self, out_dir: Path):
        """The rewrite must not reach scripts, YAML or data fixtures."""
        pairs = [
            (src, dest)
            for src, dest in self._expected_pairs(out_dir)
            if src.suffix.lower() not in REWRITTEN_SUFFIXES
        ]
        assert pairs, "no non-markdown catalog files found; test is vacuous"
        differing = [
            str(dest)
            for src, dest in pairs
            if dest.read_bytes() != src.read_bytes()
        ]
        assert not differing, f"non-markdown drift: {differing[:5]}"

    def test_no_emitted_component_file_is_unaccounted_for(self, out_dir: Path):
        """Nothing appears in a plugin that did not come from the catalog."""
        expected = {dest for _src, dest in self._expected_pairs(out_dir)}
        generated = {
            out_dir / "README.md",
            out_dir / MARKER_NAME,
            out_dir / ".claude-plugin" / "marketplace.json",
            out_dir / "kitt-core" / ".mcp.json",
            out_dir / "kitt-core" / "data" / "roles.resolved.json",
        }
        for plugin_dir in _plugin_dirs(out_dir):
            generated.add(plugin_dir / ".claude-plugin" / "plugin.json")
        server_dir = out_dir / "kitt-core" / "server"

        unaccounted = [
            str(path)
            for path in out_dir.rglob("*")
            if path.is_file()
            and path not in expected
            and path not in generated
            and server_dir not in path.parents
            and path != out_dir / "kitt-core" / "scripts" / "bootstrap-serve.sh"
        ]
        assert not unaccounted, unaccounted[:5]

    def test_routing_eval_fixtures_are_never_shipped(self, out_dir: Path):
        """Dev-time fixtures for the slimming gate; useless to an install."""
        assert list(CATALOG_ROOT.rglob("routing-eval.jsonl")), (
            "catalog has no routing fixtures; this test would be vacuous"
        )
        assert not list(out_dir.rglob("routing-eval.jsonl"))

    def test_pack_readmes_are_not_shipped(self, out_dir: Path):
        """Pack-root READMEs document the retired `kitt add` install path."""
        assert (CATALOG_ROOT / "crew" / "README.md").is_file()
        assert not (out_dir / "kitt-crew" / "README.md").exists()

    def test_core_context_docs_are_gone(self, out_dir: Path):
        """`get_shared_context` retired in P1 and the unshipped docs it
        served were deleted on 2026-12-08; nothing may bring them back."""
        assert not (CATALOG_ROOT / "_core" / "context").exists()
        assert not (out_dir / "kitt-core" / "context").exists()

    def test_copilot_only_artifacts_stay_out_of_the_claude_tree(self, out_dir: Path):
        """The vendored code-simplifier and its license ship to Copilot
        only; Claude Code has the built-in /simplify."""
        assert (CATALOG_ROOT / "_core" / "agents" / "code-simplifier.md").is_file()
        assert not (out_dir / "kitt-core" / "agents").exists()
        assert not (out_dir / "kitt-core" / "data" / "third-party").exists()

    def test_skills_keep_their_kebab_case_directory_names(self, out_dir: Path):
        names = sorted(p.name for p in (out_dir / "kitt-core" / "skills").iterdir())
        assert "kitt-cross-harness-authoring" in names
        assert all(
            re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) for name in names
        ), names

    def test_every_emitted_skill_dir_holds_a_skill_md(self, out_dir: Path):
        for skills_dir in out_dir.glob("*/skills"):
            for skill_dir in skills_dir.iterdir():
                assert (skill_dir / "SKILL.md").is_file(), skill_dir


class TestToolNameRewrite:
    """The catalog spells tools ``mcp__kitt__x``; the runtime does not.

    A plugin-provided MCP server is namespaced
    ``mcp__plugin_<plugin>_<server-key>__<tool>``. An agent ``tools:``
    grant that does not match the runtime name grants nothing, silently:
    the tool is never offered and the agent reports success having
    written nothing. That is how the crew auditor's ``append_learnings``
    grant died, taking the CRAG write path with it. These tests pin the
    generator as the single place that knows the runtime name.
    """

    def test_prefix_is_derived_from_the_plugin_and_the_server_key(self):
        assert server_plugin_name() == "kitt-core"
        assert runtime_tool_prefix() == "mcp__plugin_kitt-core_kitt__"
        assert runtime_tool_prefix("kitt-elsewhere") == (
            "mcp__plugin_kitt-elsewhere_kitt__"
        )
        assert runtime_tool_prefix("p", "srv") == "mcp__plugin_p_srv__"

    def test_prefix_agrees_with_the_emitted_mcp_config(self, out_dir: Path):
        """The generator must not learn the server key in two places."""
        config = _read_json(out_dir / "kitt-core" / ".mcp.json")
        (server_key,) = config["mcpServers"].keys()
        assert server_key == MCP_SERVER_KEY
        assert runtime_tool_prefix() == f"mcp__plugin_kitt-core_{server_key}__"

    def test_rewrites_a_frontmatter_tools_list(self):
        source = (
            "---\nname: crew-auditor\ntools:\n  - Read\n"
            "  - mcp__kitt__append_learnings\n---\n"
        )
        assert rewrite_tool_names(source) == (
            "---\nname: crew-auditor\ntools:\n  - Read\n"
            "  - mcp__plugin_kitt-core_kitt__append_learnings\n---\n"
        )

    def test_rewrites_prose_including_backticked_and_bare_mentions(self):
        source = (
            "Call `mcp__kitt__detect_stack`, then mcp__kitt__write_kitt_yml.\n"
        )
        assert rewrite_tool_names(source) == (
            "Call `mcp__plugin_kitt-core_kitt__detect_stack`, then "
            "mcp__plugin_kitt-core_kitt__write_kitt_yml.\n"
        )

    def test_leaves_other_servers_alone(self):
        source = (
            '"matcher": "mcp__memory__.*"\n'
            "mcp__context7__resolve-library-id\n"
            "mcp__plugin_atlassian_atlassian__getJiraIssue\n"
            "mcp__ag-mcp__*\n"
        )
        assert rewrite_tool_names(source) == source

    def test_a_bare_prefix_mention_is_not_rewritten(self):
        """Prose about the naming scheme is not a tool reference."""
        source = "tools are named `mcp__kitt__` plus the tool name\n"
        assert rewrite_tool_names(source) == source

    def test_is_idempotent(self):
        once = rewrite_tool_names("`mcp__kitt__seed_learnings`")
        assert rewrite_tool_names(once) == once

    def test_no_source_form_survives_anywhere_in_the_emitted_tree(
        self, out_dir: Path
    ):
        """The end-to-end assertion: nothing ships the dead name.

        The bundled server SOURCE is exempt: ``build_plugins.py`` and
        ``converters.py`` discuss the source form in comments, and
        rewriting Python would be the generator editing itself.
        """
        server_src = out_dir / "kitt-core" / "server" / "src"
        offenders = [
            f"{path.relative_to(out_dir)}"
            for path in sorted(out_dir.rglob("*.md"))
            if server_src not in path.parents
            and SOURCE_TOOL_PREFIX in path.read_text(encoding="utf-8")
        ]
        assert not offenders, offenders

    def test_the_rewrite_actually_fired_on_the_real_catalog(self, out_dir: Path):
        """Guards the test above from passing because nothing matched."""
        prefix = runtime_tool_prefix()
        hits = [
            path.relative_to(out_dir)
            for path in sorted(out_dir.rglob("*.md"))
            if prefix in path.read_text(encoding="utf-8")
        ]
        assert len(hits) >= 5, hits

    def test_the_auditors_learnings_grant_is_live(self, out_dir: Path):
        """The specific grant whose silence killed the CRAG write path."""
        auditor = out_dir / "kitt-crew" / "agents" / "kitt-crew-auditor.md"
        text = auditor.read_text(encoding="utf-8")
        frontmatter = text.split("---")[1]
        assert (
            f"  - {runtime_tool_prefix()}append_learnings" in frontmatter
        ), frontmatter

    def test_non_core_plugins_get_the_core_plugins_prefix(self, out_dir: Path):
        """`kitt` is the marketplace's only server; every plugin calls it."""
        crew = out_dir / "kitt-crew"
        assert not (crew / ".mcp.json").exists()
        text = (crew / "agents" / "kitt-crew-auditor.md").read_text(
            encoding="utf-8"
        )
        assert "mcp__plugin_kitt-core_kitt__" in text
        assert "mcp__plugin_kitt-crew_kitt__" not in text


class TestCollisionDetection:
    def _plan(self, name: str, **kwargs: list[str]) -> PluginPlan:
        return PluginPlan(
            pack=name,
            name=name,
            description="d",
            keywords=[],
            commands=kwargs.get("commands", []),
            agents=kwargs.get("agents", []),
            skills=kwargs.get("skills", []),
        )

    def test_the_real_catalog_has_no_collisions(self):
        plans = plan_plugins(CATALOG_ROOT, REPO_ROOT / "catalog.yaml")
        check_collisions(plans)
        check_skill_descriptions(CATALOG_ROOT, plans)

    @pytest.mark.parametrize("kind", ["commands", "agents", "skills"])
    def test_a_shared_component_name_fails_generation(self, kind: str):
        plans = [
            self._plan("kitt-a", **{kind: ["kitt-thing"]}),
            self._plan("kitt-b", **{kind: ["kitt-thing"]}),
        ]
        with pytest.raises(PluginCollisionError) as excinfo:
            check_collisions(plans)
        message = str(excinfo.value)
        assert "kitt-thing" in message
        assert "kitt-a" in message and "kitt-b" in message
        assert kind[:-1] in message

    def test_distinct_names_pass(self):
        check_collisions(
            [
                self._plan("kitt-a", commands=["one"], skills=["s1"]),
                self._plan("kitt-b", commands=["two"], skills=["s2"]),
            ]
        )

    def test_duplicate_skill_descriptions_fail_generation(self, tmp_path: Path):
        catalog = tmp_path / "catalog"
        for pack, skill in (("a", "skill-one"), ("b", "skill-two")):
            skill_dir = catalog / pack / "skills" / skill
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                f"---\nname: {skill}\ndescription: Do the exact same thing\n---\n",
                encoding="utf-8",
            )
        plans = [
            self._plan("kitt-a", skills=["skill-one"]),
            self._plan("kitt-b", skills=["skill-two"]),
        ]
        with pytest.raises(PluginCollisionError) as excinfo:
            check_skill_descriptions(catalog, plans)
        assert "skill-one" in str(excinfo.value)


class TestPackSelection:
    def test_a_pack_with_no_components_is_skipped(self, tmp_path: Path):
        catalog = tmp_path / "catalog"
        (catalog / "empty-pack" / "templates").mkdir(parents=True)
        (catalog / "empty-pack" / "templates" / "t.md").write_text("x", "utf-8")
        real = catalog / "real-pack" / "commands"
        real.mkdir(parents=True)
        (real / "cmd.md").write_text("x", encoding="utf-8")

        plans = plan_plugins(catalog, tmp_path / "catalog.yaml")

        assert [plan.name for plan in plans] == ["kitt-real-pack"]


class TestServerBundle:
    def test_ships_a_lock_that_matches_its_pyproject(self, out_dir: Path):
        server_dir = out_dir / "kitt-core" / "server"
        assert (server_dir / SERVER_LOCK_NAME).is_file()
        result = subprocess.run(
            ["uv", "lock", "--check", "--project", str(server_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr

    def test_a_rebuild_carries_the_previous_lock_across_the_wipe(
        self, tmp_path: Path
    ):
        out = tmp_path / "marketplace"
        first = build_plugins(out, REPO_ROOT)
        lock = out / "kitt-core" / "server" / SERVER_LOCK_NAME
        marker = b"# sentinel: previous lock survives the wipe\n"
        lock.write_bytes(marker + lock.read_bytes())
        build_plugins(out, REPO_ROOT)
        assert first.out_dir == out
        assert lock.read_bytes().startswith(marker)

    def test_package_source_is_present(self, out_dir: Path):
        package = out_dir / "kitt-core" / "server" / "src" / "kitt"
        assert (package / "server.py").is_file()
        assert (package / "cli.py").is_file()
        assert (package / "tools" / "learnings.py").is_file()

    def test_no_dev_time_files_ride_along(self, out_dir: Path):
        server_dir = out_dir / "kitt-core" / "server"
        offenders = [
            str(path)
            for path in server_dir.rglob("*")
            if path.is_file()
            and (
                path.name.startswith("test_")
                or path.suffix in {".pyc", ".pyo"}
                or path.name == "routing-eval.jsonl"
                or "__pycache__" in path.parts
                or "evals" in path.parts
                or "tests" in path.parts
            )
        ]
        assert not offenders, offenders[:5]

    def test_pyproject_declares_runtime_deps_and_the_entry_points(
        self, out_dir: Path
    ):
        text = (out_dir / "kitt-core" / "server" / "pyproject.toml").read_text(
            encoding="utf-8"
        )
        for dep in SERVER_DEPENDENCIES:
            assert f'"{dep}"' in text
        assert f'{SERVER_ENTRY_POINT} = "kitt.cli:serve"' in text
        # scripts/approve-reqs.sh runs `kitt approve-reqs` from this bundle.
        assert 'kitt = "kitt.cli:main"' in text
        assert to_semver(__version__) in text
        # The embeddings deps ship deliberately (Phase 1): the local
        # semantic-search provider is the default and must work out of
        # the box.
        assert "fastembed" in text
        assert "numpy" in text
        # The dev extra is dev-time weight; a plugin install must not
        # resolve pytest or mypy. The bedrock extra is opt-in; boto3
        # must not ship either.
        assert "pytest" not in text
        assert "mypy" not in text
        assert "boto3" not in text

    def test_bundled_dependencies_match_the_source_project(self):
        """The bundle's deps are a hand-maintained copy; catch the drift.

        The bundle ships the base runtime dependencies PLUS the
        ``embeddings`` extra's pins (Phase 1 decision: the local
        semantic-search provider works out of the box), so the
        lockstep shape is base + embeddings, exactly and in order.
        """
        text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        base_block = re.search(r"^dependencies = \[(.*?)^\]", text, re.S | re.M)
        assert base_block, "could not find the dependencies block in pyproject.toml"
        embeddings_block = re.search(r"^embeddings = \[(.*?)^\]", text, re.S | re.M)
        assert embeddings_block, (
            "could not find the embeddings extra block in pyproject.toml"
        )
        declared = re.findall(r'"([^"]+)"', base_block.group(1)) + re.findall(
            r'"([^"]+)"', embeddings_block.group(1)
        )
        assert list(SERVER_DEPENDENCIES) == declared

    def test_pyproject_caps_python_at_the_declared_range(self, out_dir: Path):
        """Without an upper bound, uv builds the venv on whatever Python is
        the machine's default, and a CPython newer than the lock's wheels
        fails the first launch outright."""
        text = (out_dir / "kitt-core" / "server" / "pyproject.toml").read_text(
            encoding="utf-8"
        )
        assert f'requires-python = "{SERVER_REQUIRES_PYTHON}"' in text
        assert re.search(r"<\s*3\.\d+", SERVER_REQUIRES_PYTHON), (
            "SERVER_REQUIRES_PYTHON must carry an upper bound"
        )

    def test_source_project_declares_the_same_python_range(self):
        """The ``embeddings`` extra pulls in the same wheels-only
        onnxruntime, so the source project is bound by the same range."""
        text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        declared = re.search(r'^requires-python = "([^"]+)"', text, re.M)
        assert declared, "could not find requires-python in pyproject.toml"
        assert declared.group(1) == SERVER_REQUIRES_PYTHON

    def test_runtime_resources_are_bundled(self, out_dir: Path):
        resources = out_dir / "kitt-core" / "server" / "resources"
        assert (resources / "catalog.yaml").is_file()
        for parts in BUNDLED_RESOURCES:
            assert resources.joinpath(*parts).is_dir()
        assert (
            resources / "crew" / "templates" / "by-stack" / "fastapi" / "coder-spec.md"
        ).is_file()
        assert (
            resources / "crew" / "data" / "learnings-seed" / "fastapi.md"
        ).is_file()

    def test_bundled_resources_match_the_catalog(self, out_dir: Path):
        resources = out_dir / "kitt-core" / "server" / "resources"
        for parts in BUNDLED_RESOURCES:
            source_dir = CATALOG_ROOT.joinpath(*parts)
            for source in sorted(source_dir.rglob("*")):
                if not source.is_file():
                    continue
                dest = resources.joinpath(*parts, *source.relative_to(source_dir).parts)
                assert dest.is_file(), dest
                # Markdown here reaches a model through
                # ``get_pack_template``, so it carries the same rewrite
                # as the component tree.
                assert dest.read_bytes() == _expected_bytes(source), dest


@pytest.fixture(scope="module")
def shim(out_dir: Path) -> Path:
    return out_dir / "kitt-core" / "scripts" / "bootstrap-serve.sh"


class TestBootstrapShim:
    def test_is_executable(self, shim: Path):
        assert shim.stat().st_mode & 0o111, "shim must be executable"

    def test_is_valid_bash(self, shim: Path):
        result = subprocess.run(
            ["bash", "-n", str(shim)], capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr

    def test_execs_uv_against_the_bundled_server(self, shim: Path):
        text = shim.read_text(encoding="utf-8")
        assert text.startswith("#!/usr/bin/env bash\n")
        assert f'exec uv run --project "$plugin_root/server" {SERVER_ENTRY_POINT}' in text

    def test_prints_per_os_install_lines_when_uv_is_missing(self, shim: Path):
        text = shim.read_text(encoding="utf-8")
        assert "astral.sh/uv/install.ps1" in text
        assert "winget install astral-sh.uv" in text
        assert "brew install uv" in text
        assert "astral.sh/uv/install.sh" in text
        assert "exit 1" in text

    def test_missing_uv_exits_nonzero_with_guidance(self, shim: Path, tmp_path: Path):
        """Run the real shim with a PATH that has bash but no uv."""
        result = subprocess.run(
            [str(shim)],
            capture_output=True,
            text=True,
            env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        )
        assert result.returncode == 1
        assert "uv was not found" in result.stderr
        assert "brew install uv" in result.stderr


class TestMarkerFile:
    def test_marker_records_the_generator_and_version(self, out_dir: Path):
        marker = _read_json(out_dir / MARKER_NAME)
        assert marker["generator"] == "kitt build-plugins"
        assert marker["generator_version"] == to_semver(__version__)
        assert marker["marketplace"] == MARKETPLACE_NAME

    def test_marker_carries_no_timestamp(self, out_dir: Path):
        """A timestamp would make every regeneration a diff."""
        assert "date" not in (out_dir / MARKER_NAME).read_text(encoding="utf-8")


class TestReporting:
    def test_report_names_every_plugin_and_the_server(self, built: BuildResult):
        report = format_build_report(built)
        for plan in built.plugins:
            assert plan.name in report
        assert "bundled MCP server" in report
        assert str(built.file_count) in report

    def test_singular_counts_read_correctly(self, built: BuildResult):
        assert "1 skills" not in format_build_report(built)


class TestRepoRootDiscovery:
    def test_finds_the_repo_root_from_the_installed_module(self):
        assert find_repo_root() == REPO_ROOT


def _tree_bytes(root: Path) -> dict[str, bytes]:
    """Every file under ``root`` keyed by POSIX relative path."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture(scope="module")
def hosted(tmp_path_factory: pytest.TempPathFactory) -> BuildResult:
    """One hosted build for the whole module, like ``built`` above."""
    root = tmp_path_factory.mktemp("hosted-repo")
    return build_plugins(root / "plugins", REPO_ROOT, marketplace_root=root)


class TestHostedLayout:
    """``marketplace_root`` hosts the manifest above the plugin tree.

    A marketplace served from git needs ``.claude-plugin/marketplace.json``
    at the repo root with sources that point down into the generated
    tree. The tree itself must not change shape, or the self-contained
    tests above would be testing something nobody installs.
    """

    def test_manifest_lands_under_the_root_not_inside_the_tree(
        self, hosted: BuildResult
    ):
        root = hosted.out_dir.parent
        assert hosted.manifest_path == root / ".claude-plugin" / "marketplace.json"
        assert hosted.manifest_path.is_file()
        assert not (hosted.out_dir / ".claude-plugin").exists()

    def test_sources_resolve_from_the_root_into_the_tree(self, hosted: BuildResult):
        assert hosted.manifest_path is not None
        root = hosted.manifest_path.parents[1]
        manifest = _read_json(hosted.manifest_path)
        assert manifest["name"] == MARKETPLACE_NAME
        for entry in manifest["plugins"]:
            assert entry["source"] == f"./plugins/{entry['name']}"
            assert (root / entry["source"] / ".claude-plugin" / "plugin.json").is_file()

    def test_the_tree_is_byte_identical_to_a_self_contained_build(
        self, hosted: BuildResult, built: BuildResult
    ):
        manifest_rel = ".claude-plugin/marketplace.json"
        self_contained = _tree_bytes(built.out_dir)
        self_contained.pop(manifest_rel)
        assert _tree_bytes(hosted.out_dir) == self_contained

    def test_only_the_manifest_is_written_outside_the_tree(self, hosted: BuildResult):
        root = hosted.out_dir.parent
        assert sorted(p.name for p in root.iterdir()) == [".claude-plugin", "plugins"]
        assert [p.name for p in (root / ".claude-plugin").iterdir()] == [
            "marketplace.json"
        ]

    def test_refuses_an_out_dir_outside_the_root(self, tmp_path: Path):
        with pytest.raises(BuildPluginsError, match="must sit inside"):
            build_plugins(
                tmp_path / "elsewhere", REPO_ROOT, marketplace_root=tmp_path / "root"
            )
        assert not (tmp_path / "elsewhere").exists()

    def test_a_root_equal_to_out_is_the_self_contained_layout(self, tmp_path: Path):
        out = tmp_path / "marketplace"
        result = build_plugins(out, REPO_ROOT, marketplace_root=out)
        assert result.manifest_path == out / ".claude-plugin" / "marketplace.json"
        manifest = _read_json(result.manifest_path)
        assert all(e["source"] == f"./{e['name']}" for e in manifest["plugins"])

    def test_report_names_the_manifest_only_when_it_is_outside_the_tree(
        self, hosted: BuildResult, built: BuildResult
    ):
        assert str(hosted.manifest_path) in format_build_report(hosted)
        assert "marketplace manifest:" not in format_build_report(built)


class TestCommittedTreeIsCurrent:
    """A committed ``plugins/`` tree must never lag the catalog.

    Hosting the marketplace from git means the generated tree is checked
    in. This test is the drift gate: it rebuilds into a scratch root and
    demands byte equality with what is committed. It skips, rather than
    passes, in a checkout that hosts nothing.
    """

    def test_committed_plugins_match_a_fresh_build(self, tmp_path: Path):
        committed = REPO_ROOT / "plugins"
        committed_manifest = REPO_ROOT / ".claude-plugin" / "marketplace.json"
        if not (committed / MARKER_NAME).is_file():
            pytest.skip("this checkout does not host a committed plugins/ tree")

        root = tmp_path / "repo"
        result = build_plugins(root / "plugins", REPO_ROOT, marketplace_root=root)

        fresh = _tree_bytes(result.out_dir)
        stale = _tree_bytes(committed)
        assert sorted(fresh) == sorted(stale), (
            "committed plugins/ has a different file set than a fresh build; "
            f"rerun `{CLI_PROG} build-plugins --out plugins --marketplace-root .`"
        )
        # The lock is resolved against the registry, not derived from the
        # catalog, so a scratch build may legitimately pin newer versions
        # than the committed one. Its own check follows.
        lock_rel = f"{server_plugin_name()}/server/{SERVER_LOCK_NAME}"
        changed = [
            rel for rel in fresh if rel != lock_rel and fresh[rel] != stale[rel]
        ]
        assert not changed, f"committed plugins/ is stale: {changed[:10]}"
        assert result.manifest_path is not None
        assert result.manifest_path.read_bytes() == committed_manifest.read_bytes()

    def test_committed_lock_satisfies_the_committed_pyproject(self):
        server_dir = REPO_ROOT / "plugins" / server_plugin_name() / "server"
        if not (server_dir / SERVER_LOCK_NAME).is_file():
            pytest.skip("this checkout does not host a committed plugins/ tree")
        result = subprocess.run(
            ["uv", "lock", "--check", "--project", str(server_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


    def test_committed_lock_has_wheels_for_every_python_in_range(self):
        """The declared range and dependency markers must not outrun the lock.

        A locked package that ships no sdist can only install from a
        wheel. For every CPython minor inside ``SERVER_REQUIRES_PYTHON``
        and every platform below, walk the lock's dependency graph from
        the server (following markers, versions, and extras exactly as
        uv would) and require a compatible wheel for each wheels-only
        package reached. onnxruntime sets the limits today: it dropped
        macOS Intel and macOS 13 wheels at 1.24 and has no cp315 wheel,
        which is what ``SERVER_DEPENDENCIES``' markers and the upper
        Python bound route around.
        """
        tomllib = pytest.importorskip("tomllib")
        from packaging.markers import Marker
        from packaging.specifiers import SpecifierSet

        lock_path = (
            REPO_ROOT / "plugins" / server_plugin_name() / "server" / SERVER_LOCK_NAME
        )
        if not lock_path.is_file():
            pytest.skip("this checkout does not host a committed plugins/ tree")
        lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))

        spec = SpecifierSet(SERVER_REQUIRES_PYTHON)
        minors = [m for m in range(30) if f"3.{m}.0" in spec]
        assert minors, f"no CPython 3.x minor satisfies {SERVER_REQUIRES_PYTHON}"

        def manylinux_ok(tag: str, arch: str) -> bool:
            legacy = {"manylinux1", "manylinux2010", "manylinux2014"}
            if tag in {f"{name}_{arch}" for name in legacy}:
                return True
            m = re.fullmatch(rf"manylinux_(\d+)_(\d+)_{arch}", tag)
            return bool(m) and (int(m[1]), int(m[2])) <= (2, 28)

        def macos_ok(tag: str, arch: str, major: int) -> bool:
            m = re.fullmatch(r"macosx_(\d+)_(\d+)_(\w+)", tag)
            return bool(m) and int(m[1]) <= major and m[3] in {arch, "universal2"}

        # name, marker environment, platform-tag check
        platforms = [
            ("linux x86_64", ("linux", "x86_64", "Linux", "6.8.0"),
             lambda t: manylinux_ok(t, "x86_64")),
            ("linux aarch64", ("linux", "aarch64", "Linux", "6.8.0"),
             lambda t: manylinux_ok(t, "aarch64")),
            ("windows amd64", ("win32", "AMD64", "Windows", "10"),
             lambda t: t == "win_amd64"),
            ("windows arm64", ("win32", "ARM64", "Windows", "10"),
             lambda t: t == "win_arm64"),
            ("macOS 13 arm64", ("darwin", "arm64", "Darwin", "22.6.0"),
             lambda t: macos_ok(t, "arm64", 13)),
            ("macOS 14 arm64", ("darwin", "arm64", "Darwin", "23.6.0"),
             lambda t: macos_ok(t, "arm64", 14)),
            ("macOS 13 x86_64", ("darwin", "x86_64", "Darwin", "22.6.0"),
             lambda t: macos_ok(t, "x86_64", 13)),
        ]

        def installs(wheel_url: str, minor: int, platform_ok) -> bool:
            python_tag, abi_tag, plat_tag = (
                wheel_url.rsplit("/", 1)[1][:-4].split("-")[-3:]
            )
            if plat_tag != "any" and not any(
                platform_ok(t) for t in plat_tag.split(".")
            ):
                return False
            for tag in python_tag.split("."):
                if tag in {"py3", f"cp3{minor}"} and abi_tag in {"none", "abi3", f"cp3{minor}"}:
                    return True
                if abi_tag == "abi3" and re.fullmatch(r"cp3\d+", tag) and int(tag[3:]) <= minor:
                    return True
            return False

        by_name: dict[str, list[dict]] = {}
        for pkg in lock["package"]:
            by_name.setdefault(pkg["name"], []).append(pkg)
        roots = [
            p for p in lock["package"]
            if "editable" in p["source"] or "virtual" in p["source"]
        ]
        assert len(roots) == 1, "expected the server as the lock's one local package"
        assert any(
            pkg["name"] == "onnxruntime" and "sdist" not in pkg for pkg in lock["package"]
        )

        missing = []
        for minor in minors:
            for name, (sys_platform, machine, system, release), platform_ok in platforms:
                env = {
                    "python_version": f"3.{minor}",
                    "python_full_version": f"3.{minor}.0",
                    "sys_platform": sys_platform,
                    "platform_machine": machine,
                    "platform_system": system,
                    "platform_release": release,
                    "os_name": "nt" if sys_platform == "win32" else "posix",
                    "implementation_name": "cpython",
                    "platform_python_implementation": "CPython",
                }
                seen: set[tuple[str, str]] = set()
                queue = [(roots[0], ())]
                while queue:
                    pkg, extras = queue.pop()
                    key = (pkg["name"], pkg["version"])
                    edges = list(pkg.get("dependencies", []))
                    for extra in extras:
                        edges += pkg.get("optional-dependencies", {}).get(extra, [])
                    if key in seen and not extras:
                        continue
                    seen.add(key)
                    if (
                        "registry" in pkg["source"]
                        and "sdist" not in pkg
                        and not any(installs(w["url"], minor, platform_ok) for w in pkg["wheels"])
                    ):
                        missing.append(f"{pkg['name']} {pkg['version']} on 3.{minor} {name}")
                    for dep in edges:
                        if "marker" in dep and not Marker(dep["marker"]).evaluate(env):
                            continue
                        candidates = [
                            p for p in by_name[dep["name"]]
                            if "version" not in dep or p["version"] == dep["version"]
                        ]
                        assert len(candidates) == 1, f"ambiguous lock edge {dep}"
                        queue.append((candidates[0], tuple(dep.get("extra", ()))))
        assert not missing, (
            f"{SERVER_REQUIRES_PYTHON} and the dependency markers cover "
            f"environments the lock cannot install: {missing}"
        )


# ---------------------------------------------------------------------------
# The GitHub Copilot CLI tree
# ---------------------------------------------------------------------------

COPILOT_MANIFEST_REL = Path(".github") / "plugin"


@pytest.fixture(scope="module")
def copilot_hosted(tmp_path_factory: pytest.TempPathFactory) -> BuildResult:
    """A hosted build of both trees, the layout this repo commits."""
    root = tmp_path_factory.mktemp("copilot-repo")
    return build_plugins(
        root / "plugins",
        REPO_ROOT,
        marketplace_root=root,
        copilot_out=root / "plugins-copilot",
    )


@pytest.fixture(scope="module")
def copilot_dir(copilot_hosted: BuildResult) -> Path:
    assert copilot_hosted.copilot is not None
    return copilot_hosted.copilot.out_dir


def _catalog_components(kind: str) -> list[tuple[str, Path]]:
    """(plugin name, source) for every catalog command or agent."""
    return [
        (plugin_name_for_pack(p.parent.parent.name), p)
        for p in sorted(CATALOG_ROOT.glob(f"*/{kind}/*.md"))
    ]


class TestCopilotTree:
    """The converters are wired into the build, and the output is exactly
    what they produce: no more, no less, no hand-written drift."""

    def test_same_plugins_as_the_claude_tree(
        self, copilot_hosted: BuildResult, copilot_dir: Path
    ):
        claude = [p.name for p in copilot_hosted.plugins]
        assert copilot_hosted.copilot is not None
        assert [p.name for p in copilot_hosted.copilot.plugins] == claude
        for name in claude:
            manifest = _read_json(
                copilot_dir / name / COPILOT_MANIFEST_REL / "plugin.json"
            )
            assert manifest["name"] == name
            assert manifest["version"] == to_semver(__version__)
            assert not (copilot_dir / name / ".claude-plugin").exists()

    def test_agents_are_the_converter_output(self, copilot_dir: Path):
        from kitt.build_plugins import copilot_rewrite_tool_names
        from kitt.converters import is_convertible, to_copilot_agent

        emitted = 0
        for plugin, source in _catalog_components("agents"):
            dest = copilot_dir / plugin / "agents" / f"{source.stem}.agent.md"
            if not is_convertible(source.stem, "agent", cli="copilot"):
                assert not dest.exists(), dest
                continue
            expected = copilot_rewrite_tool_names(
                to_copilot_agent(source.read_text(encoding="utf-8"), source.stem)
            )
            assert dest.read_text(encoding="utf-8") == expected, dest
            emitted += 1
        # 6 crew + 6 stack agents + the vendored code-simplifier.
        assert emitted >= 13
        assert (copilot_dir / "kitt-core" / "agents" / "code-simplifier.agent.md").is_file()
        assert (
            copilot_dir / "kitt-core" / "data" / "third-party" / "code-simplifier" / "LICENSE"
        ).is_file()

    def test_commands_ship_as_converter_generated_skills(self, copilot_dir: Path):
        from kitt.build_plugins import copilot_rewrite_tool_names
        from kitt.converters import is_convertible, to_copilot_skill

        emitted = skipped = 0
        for plugin, source in _catalog_components("commands"):
            dest = copilot_dir / plugin / "skills" / source.stem / "SKILL.md"
            if not is_convertible(source.stem, "command", cli="copilot"):
                assert not dest.exists(), dest
                skipped += 1
                continue
            expected = copilot_rewrite_tool_names(
                to_copilot_skill(source.read_text(encoding="utf-8"), source.stem)
            )
            assert dest.read_text(encoding="utf-8") == expected, dest
            emitted += 1
        # Every live command is a hook configurator since the generic
        # commands and the Skill-tool aliases were retired on 2026-12-08,
        # and every hook configurator ships to Copilot CLI as a skill.
        convertible = [
            s.stem
            for _p, s in _catalog_components("commands")
            if is_convertible(s.stem, "command", cli="copilot")
        ]
        assert emitted == len(convertible)
        assert emitted >= 4, "the kitt-configure-* commands ship to Copilot"

    def test_hook_configure_skills_carry_only_copilot_instructions(
        self, copilot_dir: Path
    ):
        """The Claude block is dropped, the Copilot block kept, and no
        Claude registration instruction leaks into a Copilot skill."""
        skills = sorted(copilot_dir.glob("kitt-core/skills/kitt-configure-*/SKILL.md"))
        assert len(skills) == 5, skills
        for path in skills:
            text = path.read_text(encoding="utf-8")
            assert "--harness copilot" in text, path
            assert "${CLAUDE_PLUGIN_ROOT}" not in text, path
            assert "--cli claude" not in text, path
            assert "{{" not in text, path
            assert "disable-model-invocation: true" in text, path

    def test_catalog_skills_carry_only_the_tool_rename_and_role_resolution(
        self, copilot_dir: Path
    ):
        from kitt.build_plugins import copilot_rewrite_tool_names

        checked = 0
        for pack_dir in sorted(CATALOG_ROOT.iterdir()):
            for dirname in ("skills", "scripts", "templates", "data"):
                for source in sorted((pack_dir / dirname).rglob("*")):
                    if not source.is_file() or source.name in EXCLUDED_FILE_NAMES:
                        continue
                    rel = source.relative_to(pack_dir)
                    if any(p.startswith(".") or p == "__pycache__" for p in rel.parts):
                        continue
                    dest = copilot_dir / plugin_name_for_pack(pack_dir.name) / rel
                    if source.suffix.lower() == ".md":
                        expected = copilot_rewrite_tool_names(
                            _copilot_resolve(source.read_text(encoding="utf-8"))
                        ).encode("utf-8")
                    else:
                        expected = source.read_bytes()
                    assert dest.read_bytes() == expected, dest
                    checked += 1
        assert checked > 60

    def test_hook_source_ships_to_copilot_and_is_inert(self, copilot_dir: Path):
        """kitt-core carries every hook (manifest, handler, harness adapter),
        and no ``hooks.json``: Copilot auto-loads a plugin's ``hooks.json``
        / ``hooks/hooks.json``, and kitt hooks must be registered per
        project by the configure skills, never globally by install."""
        hooks = copilot_dir / "kitt-core" / "hooks"
        names = {p.name for p in hooks.iterdir()}
        for hook in (
            "approval-guard",
            "capture-skill-trigger",
            "git-branch-guard",
            "prompt-log",
            "token-usage",
        ):
            assert f"{hook}.HOOK.yaml" in names, hook
        assert "kitt_hook_harness.py" in names
        assert "git-branch-guard.sh" in names
        assert not (copilot_dir / "kitt-core" / "hooks.json").exists()
        assert "hooks.json" not in names
        assert [p.parent.name for p in copilot_dir.glob("*/hooks")] == ["kitt-core"]

    def test_no_claude_form_tool_name_survives(self, copilot_dir: Path):
        offenders = []
        for path in copilot_dir.rglob("*.md"):
            text = path.read_text(encoding="utf-8")
            if re.search(r"mcp__kitt__[a-z]|mcp__plugin_kitt-core_kitt__", text):
                offenders.append(str(path))
        assert not offenders, offenders[:5]

    def test_the_tool_rename_fired(self, copilot_dir: Path):
        agent = copilot_dir / "kitt-crew" / "agents" / "kitt-crew-auditor.agent.md"
        assert f"{MCP_SERVER_KEY}/" in agent.read_text(encoding="utf-8")

    def test_only_kitt_core_declares_the_server(self, copilot_dir: Path):
        configs = sorted(copilot_dir.glob("*/.mcp.json"))
        assert [p.parent.name for p in configs] == ["kitt-core"]
        server = _read_json(configs[0])["mcpServers"][MCP_SERVER_KEY]
        assert server["command"] == "bash"
        assert server["args"] == ["${PLUGIN_ROOT}/scripts/bootstrap-serve.sh"]
        assert server["env"] == {"KITT_PLUGIN_ROOT": "${PLUGIN_ROOT}"}
        assert (copilot_dir / "kitt-core" / "scripts" / "bootstrap-serve.sh").is_file()

    def test_server_bundle_and_lock_match_the_claude_tree(
        self, copilot_hosted: BuildResult, copilot_dir: Path
    ):
        claude_server = copilot_hosted.out_dir / "kitt-core" / "server"
        copilot_server = copilot_dir / "kitt-core" / "server"
        assert (copilot_server / SERVER_LOCK_NAME).read_bytes() == (
            claude_server / SERVER_LOCK_NAME
        ).read_bytes()
        assert (copilot_server / "src" / "kitt" / "server.py").is_file()

    def test_marketplace_lands_under_github_plugin(
        self, copilot_hosted: BuildResult, copilot_dir: Path
    ):
        root = copilot_dir.parent
        assert copilot_hosted.copilot is not None
        manifest_path = root / COPILOT_MANIFEST_REL / "marketplace.json"
        assert copilot_hosted.copilot.manifest_path == manifest_path
        manifest = _read_json(manifest_path)
        assert manifest["name"] == MARKETPLACE_NAME
        for entry in manifest["plugins"]:
            assert entry["source"] == f"./plugins-copilot/{entry['name']}"
            plugin = root / entry["source"]
            assert (plugin / COPILOT_MANIFEST_REL / "plugin.json").is_file()

    def test_the_claude_tree_is_unchanged_by_the_copilot_build(
        self, copilot_hosted: BuildResult, hosted: BuildResult
    ):
        assert _tree_bytes(copilot_hosted.out_dir) == _tree_bytes(hosted.out_dir)

    def test_refuses_overlapping_output_dirs(self, tmp_path: Path):
        out = tmp_path / "plugins"
        with pytest.raises(BuildPluginsError, match="must not overlap"):
            build_plugins(out, REPO_ROOT, copilot_out=out / "copilot")
        assert not out.exists()

    def test_refuses_an_unmarked_copilot_dir(self, tmp_path: Path):
        target = tmp_path / "copilot"
        target.mkdir()
        (target / "keep.txt").write_text("x", encoding="utf-8")
        with pytest.raises(UnsafeOutputDirError):
            build_plugins(tmp_path / "plugins", REPO_ROOT, copilot_out=target)
        assert (target / "keep.txt").is_file()

    def test_report_names_the_copilot_tree(self, copilot_hosted: BuildResult):
        report = format_build_report(copilot_hosted)
        assert "Copilot CLI plugins" in report
        assert "kitt-crew: 6 agents, 1 skill" in report


class TestCommittedCopilotTreeIsCurrent:
    """The Copilot twin of :class:`TestCommittedTreeIsCurrent`."""

    def test_committed_copilot_plugins_match_a_fresh_build(self, tmp_path: Path):
        committed = REPO_ROOT / "plugins-copilot"
        committed_manifest = REPO_ROOT / COPILOT_MANIFEST_REL / "marketplace.json"
        if not (committed / MARKER_NAME).is_file():
            pytest.skip("this checkout does not host a committed plugins-copilot/ tree")

        root = tmp_path / "repo"
        result = build_plugins(
            root / "plugins",
            REPO_ROOT,
            marketplace_root=root,
            copilot_out=root / "plugins-copilot",
        )
        assert result.copilot is not None

        fresh = _tree_bytes(result.copilot.out_dir)
        stale = _tree_bytes(committed)
        assert sorted(fresh) == sorted(stale), (
            "committed plugins-copilot/ has a different file set than a fresh "
            f"build; rerun `{CLI_PROG} build-plugins --out plugins "
            "--marketplace-root .`"
        )
        lock_rel = f"{server_plugin_name()}/server/{SERVER_LOCK_NAME}"
        changed = [
            rel for rel in fresh if rel != lock_rel and fresh[rel] != stale[rel]
        ]
        assert not changed, f"committed plugins-copilot/ is stale: {changed[:10]}"
        assert result.copilot.manifest_path.read_bytes() == (
            committed_manifest.read_bytes()
        )

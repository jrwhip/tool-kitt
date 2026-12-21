"""The role registry: catalog/roles.yaml, catalog/artifacts.yaml, kitt.roles.

Catalog prose that hands work to another artifact names a role
(``{{role:skill-authoring}}``) and the build resolves it per harness.
These tests are what make a provider swap or a retirement safe: they
fail the suite on anything left dangling, in source or in either
generated tree.

- T1 the registry is valid; every role has a chain for both harnesses
  that ends in a terminal provider.
- T2 every token in the catalog resolves on every harness its file
  ships to; no token survives in either generated tree.
- T3 no raw ``kitt-*``, ``/kitt-*``, ``Skill(...)`` or ``subagent_type=``
  reference to a missing or retired artifact anywhere in catalog/, src/,
  docs/, evals/, README.md or catalog.yaml.
- T4 per-tree closure: every kitt name in ``plugins/`` exists in
  ``plugins/``; the same for ``plugins-copilot/``.
- T5 no raw official-provider names (the roles.yaml candidates) in
  catalog prose; they must arrive through tokens.
- T6 the ledger is append-only, and a retired artifact's roles still
  resolve on every harness.
- T7 no tokens where the build never resolves them: raw-served
  templates and data, non-markdown files, unshipped markdown, and
  frontmatter that routing scanners read raw.
- T9 conversion_manifest.py's tier tables agree with the ledger.

T8 (per-harness routing evals with ``expected_role`` fixtures) is not
implemented yet: routing fixtures still name catalog skills. Where a
role's Claude Code primary is external, fixtures name the kitt artifact
in its chain (see docs/role-registry.md).
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from kitt.build_plugins import (
    AUXILIARY_DIRS,
    BUNDLED_RESOURCES,
    COMPONENT_DIRS,
    REWRITTEN_SUFFIXES,
    plan_plugins,
    plugin_name_for_pack,
    scope_plan,
)
from kitt.conversion_manifest import (
    AGENT_TIERS,
    COMMAND_TIERS,
    SKILL_WRAPPER_COMMANDS,
)
from kitt.converters import is_convertible, parse_claude
from kitt.copilot_plugins import plan_copilot_plugin
from kitt.roles import (
    FORMS,
    HARNESSES,
    TOKEN_RE,
    RoleRegistry,
    RoleRegistryError,
    load_registry,
    roles_in,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG_ROOT = REPO_ROOT / "catalog"
CLAUDE_TREE = REPO_ROOT / "plugins"
COPILOT_TREE = REPO_ROOT / "plugins-copilot"

REGISTRY = load_registry(CATALOG_ROOT)

_TOKEN_START = "{{role"


def _rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _shipped_markdown() -> list[tuple[Path, str, str]]:
    """(path, pack, pack-relative path) for every markdown file the
    build emits and therefore resolves."""
    out = []
    for pack_dir in sorted(p for p in CATALOG_ROOT.iterdir() if p.is_dir()):
        for dirname in (*COMPONENT_DIRS, *AUXILIARY_DIRS):
            for path in sorted((pack_dir / dirname).rglob("*")):
                if path.is_file() and path.suffix.lower() in REWRITTEN_SUFFIXES:
                    rel = path.relative_to(pack_dir).as_posix()
                    if any(part.startswith(".") for part in rel.split("/")):
                        continue
                    out.append((path, pack_dir.name, rel))
    return out


SHIPPED_MARKDOWN = _shipped_markdown()


# ===========================================================================
# T1. The registry is valid
# ===========================================================================


class TestRegistryIsValid:
    def test_the_real_registry_loads(self):
        assert len(REGISTRY.roles) >= 20
        assert len(REGISTRY.artifacts) >= 60

    def test_every_role_has_a_terminal_chain_on_every_harness(self):
        for role in REGISTRY.roles.values():
            for harness in HARNESSES:
                chain = role.providers[harness]
                assert chain, (role.id, harness)
                assert chain[-1].is_terminal(), (role.id, harness)

    def test_every_role_renders_its_display_and_chain_forms(self):
        for role_id in REGISTRY.roles:
            for harness in HARNESSES:
                assert REGISTRY.render(role_id, "display", harness)
                chain = REGISTRY.render(role_id, "chain", harness)
                primary = REGISTRY.primary(role_id, harness)
                if REGISTRY.effective_kind(primary) == "docs":
                    # A docs primary states a fact as its own sentence.
                    text = (primary.text or "").strip()
                    assert chain.startswith(text[:1].upper() + text[1:]), (
                        role_id,
                        harness,
                    )
                else:
                    assert chain.startswith("Use "), (role_id, harness)

    def test_every_catalog_component_is_in_the_ledger(self):
        from kitt.roles import scan_catalog_artifacts

        found = scan_catalog_artifacts(CATALOG_ROOT)
        assert set(found) <= set(REGISTRY.artifacts)

    def test_agents_carry_their_dispatch_names(self):
        assert REGISTRY.artifacts["code-simplifier"].dispatch == "code-simplifier"
        assert REGISTRY.artifacts["kitt-crew-auditor"].dispatch == "crew-auditor"

    def test_hooks_own_their_handler_and_extra_files(self):
        owner = REGISTRY.owner_of("_core", "hooks/token-usage-report.py")
        assert owner is not None and owner.name == "token-usage"
        owner = REGISTRY.owner_of("_core", "hooks/git-branch-guard.sh")
        assert owner is not None and owner.name == "git-branch-guard"
        assert REGISTRY.owner_of("_core", "hooks/README.md") is None


def _write_registry(
    root: Path, roles: dict, artifacts: dict, *, skills: list[tuple[str, str]] = ()
) -> Path:
    """A synthetic catalog: ``skills`` is (pack, name) pairs to create."""
    catalog = root / "catalog"
    for pack, name in skills:
        skill_dir = catalog / pack / "skills" / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {name} does a distinct thing\n---\n"
            f"Body of {name}. Hand off to {{{{role:other}}}}.\n",
            encoding="utf-8",
        )
    catalog.mkdir(parents=True, exist_ok=True)
    (catalog / "roles.yaml").write_text(
        yaml.safe_dump(
            {"schema": 1, "harnesses": list(HARNESSES), "roles": roles},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (catalog / "artifacts.yaml").write_text(
        yaml.safe_dump({"schema": 1, "artifacts": artifacts}, sort_keys=False),
        encoding="utf-8",
    )
    return catalog


def _skill_chain(name: str) -> dict:
    return {h: [{"kind": "skill", "artifact": name}] for h in HARNESSES}


class TestRegistryRejects:
    """Each validation rule fails loudly, naming what is wrong."""

    def _load(self, tmp_path: Path, roles: dict, artifacts: dict, skills=()):
        catalog = _write_registry(tmp_path, roles, artifacts, skills=list(skills))
        return load_registry(catalog)

    def _base(self):
        roles = {"other": {"description": "d", "providers": _skill_chain("kitt-a")}}
        artifacts = {
            "kitt-a": {
                "kind": "skill",
                "pack": "p",
                "ships": ["claude", "copilot"],
                "roles": ["other"],
            }
        }
        return roles, artifacts

    def test_a_valid_synthetic_registry_loads(self, tmp_path: Path):
        roles, artifacts = self._base()
        registry = self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])
        assert registry.render("other", "invoke", "copilot") == "/kitt-a"

    def test_a_chain_without_a_terminal_provider(self, tmp_path: Path):
        roles, artifacts = self._base()
        plugin = {
            "kind": "skill",
            "plugin": "x",
            "marketplace": "m",
            "name": "x",
        }
        roles["other"]["providers"]["copilot"] = [plugin]
        with pytest.raises(RoleRegistryError, match="terminal"):
            self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])

    def test_a_missing_harness_chain(self, tmp_path: Path):
        roles, artifacts = self._base()
        del roles["other"]["providers"]["copilot"]
        with pytest.raises(RoleRegistryError, match="no provider chain"):
            self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])

    def test_a_kind_mismatch_between_chain_and_ledger(self, tmp_path: Path):
        roles, artifacts = self._base()
        roles["other"]["providers"]["claude"] = [{"kind": "agent", "artifact": "kitt-a"}]
        with pytest.raises(RoleRegistryError, match="kind mismatch"):
            self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])

    def test_a_provider_that_does_not_ship_to_its_harness(self, tmp_path: Path):
        roles, artifacts = self._base()
        artifacts["kitt-a"]["ships"] = ["claude"]
        with pytest.raises(RoleRegistryError, match="does not ship to copilot"):
            self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])

    def test_a_catalog_artifact_missing_from_the_ledger(self, tmp_path: Path):
        roles, artifacts = self._base()
        with pytest.raises(RoleRegistryError, match=r"not in artifacts\.yaml"):
            self._load(
                tmp_path, roles, artifacts, [("p", "kitt-a"), ("p", "kitt-b")]
            )

    def test_a_deleted_artifact_must_be_retired_not_dropped(self, tmp_path: Path):
        roles, artifacts = self._base()
        artifacts["kitt-gone"] = {
            "kind": "skill",
            "pack": "p",
            "ships": ["claude"],
            "roles": [],
        }
        with pytest.raises(RoleRegistryError, match="retire it"):
            self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])

    def test_emptying_ships_requires_a_retired_record(self, tmp_path: Path):
        roles, artifacts = self._base()
        artifacts["kitt-gone"] = {
            "kind": "skill",
            "pack": "p",
            "ships": [],
            "roles": [],
        }
        with pytest.raises(RoleRegistryError, match="no retired record"):
            self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])

    def test_ledger_roles_must_match_the_chains(self, tmp_path: Path):
        roles, artifacts = self._base()
        roles["second"] = {"description": "d", "providers": _skill_chain("kitt-a")}
        with pytest.raises(RoleRegistryError, match="ledger roles"):
            self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])

    def test_unknown_provider_keys(self, tmp_path: Path):
        roles, artifacts = self._base()
        roles["other"]["providers"]["claude"][0]["skil"] = "typo"
        with pytest.raises(RoleRegistryError, match="unknown provider keys"):
            self._load(tmp_path, roles, artifacts, [("p", "kitt-a")])


# ===========================================================================
# Resolution forms and failure modes
# ===========================================================================


class TestResolution:
    @pytest.mark.parametrize(
        ("token", "harness", "expected"),
        [
            (
                "{{role:skill-authoring}}",
                "claude",
                "`skill-creator` (from the `skill-creator@claude-plugins-official` plugin)",
            ),
            ("{{role:skill-authoring|display}}", "copilot", "`kitt-cross-harness-authoring`"),
            ("{{role:skill-authoring|invoke}}", "copilot", "/kitt-cross-harness-authoring"),
            ("{{role:skill-authoring|invoke}}", "claude", "/skill-creator:skill-creator"),
            ("{{role:skill-authoring|ref:skill}}", "claude", "skill-creator:skill-creator"),
            ("{{role:skill-authoring|ref:skill}}", "copilot", "kitt-cross-harness-authoring"),
            (
                "{{role:skill-authoring|install}}",
                "claude",
                "/plugin install skill-creator@claude-plugins-official",
            ),
            ("{{role:skill-audit|ref:agent}}", "claude", "skill-reviewer"),
            ("{{role:skill-audit}}", "copilot", "`kitt-cross-harness-authoring`"),
            ("{{role:simplify}}", "claude", "`/simplify`"),
            ("{{role:simplify|ref:agent}}", "copilot", "code-simplifier"),
            ("{{role:code-review|invoke}}", "copilot", "/review"),
            ("{{role:planning}}", "claude", "plan mode"),
            ("{{role:planning|invoke}}", "copilot", "Shift+Tab"),
            ("{{role:prompt-log-registration|ref}}", "claude", "kitt-configure-prompt-log"),
            (
                "{{role:skill-capture|install}}",
                "claude",
                "/plugin install kitt-core@kitt-marketplace",
            ),
            (
                "{{role:skill-capture|install}}",
                "copilot",
                "copilot plugin install kitt-core@kitt-marketplace",
            ),
            (
                "{{role:skill-usage-telemetry}}",
                "copilot",
                "not available on Copilot CLI; no built-in or kitt tool counts skill use there",
            ),
            ("{{role:handoff|chain}}", "claude", "Use `kitt-whats-next`."),
            (
                "{{role:git-guard-registration}}",
                "claude",
                "`/kitt-configure-git-guard`",
            ),
        ],
    )
    def test_forms(self, token: str, harness: str, expected: str):
        assert REGISTRY.resolve_text(token, harness) == expected

    def test_copilot_hook_registration_resolves_to_the_configure_skill(self):
        """The Copilot hook gap is closed: both registration roles name the
        configure command, which ships to Copilot as a skill."""
        for role, command in (
            ("git-guard-registration", "kitt-configure-git-guard"),
            ("prompt-log-registration", "kitt-configure-prompt-log"),
        ):
            assert REGISTRY.resolve_text(f"{{{{role:{role}|invoke}}}}", "copilot") == (
                f"/{command}"
            )
            assert REGISTRY.ships(command, "copilot")

    def test_other_placeholders_pass_through(self):
        text = "{{FEEDBACK_DATA}} and {{args}} and {{role:handoff}}"
        assert REGISTRY.resolve_text(text, "claude") == (
            "{{FEEDBACK_DATA}} and {{args}} and `kitt-whats-next`"
        )

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("{{role:no-such-role}}", "unknown role"),
            ("{{role:handoff|nope}}", "unknown form"),
            ("{{role:skill-audit|ref:skill}}", "has no 'ref:skill' form"),
            ("{{role:skill-authoring|ref:agent}}", "has no 'ref:agent' form"),
            ("{{role:skill-audit|invoke}}", "has no 'invoke' form"),
            ("{{role:handoff", "malformed role token"),
            ("{{ role:handoff }}", "malformed role token"),
        ],
    )
    def test_failures_name_the_source(self, text: str, message: str):
        with pytest.raises(RoleRegistryError, match=message) as excinfo:
            REGISTRY.resolve_text(text, "claude", source="x/y.md")
        assert "x/y.md" in str(excinfo.value)

    def test_docs_providers_have_no_install_form(self):
        with pytest.raises(RoleRegistryError, match="no 'install' form"):
            REGISTRY.resolve_text("{{role:skill-usage-telemetry|install}}", "copilot")

    def test_every_form_is_exercised_by_this_file(self):
        exercised = set()
        for match in TOKEN_RE.finditer(Path(__file__).read_text(encoding="utf-8")):
            exercised.add((match.group("form") or "display").strip())
        assert set(FORMS) <= exercised

    def test_resolved_json_is_deterministic_and_complete(self):
        for harness in HARNESSES:
            first = REGISTRY.resolved_json(harness)
            assert first == REGISTRY.resolved_json(harness)
            data = json.loads(first)
            assert data["harness"] == harness
            assert set(data["roles"]) == set(REGISTRY.roles)
            primary = data["roles"]["skill-capture"]["primary"]
            assert primary["name"] == "kitt-capture-skill"
            assert primary["invoke"] == "/kitt-capture-skill"


# ===========================================================================
# T2. Tokens resolve; none survive
# ===========================================================================


class TestTokensResolve:
    def test_the_catalog_uses_tokens(self):
        """Guard against a vacuous pass after a refactor drops them all."""
        used = set()
        for path, _pack, _rel in SHIPPED_MARKDOWN:
            used |= roles_in(path.read_text(encoding="utf-8"))
        assert len(used) >= 15, sorted(used)

    def test_every_shipped_token_resolves_on_every_harness_it_ships_to(self):
        problems = []
        for path, pack, rel in SHIPPED_MARKDOWN:
            text = path.read_text(encoding="utf-8")
            if _TOKEN_START not in text:
                continue
            for harness in HARNESSES:
                if not REGISTRY.file_ships(pack, rel, harness):
                    continue
                try:
                    REGISTRY.resolve_text(text, harness, _rel(path))
                except RoleRegistryError as exc:
                    problems.append(str(exc))
        assert not problems, "\n".join(problems)

    @pytest.mark.parametrize("tree", [CLAUDE_TREE, COPILOT_TREE], ids=["claude", "copilot"])
    def test_no_token_survives_in_a_generated_tree(self, tree: Path):
        if not tree.is_dir():
            pytest.skip(f"{tree.name}/ is not committed in this checkout")
        offenders = []
        for path in tree.rglob("*"):
            if not path.is_file() or path.suffix not in {".md", ".json", ".yaml", ".yml"}:
                continue
            if _TOKEN_START in path.read_text(encoding="utf-8", errors="replace"):
                offenders.append(_rel(path))
        assert not offenders, offenders

    def test_plugin_manifests_record_provides_and_consumes(self):
        manifest = json.loads(
            (CLAUDE_TREE / "kitt-crew" / ".claude-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        kitt = manifest["metadata"]["kitt"]
        assert "requirements-format" in kitt["consumes"]
        core = json.loads(
            (CLAUDE_TREE / "kitt-core" / ".claude-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        assert "requirements-format" in core["metadata"]["kitt"]["provides"]
        assert "dependencies" not in core

    @pytest.mark.parametrize(
        ("tree", "harness"), [(CLAUDE_TREE, "claude"), (COPILOT_TREE, "copilot")]
    )
    def test_each_tree_carries_its_resolved_registry(self, tree: Path, harness: str):
        data = json.loads(
            (tree / "kitt-core" / "data" / "roles.resolved.json").read_text(
                encoding="utf-8"
            )
        )
        assert data["harness"] == harness
        assert set(data["roles"]) == set(REGISTRY.roles)


# ===========================================================================
# T3. No raw reference to a missing or retired artifact
# ===========================================================================

NON_ARTIFACT_TOKENS: dict[str, str] = {
    "kitt-marketplace": "the marketplace name (product.MARKETPLACE_NAME)",
    "kitt-plugins": "the Claude tree's old name in prose",
    "kitt-serve": "the server entry point",
    "kitt-yml-schema": "a crew template file name, kitt-yml-schema.md",
    "kitt-project": "a Jira label prefix in kitt-draft-req",
    "kitt-also-writes": "a Jira label prefix in kitt-draft-req",
    "kitt-eval": "the git author name in evals/golden-req-3/prepare-run.sh",
    "kitt-skill-guard-v1": "the skill-guard scanner version string",
    "kitt-osv-check": "the OSV checker User-Agent",
    "kitt-approval-guard": "Copilot hook file stem, .github/hooks/kitt-approval-guard.json",
    "kitt-capture-skill-trigger": (
        "Copilot hook file stem, .github/hooks/kitt-capture-skill-trigger.json"
    ),
    "kitt-git-branch-guard": "Copilot hook file stem, .github/hooks/kitt-git-branch-guard.json",
    "kitt-prompt-log": "Copilot hook file stem, .github/hooks/kitt-prompt-log.json",
    "kitt-token-usage": "Copilot hook file stem, .github/hooks/kitt-token-usage.json",
}
"""Tokens that look like artifact names and are not. Each entry says
what it is; keep this list short and honest."""

NON_ARTIFACT_PREFIXES: dict[str, str] = {
    "kitt-golden-": "evals/ fixture package names and run ids",
}

ILLUSTRATIVE_SKILL_REFS: dict[str, str] = {}

SCANNED_SUFFIXES = {
    ".md", ".py", ".yaml", ".yml", ".sh", ".json", ".jsonl", ".toml", ".mjs", ".html",
}
PROSE_SUFFIXES = {".md", ".yaml", ".yml", ".jsonl"}
"""``Skill(...)`` and ``subagent_type=`` are checked in prose only:
Python code constructs ``Skill(...)`` objects of its own."""

LEDGER_FILES = {CATALOG_ROOT / "artifacts.yaml", CATALOG_ROOT / "roles.yaml"}

_NAME = r"kitt-[a-z0-9]+(?:-[a-z0-9]+)*"
KITT_NAME_RE = re.compile(rf"(?<![\w.*-])(?P<slash>/)?(?P<name>{_NAME})(?![\w-]|\*)")
"""A kitt-shaped name, optionally slash-invoked. Not preceded by a path
character, so ``.kitt-generated`` and ``mcp__plugin_kitt-core_...`` are
not names, and ``cache/*/kitt-core/`` is a path, not an invocation;
not followed by ``*``/``-*``, so ``/kitt-create-*`` is a glob over names
rather than one. ``skills/kitt-x/`` matches as a bare name."""

SKILL_CALL_RE = re.compile(r"Skill\(\s*[\"']?(?P<name>[^\s\"')]+)")
SUBAGENT_RE = re.compile(r"subagent_type\s*=\s*[\"']?(?P<name>[\w-]+)")


def _is_placeholder(token: str) -> bool:
    return any(ch in token for ch in "<>{}$=.") or token.isupper()


def _scanned_files() -> list[Path]:
    files: list[Path] = []
    for base in ("catalog", "src", "docs", "evals"):
        for path in sorted((REPO_ROOT / base).rglob("*")):
            if not path.is_file() or path.suffix not in SCANNED_SUFFIXES:
                continue
            parts = path.relative_to(REPO_ROOT).parts
            if any(p in {"__pycache__", "node_modules"} or p.startswith(".") for p in parts):
                continue
            if path in LEDGER_FILES:
                continue
            files.append(path)
    files += [REPO_ROOT / "README.md", REPO_ROOT / "catalog.yaml"]
    return files


def _plugin_names() -> set[str]:
    packs = {p.name for p in CATALOG_ROOT.iterdir() if p.is_dir()}
    packs |= {a.pack for a in REGISTRY.artifacts.values()}
    return {plugin_name_for_pack(pack) for pack in packs}


def _reference_problems(
    files: list[Path],
    *,
    commands_and_skills: set[str],
    skills: set[str],
    names: set[str],
    dispatch: set[str],
    label,
) -> tuple[list[str], int]:
    problems: list[str] = []
    checked = 0
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        prose = path.suffix in PROSE_SUFFIXES
        for lineno, line in enumerate(text.splitlines(), start=1):
            where = f"{label(path)}:{lineno}"
            for match in KITT_NAME_RE.finditer(line):
                name = match.group("name")
                checked += 1
                if name in NON_ARTIFACT_TOKENS or name.startswith(
                    tuple(NON_ARTIFACT_PREFIXES)
                ):
                    continue
                if match.group("slash"):
                    if name not in commands_and_skills:
                        problems.append(f"{where}: /{name} invokes no command or skill")
                elif name not in names:
                    problems.append(f"{where}: {name} names no artifact or plugin")
            if not prose:
                continue
            for match in SKILL_CALL_RE.finditer(line):
                name = match.group("name")
                if _is_placeholder(name) or name in ILLUSTRATIVE_SKILL_REFS:
                    continue
                checked += 1
                if name not in skills:
                    problems.append(f"{where}: Skill({name}) names no skill")
            for match in SUBAGENT_RE.finditer(line):
                name = match.group("name")
                if _is_placeholder(name):
                    continue
                checked += 1
                if name not in dispatch:
                    problems.append(f"{where}: subagent_type={name} names no agent")
    return problems, checked


class TestNoDanglingRawReferences:
    def test_source_references_name_live_artifacts(self):
        live = {n: a for n, a in REGISTRY.artifacts.items() if a.live}
        skills = {n for n, a in live.items() if a.kind == "skill"}
        commands = {n for n, a in live.items() if a.kind == "command"}
        dispatch = {a.dispatch for a in live.values() if a.dispatch} | {"general-purpose"}
        problems, checked = _reference_problems(
            _scanned_files(),
            commands_and_skills=skills | commands,
            skills=skills,
            names=set(live) | _plugin_names(),
            dispatch=dispatch,
            label=_rel,
        )
        assert checked > 300, f"only {checked} references checked; regex drift?"
        assert not problems, f"{len(problems)} dangling reference(s):\n" + "\n".join(
            problems
        )

    def test_the_allowlist_carries_no_dead_entries(self):
        corpus = "\n".join(
            p.read_text(encoding="utf-8", errors="replace") for p in _scanned_files()
        )
        dead = [t for t in NON_ARTIFACT_TOKENS if t not in corpus]
        dead += [t for t in ILLUSTRATIVE_SKILL_REFS if t not in corpus]
        dead += [t for t in NON_ARTIFACT_PREFIXES if t not in corpus]
        assert not dead, dead
        live = set(REGISTRY.artifacts)
        assert not live & set(NON_ARTIFACT_TOKENS), "an allowlisted token is an artifact"

    def test_the_scan_catches_a_dangling_reference(self, tmp_path: Path):
        probe = tmp_path / "probe.md"
        probe.write_text(
            "Run `/kitt-nope`, then Skill(kitt-gone) and "
            "subagent_type=ghost; see kitt-missing.\n",
            encoding="utf-8",
        )
        problems, _ = _reference_problems(
            [probe],
            commands_and_skills=set(),
            skills=set(),
            names=set(),
            dispatch=set(),
            label=lambda p: p.name,
        )
        # /kitt-nope, kitt-gone (as a name and as a Skill), ghost, kitt-missing
        assert len(problems) == 5, problems


# ===========================================================================
# T4. Per-tree closure
# ===========================================================================


def _tree_inventory(tree: Path) -> dict[str, set[str]]:
    skills = {p.parent.name for p in tree.glob("*/skills/*/SKILL.md")}
    commands = {p.stem for p in tree.glob("*/commands/*.md")}
    agents = {
        p.name.removesuffix(".md").removesuffix(".agent") for p in tree.glob("*/agents/*.md")
    }
    dispatch = {"general-purpose"}
    for path in tree.glob("*/agents/*.md"):
        name = parse_claude(path.read_text(encoding="utf-8")).frontmatter.get("name")
        if isinstance(name, str):
            dispatch.add(name.strip())
    hooks = {p.name.removesuffix(".HOOK.yaml") for p in tree.glob("*/hooks/*.HOOK.yaml")}
    plugins = {p.name for p in tree.iterdir() if p.is_dir()}
    return {
        "skills": skills,
        "commands_and_skills": skills | commands,
        "names": skills | commands | agents | hooks | plugins,
        "dispatch": dispatch,
    }


def _is_server_source(tree: Path, path: Path) -> bool:
    """``<core>/server/src/**`` is the package source, not prose."""
    parts = path.relative_to(tree).parts
    return len(parts) > 2 and parts[1] == "server" and parts[2] == "src"


class TestPerTreeClosure:
    @pytest.mark.parametrize("tree", [CLAUDE_TREE, COPILOT_TREE], ids=["claude", "copilot"])
    def test_every_kitt_name_in_a_tree_exists_in_that_tree(self, tree: Path):
        if not tree.is_dir():
            pytest.skip(f"{tree.name}/ is not committed in this checkout")
        inv = _tree_inventory(tree)
        # The tree README lists what does NOT ship ("Not shipped for
        # Copilot"); that list is checked against the ledger below.
        readme = tree / "README.md"
        files = sorted(
            p
            for p in tree.rglob("*.md")
            if p != readme and not _is_server_source(tree, p)
        )
        problems, checked = _reference_problems(
            files,
            commands_and_skills=inv["commands_and_skills"],
            skills=inv["skills"],
            names=inv["names"],
            dispatch=inv["dispatch"],
            label=lambda p: p.relative_to(tree.parent).as_posix(),
        )
        assert checked > 100
        assert not problems, f"{len(problems)} reference(s) dangle in {tree.name}/:\n" + (
            "\n".join(problems)
        )
        unknown = [
            m.group("name")
            for m in KITT_NAME_RE.finditer(readme.read_text(encoding="utf-8"))
            if m.group("name") not in REGISTRY.artifacts
            and m.group("name") not in _plugin_names()
            and m.group("name") not in NON_ARTIFACT_TOKENS
        ]
        assert not unknown, unknown


# ===========================================================================
# T5. Official provider names arrive through tokens
# ===========================================================================

RAW_PROVIDER_ALLOWLIST: dict[tuple[str, str], str] = {
    (
        "catalog/_core/agents/code-simplifier.md",
        "code-simplifier",
    ): "the vendored copy's own name and provenance note, not a hand-off",
    (
        "catalog/_core/agents/code-simplifier.md",
        "/simplify",
    ): "the provenance note saying why the copy ships to Copilot only",
}


def _official_names() -> set[str]:
    """Names of every non-kitt provider in a chain or candidate list.

    Single-word names (``debug``, ``engineering``) and modes are too
    generic to police in prose; the hyphenated plugin, skill and agent
    names and the slash commands are specific enough to mean the
    provider.
    """
    names: set[str] = set()
    for role in REGISTRY.roles.values():
        for chains in (role.providers, role.candidates):
            for providers in chains.values():
                for provider in providers:
                    if provider.is_artifact or provider.kind in ("docs", "builtin-mode"):
                        continue
                    for value in (provider.name, provider.plugin, provider.invoke):
                        if value and ("-" in value or value.startswith("/")):
                            names.add(value)
    return names


class TestOfficialNamesComeThroughTokens:
    def test_the_candidate_list_is_not_vacuous(self):
        names = _official_names()
        assert {"skill-creator", "plugin-dev", "/code-review"} <= names

    def test_catalog_prose_names_no_official_provider_raw(self):
        problems = []
        names = sorted(_official_names(), key=len, reverse=True)
        patterns = {
            n: re.compile(rf"(?<![\w/.-]){re.escape(n)}(?![\w-])") for n in names
        }
        for path in sorted(CATALOG_ROOT.glob("*/**/*.md")):
            rel = _rel(path)
            for lineno, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                for name, pattern in patterns.items():
                    if pattern.search(line) and (rel, name) not in RAW_PROVIDER_ALLOWLIST:
                        problems.append(f"{rel}:{lineno}: raw {name!r}; use a role token")
        assert not problems, "\n".join(problems)

    def test_the_allowlist_carries_no_dead_entries(self):
        for (rel, name), _why in RAW_PROVIDER_ALLOWLIST.items():
            assert name in (REPO_ROOT / rel).read_text(encoding="utf-8"), (rel, name)


# ===========================================================================
# T6. The ledger is append-only; retirement keeps roles resolvable
# ===========================================================================


def _git_ledger_names(ref: str) -> set[str] | None:
    try:
        result = subprocess.run(
            ["git", "show", f"{ref}:catalog/artifacts.yaml"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    data = yaml.safe_load(result.stdout) or {}
    return set((data.get("artifacts") or {}).keys())


def _merge_base() -> str | None:
    try:
        result = subprocess.run(
            ["git", "merge-base", "HEAD", "origin/main"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    return result.stdout.strip() or None if result.returncode == 0 else None


class TestLedgerIsAppendOnly:
    def test_no_entry_was_removed(self):
        """Compared against the ledger at the merge base with origin/main,
        or at HEAD when the merge base predates the ledger or the
        checkout is shallow. Retire an artifact; never delete its entry."""
        baseline = None
        used = None
        for ref in (_merge_base(), "HEAD"):
            if ref is None:
                continue
            baseline = _git_ledger_names(ref)
            if baseline is not None:
                used = ref
                break
        if baseline is None:
            pytest.skip("no committed ledger reachable through git")
        removed = baseline - set(REGISTRY.artifacts)
        assert not removed, (
            f"ledger entries removed since {used}: {sorted(removed)}; mark them "
            "retired instead"
        )

    def test_retired_artifacts_roles_still_resolve_everywhere(self):
        for artifact in REGISTRY.artifacts.values():
            if artifact.retired is None:
                continue
            for role_id in artifact.roles:
                for harness in HARNESSES:
                    REGISTRY.render(role_id, "display", harness)

    def test_retirement_round_trip(self, tmp_path: Path):
        """Retire kitt-old on Claude only: it leaves the Claude tree, still
        ships to Copilot, and its role keeps resolving on both."""
        roles = {
            "job": {
                "description": "d",
                "providers": {
                    "claude": [{"kind": "skill", "artifact": "kitt-new"}],
                    "copilot": [
                        {"kind": "skill", "artifact": "kitt-old"},
                        {"kind": "skill", "artifact": "kitt-new"},
                    ],
                },
            },
            "other": {"description": "d", "providers": _skill_chain("kitt-new")},
        }
        artifacts = {
            "kitt-new": {
                "kind": "skill",
                "pack": "p",
                "ships": ["claude", "copilot"],
                "roles": ["job", "other"],
            },
            "kitt-old": {
                "kind": "skill",
                "pack": "p",
                "ships": ["copilot"],
                "roles": ["job"],
                "retired": {
                    "harnesses": ["claude"],
                    "date": "2026-12-08",
                    "replaced_by": "role job -> kitt-new",
                    "reason": "test",
                },
            },
        }
        catalog = _write_registry(
            tmp_path, roles, artifacts, skills=[("p", "kitt-new"), ("p", "kitt-old")]
        )
        registry = load_registry(catalog)
        assert registry.render("job", "chain", "copilot") == (
            "Use `kitt-old`. If it isn't available, use `kitt-new`."
        )
        assert registry.render("job", "display", "claude") == "`kitt-new`"

        (plan,) = plan_plugins(catalog, tmp_path / "catalog.yaml")
        claude = scope_plan(plan, registry, "claude")
        assert claude.skills == ["kitt-new"]
        assert all("kitt-old" not in f.dest for f in claude.files)

        copilot = plan_copilot_plugin(plan, "kitt/", lambda t, _p: t, registry)
        assert copilot.skills == ["kitt-new", "kitt-old"]
        body = copilot.files["skills/kitt-old/SKILL.md"].decode("utf-8")
        assert "Hand off to `kitt-new`." in body


# ===========================================================================
# T7. No tokens where the build never resolves them
# ===========================================================================


def _raw_served_roots() -> list[Path]:
    return [CATALOG_ROOT.joinpath(*parts) for parts in BUNDLED_RESOURCES]


class TestNoTokensWhereNothingResolves:
    def test_raw_served_resources_carry_no_tokens(self):
        """The wheel install serves crew templates and learnings seeds
        straight from the package, with no build step to resolve them."""
        offenders = [
            _rel(p)
            for root in _raw_served_roots()
            for p in root.rglob("*")
            if p.is_file() and _TOKEN_START in p.read_text(encoding="utf-8", errors="replace")
        ]
        assert not offenders, offenders

    def test_tokens_appear_only_in_shipped_markdown(self):
        shipped = {path for path, _pack, _rel in SHIPPED_MARKDOWN}
        offenders = []
        for path in sorted(CATALOG_ROOT.rglob("*")):
            if not path.is_file() or path in shipped or path in LEDGER_FILES:
                continue
            if _TOKEN_START in path.read_text(encoding="utf-8", errors="replace"):
                offenders.append(_rel(path))
        for extra in (REPO_ROOT / "catalog.yaml",):
            if _TOKEN_START in extra.read_text(encoding="utf-8"):
                offenders.append(_rel(extra))
        assert not offenders, (
            "role tokens in files the build copies raw or never ships: "
            f"{offenders}"
        )

    def test_no_tokens_in_names_or_descriptions(self):
        """Routing evals, the duplicate-description check and Copilot's
        skill loader read frontmatter raw."""
        offenders = []
        for path, _pack, _rel in SHIPPED_MARKDOWN:
            front = parse_claude(path.read_text(encoding="utf-8")).frontmatter
            for key in ("name", "description"):
                value = front.get(key)
                if isinstance(value, str) and _TOKEN_START in value:
                    offenders.append(f"{_rel(path)}: {key}")
        assert not offenders, offenders


# ===========================================================================
# T9. conversion_manifest.py agrees with the ledger
# ===========================================================================


def _tier_names(tiers: dict) -> set[str]:
    return set(tiers["tier1"]) | set(tiers["tier2"]) | set(tiers["tier3"])


class TestConversionManifestAgreesWithLedger:
    @pytest.mark.parametrize(
        ("kind", "tiers"), [("command", COMMAND_TIERS), ("agent", AGENT_TIERS)]
    )
    def test_every_tiered_name_is_a_ledger_artifact_of_that_kind(self, kind, tiers):
        problems = [
            name
            for name in sorted(_tier_names(tiers))
            if name not in REGISTRY.artifacts or REGISTRY.artifacts[name].kind != kind
        ]
        assert not problems, f"tiered {kind}s missing from the ledger: {problems}"

    @pytest.mark.parametrize("kind", ["command", "agent"])
    def test_copilot_ships_exactly_the_convertible_components(self, kind: str):
        mismatched = [
            name
            for name, artifact in sorted(REGISTRY.artifacts.items())
            if artifact.kind == kind
            and artifact.live
            and artifact.ships_to("copilot")
            != is_convertible(name, kind, cli="copilot")
        ]
        assert not mismatched, mismatched

    def test_skill_wrappers_name_roles_their_command_can_reach(self):
        for command, entry in SKILL_WRAPPER_COMMANDS.items():
            assert set(entry) == {"role", "description"}, command
            role = entry["role"]
            assert REGISTRY.render(role, "invoke", "copilot").startswith("/")
            assert REGISTRY.render(role, "ref:skill", "claude")
            source = next(CATALOG_ROOT.glob(f"*/commands/{command}.md"))
            assert f"{{{{role:{role}|ref:skill}}}}" in source.read_text(encoding="utf-8")

    def test_hooks_ship_exactly_where_their_manifest_has_a_target(self):
        for artifact in REGISTRY.artifacts.values():
            if artifact.kind != "hook" or not artifact.live:
                continue
            manifest = CATALOG_ROOT / artifact.pack / "hooks" / f"{artifact.name}.HOOK.yaml"
            targets = set((yaml.safe_load(manifest.read_text(encoding="utf-8")) or {})["targets"])
            assert set(artifact.ships) == targets & set(HARNESSES), artifact.name


# ===========================================================================
# Hook loader: hooks read roles.resolved.json, not tokens
# ===========================================================================

HOOK_SOURCE = CATALOG_ROOT / "_core" / "hooks" / "capture-skill-trigger-hook.py"


def _load_hook(plugin_root: Path):
    hooks = plugin_root / "hooks"
    hooks.mkdir(parents=True)
    target = hooks / HOOK_SOURCE.name
    shutil.copy(HOOK_SOURCE, target)
    # The handler imports its harness adapter from its own directory.
    shutil.copy(HOOK_SOURCE.parent / "kitt_hook_harness.py", hooks)
    spec = importlib.util.spec_from_file_location("capture_hook_under_test", target)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestHookLoader:
    def test_falls_back_without_a_resolved_registry(self, tmp_path: Path):
        hook = _load_hook(tmp_path / "plugin")
        assert hook.load_role_primary() is None
        assert hook.capture_skill_names() == ("kitt-capture-skill", "capture-skill")
        assert hook.nudge_skill_phrase() == hook.FALLBACK_SKILL_PHRASE

    def test_follows_the_resolved_primary(self, tmp_path: Path):
        plugin = tmp_path / "plugin"
        data = json.loads(REGISTRY.resolved_json("claude"))
        data["roles"]["skill-capture"]["primary"].update(
            name="swapped-capture", display="`swapped-capture`"
        )
        (plugin / "data").mkdir(parents=True)
        (plugin / "data" / "roles.resolved.json").write_text(
            json.dumps(data), encoding="utf-8"
        )
        hook = _load_hook(plugin)
        assert hook.capture_skill_names()[0] == "swapped-capture"
        assert hook.nudge_skill_phrase() == "the `swapped-capture` skill"

    def test_the_built_tree_resolves_the_real_primary(self):
        data = json.loads(
            (CLAUDE_TREE / "kitt-core" / "data" / "roles.resolved.json").read_text(
                encoding="utf-8"
            )
        )
        assert data["roles"]["skill-capture"]["primary"]["name"] == "kitt-capture-skill"


def test_registry_type_is_exported():
    assert isinstance(REGISTRY, RoleRegistry)

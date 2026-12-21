"""Emit the ``kitt-plugins`` Claude Code marketplace from the catalog.

One catalog pack becomes one plugin. The generated tree is a complete,
installable marketplace: ``.claude-plugin/marketplace.json`` at the
root, one plugin directory per pack, and inside ``kitt-core`` the MCP
server itself (source, a runtime-only ``pyproject.toml``, the packaged
resources the surviving tools read, and a bootstrap shim that launches
it through ``uv``).

Distribution posture (decided 2026-08-21): marketplace only. There is
no ``kitt install`` of any kind and no PyPI dependency at install time.
``/plugin install kitt-core@kitt-marketplace`` copies the plugin into
the plugin cache; the first MCP launch runs
``uv run --project <plugin>/server kitt-serve``, and uv installs the
locked runtime dependencies from PyPI at that point. The only
prerequisite on the user's machine is uv, which is a static binary
that picks, or downloads, a Python inside the bundle's declared range
(:data:`SERVER_REQUIRES_PYTHON`).

Generation is deterministic and total:

* **Deterministic.** Same catalog in, byte-identical tree out. No
  timestamps, no ordering that depends on filesystem iteration order,
  no host paths embedded in generated content. That is what makes the
  drift test (regenerate, compare) meaningful.
* **Total.** The output directory is wiped and rewritten on every run.
  Nothing is merged, so a file deleted from the catalog cannot survive
  in the emitted tree. The wipe is gated on a marker file
  (:data:`MARKER_NAME`) written at the root of every tree this
  generator produces: an existing non-empty directory without that
  marker is refused, so pointing ``--out`` at the wrong path destroys
  nothing.

What is deliberately NOT emitted:

* ``routing-eval.jsonl`` fixtures. They are dev-time evidence for the
  slimming gate (``check_routing_evals``), read from the source
  catalog, and are useless to an installed plugin.
* Pack-root ``README.md`` files. They document the retired
  ``kitt add <pack>`` install path and would ship stale instructions.
* Tests, evals, and lint/type config. The bundle is the runtime
  projection of the package, not a copy of the repo. The ``embeddings``
  extra's deps DO ship (decided in Phase 1): CRAG's semantic half is
  a headline feature, so its ~100MB install weight is paid once at
  first launch rather than pushed onto an opt-in extra nobody
  installs. The model itself still downloads lazily on first use, and
  the sticky-fail path means an offline operator loses only the
  semantic half — the deterministic prefilter keeps working.

Two things ARE rewritten on the way out, in markdown only: MCP tool
names (see :data:`SOURCE_TOOL_PREFIX` and :func:`rewrite_tool_names`)
and role tokens, ``{{role:<id>[|form]}}``, resolved per harness from
``catalog/roles.yaml`` (see :mod:`kitt.roles`). The artifact ledger,
``catalog/artifacts.yaml``, scopes emission: an artifact reaches a
harness's tree only when its ``ships`` list names that harness. Each
tree's core plugin also carries ``data/roles.resolved.json``, the
resolved registry for non-markdown consumers (hooks).

Given ``copilot_out``, the same run also emits a GitHub Copilot CLI
plugin tree from the same plans (see :mod:`kitt.copilot_plugins`), with
its marketplace at ``.github/plugin/marketplace.json``.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from . import __version__
from .config import PLUGIN_RESOURCES_DIRNAME, PLUGIN_SERVER_DIRNAME

# ---------------------------------------------------------------------------
# Constants: the shape of the emitted tree
# ---------------------------------------------------------------------------
from .product import (  # re-exported for callers and tests
    CLI_PROG,
    MARKER_NAME,
    MARKETPLACE_DESCRIPTION,
    MARKETPLACE_NAME,
    MARKETPLACE_OWNER,
    MCP_SERVER_KEY,
    PLUGIN_PREFIX,
    SERVER_ENTRY_POINT,
)
from .roles import RESOLVED_FILE, RoleRegistry, load_registry, roles_in
from .tools._routing_eval import find_duplicate_descriptions, scan_catalog_skills

"""Marker file at the marketplace root. Its presence is the ONLY thing
that authorizes this generator to wipe an existing directory."""

PLUGIN_LICENSE = "MIT"

PLUGIN_MANIFEST_DIR = ".claude-plugin"
PLUGIN_MANIFEST_NAME = "plugin.json"
MARKETPLACE_MANIFEST_NAME = "marketplace.json"
MCP_CONFIG_NAME = ".mcp.json"
"""``MCP_SERVER_KEY``: the key this generator writes under ``mcpServers`` in ``.mcp.json``.

Half of the runtime tool namespace. :func:`runtime_tool_prefix` is the
other half's only consumer, so the two cannot drift."""

CORE_PACK = "_core"
"""The pack that carries the server, the shim, and ``.mcp.json``."""

BOOTSTRAP_SCRIPT_REL = "scripts/bootstrap-serve.sh"

RESOLVED_DATA_REL = f"data/{RESOLVED_FILE}"
"""Where each tree's core plugin carries the resolved role registry."""

SERVER_LOCK_NAME = "uv.lock"
"""Lock file shipped beside the bundled server's ``pyproject.toml``.

Written at build time by ``uv lock`` so every install resolves the
same dependency versions, and so first launch never writes into the
plugin directory (which, for a marketplace served from git, is a
checkout). A prior tree's lock is carried across the wipe so a rebuild
re-locks minimally instead of re-resolving from scratch."""

PLUGIN_NAME_OVERRIDES: dict[str, str] = {
    "_core": f"{PLUGIN_PREFIX}core",
    # Retired 2026-12-08; kept so the ledger entries of its retired
    # artifacts still name the plugin they shipped in.
    "meta-authoring": f"{PLUGIN_PREFIX}meta",
}
"""Pack directory name -> plugin name, where the default rule does not
apply. Every other pack becomes ``kitt-<pack>``."""

COMPONENT_DIRS: tuple[str, ...] = ("commands", "agents", "skills")
"""Claude Code component directories, scanned by the plugin loader at
their default locations. A pack that has none of these ships nothing
and is skipped."""

AUXILIARY_DIRS: tuple[str, ...] = ("hooks", "scripts", "templates", "data")
"""Pack-owned support directories copied verbatim when present.

``hooks/`` is KITT's own hook source (``*.HOOK.yaml`` manifests plus
the scripts they register), NOT a Claude Code ``hooks/hooks.json``.
Claude Code only loads ``hooks/hooks.json`` by default and no emitted
pack has one, so the directory is inert until an operator runs
``/kitt-configure-*``."""

EXCLUDED_FILE_NAMES = frozenset({"routing-eval.jsonl"})
EXCLUDED_DIR_NAMES = frozenset({"__pycache__", "node_modules"})
"""Directories never copied. Dot-prefixed names (``.git``, ``.venv``,
``.mypy_cache``) are excluded by the leading-dot rule instead, which
covers every future cache directory without a maintenance list."""

# ---------------------------------------------------------------------------
# Constants: MCP tool naming
# ---------------------------------------------------------------------------
#
# POLICY (decided 2026-08-22, after a live plugin session found every
# agent tool grant dead on arrival):
#
#   The catalog source names KITT's MCP tools install-agnostically, as
#   ``mcp__kitt__<tool>``. The generator owns the runtime name.
#
# Why the source form cannot also be the runtime form. Claude Code
# namespaces an MCP server by how it was reached. A server registered
# by hand in ``~/.claude.json`` under the key ``kitt`` presents its
# tools as ``mcp__kitt__<tool>``. The SAME server, shipped inside a
# plugin, presents them as ``mcp__plugin_<plugin>_<server-key>__<tool>``
# — here ``mcp__plugin_kitt-core_kitt__<tool>``, verified against a live
# session's tool list and against the sibling Atlassian plugin's
# ``mcp__plugin_atlassian_atlassian__*``. So there is no single string
# that is correct in both worlds, and the catalog has to pick one.
#
# It picks the short one, for three reasons:
#
# 1. The plugin name is a distribution decision (``PLUGIN_NAME_OVERRIDES``
#    maps ``_core`` -> ``kitt-core`` today and could map it elsewhere
#    tomorrow). Baking a distribution decision into 58 prose references
#    across 7 catalog files means a rename becomes a catalog-wide sed.
# 2. The catalog is also read directly out of the repo by developers and
#    by the wheel install, where the plugin prefix would be a lie.
# 3. One rewrite site is auditable. 58 hand-written long names are not:
#    a typo in an agent's ``tools:`` frontmatter is silent — the grant
#    simply does not match, the tool is not offered, and the agent
#    reports success having written nothing. That is exactly how the
#    CRAG write path died.
#
# Enforcement lives in ``tests/test_prose_contract.py``: every
# ``mcp__kitt__<tool>`` token in the catalog must name a tool
# ``create_app()`` actually registers, and the runtime form must never
# appear in source.
#
# The rewrite applies to EVERY plugin's markdown, not just
# ``kitt-core``'s. ``kitt`` is the only MCP server in the marketplace;
# a skill in ``kitt-crew`` calling ``append_learnings`` is calling the
# server that ``kitt-core`` carries, so it needs ``kitt-core``'s prefix.

SOURCE_TOOL_PREFIX = f"mcp__{MCP_SERVER_KEY}__"
"""How the catalog spells a KITT MCP tool. Install-agnostic."""

_SOURCE_TOOL_RE = re.compile(
    re.escape(SOURCE_TOOL_PREFIX) + r"(?P<tool>[a-z][a-z0-9_]*)"
)
"""Matches a whole tool reference, never a bare prefix mention.

Requiring a trailing tool name keeps prose that discusses the naming
scheme itself (``the mcp__kitt__ prefix``) out of the rewrite, and
makes the substitution idempotent: the runtime form it produces does
not contain :data:`SOURCE_TOOL_PREFIX` as a substring."""

REWRITTEN_SUFFIXES = frozenset({".md"})
"""File types the rewrite touches.

Markdown only: it is the whole model-facing surface (agent frontmatter,
skill bodies, command bodies, template prose). Scripts and YAML hook
manifests are executed or parsed by machines that do not resolve tool
names, and rewriting them would be scope the policy above does not
justify."""

# ---------------------------------------------------------------------------
# Constants: the server bundle
# ---------------------------------------------------------------------------

# Where onnxruntime (fastembed's engine, wheels only) publishes a wheel
# for the locked version. Everywhere else fastembed is left out and
# learnings_search degrades to the deterministic prefilter instead of
# the first launch failing to build the venv. The gaps: macOS Intel and
# macOS 13 (Darwin 22) on CPython 3.14, where onnxruntime 1.24+ ships
# macOS 14 arm64 wheels only, and Windows ARM64 on CPython 3.10, where
# the last cp310 release (1.23.x) has no win_arm64 wheel. PEP 508 has
# no ``not``, so the marker lists the supported cases.
_FASTEMBED_MARKER = (
    "(sys_platform != 'darwin' and sys_platform != 'win32')"
    " or (sys_platform == 'darwin' and python_full_version < '3.14')"
    " or (sys_platform == 'darwin' and platform_machine == 'arm64'"
    " and platform_release >= '23')"
    " or (sys_platform == 'win32' and platform_machine != 'ARM64')"
    " or (sys_platform == 'win32' and python_full_version >= '3.11')"
)

SERVER_DEPENDENCIES: tuple[str, ...] = (
    "mcp[cli]>=1.0.0,<2",
    "pyyaml>=6.0",
    f"fastembed>=0.7; {_FASTEMBED_MARKER}",
    # onnxruntime 1.24 dropped macOS Intel and macOS 13 wheels, so macOS
    # stays on 1.23.x wherever 1.23.x has a wheel (CPython <= 3.13).
    "onnxruntime<1.24; sys_platform == 'darwin' and python_full_version < '3.14'",
    # The complement, stated so uv forks the resolution per platform
    # instead of settling every platform on the macOS pin.
    "onnxruntime>=1.24.2; (sys_platform != 'darwin' and python_full_version >= '3.11')"
    " or (sys_platform == 'darwin' and python_full_version >= '3.14'"
    " and platform_machine == 'arm64' and platform_release >= '23')",
    "numpy>=1.24",
)
"""Runtime dependencies, kept in lockstep with ``pyproject.toml`` by
``tests/test_build_plugins.py``: the base dependencies plus the
``embeddings`` extra's pins, exactly. The dev extra (pytest, ruff,
mypy) is dev-time weight and does not ship. The embeddings deps ship
deliberately (Phase 1): the local semantic-search provider is the
default, its ~100MB (fastembed + onnxruntime) resolves once at first
launch, the model downloads lazily on first use, and offline operators
degrade to the deterministic prefilter instead of crashing. The
``bedrock`` extra does NOT ship: boto3 is opt-in for operators who
select that provider."""

SERVER_REQUIRES_PYTHON = ">=3.10,<3.15"
"""The bundled server's ``requires-python``, mirrored by the source
``pyproject.toml`` (a test holds the two equal).

Tied to the binary wheels in the locked dependency set, chiefly
onnxruntime (pulled in by fastembed), which publishes no sdist: the
lock covers cp310 (onnxruntime 1.23.2) through cp314 (1.31.1) and
nothing newer. The upper bound is what lets ``uv run`` skip a newer
default interpreter and pick, or download, one the lock can install.
Raise it once onnxruntime ships wheels for the next CPython and a
rebuild has re-locked onto them; ``tests/test_build_plugins.py``
fails if the range runs ahead of the committed lock."""

BUNDLED_RESOURCES: tuple[tuple[str, ...], ...] = (
    ("crew", "templates"),
    ("crew", "data", "learnings-seed"),
    ("angular", "review-rules"),
    ("python", "review-rules"),
    ("turbo-jam", "review-rules"),
)
"""Catalog subtrees the surviving MCP tools read at run time, copied
into ``<plugin>/server/resources/`` under the same relative layout the
wheel build uses (``hatch_build.py``). ``get_pack_template`` /
``list_pack_templates`` / ``write_spec_stubs`` read the first;
``seed_learnings`` reads the second; ``write_review_rules`` reads the
stack packs' ``review-rules/``. ``catalog.yaml`` rides along
separately (``get_help`` loads it)."""


class BuildPluginsError(Exception):
    """Base class for every generation failure."""


class UnsafeOutputDirError(BuildPluginsError):
    """The requested output directory was not produced by this generator."""


class PluginCollisionError(BuildPluginsError):
    """Two emitted plugins would ship the same component name."""


@dataclass(frozen=True)
class EmittedFile:
    """One file to copy: absolute source, marketplace-relative destination."""

    source: Path
    dest: str


@dataclass
class PluginPlan:
    """Everything known about one plugin before anything is written.

    Planning fully before writing is what lets collision detection fail
    the whole run without leaving a half-generated tree on disk.
    """

    pack: str
    name: str
    description: str
    keywords: list[str]
    files: list[EmittedFile] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    agents: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)

    @property
    def ships_components(self) -> bool:
        return bool(self.commands or self.agents or self.skills)


if TYPE_CHECKING:
    from collections.abc import Sequence

    from .copilot_plugins import CopilotBuildResult, CopilotPluginPlan


@dataclass(frozen=True)
class BuildResult:
    """Summary of one generation run, for the CLI and for tests."""

    out_dir: Path
    marketplace_name: str
    version: str
    plugins: list[PluginPlan]
    file_count: int
    manifest_path: Path | None = None
    """Where ``marketplace.json`` was written. Inside ``out_dir`` for a
    self-contained tree; under ``marketplace_root`` for a hosted one."""
    copilot: CopilotBuildResult | None = None
    """The Copilot CLI tree, when ``copilot_out`` was given."""


# ---------------------------------------------------------------------------
# Version mapping
# ---------------------------------------------------------------------------

_PEP440_DEV_RE = re.compile(r"^(\d+\.\d+\.\d+)\.dev(\d+)$")
_PEP440_PRE_RE = re.compile(r"^(\d+\.\d+\.\d+)(a|b|rc)(\d+)$")
_PRE_LABELS = {"a": "alpha", "b": "beta", "rc": "rc"}


def to_semver(version: str) -> str:
    """Map a PEP 440 package version onto the semver plugin manifests want.

    ``plugin.json`` and ``marketplace.json`` document ``version`` as a
    semantic version. Python packaging uses PEP 440, and the two
    disagree exactly on pre-release spelling: ``1.0.0.dev0`` is a legal
    PEP 440 version and an illegal semver one. Rather than fork the
    version string across the repo, the package keeps PEP 440 as the
    single source of truth and this function projects it.

    ``1.0.0.dev0`` -> ``1.0.0-dev.0``; ``1.2.0rc1`` -> ``1.2.0-rc.1``;
    a plain ``1.2.3`` passes through untouched. Anything else is
    returned as-is: guessing at an unrecognized scheme would be worse
    than shipping the literal string.
    """
    dev = _PEP440_DEV_RE.match(version)
    if dev:
        return f"{dev.group(1)}-dev.{dev.group(2)}"
    pre = _PEP440_PRE_RE.match(version)
    if pre:
        return f"{pre.group(1)}-{_PRE_LABELS[pre.group(2)]}.{pre.group(3)}"
    return version


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def plugin_name_for_pack(pack: str) -> str:
    """Return the plugin name for a catalog pack directory name."""
    return PLUGIN_NAME_OVERRIDES.get(pack, f"{PLUGIN_PREFIX}{pack}")


def server_plugin_name() -> str:
    """The plugin that carries ``.mcp.json``, and therefore the server."""
    return plugin_name_for_pack(CORE_PACK)


def runtime_tool_prefix(
    plugin_name: str | None = None, server_key: str = MCP_SERVER_KEY
) -> str:
    """Build the tool prefix Claude Code exposes for a plugin's MCP server.

    Claude Code composes it from the plugin that declares the server and
    the key that server sits under in ``.mcp.json``:
    ``mcp__plugin_<plugin>_<server-key>__``. Both inputs default to the
    values this generator emits, so the prefix cannot drift from
    :func:`render_mcp_config` without a test noticing.
    """
    return f"mcp__plugin_{plugin_name or server_plugin_name()}_{server_key}__"


def copilot_rewrite_tool_names(text: str, prefix: str | None = None) -> str:
    """The Copilot tree's form of :func:`rewrite_tool_names`.

    Copilot grants an MCP server's tools as ``<server>/<tool>``, so
    ``mcp__kitt__append_learnings`` becomes ``kitt/append_learnings``.
    Same regex, so the same tokens are touched in both trees.
    """
    runtime = prefix if prefix is not None else f"{MCP_SERVER_KEY}/"
    return _SOURCE_TOOL_RE.sub(lambda m: runtime + m.group("tool"), text)


def rewrite_tool_names(text: str, prefix: str | None = None) -> str:
    """Rewrite catalog tool references into their runtime form.

    ``mcp__kitt__append_learnings`` becomes
    ``mcp__plugin_kitt-core_kitt__append_learnings``. Frontmatter
    ``tools:`` entries and prose are the same substitution: both are
    plain text as far as this function is concerned, and a grant that
    does not match the runtime name grants nothing.

    Tokens for other MCP servers are left alone, so hook-matcher
    examples (``mcp__memory__.*``) and the crew's Atlassian references
    (``mcp__plugin_atlassian_atlassian__getJiraIssue``) survive intact.
    """
    runtime = prefix if prefix is not None else runtime_tool_prefix()
    return _SOURCE_TOOL_RE.sub(lambda m: runtime + m.group("tool"), text)


def _is_excluded(rel_path: Path) -> bool:
    """True when a path relative to a copy root must not be copied."""
    if rel_path.name in EXCLUDED_FILE_NAMES:
        return True
    return any(
        part.startswith(".") or part in EXCLUDED_DIR_NAMES
        for part in rel_path.parts
    )


def _walk_files(root: Path) -> list[Path]:
    """Every copyable file under ``root``, sorted for determinism."""
    if not root.is_dir():
        return []
    return sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and not _is_excluded(p.relative_to(root))
    )


def plan_pack(pack_dir: Path, pack_meta: dict[str, Any]) -> PluginPlan:
    """Build the :class:`PluginPlan` for one catalog pack."""
    pack = pack_dir.name
    plan = PluginPlan(
        pack=pack,
        name=plugin_name_for_pack(pack),
        description=str(pack_meta.get("description") or "").strip(),
        keywords=[str(tag) for tag in pack_meta.get("tags") or []],
    )

    for dirname in (*COMPONENT_DIRS, *AUXILIARY_DIRS):
        source_dir = pack_dir / dirname
        for source in _walk_files(source_dir):
            rel = source.relative_to(pack_dir).as_posix()
            plan.files.append(
                EmittedFile(source=source, dest=f"{plan.name}/{rel}")
            )

    plan.commands = [p.stem for p in _walk_files(pack_dir / "commands")]
    plan.agents = [p.stem for p in _walk_files(pack_dir / "agents")]
    skills_dir = pack_dir / "skills"
    if skills_dir.is_dir():
        plan.skills = sorted(
            d.name
            for d in skills_dir.iterdir()
            if d.is_dir() and (d / "SKILL.md").is_file()
        )
    return plan


def plan_plugins(catalog_root: Path, catalog_yaml: Path) -> list[PluginPlan]:
    """Plan every plugin the catalog can produce, in emission order.

    Packs that ship no commands, agents or skills are skipped: an empty
    plugin is noise in ``/plugin`` and cannot do anything.
    """
    if not catalog_root.is_dir():
        raise BuildPluginsError(f"Catalog directory not found: {catalog_root}")

    packs_meta: dict[str, Any] = {}
    if catalog_yaml.is_file():
        loaded = yaml.safe_load(catalog_yaml.read_text(encoding="utf-8")) or {}
        packs_meta = loaded.get("packs") or {}

    plans: list[PluginPlan] = []
    for pack_dir in sorted(catalog_root.iterdir()):
        if not pack_dir.is_dir() or pack_dir.name in EXCLUDED_DIR_NAMES:
            continue
        plan = plan_pack(pack_dir, packs_meta.get(pack_dir.name) or {})
        if plan.ships_components:
            plans.append(plan)
    return plans


# ---------------------------------------------------------------------------
# Cross-plugin checks
# ---------------------------------------------------------------------------


def check_collisions(plans: list[PluginPlan]) -> None:
    """Fail when two plugins would ship the same command, agent or skill.

    Claude Code namespaces plugin components by plugin name, so a
    collision is not fatal to the loader. It IS fatal to routing: two
    identically named skills give the model no content-level reason to
    prefer either, which is the exact failure ``find_duplicate_
    descriptions`` exists to catch one level down. A collision here
    always means a catalog mistake (a file copied between packs instead
    of moved), so the generator refuses rather than emitting it.
    """
    problems: list[str] = []
    for kind in ("commands", "agents", "skills"):
        owners: dict[str, str] = {}
        for plan in plans:
            for name in getattr(plan, kind):
                previous = owners.get(name)
                if previous is not None:
                    problems.append(
                        f"  {kind[:-1]} {name!r} is shipped by both "
                        f"{previous!r} and {plan.name!r}"
                    )
                else:
                    owners[name] = plan.name
    if problems:
        raise PluginCollisionError(
            "Name collisions across emitted plugins:\n"
            + "\n".join(problems)
            + "\nEach command, agent and skill must live in exactly one pack."
        )


def check_skill_descriptions(catalog_root: Path, plans: list[PluginPlan]) -> None:
    """Fail when two emitted skills share a description byte for byte.

    Reuses the routing-eval checker so the generator and
    ``check_routing_evals`` cannot disagree about what a duplicate is.
    Scoped to skills that actually ship: a duplicate between two packs
    that never reach a marketplace is not this command's problem.
    """
    emitted = {name for plan in plans for name in plan.skills}
    skills = [
        skill
        for skill in scan_catalog_skills(catalog_root)
        if skill.path.parent.name in emitted
    ]
    dupes = find_duplicate_descriptions(skills)
    if dupes:
        lines = [
            f"  {a!r} and {b!r} share the description: {desc[:80]!r}"
            for a, b, desc in dupes
        ]
        raise PluginCollisionError(
            "Duplicate skill descriptions across emitted plugins:\n"
            + "\n".join(lines)
            + "\nNothing can route between two skills that describe "
            "themselves identically."
        )


# ---------------------------------------------------------------------------
# Manifest rendering
# ---------------------------------------------------------------------------


def _dump_json(data: dict[str, Any]) -> str:
    """Render a manifest: two-space indent, key order as constructed."""
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def render_plugin_manifest(
    plan: PluginPlan, version: str, kitt_metadata: dict[str, Any] | None = None
) -> str:
    """Render one ``.claude-plugin/plugin.json``.

    ``kitt_metadata`` lands under ``metadata.kitt``: the roles this
    plugin provides and consumes (see :func:`plugin_role_metadata`).
    Claude Code does not read ``metadata``; it is a sanctioned free-form
    slot, and kitt-doctor is its reader. Soft dependencies only:
    ``dependencies`` is never emitted, because a missing dependency
    disables the dependent plugin and would take the MCP server down.
    """
    manifest: dict[str, Any] = {
        "name": plan.name,
        "description": plan.description,
        "version": version,
        "author": {"name": MARKETPLACE_OWNER},
        "license": PLUGIN_LICENSE,
    }
    if plan.keywords:
        manifest["keywords"] = plan.keywords
    if kitt_metadata is not None:
        manifest["metadata"] = {"kitt": kitt_metadata}
    return _dump_json(manifest)


def plugin_role_metadata(
    plan: PluginPlan, registry: RoleRegistry, harness: str = "claude"
) -> dict[str, Any]:
    """``metadata.kitt`` for one plugin: ``provides``, ``consumes`` and,
    when a consumed role's chain names a non-kitt plugin, ``recommends``."""
    consumed: set[str] = set()
    for emitted in plan.files:
        if emitted.source.suffix.lower() in REWRITTEN_SUFFIXES:
            consumed |= roles_in(emitted.source.read_text(encoding="utf-8"))
    provides = registry.provides(plan.pack, harness)
    consumes = sorted(consumed)
    meta: dict[str, Any] = {"provides": provides, "consumes": consumes}
    recommends = registry.recommends(consumes, harness)
    if recommends:
        meta["recommends"] = recommends
    return meta


def scope_plan(plan: PluginPlan, registry: RoleRegistry, harness: str) -> PluginPlan:
    """``plan`` minus every artifact the ledger does not ship to ``harness``."""
    prefix = f"{plan.name}/"
    files = [
        f
        for f in plan.files
        if registry.file_ships(plan.pack, f.dest[len(prefix):], harness)
    ]

    def keep(names: list[str]) -> list[str]:
        return [n for n in names if registry.ships(n, harness)]

    return PluginPlan(
        pack=plan.pack,
        name=plan.name,
        description=plan.description,
        keywords=list(plan.keywords),
        files=files,
        commands=keep(plan.commands),
        agents=keep(plan.agents),
        skills=keep(plan.skills),
    )


def render_marketplace_manifest(
    plans: Sequence[PluginPlan | CopilotPluginPlan],
    version: str,
    source_base: str = ".",
) -> str:
    """Render ``.claude-plugin/marketplace.json`` for the whole tree.

    ``source_base`` is the plugin directory relative to wherever the
    manifest lands: ``"."`` for a self-contained tree, ``"./plugins"``
    when the manifest sits at a repo root above the generated tree.
    """
    entries: list[dict[str, Any]] = []
    for plan in plans:
        entry: dict[str, Any] = {
            "name": plan.name,
            "source": f"{source_base}/{plan.name}",
            "description": plan.description,
            "version": version,
        }
        if plan.keywords:
            entry["keywords"] = plan.keywords
        entries.append(entry)

    manifest: dict[str, Any] = {
        "name": MARKETPLACE_NAME,
        "owner": {"name": MARKETPLACE_OWNER},
        "description": MARKETPLACE_DESCRIPTION,
        "version": version,
        "plugins": entries,
    }
    return _dump_json(manifest)


def render_mcp_config() -> str:
    """Render ``kitt-core/.mcp.json``.

    ``${CLAUDE_PLUGIN_ROOT}`` is expanded by Claude Code in ``command``,
    ``args`` and ``env`` for stdio servers. ``KITT_PLUGIN_ROOT`` is
    passed through so the server can find its bundled resources without
    inferring anything from ``__file__`` (see
    :func:`kitt.config.plugin_resources_root`).
    """
    config = {
        "mcpServers": {
            MCP_SERVER_KEY: {
                "command": "${CLAUDE_PLUGIN_ROOT}/" + BOOTSTRAP_SCRIPT_REL,
                "env": {"KITT_PLUGIN_ROOT": "${CLAUDE_PLUGIN_ROOT}"},
            }
        }
    }
    return _dump_json(config)


def render_bootstrap_script() -> str:
    """Render the shim that launches the bundled server through uv.

    The shim exists so ``.mcp.json`` can name one stable command while
    the launch details (uv, the project path, the missing-uv guidance)
    live in a file that can be read and debugged. It resolves the
    plugin root from ``KITT_PLUGIN_ROOT`` (set by ``.mcp.json``), then
    ``CLAUDE_PLUGIN_ROOT``, then from its own location, so it also
    works when run by hand from a terminal.
    """
    return """#!/usr/bin/env bash
# Launch the KITT MCP server bundled inside this plugin.
#
# Generated by `kitt build-plugins`. Do not edit by hand: the next
# `/plugin update` overwrites it.
#
# uv is the only prerequisite. It is a static binary that installs
# into the user profile and needs no admin rights. First launch picks a
# Python inside the server's `requires-python` range (downloading one
# if none is installed) and installs the locked dependencies from PyPI
# into a venv beside the bundled server; later launches reuse it.
set -euo pipefail

plugin_root="${KITT_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
if [ -z "$plugin_root" ]; then
  script_dir="$(cd "$(dirname "$0")" && pwd)"
  plugin_root="$(dirname "$script_dir")"
fi

if ! command -v uv >/dev/null 2>&1; then
  {
    echo "kitt: uv was not found on PATH, and the bundled KITT MCP server needs it."
    echo "Install uv, then restart Claude Code:"
    echo "  Windows: powershell -c \\"irm https://astral.sh/uv/install.ps1 | iex\\""
    echo "           or: winget install astral-sh.uv"
    echo "  macOS:   brew install uv"
    echo "  Linux:   curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "Docs: https://docs.astral.sh/uv/getting-started/installation/"
  } >&2
  exit 1
fi

export KITT_PLUGIN_ROOT="$plugin_root"
exec uv run --project "$plugin_root/@SERVER_DIR@" @SERVER_ENTRY@
""".replace("@SERVER_DIR@", PLUGIN_SERVER_DIRNAME).replace(
        "@SERVER_ENTRY@", SERVER_ENTRY_POINT
    )


def render_server_pyproject(version: str) -> str:
    """Render the bundled server's ``pyproject.toml``.

    Runtime projection only. The source project's dev extra,
    ruff/mypy/pytest configuration and catalog build hook are all
    absent: none of them is needed to answer an MCP request, and every
    one of them would cost the user resolve time on first launch. The
    ``embeddings`` extra's deps are promoted into the bundle's base
    dependencies (see :data:`SERVER_DEPENDENCIES`) so the semantic
    half of CRAG works out of the box; the ``bedrock`` extra stays
    opt-in.

    ``requires-python`` is :data:`SERVER_REQUIRES_PYTHON`, the range
    the locked wheels cover, so ``uv run`` chooses a compatible
    interpreter on its own whatever the machine's default Python is.
    """
    deps = "\n".join(f'    "{dep}",' for dep in SERVER_DEPENDENCIES)
    return f"""# Generated by `kitt build-plugins`. Do not edit by hand.
#
# The runtime projection of the KITT package: the server source plus
# the dependencies it imports at run time (including the embeddings
# stack for CRAG's semantic search). `uv run --project .` resolves
# these on first launch.
[project]
name = "kitt"
version = "{version}"
description = "KITT MCP server, bundled inside the kitt-core Claude Code plugin"
requires-python = "{SERVER_REQUIRES_PYTHON}"
dependencies = [
{deps}
]

[project.scripts]
{SERVER_ENTRY_POINT} = "kitt.cli:serve"
{CLI_PROG} = "kitt.cli:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/kitt"]
"""


def render_marker(version: str) -> str:
    """Render the marker file that authorizes wipe-and-rewrite."""
    return _dump_json(
        {
            "generator": f"{CLI_PROG} build-plugins",
            "generator_version": version,
            "marketplace": MARKETPLACE_NAME,
            "warning": (
                "This directory is regenerated in full on every "
                f"`{CLI_PROG} build-plugins` run. Every file is overwritten. "
                "Edit the catalog, not this tree."
            ),
        }
    )


def render_marketplace_readme(plans: list[PluginPlan], version: str) -> str:
    """Render the marketplace README (install matrix + uv prerequisite)."""
    rows = "\n".join(
        f"| `{plan.name}` | {plan.description} |" for plan in plans
    )
    return f"""# KITT plugins

Generated by `kitt build-plugins`. Do not hand-edit: this whole tree is
rewritten on every run. Change the catalog in the `kitt` repo instead.

Marketplace: `{MARKETPLACE_NAME}` (version {version})

## Install

```
/plugin marketplace add <path-or-repo>
/plugin install {server_plugin_name()}@{MARKETPLACE_NAME}
```

Install `kitt-core` first: it carries the MCP server every other pack's
skills call. Add the rest as needed.

| Plugin | What it ships |
|--------|---------------|
{rows}

## Prerequisite: uv

`kitt-core` runs its MCP server through [uv](https://docs.astral.sh/uv/).
uv is a static binary, installs into your user profile, needs no admin
rights, and picks a Python in the server's supported range
(`{SERVER_REQUIRES_PYTHON}`), downloading one when none is installed,
so nothing else is required.

- Windows: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`,
  or `winget install astral-sh.uv`
- macOS: `brew install uv`
- Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`

On Windows, Claude Code bundles Git Bash, so the bootstrap shim and the
pack scripts run there unchanged.

The server ships a `uv.lock`, so first MCP launch installs exactly the
pinned versions and takes a few seconds. Later launches reuse the
resolved environment.

Semantic search for learnings (fastembed) installs everywhere except
Intel Macs and macOS 13 on Python 3.14, and Windows on Arm on Python 3.10,
where onnxruntime ships no wheel; there `learnings_search` falls back to
its deterministic prefilter.
"""


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def _prepare_output_dir(out_dir: Path) -> None:
    """Create or clear ``out_dir``, refusing anything we did not generate.

    The generator's contract is wipe-and-rewrite, which is exactly the
    contract that turns a mistyped ``--out`` into data loss. The marker
    file is the guard: an existing, non-empty directory without it is
    refused outright, with the path in the message.
    """
    if out_dir.exists() and not out_dir.is_dir():
        raise UnsafeOutputDirError(
            f"Output path exists and is not a directory: {out_dir}"
        )

    if out_dir.is_dir():
        entries = sorted(out_dir.iterdir())
        if entries and not (out_dir / MARKER_NAME).is_file():
            raise UnsafeOutputDirError(
                f"Refusing to write into {out_dir}: it is not empty and has "
                f"no {MARKER_NAME} marker, so it was not generated by "
                "`kitt build-plugins`. This command wipes and rewrites its "
                "output directory. Pick an empty or previously generated "
                "path, or delete that one yourself first."
            )
        for entry in entries:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()
        return

    out_dir.mkdir(parents=True)


def _write_text(path: Path, content: str, *, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if executable:
        path.chmod(0o755)


def _copy_file(source: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest)


def _emit_file(
    source: Path,
    dest: Path,
    prefix: str,
    registry: RoleRegistry | None = None,
    harness: str = "claude",
) -> None:
    """Copy one catalog file, resolving role tokens and rewriting tool
    names in markdown.

    Everything else is a byte-for-byte copy, so ``copy2``'s mode
    preservation still covers the executable scripts packs ship.
    """
    if source.suffix.lower() not in REWRITTEN_SUFFIXES:
        _copy_file(source, dest)
        return
    text = source.read_text(encoding="utf-8")
    if registry is not None:
        text = registry.resolve_text(text, harness, str(source))
    _write_text(dest, rewrite_tool_names(text, prefix))


def _write_server_bundle(
    core_dir: Path,
    repo_root: Path,
    catalog_root: Path,
    version: str,
    prefix: str,
    previous_lock: bytes | None = None,
    registry: RoleRegistry | None = None,
) -> int:
    """Copy the server into ``kitt-core/server/``. Returns the file count.

    Four parts, in the layout ``uv run --project`` and
    :func:`kitt.config.plugin_resources_root` expect:

    * ``server/src/kitt/`` - the package source, minus caches. Tests,
      evals and repo tooling live outside ``src/`` and never enter.
    * ``server/resources/`` - the catalog subtrees the surviving tools
      read at run time, plus ``catalog.yaml``. Same relative layout as
      the wheel's ``kitt/resources/``, so a plugin install and a pip
      install resolve identically. Markdown here gets the same tool-name
      rewrite as the component tree: ``get_pack_template`` hands this
      content straight to a model, so a source-form tool name in a
      template is as dead as one in a skill body. Role tokens are
      resolved too, although the wheel install serves these files raw,
      so ``tests/test_roles.py`` (T7) keeps tokens out of them.
    * ``server/pyproject.toml`` - runtime dependencies, the
      ``kitt-serve`` entry point the MCP launch runs, and the ``kitt``
      command line the operator's ``scripts/approve-reqs.sh`` runs.
    * ``server/uv.lock`` - the pinned resolution of those dependencies,
      produced by ``uv lock`` (see :data:`SERVER_LOCK_NAME`).
    """
    server_dir = core_dir / PLUGIN_SERVER_DIRNAME
    count = 0

    package_src = repo_root / "src" / "kitt"
    for source in _walk_package_files(package_src):
        rel = source.relative_to(package_src)
        _copy_file(source, server_dir / "src" / "kitt" / rel)
        count += 1

    resources_dir = server_dir / PLUGIN_RESOURCES_DIRNAME
    for parts in BUNDLED_RESOURCES:
        subtree = catalog_root.joinpath(*parts)
        for source in _walk_files(subtree):
            rel = source.relative_to(subtree)
            _emit_file(
                source,
                resources_dir.joinpath(*parts, *rel.parts),
                prefix,
                registry,
            )
            count += 1

    catalog_yaml = repo_root / "catalog.yaml"
    if catalog_yaml.is_file():
        _copy_file(catalog_yaml, resources_dir / "catalog.yaml")
        count += 1

    _write_text(server_dir / "pyproject.toml", render_server_pyproject(version))
    _lock_server_bundle(server_dir, previous_lock)
    return count + 2


def _read_previous_lock(out_dir: Path) -> bytes | None:
    """The lock a prior build left at ``out_dir``, if any, before the wipe."""
    lock = (
        out_dir / server_plugin_name() / PLUGIN_SERVER_DIRNAME / SERVER_LOCK_NAME
    )
    return lock.read_bytes() if lock.is_file() else None


def _lock_server_bundle(server_dir: Path, previous_lock: bytes | None) -> None:
    """Write ``server/uv.lock`` with ``uv lock``.

    Seeds the directory with the previous lock first so uv keeps the
    existing resolution wherever the constraints still allow it; a
    build therefore changes the lock only when ``SERVER_DEPENDENCIES``
    or the registry's ability to satisfy them changed.
    """
    uv = shutil.which("uv")
    if uv is None:
        raise BuildPluginsError(
            "uv was not found on PATH. build-plugins runs `uv lock` to pin "
            "the bundled server's dependencies. Install uv: "
            "https://docs.astral.sh/uv/getting-started/installation/"
        )
    if previous_lock is not None:
        (server_dir / SERVER_LOCK_NAME).write_bytes(previous_lock)
    result = subprocess.run(
        [uv, "lock", "--project", str(server_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise BuildPluginsError(
            f"`uv lock` failed for the bundled server at {server_dir}:\n"
            f"{result.stderr.strip()}"
        )


def _walk_package_files(package_src: Path) -> list[Path]:
    """Every file of the server package worth shipping, sorted."""
    if not package_src.is_dir():
        raise BuildPluginsError(f"Server package source not found: {package_src}")
    return sorted(
        p
        for p in package_src.rglob("*")
        if p.is_file()
        and p.suffix not in {".pyc", ".pyo"}
        and not _is_excluded(p.relative_to(package_src))
    )


def build_plugins(
    out_dir: Path,
    repo_root: Path,
    marketplace_root: Path | None = None,
    copilot_out: Path | None = None,
) -> BuildResult:
    """Generate the whole marketplace tree at ``out_dir``.

    Args:
        out_dir: Plugin tree root. Created if absent; wiped and
            rewritten if it carries this generator's marker file;
            refused otherwise.
        repo_root: The ``kitt`` repo root (holds ``catalog/``,
            ``catalog.yaml`` and ``src/kitt/``).
        marketplace_root: Where ``.claude-plugin/marketplace.json``
            lands. ``None`` (the default) keeps the tree self-contained:
            the manifest sits inside ``out_dir`` and each plugin's
            ``source`` is ``./<name>``. Pass the repo root to host the
            marketplace from git: the manifest is written at
            ``<marketplace_root>/.claude-plugin/`` with sources
            pointing into ``out_dir``, which must sit inside
            ``marketplace_root``. Only that one manifest file is
            written outside ``out_dir``; nothing else there is touched.
        copilot_out: When set, also emit the GitHub Copilot CLI plugin
            tree here (same safety rules as ``out_dir``; must not
            overlap it). Its marketplace manifest goes to
            ``.github/plugin/marketplace.json`` under
            ``marketplace_root`` when that is set, else inside
            ``copilot_out``.

    Raises:
        UnsafeOutputDirError: ``out_dir`` exists, is non-empty, and was
            not generated by this command.
        BuildPluginsError: ``marketplace_root`` is set and ``out_dir``
            is not inside it.
        PluginCollisionError: two plugins would ship the same component
            name or two emitted skills share a description.
        BuildPluginsError: the catalog or the server source is missing.
    """
    catalog_root = repo_root / "catalog"
    catalog_yaml = repo_root / "catalog.yaml"
    version = to_semver(__version__)
    source_base, manifest_path = _resolve_manifest_location(out_dir, marketplace_root)

    registry = load_registry(catalog_root)
    all_plans = plan_plugins(catalog_root, catalog_yaml)
    plans = [scope_plan(p, registry, "claude") for p in all_plans]
    plans = [p for p in plans if p.ships_components]
    if not plans:
        raise BuildPluginsError(
            f"No pack under {catalog_root} ships commands, agents or skills."
        )
    check_collisions(plans)
    check_skill_descriptions(catalog_root, plans)

    core_plan = next((p for p in plans if p.pack == CORE_PACK), None)
    if core_plan is None:
        raise BuildPluginsError(
            f"Pack {CORE_PACK!r} is missing from {catalog_root}; it carries "
            "the MCP server and cannot be skipped."
        )

    copilot_plans = None
    if copilot_out is not None:
        copilot_plans, copilot_source_base, copilot_manifest_path = (
            _plan_copilot(
                out_dir, copilot_out, marketplace_root, all_plans, registry
            )
        )

    previous_lock = _read_previous_lock(out_dir)
    _prepare_output_dir(out_dir)
    if copilot_out is not None:
        _prepare_output_dir(copilot_out)

    # One prefix for the whole tree: `kitt` is the marketplace's only
    # MCP server, and `kitt-core` is the only plugin that declares it.
    prefix = runtime_tool_prefix(core_plan.name)

    file_count = 0
    for plan in plans:
        for emitted in plan.files:
            _emit_file(emitted.source, out_dir / emitted.dest, prefix, registry)
            file_count += 1
        _write_text(
            out_dir / plan.name / PLUGIN_MANIFEST_DIR / PLUGIN_MANIFEST_NAME,
            render_plugin_manifest(
                plan, version, plugin_role_metadata(plan, registry)
            ),
        )
        file_count += 1

    core_dir = out_dir / core_plan.name
    _write_text(core_dir / MCP_CONFIG_NAME, render_mcp_config())
    _write_text(
        core_dir / BOOTSTRAP_SCRIPT_REL, render_bootstrap_script(), executable=True
    )
    _write_text(core_dir / RESOLVED_DATA_REL, registry.resolved_json("claude"))
    file_count += 3
    file_count += _write_server_bundle(
        core_dir,
        repo_root,
        catalog_root,
        version,
        prefix,
        previous_lock,
        registry,
    )

    _write_text(
        manifest_path, render_marketplace_manifest(plans, version, source_base)
    )
    _write_text(out_dir / "README.md", render_marketplace_readme(plans, version))
    _write_text(out_dir / MARKER_NAME, render_marker(version))
    file_count += 3

    copilot_result = None
    if copilot_out is not None and copilot_plans is not None:
        copilot_result = _write_copilot_tree(
            copilot_out,
            copilot_plans,
            core_dir / PLUGIN_SERVER_DIRNAME,
            catalog_root,
            version,
            copilot_source_base,
            copilot_manifest_path,
            registry,
        )

    return BuildResult(
        out_dir=out_dir,
        marketplace_name=MARKETPLACE_NAME,
        version=version,
        plugins=plans,
        file_count=file_count,
        manifest_path=manifest_path,
        copilot=copilot_result,
    )


def _plan_copilot(
    out_dir: Path,
    copilot_out: Path,
    marketplace_root: Path | None,
    plans: list[PluginPlan],
    registry: RoleRegistry,
) -> tuple[list[CopilotPluginPlan], str, Path]:
    """Render every Copilot plugin in memory and check it, before any write."""
    from .copilot_plugins import (
        COPILOT_MANIFEST_DIR,
        check_copilot_collisions,
        copilot_tool_prefix,
        plan_copilot_plugin,
    )

    a, b = out_dir.resolve(), copilot_out.resolve()
    if a == b or a in b.parents or b in a.parents:
        raise BuildPluginsError(
            f"--copilot-out {b} must not overlap --out {a}: each tree is "
            "wiped and rewritten on its own."
        )

    prefix = copilot_tool_prefix(MCP_SERVER_KEY)
    copilot_plans = [
        plan_copilot_plugin(plan, prefix, copilot_rewrite_tool_names, registry)
        for plan in plans
    ]
    copilot_plans = [
        p for p in copilot_plans if p.agents or p.skills
    ]
    core = next((p for p in copilot_plans if p.pack == CORE_PACK), None)
    if core is None:
        raise BuildPluginsError(
            f"Pack {CORE_PACK!r} ships nothing to Copilot; it carries the MCP "
            "server and cannot be skipped."
        )
    core.files[RESOLVED_DATA_REL] = registry.resolved_json("copilot").encode(
        "utf-8"
    )
    problems = check_copilot_collisions(copilot_plans)
    if problems:
        raise PluginCollisionError(
            "Name collisions across emitted Copilot plugins:\n"
            + "\n".join(problems)
            + "\nOn Copilot, commands ship as skills and share their namespace."
        )

    manifest_rel = Path(COPILOT_MANIFEST_DIR) / MARKETPLACE_MANIFEST_NAME
    if marketplace_root is None:
        return copilot_plans, ".", copilot_out / manifest_rel
    root = marketplace_root.resolve()
    try:
        rel = b.relative_to(root)
    except ValueError:
        raise BuildPluginsError(
            f"--copilot-out {b} must sit inside --marketplace-root {root}."
        ) from None
    if rel == Path("."):
        return copilot_plans, ".", copilot_out / manifest_rel
    return copilot_plans, f"./{rel.as_posix()}", root / manifest_rel


def _write_copilot_tree(
    copilot_out: Path,
    copilot_plans: list[CopilotPluginPlan],
    claude_server: Path,
    catalog_root: Path,
    version: str,
    source_base: str,
    manifest_path: Path,
    registry: RoleRegistry,
) -> CopilotBuildResult:
    from .copilot_plugins import (
        COPILOT_MANIFEST_DIR,
        CopilotBuildResult,
        copilot_tool_prefix,
        copy_server_bundle,
        render_copilot_mcp_config,
        render_copilot_plugin_manifest,
        render_copilot_readme,
        write_copilot_plugin,
    )

    file_count = 0
    for plan in copilot_plans:
        plugin_dir = copilot_out / plan.name
        file_count += write_copilot_plugin(plan, plugin_dir)
        _write_text(
            plugin_dir / COPILOT_MANIFEST_DIR / PLUGIN_MANIFEST_NAME,
            render_copilot_plugin_manifest(
                plan, version, MARKETPLACE_OWNER, PLUGIN_LICENSE
            ),
        )
        file_count += 1

    core = next(p for p in copilot_plans if p.pack == CORE_PACK)
    core_dir = copilot_out / core.name
    _write_text(
        core_dir / MCP_CONFIG_NAME,
        render_copilot_mcp_config(MCP_SERVER_KEY, BOOTSTRAP_SCRIPT_REL),
    )
    _write_text(
        core_dir / BOOTSTRAP_SCRIPT_REL, render_bootstrap_script(), executable=True
    )
    file_count += 2
    file_count += copy_server_bundle(
        claude_server,
        core_dir / PLUGIN_SERVER_DIRNAME,
        catalog_root,
        PLUGIN_RESOURCES_DIRNAME,
        copilot_tool_prefix(MCP_SERVER_KEY),
        copilot_rewrite_tool_names,
        registry.resolver("copilot"),
    )

    # Same entry shape as the Claude marketplace; the plans carry the
    # same name/description/keywords fields render_marketplace_manifest reads.
    _write_text(
        manifest_path,
        render_marketplace_manifest(copilot_plans, version, source_base),
    )
    _write_text(
        copilot_out / "README.md",
        render_copilot_readme(
            copilot_plans, version, MARKETPLACE_NAME, core.name
        ),
    )
    _write_text(copilot_out / MARKER_NAME, render_marker(version))
    file_count += 3

    return CopilotBuildResult(
        out_dir=copilot_out,
        plugins=copilot_plans,
        file_count=file_count,
        manifest_path=manifest_path,
    )


def _resolve_manifest_location(
    out_dir: Path, marketplace_root: Path | None
) -> tuple[str, Path]:
    """Decide where ``marketplace.json`` goes and how it names plugin dirs.

    Returns ``(source_base, manifest_path)``. Self-contained trees keep
    both inside ``out_dir``. Hosted trees put the manifest under
    ``marketplace_root`` and point sources at ``out_dir`` relative to
    it, so a ``/plugin marketplace add <repo>`` resolves every plugin.
    """
    manifest_rel = Path(PLUGIN_MANIFEST_DIR) / MARKETPLACE_MANIFEST_NAME
    if marketplace_root is None:
        return ".", out_dir / manifest_rel

    root = marketplace_root.resolve()
    out = out_dir.resolve()
    try:
        rel = out.relative_to(root)
    except ValueError:
        raise BuildPluginsError(
            f"--out {out} must sit inside --marketplace-root {root}: the "
            "marketplace manifest can only reference plugins by a relative "
            "path below itself."
        ) from None
    if rel == Path("."):
        # Manifest and tree coincide: that is just the self-contained layout.
        return ".", out_dir / manifest_rel
    return f"./{rel.as_posix()}", root / manifest_rel


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the repo root that holds ``catalog/`` and ``src/kitt/``.

    Walks up from this module's own location, which is correct for both
    an editable install (the repo itself) and a source checkout. A
    non-editable install has no catalog to build from, and the error
    says so rather than emitting an empty marketplace.
    """
    here = (start or Path(__file__)).resolve()
    for candidate in [here, *here.parents]:
        if (candidate / "catalog").is_dir() and (candidate / "src" / "kitt").is_dir():
            return candidate
    raise BuildPluginsError(
        "Could not find the kitt repo root (a directory holding both "
        f"catalog/ and src/kitt/) above {here}. `kitt build-plugins` "
        "generates from the source catalog and must run from a checkout."
    )


def _count(n: int, noun: str) -> str:
    """``2, "skill"`` -> ``"2 skills"``; zero renders as the empty string."""
    if n == 0:
        return ""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def format_build_report(result: BuildResult) -> str:
    """Human-readable summary of a completed run."""
    lines = [
        f"Wrote {result.marketplace_name} to {result.out_dir}",
        f"  version: {result.version}",
        f"  plugins: {len(result.plugins)}",
    ]
    for plan in result.plugins:
        parts = [
            _count(len(plan.commands), "command"),
            _count(len(plan.agents), "agent"),
            _count(len(plan.skills), "skill"),
        ]
        parts = [part for part in parts if part]
        suffix = " + bundled MCP server" if plan.pack == CORE_PACK else ""
        lines.append(f"    {plan.name}: {', '.join(parts)}{suffix}")
    lines.append(f"  files: {result.file_count}")
    if result.manifest_path is not None and not _is_within(
        result.manifest_path, result.out_dir
    ):
        lines.append(f"  marketplace manifest: {result.manifest_path}")
    if result.copilot is not None:
        cp = result.copilot
        lines.append(f"Wrote Copilot CLI plugins to {cp.out_dir}")
        for cplan in cp.plugins:
            parts = [
                _count(len(cplan.agents), "agent"),
                _count(len(cplan.skills), "skill"),
            ]
            parts = [part for part in parts if part]
            suffix = " + bundled MCP server" if cplan.pack == CORE_PACK else ""
            lines.append(f"    {cplan.name}: {', '.join(parts)}{suffix}")
        lines.append(f"  files: {cp.file_count}")
        if not _is_within(cp.manifest_path, cp.out_dir):
            lines.append(f"  marketplace manifest: {cp.manifest_path}")
    return "\n".join(lines)


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
    except ValueError:
        return False
    return True

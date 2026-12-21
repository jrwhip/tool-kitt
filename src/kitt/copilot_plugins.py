"""Emit the GitHub Copilot CLI plugin tree alongside the Claude one.

:func:`kitt.build_plugins.build_plugins` calls this when given a
``copilot_out`` directory. It projects the same catalog packs into the
Copilot CLI plugin format, using the converters in
:mod:`kitt.converters` and the tier tables in
:mod:`kitt.conversion_manifest`:

* **Agents** become ``agents/<name>.agent.md`` via
  :func:`~kitt.converters.to_copilot_agent` (canonical Copilot tool
  names, tier-2 path rewrites). Tier-3 agents are skipped.
* **Commands** become generated Agent Skills,
  ``skills/<command>/SKILL.md``, via
  :func:`~kitt.converters.to_copilot_skill`. Copilot CLI has no
  markdown slash commands; a skill named after the command is invocable
  as ``/<command>``. Tier-3 commands are skipped, except the Skill-tool
  wrappers the manifest marks convertible for Copilot.
* **Skills** are copied as they are. Their bodies are NOT path-rewritten:
  many of them teach authoring Claude Code artifacts and must keep their
  literal ``.claude/`` paths. They get the tool-name rewrite only.
* ``scripts/``, ``templates/`` and ``data/`` ride along, because skills
  reference them by relative path. ``hooks/`` rides along too, scoped by
  the ledger: each hook handler detects the harness from its payload, and
  the ``kitt-configure-*`` command-skills register it in
  ``.github/hooks/kitt-<hook>.json`` (see docs/copilot-hooks.md). The
  directory is inert until then: Copilot loads plugin hooks only from a
  plugin's ``hooks.json`` / ``hooks/hooks.json``, which kitt never emits.
* ``kitt-core`` carries the MCP server: ``.mcp.json``, the bootstrap
  shim and the bundled ``server/`` (copied from the Claude tree, which
  already holds the ``uv.lock``).

Layout, per the Copilot CLI plugin reference (legacy plugin format):
the manifest lives at ``<plugin>/.github/plugin/plugin.json`` and the
marketplace at ``.github/plugin/marketplace.json``. Copilot checks
``.github/plugin/marketplace.json`` before ``.claude-plugin/
marketplace.json``, so one repo can host both marketplaces and each CLI
gets its own tree.

Role tokens (``{{role:<id>[|form]}}``) are resolved for Copilot from
``catalog/roles.yaml``, and the artifact ledger decides what ships:
a component reaches this tree only when its ``ships`` list in
``catalog/artifacts.yaml`` names ``copilot``. The ledger and the tier
tables must agree; a disagreement fails the build.

MCP tool names. The catalog spells KITT tools ``mcp__kitt__<tool>``.
Copilot grants an MCP server's tools as ``<server>/<tool>``, so the
Copilot tree rewrites them to ``kitt/<tool>`` (frontmatter and prose
alike, one rewrite site, the same policy as the Claude tree).

Generation is deterministic and total in the same way as the Claude
tree, and the output directory is guarded by the same marker file.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .converters import is_convertible, to_copilot_agent, to_copilot_skill

if TYPE_CHECKING:
    from .build_plugins import PluginPlan
    from .roles import RoleRegistry

Rewrite = Callable[[str, str], str]
Resolve = Callable[[str], str]

COPILOT_MANIFEST_DIR = ".github/plugin"
"""Where Copilot's legacy-format ``plugin.json`` and the Copilot
``marketplace.json`` live, relative to a plugin dir and the marketplace
root respectively."""

COPILOT_AGENT_SUFFIX = ".agent.md"

COPILOT_AUXILIARY_DIRS: tuple[str, ...] = ("hooks", "scripts", "templates", "data")
"""Support directories copied into Copilot plugins, each file scoped by
the artifact ledger (a hook's manifest and handler ship where the hook
does; unowned support files such as ``hooks/README.md`` ship always)."""

COPILOT_PLUGIN_ROOT_VAR = "${PLUGIN_ROOT}"
"""Copilot expands this in stdio MCP ``args``, ``env`` and ``cwd``. It
is not documented to expand in ``command``, so ``.mcp.json`` runs the
shim through ``bash`` with the path in ``args``."""


@dataclass
class CopilotPluginPlan:
    """One Copilot plugin, fully rendered in memory before anything is written."""

    name: str
    pack: str
    description: str
    keywords: list[str]
    files: dict[str, bytes | Path] = field(default_factory=dict)
    """Plugin-relative path -> rendered bytes, or a source path to copy."""
    agents: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    """Catalog skills plus command-skills, sorted."""
    skipped: list[str] = field(default_factory=list)
    """``kind:name`` of every catalog component that did not convert."""


@dataclass(frozen=True)
class CopilotBuildResult:
    out_dir: Path
    plugins: list[CopilotPluginPlan]
    file_count: int
    manifest_path: Path


def copilot_tool_prefix(server_key: str) -> str:
    """How a Copilot agent grants one tool of an MCP server: ``<server>/``."""
    return f"{server_key}/"


def _ships_to_copilot(
    registry: RoleRegistry | None, pack: str, rel: str, kind: str, name: str
) -> bool:
    """The ledger's verdict, held against the tier tables.

    Without a registry the tier tables decide alone (the pre-ledger
    behaviour, kept for callers that plan without a catalog).
    """
    convertible = is_convertible(name, kind, cli="copilot")  # type: ignore[arg-type]
    if registry is None:
        return convertible
    ships = registry.file_ships(pack, rel, "copilot")
    if ships != convertible:
        from .roles import RoleRegistryError

        raise RoleRegistryError(
            f"{kind} {name!r}: catalog/artifacts.yaml says it "
            f"{'ships' if ships else 'does not ship'} to copilot, but "
            "conversion_manifest.py tiers make it "
            f"{'convertible' if convertible else 'not convertible'}; "
            "make them agree"
        )
    return ships


def plan_copilot_plugin(
    plan: PluginPlan,
    prefix: str,
    rewrite: Rewrite,
    registry: RoleRegistry | None = None,
) -> CopilotPluginPlan:
    """Render one Copilot plugin from a Claude :class:`PluginPlan`.

    ``rewrite(text, prefix)`` is the tool-name rewrite from
    :mod:`kitt.build_plugins`, passed in to keep the import one-way.
    ``registry`` scopes emission to artifacts whose ledger ``ships``
    names copilot and resolves role tokens for Copilot. ``plan`` must be
    the unscoped catalog plan, so an artifact retired on Claude can still
    ship here.
    """
    resolve_text = registry.resolve_text if registry is not None else None
    out = CopilotPluginPlan(
        name=plan.name,
        pack=plan.pack,
        description=plan.description,
        keywords=list(plan.keywords),
    )
    for emitted in plan.files:
        rel = emitted.dest.split("/", 1)[1]
        top = rel.split("/", 1)[0]
        source: Path = emitted.source

        def resolve(text: str, _src: Path = source) -> str:
            if resolve_text is None:
                return text
            return resolve_text(text, "copilot", str(_src))

        if top == "agents":
            name = source.stem
            if not _ships_to_copilot(registry, plan.pack, rel, "agent", name):
                out.skipped.append(f"agent:{name}")
                continue
            text = to_copilot_agent(
                source.read_text(encoding="utf-8"),
                name,
                resolve if registry is not None else None,
            )
            out.files[f"agents/{name}{COPILOT_AGENT_SUFFIX}"] = _md(
                rewrite(text, prefix)
            )
            out.agents.append(name)
        elif top == "commands":
            name = source.stem
            if not _ships_to_copilot(registry, plan.pack, rel, "command", name):
                out.skipped.append(f"command:{name}")
                continue
            text = to_copilot_skill(
                source.read_text(encoding="utf-8"),
                name,
                resolve if registry is not None else None,
            )
            out.files[f"skills/{name}/SKILL.md"] = _md(rewrite(text, prefix))
            out.skills.append(name)
        elif top == "skills" or top in COPILOT_AUXILIARY_DIRS:
            if registry is not None and not registry.file_ships(
                plan.pack, rel, "copilot"
            ):
                continue
            if source.suffix.lower() == ".md":
                out.files[rel] = _md(
                    rewrite(resolve(source.read_text(encoding="utf-8")), prefix)
                )
            else:
                out.files[rel] = source
        # Anything else: not part of the Copilot tree.

    catalog_skills = (
        plan.skills
        if registry is None
        else [s for s in plan.skills if registry.ships(s, "copilot")]
    )
    out.skills = sorted(set(out.skills) | set(catalog_skills))
    out.agents.sort()
    out.skipped.sort()
    return out


def _md(text: str) -> bytes:
    return text.encode("utf-8")


def check_copilot_collisions(plans: list[CopilotPluginPlan]) -> list[str]:
    """Names that two Copilot components would share, as error lines.

    On Copilot, commands and skills share one namespace (commands ship
    as skills), so a command and a skill with the same name collide
    here even though they do not in the Claude tree.
    """
    problems: list[str] = []
    for kind in ("agents", "skills"):
        owners: dict[str, str] = {}
        for plan in plans:
            for name in getattr(plan, kind):
                if name in owners:
                    problems.append(
                        f"  copilot {kind[:-1]} {name!r} is shipped by both "
                        f"{owners[name]!r} and {plan.name!r}"
                    )
                else:
                    owners[name] = plan.name
    return problems


def render_copilot_plugin_manifest(
    plan: CopilotPluginPlan, version: str, author: str, license_: str
) -> str:
    manifest: dict[str, Any] = {
        "name": plan.name,
        "description": plan.description,
        "version": version,
        "author": {"name": author},
        "license": license_,
    }
    if plan.keywords:
        manifest["keywords"] = plan.keywords
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def render_copilot_mcp_config(server_key: str, bootstrap_rel: str) -> str:
    """Render ``kitt-core/.mcp.json`` for Copilot CLI."""
    config = {
        "mcpServers": {
            server_key: {
                "type": "stdio",
                "command": "bash",
                "args": [f"{COPILOT_PLUGIN_ROOT_VAR}/{bootstrap_rel}"],
                "env": {"KITT_PLUGIN_ROOT": COPILOT_PLUGIN_ROOT_VAR},
                "tools": ["*"],
            }
        }
    }
    return json.dumps(config, indent=2, ensure_ascii=False) + "\n"


def render_copilot_readme(
    plans: list[CopilotPluginPlan], version: str, marketplace: str, core: str
) -> str:
    rows = "\n".join(f"| `{p.name}` | {p.description} |" for p in plans)
    skipped = sorted(s for p in plans for s in p.skipped)
    skipped_block = (
        "\n".join(f"- `{s}`" for s in skipped) if skipped else "- (none)"
    )
    return f"""# KITT plugins for GitHub Copilot CLI

Generated by `kitt build-plugins`. Do not hand-edit: this whole tree is
rewritten on every run. Change the catalog in the `kitt` repo instead.

Marketplace: `{marketplace}` (version {version})

## Install

```
copilot plugin marketplace add <path-or-repo>
copilot plugin install {core}@{marketplace}
```

Install `{core}` first: it carries the MCP server every other pack's
skills call. KITT skills keep their names, so `/kitt-doctor` and
friends are invoked the same way as on Claude Code; any convertible
command ships as an Agent Skill of the same name.

| Plugin | What it ships |
|--------|---------------|
{rows}

## Prerequisite: uv

`{core}` runs its MCP server through [uv](https://docs.astral.sh/uv/),
exactly as the Claude Code plugin does.

## Hooks

`{core}` ships KITT's hooks (`hooks/`) for Copilot CLI too. They are
inert until registered per project: run the `/kitt-configure-*` skills
(`kitt-configure-git-guard`, `kitt-configure-prompt-log`,
`kitt-configure-approval-guard`, `kitt-configure-capture-skill-hook`,
`kitt-configure-token-usage-hook`),
which write `.github/hooks/kitt-<hook>.json`. Token usage is partial on
Copilot (per-tool calls and result sizes only; Copilot's hook payloads
carry no token counts). See `hooks/README.md` in `{core}`.

## Not shipped for Copilot

These catalog components are Claude Code-specific (see the tier-3
reasons in `conversion_manifest.py`):

{skipped_block}
"""


def write_copilot_plugin(plan: CopilotPluginPlan, plugin_dir: Path) -> int:
    """Write one planned plugin's files. Returns the file count."""
    count = 0
    for rel, content in sorted(plan.files.items()):
        dest = plugin_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Path):
            shutil.copy2(content, dest)
        else:
            dest.write_bytes(content)
        count += 1
    return count


def copy_server_bundle(
    claude_server: Path,
    copilot_server: Path,
    catalog_root: Path,
    resources_dirname: str,
    prefix: str,
    rewrite: Rewrite,
    resolve: Resolve | None = None,
) -> int:
    """Copy the Claude tree's built ``server/`` into the Copilot tree.

    The lock and package source carry over byte for byte. Markdown under
    ``resources/`` is re-rendered from the catalog with the Copilot tool
    prefix (and Copilot role resolution): ``get_pack_template`` hands it
    straight to a model, so a Claude-form tool name there would be a dead
    reference on Copilot.
    """
    count = 0
    resources = claude_server / resources_dirname
    for source in sorted(p for p in claude_server.rglob("*") if p.is_file()):
        rel = source.relative_to(claude_server)
        dest = copilot_server / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if resources in source.parents and source.suffix.lower() == ".md":
            catalog_source = catalog_root / source.relative_to(resources)
            text = catalog_source.read_text(encoding="utf-8")
            if resolve is not None:
                text = resolve(text)
            text = rewrite(text, prefix)
            dest.write_text(text, encoding="utf-8")
        else:
            shutil.copy2(source, dest)
        count += 1
    return count

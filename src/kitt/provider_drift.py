"""Weekly check that the role registry's external providers still exist.

``catalog/roles.yaml`` names official Claude Code and Copilot CLI
providers: plugins from Anthropic's marketplaces and the built-in
commands, agents and modes of each CLI. Upstream renames and removals
would leave a chain pointing at nothing, so this module compares the
registry with the live sources:

- every marketplace plugin item a chain or candidate names (the plugin
  entry in ``.claude-plugin/marketplace.json`` and the skill, agent or
  command file inside the plugin);
- every built-in, against the Claude Code commands page and the Copilot
  CLI command reference;
- official plugins and built-ins that no role references but whose name
  and description share keywords with a role (possible new overlap);
- official plugins and built-ins that are new since the committed
  ``catalog/official-snapshot.json``.

It never edits ``roles.yaml``: findings go to a human.

Parsing and comparison are pure functions over text and dicts, so the
tests run offline. Network I/O is confined to :func:`fetch_sources`.

Exit codes of :func:`main`: 0 clean, 1 drift (a referenced provider is
gone, renamed or changed kind), 2 informational only (possible overlaps,
new upstream entries, or sources that could not be fetched).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .roles import Provider, RoleRegistry

SNAPSHOT_FILE = "official-snapshot.json"
SNAPSHOT_SCHEMA = 1

DEFAULT_MARKETPLACE_REPOS: dict[str, str] = {
    "claude-plugins-official": "anthropics/claude-plugins-official",
}
"""Fallback when a ``marketplaces:`` entry in roles.yaml has no ``repo``."""

CLAUDE_COMMANDS_URLS: tuple[str, ...] = (
    "https://code.claude.com/docs/en/commands.md",
)
COPILOT_REFERENCE_URLS: tuple[str, ...] = (
    # The docs source is plain markdown (with Liquid variables) and is
    # reachable wherever raw.githubusercontent.com is; the rendered
    # article API is the fallback.
    "https://raw.githubusercontent.com/github/docs/main/content/copilot/"
    "reference/copilot-cli-reference/cli-command-reference.md",
    "https://docs.github.com/api/article/body?pathname="
    "/en/copilot/reference/copilot-cli-reference/cli-command-reference",
)

OFFICIAL_AUTHOR = "anthropic"

DRIFT = "drift"
UNKNOWN = "unknown"
OVERLAP = "overlap"
NEW = "new"
GONE = "gone"
OK = "ok"

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Reference:
    """One external provider named by the registry."""

    role: str
    harness: str
    where: str  # "chain" or "candidate"
    provider: Provider

    @property
    def label(self) -> str:
        p = self.provider
        if p.plugin:
            what = f"{p.kind} `{p.name}` in `{p.plugin}@{p.marketplace}`"
        else:
            what = f"{p.kind} `{p.invoke or p.name}`"
        return f"{what} (role `{self.role}`, {self.harness} {self.where})"


@dataclass(frozen=True)
class PluginEntry:
    name: str
    description: str
    author: str | None
    source: Any

    @property
    def local_dir(self) -> str | None:
        """The plugin's directory inside the marketplace repo, if local."""
        if isinstance(self.source, str):
            return self.source.strip().removeprefix("./").rstrip("/")
        return None


@dataclass(frozen=True)
class Marketplace:
    name: str
    owner: str | None
    plugins: Mapping[str, PluginEntry]
    renames: Mapping[str, str | None]
    paths: frozenset[str] | None = None
    """Every file path in the marketplace repo, or None if not listed."""


@dataclass(frozen=True)
class BuiltinDocs:
    """Built-ins one CLI documents: name -> description."""

    commands: Mapping[str, str]
    agents: Mapping[str, str] = field(default_factory=dict)
    text: str = ""
    """The page text with ``<kbd>`` tags removed, for key-binding checks."""


@dataclass(frozen=True)
class Finding:
    kind: str  # DRIFT, UNKNOWN, OVERLAP, NEW, GONE, OK
    message: str
    acknowledged: bool = False
    """An overlap already recorded in the snapshot: shown, not counted."""


@dataclass
class Sources:
    marketplaces: dict[str, Marketplace | None]
    marketplace_errors: dict[str, str]
    builtins: dict[str, BuiltinDocs | None]
    builtin_errors: dict[str, str]
    urls: dict[str, str] = field(default_factory=dict)
    """Where each source was read from: marketplace or harness -> URL."""


@dataclass
class Report:
    findings: list[Finding]
    sources: dict[str, str] = field(default_factory=dict)
    """Source name -> URL it was read from, listed in the report."""

    def of(self, kind: str, *, acknowledged: bool | None = False) -> list[Finding]:
        return [
            f
            for f in self.findings
            if f.kind == kind and (acknowledged is None or f.acknowledged == acknowledged)
        ]

    @property
    def exit_code(self) -> int:
        if self.of(DRIFT):
            return 1
        if self.of(UNKNOWN) or self.of(OVERLAP) or self.of(NEW):
            return 2
        return 0

    @property
    def title(self) -> str:
        drift = len(self.of(DRIFT))
        overlaps = len(self.of(OVERLAP))
        new = len(self.of(NEW))
        unknown = len(self.of(UNKNOWN))
        parts = [f"{drift} removed/renamed", f"{overlaps} possible overlaps"]
        if new:
            parts.append(f"{new} new upstream")
        if unknown:
            parts.append(f"{unknown} unknown")
        return "Provider drift: " + ", ".join(parts)

    def to_markdown(self) -> str:
        lines = [f"# {self.title}", ""]
        lines.append(
            "Weekly comparison of `catalog/roles.yaml` with the official "
            "marketplaces and the Claude Code / Copilot CLI docs "
            "(`kitt provider-drift`). Nothing here edits the registry; see "
            "docs/role-registry.md, \"Keeping providers current\"."
        )
        lines.append("")
        sections = [
            (DRIFT, "Drift: referenced provider removed, renamed or changed"),
            (UNKNOWN, "Unknown: could not check"),
            (OVERLAP, "Possible new overlaps (review by hand)"),
            (NEW, "New upstream since the snapshot"),
            (GONE, "Gone upstream since the snapshot (not referenced)"),
        ]
        for kind, heading in sections:
            items = self.of(kind)
            lines.append(f"## {heading} ({len(items)})")
            lines.append("")
            if items:
                lines.extend(f"- {f.message}" for f in items)
            else:
                lines.append("None.")
            lines.append("")
        acked = self.of(OVERLAP, acknowledged=True)
        if acked:
            lines.append(
                f"<details><summary>Overlaps already acknowledged in the "
                f"snapshot ({len(acked)})</summary>"
            )
            lines.append("")
            lines.extend(f"- {f.message}" for f in acked)
            lines.append("")
            lines.append("</details>")
            lines.append("")
        if self.of(DRIFT) or self.of(OVERLAP):
            lines.append("## For the fixer")
            lines.append("")
            lines.append(
                "Each finding names the affected role in `catalog/roles.yaml` "
                "(`role ...`), the harness, and the old provider. Fix drift by "
                "editing that role's provider chain (never delete ledger entries "
                "in `catalog/artifacts.yaml`), then run `uv run kitt build-plugins "
                "--out plugins --marketplace-root .` and `uv run pytest -q`. "
                "Possible overlaps are decisions for the owner: propose them in "
                "the PR, or record them with `uv run kitt provider-drift "
                "--update-snapshot --acknowledge-overlaps`."
            )
            lines.append("")
        if self.sources:
            lines.append("## Sources")
            lines.append("")
            lines.extend(f"- {name}: {url}" for name, url in sorted(self.sources.items()))
            lines.append("")
        ok = self.of(OK)
        lines.append(f"<details><summary>Checked and present ({len(ok)})</summary>")
        lines.append("")
        lines.extend(f"- {f.message}" for f in ok)
        lines.append("")
        lines.append("</details>")
        lines.append("")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pure parsing
# ---------------------------------------------------------------------------


def _author_name(raw: Any) -> str | None:
    if isinstance(raw, dict):
        name = raw.get("name")
        return str(name) if name else None
    if isinstance(raw, str) and raw:
        return raw
    return None


def parse_marketplace(text: str, paths: Iterable[str] | None = None) -> Marketplace:
    """Parse a ``.claude-plugin/marketplace.json`` document."""
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("plugins"), list):
        raise ValueError("marketplace.json has no plugins list")
    plugins: dict[str, PluginEntry] = {}
    for raw in data["plugins"]:
        if not isinstance(raw, dict) or not raw.get("name"):
            continue
        name = str(raw["name"])
        plugins[name] = PluginEntry(
            name=name,
            description=" ".join(str(raw.get("description") or "").split()),
            author=_author_name(raw.get("author")),
            source=raw.get("source"),
        )
    renames = data.get("renames") or {}
    return Marketplace(
        name=str(data.get("name") or ""),
        owner=_author_name(data.get("owner")),
        plugins=plugins,
        renames={str(k): (str(v) if v else None) for k, v in renames.items()},
        paths=frozenset(paths) if paths is not None else None,
    )


def is_official(entry: PluginEntry, marketplace: Marketplace) -> bool:
    """Authored by Anthropic: by ``author``, or, with no author, a plugin
    kept in an Anthropic-owned marketplace's own tree (not
    ``external_plugins/``, which holds partner plugins)."""
    if entry.author:
        return entry.author.strip().lower() == OFFICIAL_AUTHOR
    local = entry.local_dir
    return bool(
        local
        and not local.startswith("external_plugins")
        and (marketplace.owner or "").strip().lower() == OFFICIAL_AUTHOR
    )


_ITEM_PATHS: dict[str, tuple[str, ...]] = {
    "skill": ("skills/{name}/SKILL.md",),
    "agent": ("agents/{name}.md",),
    "command": ("commands/{name}.md", "skills/{name}/SKILL.md"),
}


def locate_item(paths: frozenset[str], plugin_dir: str, kind: str, name: str) -> str | None:
    """Which kind of item ``name`` is inside ``plugin_dir``, or None.

    Returns ``kind`` itself when the item is where its kind expects; a
    different kind when it moved (say an agent became a skill).
    """
    prefix = f"{plugin_dir}/" if plugin_dir else ""
    order = [kind] + [k for k in _ITEM_PATHS if k != kind]
    for candidate in order:
        for pattern in _ITEM_PATHS.get(candidate, ()):
            if prefix + pattern.format(name=name) in paths:
                return candidate
    return None


_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_SLASH_IN_CELL = re.compile(r"`(/[a-z0-9][a-z0-9:_-]*)")
_ALIASES = re.compile(r"\bAlias(?:es)?:\s*((?:`/[^`]+`(?:\s*(?:,|and|or)\s*)?)+)")
_CODE_NAME = re.compile(r"`([a-z0-9][a-z0-9_-]*)`")
_KBD = re.compile(r"</?kbd>", re.IGNORECASE)


def _table_rows(text: str) -> Iterable[list[str]]:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in _CELL_SPLIT.split(stripped.strip("|"))]
        if cells and not set(cells[0]) <= set("-: "):
            yield cells


def parse_command_table(text: str) -> dict[str, str]:
    """Slash commands from every markdown table row whose first cell
    names one in a code span (``| `/plan [description]` | ... |``).
    Aliases listed in the same cell, or after "Alias:" in the
    description, count too."""
    commands: dict[str, str] = {}
    for cells in _table_rows(text):
        names = _SLASH_IN_CELL.findall(cells[0])
        desc = " ".join(cells[1].split()) if len(cells) > 1 else ""
        if names:
            for alias in _ALIASES.finditer(desc):
                names += _SLASH_IN_CELL.findall(alias.group(1))
        for name in names:
            commands.setdefault(name, desc)
    return commands


def _section(text: str, heading: str) -> str:
    """The body under the first heading whose title is ``heading``."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+)\s+(.*?)\s*$", line)
        if m and m.group(2).strip().lower() == heading.lower():
            level = len(m.group(1))
            body = []
            for nxt in lines[i + 1 :]:
                n = re.match(r"^(#+)\s", nxt)
                if n and len(n.group(1)) <= level:
                    break
                body.append(nxt)
            return "\n".join(body)
    return ""


def parse_claude_commands(text: str) -> BuiltinDocs:
    """The Claude Code commands page (code.claude.com/docs/en/commands.md)."""
    commands = parse_command_table(text)
    if not commands:
        raise ValueError("no command table found on the Claude Code commands page")
    return BuiltinDocs(commands=commands, text=_KBD.sub("", text))


def parse_copilot_reference(text: str) -> BuiltinDocs:
    """The Copilot CLI command reference: its slash-command table and
    its built-in agents table."""
    slash = _section(text, "Slash commands in the interactive interface") or text
    commands = parse_command_table(slash)
    agents: dict[str, str] = {}
    for cells in _table_rows(_section(text, "Built-in agents")):
        m = _CODE_NAME.fullmatch(cells[0])
        if m:
            agents[m.group(1)] = " ".join(cells[-1].split())
    if not commands:
        raise ValueError("no slash-command table found in the Copilot CLI reference")
    return BuiltinDocs(commands=commands, agents=agents, text=_KBD.sub("", text))


# ---------------------------------------------------------------------------
# Pure comparison
# ---------------------------------------------------------------------------


def collect_references(registry: RoleRegistry) -> list[Reference]:
    """Every external (non-kitt, non-docs) provider in chains and candidates."""
    refs: list[Reference] = []
    for role in registry.roles.values():
        for where, chains in (("chain", role.providers), ("candidate", role.candidates)):
            for harness, providers in chains.items():
                for provider in providers:
                    if provider.is_artifact or provider.kind == "docs":
                        continue
                    refs.append(Reference(role.id, harness, where, provider))
    return refs


def check_plugin_refs(
    refs: Iterable[Reference],
    marketplaces: Mapping[str, Marketplace | None],
    errors: Mapping[str, str] | None = None,
) -> list[Finding]:
    errors = errors or {}
    findings: list[Finding] = []
    for ref in refs:
        p = ref.provider
        if not p.plugin:
            continue
        mkt_name = p.marketplace or ""
        mkt = marketplaces.get(mkt_name)
        if mkt is None:
            why = errors.get(mkt_name, "marketplace not fetched")
            findings.append(Finding(UNKNOWN, f"{ref.label}: {why}"))
            continue
        entry = mkt.plugins.get(p.plugin)
        if entry is None:
            if p.plugin in mkt.renames:
                new = mkt.renames[p.plugin]
                to = f"renamed to `{new}`" if new else "removed (marketplace rename map says null)"
                findings.append(Finding(DRIFT, f"{ref.label}: plugin {to}"))
            else:
                findings.append(
                    Finding(DRIFT, f"{ref.label}: plugin `{p.plugin}` is not in `{mkt_name}`")
                )
            continue
        plugin_dir = entry.local_dir
        if mkt.paths is None or plugin_dir is None:
            why = (
                "repository file list unavailable"
                if mkt.paths is None
                else "plugin is hosted outside the marketplace repository"
            )
            findings.append(
                Finding(UNKNOWN, f"{ref.label}: plugin listed; item not checked ({why})")
            )
            continue
        found = locate_item(mkt.paths, plugin_dir, p.kind, p.name or p.plugin)
        if found is None:
            findings.append(
                Finding(DRIFT, f"{ref.label}: no {p.kind} `{p.name}` in `{plugin_dir}/`")
            )
        elif found != p.kind:
            findings.append(
                Finding(DRIFT, f"{ref.label}: `{p.name}` is now a {found}, not a {p.kind}")
            )
        else:
            findings.append(Finding(OK, ref.label))
    return findings


def _key_text(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def check_builtin_refs(
    refs: Iterable[Reference],
    docs: Mapping[str, BuiltinDocs | None],
    errors: Mapping[str, str] | None = None,
) -> list[Finding]:
    errors = errors or {}
    findings: list[Finding] = []
    for ref in refs:
        p = ref.provider
        if p.plugin or not p.is_builtin:
            continue
        doc = docs.get(ref.harness)
        if doc is None:
            why = errors.get(ref.harness, f"no docs source for {ref.harness}")
            findings.append(Finding(UNKNOWN, f"{ref.label}: {why}"))
            continue
        invoke = (p.invoke or "").strip()
        if p.kind == "builtin-agent":
            name = p.name or invoke.lstrip("/")
            if name in doc.agents:
                findings.append(Finding(OK, ref.label))
            elif not doc.agents:
                findings.append(
                    Finding(UNKNOWN, f"{ref.label}: the {ref.harness} docs list no built-in agents")
                )
            else:
                findings.append(
                    Finding(DRIFT, f"{ref.label}: built-in agent `{name}` is not documented")
                )
            if invoke.startswith("/") and invoke not in doc.commands:
                findings.append(
                    Finding(DRIFT, f"{ref.label}: command `{invoke}` is not documented")
                )
            continue
        if invoke.startswith("/"):
            if invoke in doc.commands:
                findings.append(Finding(OK, ref.label))
            else:
                findings.append(
                    Finding(DRIFT, f"{ref.label}: command `{invoke}` is not documented")
                )
            continue
        if invoke:
            # A key binding (``Shift+Tab``): a docs line must name both the
            # keys and the mode's first word.
            keys = _key_text(invoke)
            word = (p.name or "").split()[0].lower() if p.name else ""
            hit = any(
                keys in _key_text(line) and word in line.lower()
                for line in doc.text.splitlines()
            )
            if hit:
                findings.append(Finding(OK, ref.label))
            else:
                findings.append(
                    Finding(DRIFT, f"{ref.label}: no docs line pairs `{invoke}` with `{word}`")
                )
            continue
        findings.append(Finding(UNKNOWN, f"{ref.label}: no invoke to check"))
    return findings


_STOPWORDS = frozenset(
    {
        "about", "across", "after", "agent", "also", "always", "among", "another", "based",
        "before", "being", "between", "both", "build", "built", "change", "changes", "claude",
        "code", "codes", "context", "could", "directly", "does", "doing", "draft", "each",
        "every", "file", "first", "form", "from", "have", "help", "helps", "into", "itself",
        "just", "kitt", "made", "make", "makes", "more", "most", "much", "need", "needs",
        "only", "other", "over", "plugin", "plugins", "read", "same", "second", "session",
        "should", "show", "some", "such", "than", "that", "their", "them", "then", "there",
        "these", "they", "this", "those", "through", "tool", "tools", "used", "user", "users",
        "uses", "using", "want", "what", "when", "where", "which", "while", "will", "with",
        "within", "without", "work", "works", "write", "your", "yours",
    }
)


def keywords(text: str) -> set[str]:
    """Lower-case content words of 4+ letters, crudely singularised."""
    words = set()
    for word in re.findall(r"[a-z][a-z]+", text.lower()):
        if len(word) < 4 or word in _STOPWORDS:
            continue
        if word.endswith("ies") and len(word) > 5:
            word = word[:-3] + "y"
        elif word.endswith("s") and not word.endswith("ss") and len(word) > 4:
            word = word[:-1]
        if word not in _STOPWORDS:
            words.add(word)
    return words


def _role_keywords(registry: RoleRegistry) -> dict[str, tuple[set[str], set[str]]]:
    """Role id -> (keywords of the id, keywords of id plus description)."""
    return {
        role.id: (
            keywords(role.id.replace("-", " ")),
            keywords(role.id.replace("-", " ") + " " + role.description),
        )
        for role in registry.roles.values()
    }


MIN_SHARED_KEYWORDS = 2


def overlap_scan(
    registry: RoleRegistry,
    marketplaces: Mapping[str, Marketplace | None],
    docs: Mapping[str, BuiltinDocs | None],
    acknowledged: Mapping[str, Iterable[str]] | None = None,
) -> list[Finding]:
    """Official plugins and built-ins no role references whose name and
    description share keywords with a role.

    A match needs at least ``MIN_SHARED_KEYWORDS`` shared keywords, one
    of them from the role id itself.

    Plugins: every unreferenced official plugin, against every role.
    Built-ins: only against roles whose primary on that harness is a
    ``docs`` provider (a stated gap a built-in might now fill), so the
    long built-in lists don't drown the report.

    ``acknowledged`` maps an overlap key (``<marketplace>/<plugin>`` or
    ``<harness>:<builtin>``) to the role ids already reviewed; those
    findings are marked acknowledged and don't count.
    """
    acked = {k: set(v) for k, v in (acknowledged or {}).items()}
    role_kw = _role_keywords(registry)
    referenced_plugins: set[tuple[str, str]] = set()
    referenced_builtins: set[tuple[str, str]] = set()
    for ref in collect_references(registry):
        p = ref.provider
        if p.plugin:
            referenced_plugins.add((p.marketplace or "", p.plugin))
        elif p.is_builtin:
            for value in (p.invoke, p.name):
                if value:
                    referenced_builtins.add((ref.harness, value))
                    referenced_builtins.add((ref.harness, "/" + value.lstrip("/")))

    findings: list[Finding] = []

    def emit(key: str, label: str, text: str, roles: Iterable[str]) -> None:
        kw = keywords(text)
        for role_id in sorted(roles):
            id_kw, all_kw = role_kw[role_id]
            shared = kw & all_kw
            if len(shared) < MIN_SHARED_KEYWORDS or not shared & id_kw:
                continue
            msg = (
                f"{label} may overlap role `{role_id}` "
                f"(shared: {', '.join(sorted(shared))})"
            )
            findings.append(Finding(OVERLAP, msg, acknowledged=role_id in acked.get(key, set())))

    for mkt_name, mkt in sorted(marketplaces.items()):
        if mkt is None:
            continue
        for entry in sorted(mkt.plugins.values(), key=lambda e: e.name):
            if not is_official(entry, mkt) or (mkt_name, entry.name) in referenced_plugins:
                continue
            emit(
                f"{mkt_name}/{entry.name}",
                f"`{entry.name}@{mkt_name}`",
                entry.name.replace("-", " ") + " " + entry.description,
                registry.roles,
            )

    for harness, doc in sorted(docs.items()):
        if doc is None:
            continue
        gap_roles = [
            rid
            for rid in registry.roles
            if registry.roles[rid].providers.get(harness)
            and registry.roles[rid].providers[harness][0].kind == "docs"
        ]
        items = [(f"`{n}` command", n, d) for n, d in doc.commands.items()]
        items += [(f"`{n}` agent", n, d) for n, d in doc.agents.items()]
        for label, name, desc in sorted(items):
            if (harness, name) in referenced_builtins:
                continue
            emit(
                f"{harness}:{name}",
                f"{harness} built-in {label}",
                name.strip("/").replace("-", " ") + " " + desc,
                gap_roles,
            )
    return findings


def build_snapshot(
    marketplaces: Mapping[str, Marketplace | None],
    docs: Mapping[str, BuiltinDocs | None],
    overlaps: Iterable[Finding] = (),
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The snapshot to commit: official plugins (name -> description) per
    marketplace, built-in names per harness, and the overlaps reviewed.

    A source that could not be fetched keeps its previous section, so a
    flaky run never erases what the snapshot knew.
    """
    previous = previous or {}
    prev_mkts = previous.get("marketplaces") or {}
    prev_builtins = previous.get("builtins") or {}
    out_mkts: dict[str, Any] = {}
    for name, mkt in sorted(marketplaces.items()):
        if mkt is None:
            if name in prev_mkts:
                out_mkts[name] = prev_mkts[name]
            continue
        out_mkts[name] = {
            "plugins": {
                e.name: e.description
                for e in sorted(mkt.plugins.values(), key=lambda e: e.name)
                if is_official(e, mkt)
            }
        }
    out_builtins: dict[str, Any] = {}
    for harness, doc in sorted(docs.items()):
        if doc is None:
            if harness in prev_builtins:
                out_builtins[harness] = prev_builtins[harness]
            continue
        out_builtins[harness] = {
            "commands": sorted(doc.commands),
            "agents": sorted(doc.agents),
        }
    acked: dict[str, set[str]] = {
        k: set(v) for k, v in (previous.get("acknowledged_overlaps") or {}).items()
    }
    for f in overlaps:
        key, role = overlap_key(f)
        if key:
            acked.setdefault(key, set()).add(role)
    return {
        "schema": SNAPSHOT_SCHEMA,
        "marketplaces": out_mkts,
        "builtins": out_builtins,
        "acknowledged_overlaps": {k: sorted(v) for k, v in sorted(acked.items())},
    }


_OVERLAP_MSG = re.compile(
    r"^(?:`(?P<plugin>[^`@]+)@(?P<mkt>[^`]+)`|(?P<harness>\w+) built-in `(?P<builtin>[^`]+)` \w+)"
    r" may overlap role `(?P<role>[^`]+)`"
)


def overlap_key(finding: Finding) -> tuple[str | None, str]:
    m = _OVERLAP_MSG.match(finding.message)
    if not m:
        return None, ""
    if m.group("plugin"):
        return f"{m.group('mkt')}/{m.group('plugin')}", m.group("role")
    return f"{m.group('harness')}:{m.group('builtin')}", m.group("role")


def diff_snapshot(
    snapshot: Mapping[str, Any],
    marketplaces: Mapping[str, Marketplace | None],
    docs: Mapping[str, BuiltinDocs | None],
) -> list[Finding]:
    """Official plugins and built-ins added or dropped since ``snapshot``."""
    findings: list[Finding] = []
    old_mkts = snapshot.get("marketplaces") or {}
    for name, mkt in sorted(marketplaces.items()):
        if mkt is None:
            continue
        old = set((old_mkts.get(name) or {}).get("plugins") or {})
        now = {e.name: e for e in mkt.plugins.values() if is_official(e, mkt)}
        if name not in old_mkts:
            findings.append(
                Finding(NEW, f"marketplace `{name}` is not in the snapshot yet "
                        f"({len(now)} official plugins); run with --update-snapshot")
            )
            continue
        for pname in sorted(set(now) - old):
            desc = now[pname].description
            findings.append(Finding(NEW, f"official plugin `{pname}@{name}`: {desc}"))
        for pname in sorted(old - set(now)):
            findings.append(Finding(GONE, f"official plugin `{pname}@{name}` is no longer listed"))
    old_builtins = snapshot.get("builtins") or {}
    for harness, doc in sorted(docs.items()):
        if doc is None:
            continue
        old = old_builtins.get(harness)
        if old is None:
            findings.append(
                Finding(NEW, f"{harness} built-ins are not in the snapshot yet; "
                        "run with --update-snapshot")
            )
            continue
        for kind, now, before in (
            ("command", doc.commands, set(old.get("commands") or [])),
            ("agent", doc.agents, set(old.get("agents") or [])),
        ):
            for item in sorted(set(now) - before):
                findings.append(
                    Finding(NEW, f"{harness} built-in {kind} `{item}`: {now[item]}")
                )
            for item in sorted(before - set(now)):
                findings.append(
                    Finding(GONE, f"{harness} built-in {kind} `{item}` is no longer documented")
                )
    return findings


def build_report(
    registry: RoleRegistry, sources: Sources, snapshot: Mapping[str, Any] | None
) -> Report:
    refs = collect_references(registry)
    findings: list[Finding] = []
    for mkt, why in sorted(sources.marketplace_errors.items()):
        findings.append(Finding(UNKNOWN, f"marketplace `{mkt}`: {why}"))
    for harness, why in sorted(sources.builtin_errors.items()):
        findings.append(Finding(UNKNOWN, f"{harness} built-in docs: {why}"))
    findings += check_plugin_refs(refs, sources.marketplaces, sources.marketplace_errors)
    findings += check_builtin_refs(refs, sources.builtins, sources.builtin_errors)
    acked = (snapshot or {}).get("acknowledged_overlaps") or {}
    findings += overlap_scan(registry, sources.marketplaces, sources.builtins, acked)
    if snapshot is not None:
        findings += diff_snapshot(snapshot, sources.marketplaces, sources.builtins)
    else:
        findings.append(
            Finding(NEW, "no snapshot committed yet; run with --update-snapshot")
        )
    return Report(findings, sources=dict(sources.urls))


def marketplace_repos(registry: RoleRegistry) -> dict[str, str | None]:
    """Each marketplace a provider names -> its GitHub ``owner/repo``."""
    names = {
        r.provider.marketplace
        for r in collect_references(registry)
        if r.provider.plugin and r.provider.marketplace
    }
    names |= set(registry.marketplaces)
    out: dict[str, str | None] = {}
    for name in sorted(names):
        declared = (registry.marketplaces.get(name) or {}).get("repo")
        out[name] = declared or DEFAULT_MARKETPLACE_REPOS.get(name)
    return out


# ---------------------------------------------------------------------------
# Network I/O
# ---------------------------------------------------------------------------

USER_AGENT = "provider-drift (tool-kitt)"
TIMEOUT = 60


def fetch_url(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_first(urls: Iterable[str], fetch: Callable[[str], str] = fetch_url) -> tuple[str, str]:
    errors = []
    for url in urls:
        try:
            return url, fetch(url)
        except (urllib.error.URLError, OSError, ValueError) as e:
            errors.append(f"{url}: {e}")
    raise OSError("; ".join(errors) or "no URL to fetch")


def fetch_marketplace_repo(repo: str) -> Marketplace:
    """Shallow, blob-less clone: the file list plus one blob."""
    with tempfile.TemporaryDirectory(prefix="kitt-drift-") as tmp:
        dest = Path(tmp) / "repo"
        url = f"https://github.com/{repo}.git"
        run = lambda *a: subprocess.run(  # noqa: E731
            ["git", *a], capture_output=True, text=True, timeout=300, check=True
        )
        try:
            run("clone", "--quiet", "--depth", "1", "--filter=blob:none",
                "--no-checkout", url, str(dest))
            paths = run("-C", str(dest), "ls-tree", "-r", "--name-only", "HEAD").stdout
            text = run("-C", str(dest), "show", "HEAD:.claude-plugin/marketplace.json").stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
            stderr = getattr(e, "stderr", "") or ""
            raise OSError(f"git clone of {url} failed: {e} {stderr.strip()}") from e
    return parse_marketplace(text, paths.splitlines())


def fetch_sources(registry: RoleRegistry) -> Sources:
    sources = Sources({}, {}, {}, {})
    for name, repo in marketplace_repos(registry).items():
        if not repo:
            sources.marketplaces[name] = None
            sources.marketplace_errors[name] = (
                "no `repo:` under `marketplaces:` in roles.yaml; cannot locate it"
            )
            continue
        sources.urls[f"marketplace {name}"] = f"https://github.com/{repo}"
        try:
            sources.marketplaces[name] = fetch_marketplace_repo(repo)
        except (OSError, ValueError) as e:
            sources.marketplaces[name] = None
            sources.marketplace_errors[name] = str(e)
    for harness, urls, parse in (
        ("claude", CLAUDE_COMMANDS_URLS, parse_claude_commands),
        ("copilot", COPILOT_REFERENCE_URLS, parse_copilot_reference),
    ):
        try:
            url, text = fetch_first(urls)
            sources.urls[f"{harness} built-in docs"] = url
            sources.builtins[harness] = parse(text)
        except (OSError, ValueError) as e:
            sources.builtins[harness] = None
            sources.builtin_errors[harness] = str(e)
    return sources


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--catalog-root",
        metavar="DIR",
        default=None,
        help="Directory holding roles.yaml (default: the repo's catalog/)",
    )
    parser.add_argument(
        "--snapshot",
        metavar="FILE",
        default=None,
        help=f"Snapshot file (default: <catalog>/{SNAPSHOT_FILE})",
    )
    parser.add_argument(
        "--update-snapshot",
        action="store_true",
        help=(
            "Rewrite the snapshot's official plugin and built-in lists from "
            "the live sources. Never touches roles.yaml."
        ),
    )
    parser.add_argument(
        "--acknowledge-overlaps",
        action="store_true",
        help=(
            "With --update-snapshot: also record every overlap in this "
            "report as reviewed, so later runs list it without counting it."
        ),
    )
    parser.add_argument(
        "--report",
        metavar="FILE",
        default=None,
        help="Also write the markdown report to FILE",
    )


def run(args: argparse.Namespace) -> int:
    from .roles import find_catalog_root, load_registry

    if args.acknowledge_overlaps and not args.update_snapshot:
        print("--acknowledge-overlaps needs --update-snapshot", file=sys.stderr)
        return 64

    catalog_root = (
        Path(args.catalog_root).expanduser().resolve()
        if args.catalog_root
        else find_catalog_root()
    )
    registry = load_registry(catalog_root, check_catalog=False)
    snapshot_path = (
        Path(args.snapshot).expanduser().resolve()
        if args.snapshot
        else catalog_root / SNAPSHOT_FILE
    )
    snapshot = None
    if snapshot_path.is_file():
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))

    sources = fetch_sources(registry)
    report = build_report(registry, sources, snapshot)
    markdown = report.to_markdown()

    if args.update_snapshot:
        new = build_snapshot(
            sources.marketplaces,
            sources.builtins,
            report.of(OVERLAP, acknowledged=None) if args.acknowledge_overlaps else (),
            previous=snapshot,
        )
        snapshot_path.write_text(
            json.dumps(new, indent=2, ensure_ascii=False, sort_keys=False) + "\n",
            encoding="utf-8",
        )
        print(f"Wrote {snapshot_path}", file=sys.stderr)

    if args.report:
        Path(args.report).write_text(markdown, encoding="utf-8")
    sys.stdout.write(markdown)
    return report.exit_code

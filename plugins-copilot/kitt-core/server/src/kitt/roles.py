"""Role registry: who fills each job a kitt artifact hands off to.

Catalog prose that hands work to another artifact names a *role*, not
the artifact: ``{{role:handoff}}`` instead of ``kitt-whats-next``.
The build resolves every token per
harness (Claude Code, GitHub Copilot CLI) at the same points it already
rewrites ``mcp__kitt__`` tool names, so swapping a role's provider
(a kitt artifact today, an official plugin or a built-in tomorrow) is
one edit in ``catalog/roles.yaml`` and every consumer follows, on both
harnesses, with the build failing on anything left dangling.

Two source files, both under ``catalog/``:

``roles.yaml``
    role -> ordered provider chain per harness. The first provider is
    the primary; the rest feed the ``|chain`` form's fallback sentence.
    Every chain ends in a *terminal* provider: a built-in, a kitt
    artifact that ships to that harness, or docs text. ``candidates``
    records providers that are known but not yet in any chain (the
    official replacements awaiting approval); they are never resolved.

``artifacts.yaml``
    Append-only ledger of every artifact kitt has shipped: its kind,
    pack, which harnesses it ships to, the roles it serves, and a
    ``retired`` record once it stops shipping somewhere. The emitters
    ship an artifact to a harness only when ``ships`` names it.

Token grammar: ``{{role:<id>}}`` or ``{{role:<id>|<form>}}``. Only the
``{{role:`` prefix is ours; other ``{{...}}`` placeholders (skill
templates use ``{{FEEDBACK_DATA}}`` and the like) pass through
untouched. Forms:

- (none): the display phrase, Markdown-formatted: ``kitt-whats-next``
  in backticks, ``/code-review`` in backticks, or docs text.
- ``invoke``: what a user types, e.g. ``/kitt-doctor`` or ``/review``.
- ``ref``: the bare identifier of the primary (skill, command, or agent
  dispatch name).
- ``ref:skill``: the identifier for ``Skill(...)``; the primary must be
  a skill.
- ``ref:agent``: the identifier for ``subagent_type=``; the primary must
  be an agent.
- ``install``: the install command for the primary's plugin.
- ``chain``: "Use X. If it isn't available, use Y."

Resolution fails the build on an unknown role, an unknown form, a form
the primary's kind cannot answer (``ref:skill`` on an agent), and any
``{{role`` text left over after substitution (a malformed token).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

HARNESSES: tuple[str, ...] = ("claude", "copilot")
"""The harnesses kitt emits a tree for, in ``roles.yaml`` order."""

ROLES_FILE = "roles.yaml"
ARTIFACTS_FILE = "artifacts.yaml"
RESOLVED_FILE = "roles.resolved.json"
"""Written to ``<core plugin>/data/`` in each tree. Hooks and other
non-markdown consumers read it instead of carrying tokens."""

SCHEMA_VERSION = 1

THIRD_PARTY_DIR = "third-party"
"""``<pack>/data/third-party/<artifact>/`` holds the license text of a
vendored artifact; it ships wherever that artifact ships."""

ARTIFACT_KINDS: tuple[str, ...] = ("skill", "command", "agent", "hook")

PROVIDER_KINDS: tuple[str, ...] = (
    "builtin-command",
    "builtin-agent",
    "builtin-mode",
    "skill",
    "command",
    "agent",
    "mcp-tool",
    "docs",
)

BUILTIN_KINDS = frozenset({"builtin-command", "builtin-agent", "builtin-mode"})

FORMS: tuple[str, ...] = (
    "display",
    "invoke",
    "ref",
    "ref:skill",
    "ref:agent",
    "install",
    "chain",
)

_PROVIDER_KEYS = frozenset(
    {
        "kind",
        "artifact",
        "plugin",
        "marketplace",
        "name",
        "invoke",
        "text",
        "url",
        "license",
        "dependency",
        "verified",
        "note",
    }
)
_ROLE_KEYS = frozenset({"description", "retirable", "providers", "candidates"})
_ARTIFACT_KEYS = frozenset(
    {"kind", "pack", "ships", "roles", "retired", "extra_files", "note"}
)
_RETIRED_KEYS = frozenset({"harnesses", "date", "replaced_by", "reason"})

_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

TOKEN_RE = re.compile(r"\{\{role:(?P<role>[^|{}]*)(?:\|(?P<form>[^{}]*))?\}\}")
"""One role token. Deliberately permissive inside the braces so a typo
(``{{role:Skill Authoring}}``) is matched and reported as an unknown
role rather than skipped and caught later as a leftover."""

_LEFTOVER_RE = re.compile(r"\{\{\s*role\s*:")

HARNESS_BLOCK_RE = re.compile(
    r"\{\{harness:(?P<harnesses>[a-z,]+)\}\}\n?(?P<body>.*?)\{\{/harness\}\}\n?",
    re.DOTALL,
)
"""A harness-conditional block::

    {{harness:claude}}
    ...text only the Claude Code tree carries...
    {{/harness}}

``{{harness:claude,copilot}}`` names several. The block is kept (markers
removed) when the harness being rendered is listed and dropped otherwise.
Blocks do not nest. Used where a role token is not enough: an artifact
that ships to both harnesses but whose *instructions* differ (the hook
configurators register into different files with different commands)."""

_HARNESS_LEFTOVER_RE = re.compile(r"\{\{\s*/?\s*harness\b")


def select_harness_blocks(text: str, harness: str, source: str | None = None) -> str:
    """Keep the ``{{harness:...}}`` blocks that name ``harness``, drop the rest.

    Raises :class:`RoleRegistryError` on an unknown harness name or on
    marker text left over afterwards (an unclosed or nested block).
    """
    if "{{" not in text or "harness" not in text:
        return text
    where = f"{source}: " if source else ""

    def keep(match: re.Match[str]) -> str:
        named = match.group("harnesses").split(",")
        unknown = [h for h in named if h not in HARNESSES]
        if unknown or not named:
            raise RoleRegistryError(
                f"{where}unknown harness {unknown!r} in {match.group(0)[:40]!r}"
            )
        return match.group("body") if harness in named else ""

    selected = HARNESS_BLOCK_RE.sub(keep, text)
    leftover = _HARNESS_LEFTOVER_RE.search(selected)
    if leftover:
        start = max(0, leftover.start() - 20)
        raise RoleRegistryError(
            f"{where}malformed harness block near "
            f"{selected[start : leftover.end() + 40]!r}"
        )
    return selected


class RoleRegistryError(Exception):
    """The registry is invalid, or a token cannot be resolved."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Provider:
    """One entry of a provider chain (or a candidate)."""

    kind: str
    artifact: str | None = None
    plugin: str | None = None
    marketplace: str | None = None
    name: str | None = None
    invoke: str | None = None
    text: str | None = None
    url: str | None = None
    license: str | None = None
    dependency: str | None = None
    verified: Any = None
    note: str | None = None

    @property
    def is_artifact(self) -> bool:
        return self.artifact is not None

    @property
    def is_builtin(self) -> bool:
        return self.kind in BUILTIN_KINDS

    def is_terminal(self) -> bool:
        """Built-ins, kitt artifacts and docs need nothing installed."""
        return self.is_builtin or self.is_artifact or self.kind == "docs"


@dataclass(frozen=True)
class Role:
    id: str
    description: str
    retirable: bool
    providers: Mapping[str, tuple[Provider, ...]]
    candidates: Mapping[str, tuple[Provider, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Artifact:
    name: str
    kind: str
    pack: str
    ships: tuple[str, ...]
    roles: tuple[str, ...]
    retired: Mapping[str, Any] | None = None
    extra_files: tuple[str, ...] = ()
    dispatch: str | None = None
    """Agents only: the frontmatter ``name`` a ``subagent_type`` names."""
    handler: str | None = None
    """Hooks only: the handler script the ``HOOK.yaml`` registers."""

    @property
    def plugin(self) -> str:
        from .build_plugins import plugin_name_for_pack

        return plugin_name_for_pack(self.pack)

    def ships_to(self, harness: str) -> bool:
        return harness in self.ships

    @property
    def live(self) -> bool:
        return bool(self.ships)


# ---------------------------------------------------------------------------
# Loading and validation
# ---------------------------------------------------------------------------


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise RoleRegistryError(f"{path} not found")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RoleRegistryError(f"{path}: top level must be a mapping")
    if data.get("schema") != SCHEMA_VERSION:
        raise RoleRegistryError(
            f"{path}: schema must be {SCHEMA_VERSION}, got {data.get('schema')!r}"
        )
    return data


def _str_or_none(value: Any, where: str, key: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise RoleRegistryError(f"{where}: {key} must be a non-empty string")
    return value


def _parse_provider(raw: Any, where: str) -> Provider:
    if not isinstance(raw, dict):
        raise RoleRegistryError(f"{where}: provider must be a mapping, got {raw!r}")
    unknown = set(raw) - _PROVIDER_KEYS
    if unknown:
        raise RoleRegistryError(f"{where}: unknown provider keys {sorted(unknown)}")
    kind = raw.get("kind")
    if kind not in PROVIDER_KINDS:
        raise RoleRegistryError(
            f"{where}: provider kind {kind!r} is not one of {list(PROVIDER_KINDS)}"
        )
    values = {
        key: _str_or_none(raw.get(key), where, key)
        for key in (
            "artifact",
            "plugin",
            "marketplace",
            "name",
            "invoke",
            "text",
            "url",
            "license",
            "dependency",
            "note",
        )
    }
    provider = Provider(kind=kind, verified=raw.get("verified"), **values)

    if provider.artifact is not None:
        if kind not in ARTIFACT_KINDS:
            raise RoleRegistryError(
                f"{where}: kind {kind!r} cannot name a kitt artifact"
            )
        if provider.plugin or provider.name or provider.invoke:
            raise RoleRegistryError(
                f"{where}: an artifact provider takes its name from the "
                "ledger; drop plugin/name/invoke"
            )
    elif kind in ("skill", "command", "agent"):
        if not (provider.plugin and provider.marketplace and provider.name):
            raise RoleRegistryError(
                f"{where}: a non-kitt {kind} provider needs plugin, "
                "marketplace and name"
            )
    elif kind == "builtin-command":
        if not (provider.invoke and provider.invoke.startswith("/")):
            raise RoleRegistryError(
                f"{where}: builtin-command needs invoke: /<command>"
            )
    elif kind in ("builtin-agent", "builtin-mode", "mcp-tool"):
        if not provider.name:
            raise RoleRegistryError(f"{where}: {kind} needs a name")
    elif kind == "docs":
        if not provider.text:
            raise RoleRegistryError(f"{where}: docs provider needs text")
    if kind == "hook" and provider.artifact is None:
        raise RoleRegistryError(f"{where}: a hook provider must be a kitt artifact")
    return provider


def _parse_chain_map(
    raw: Any, where: str, *, require_all: bool
) -> dict[str, tuple[Provider, ...]]:
    if raw is None and not require_all:
        return {}
    if not isinstance(raw, dict):
        raise RoleRegistryError(f"{where}: must map harness -> provider list")
    unknown = set(raw) - set(HARNESSES)
    if unknown:
        raise RoleRegistryError(f"{where}: unknown harnesses {sorted(unknown)}")
    chains: dict[str, tuple[Provider, ...]] = {}
    for harness in HARNESSES:
        entries = raw.get(harness)
        if entries is None:
            if require_all:
                raise RoleRegistryError(
                    f"{where}: no provider chain for harness {harness!r}"
                )
            continue
        if not isinstance(entries, list) or (require_all and not entries):
            raise RoleRegistryError(
                f"{where}.{harness}: must be a non-empty provider list"
            )
        chains[harness] = tuple(
            _parse_provider(entry, f"{where}.{harness}[{i}]")
            for i, entry in enumerate(entries)
        )
    return chains


def _parse_roles(data: dict[str, Any], path: Path) -> dict[str, Role]:
    harnesses = data.get("harnesses")
    if harnesses != list(HARNESSES):
        raise RoleRegistryError(
            f"{path}: harnesses must be {list(HARNESSES)}, got {harnesses!r}"
        )
    raw_roles = data.get("roles")
    if not isinstance(raw_roles, dict) or not raw_roles:
        raise RoleRegistryError(f"{path}: roles must be a non-empty mapping")
    roles: dict[str, Role] = {}
    for role_id, raw in raw_roles.items():
        where = f"{path.name}: role {role_id!r}"
        if not isinstance(role_id, str) or not _ID_RE.match(role_id):
            raise RoleRegistryError(f"{where}: ids are kebab-case")
        if not isinstance(raw, dict):
            raise RoleRegistryError(f"{where}: must be a mapping")
        unknown = set(raw) - _ROLE_KEYS
        if unknown:
            raise RoleRegistryError(f"{where}: unknown keys {sorted(unknown)}")
        description = raw.get("description")
        if not isinstance(description, str) or not description.strip():
            raise RoleRegistryError(f"{where}: needs a description")
        retirable = raw.get("retirable", False)
        if not isinstance(retirable, bool):
            raise RoleRegistryError(f"{where}: retirable must be true or false")
        roles[role_id] = Role(
            id=role_id,
            description=description.strip(),
            retirable=retirable,
            providers=_parse_chain_map(
                raw.get("providers"), f"{where}.providers", require_all=True
            ),
            candidates=_parse_chain_map(
                raw.get("candidates"), f"{where}.candidates", require_all=False
            ),
        )
    return roles


def _parse_artifacts(
    data: dict[str, Any], path: Path, role_ids: Iterable[str]
) -> dict[str, Artifact]:
    known_roles = set(role_ids)
    raw_artifacts = data.get("artifacts")
    if not isinstance(raw_artifacts, dict) or not raw_artifacts:
        raise RoleRegistryError(f"{path}: artifacts must be a non-empty mapping")
    artifacts: dict[str, Artifact] = {}
    for name, raw in raw_artifacts.items():
        where = f"{path.name}: artifact {name!r}"
        if not isinstance(name, str) or not _ID_RE.match(name):
            raise RoleRegistryError(f"{where}: names are kebab-case")
        if not isinstance(raw, dict):
            raise RoleRegistryError(f"{where}: must be a mapping")
        unknown = set(raw) - _ARTIFACT_KEYS
        if unknown:
            raise RoleRegistryError(f"{where}: unknown keys {sorted(unknown)}")
        kind = raw.get("kind")
        if kind not in ARTIFACT_KINDS:
            raise RoleRegistryError(
                f"{where}: kind {kind!r} is not one of {list(ARTIFACT_KINDS)}"
            )
        pack = raw.get("pack")
        if not isinstance(pack, str) or not pack:
            raise RoleRegistryError(f"{where}: needs a pack")
        ships = raw.get("ships")
        if not isinstance(ships, list) or any(h not in HARNESSES for h in ships):
            raise RoleRegistryError(
                f"{where}: ships must be a list drawn from {list(HARNESSES)}"
            )
        if len(set(ships)) != len(ships):
            raise RoleRegistryError(f"{where}: ships lists a harness twice")
        roles = raw.get("roles") or []
        if not isinstance(roles, list):
            raise RoleRegistryError(f"{where}: roles must be a list")
        missing = [r for r in roles if r not in known_roles]
        if missing:
            raise RoleRegistryError(f"{where}: unknown roles {missing}")
        retired = raw.get("retired")
        if retired is not None:
            if not isinstance(retired, dict) or set(retired) - _RETIRED_KEYS:
                raise RoleRegistryError(
                    f"{where}: retired must map {sorted(_RETIRED_KEYS)}"
                )
            gone = retired.get("harnesses")
            if (
                not isinstance(gone, list)
                or not gone
                or any(h not in HARNESSES for h in gone)
            ):
                raise RoleRegistryError(
                    f"{where}: retired.harnesses must list harnesses"
                )
            if set(gone) & set(ships):
                raise RoleRegistryError(
                    f"{where}: retired on {sorted(set(gone) & set(ships))} "
                    "but still ships there"
                )
            if not retired.get("date") or not retired.get("reason"):
                raise RoleRegistryError(f"{where}: retired needs a date and reason")
        if not ships and retired is None:
            raise RoleRegistryError(
                f"{where}: ships nowhere but has no retired record; retire it "
                "instead of emptying ships"
            )
        extra = raw.get("extra_files") or []
        if extra and kind != "hook":
            raise RoleRegistryError(f"{where}: only hooks take extra_files")
        artifacts[name] = Artifact(
            name=name,
            kind=kind,
            pack=pack,
            ships=tuple(h for h in HARNESSES if h in ships),
            roles=tuple(roles),
            retired=retired,
            extra_files=tuple(extra),
        )
    return artifacts


def _frontmatter(path: Path) -> dict[str, Any]:
    from .converters import parse_claude

    return parse_claude(path.read_text(encoding="utf-8")).frontmatter


def scan_catalog_artifacts(catalog_root: Path) -> dict[str, tuple[str, str, Path]]:
    """Every component the catalog holds: name -> (kind, pack, source)."""
    found: dict[str, tuple[str, str, Path]] = {}

    def add(name: str, kind: str, pack: str, source: Path) -> None:
        if name in found:
            other = found[name]
            raise RoleRegistryError(
                f"catalog defines {name!r} twice ({other[0]} in {other[1]}, "
                f"{kind} in {pack}); artifact names must be unique"
            )
        found[name] = (kind, pack, source)

    for pack_dir in sorted(p for p in catalog_root.iterdir() if p.is_dir()):
        pack = pack_dir.name
        for path in sorted((pack_dir / "commands").glob("*.md")):
            add(path.stem, "command", pack, path)
        for path in sorted((pack_dir / "agents").glob("*.md")):
            add(path.stem, "agent", pack, path)
        skills = pack_dir / "skills"
        if skills.is_dir():
            for skill_dir in sorted(p for p in skills.iterdir() if p.is_dir()):
                if (skill_dir / "SKILL.md").is_file():
                    add(skill_dir.name, "skill", pack, skill_dir)
        for path in sorted((pack_dir / "hooks").glob("*.HOOK.yaml")):
            add(path.name[: -len(".HOOK.yaml")], "hook", pack, path)
    return found


@dataclass
class RoleRegistry:
    """Validated ``roles.yaml`` plus ``artifacts.yaml``."""

    roles: dict[str, Role]
    artifacts: dict[str, Artifact]
    marketplaces: dict[str, dict[str, str]]
    marketplace_name: str
    _file_owners: dict[tuple[str, str], str] = field(default_factory=dict)

    # -- lookups -----------------------------------------------------------

    def role(self, role_id: str) -> Role:
        try:
            return self.roles[role_id]
        except KeyError:
            raise RoleRegistryError(f"unknown role {role_id!r}") from None

    def chain(self, role_id: str, harness: str) -> tuple[Provider, ...]:
        if harness not in HARNESSES:
            raise RoleRegistryError(f"unknown harness {harness!r}")
        return self.role(role_id).providers[harness]

    def primary(self, role_id: str, harness: str) -> Provider:
        return self.chain(role_id, harness)[0]

    def ships(self, name: str, harness: str) -> bool:
        artifact = self.artifacts.get(name)
        if artifact is None:
            raise RoleRegistryError(f"{name!r} is not in the artifact ledger")
        return artifact.ships_to(harness)

    def owner_of(self, pack: str, rel: str) -> Artifact | None:
        """The artifact a pack-relative file belongs to, or None for
        support files (``scripts/``, ``templates/``, ``hooks/README.md``).

        ``data/third-party/<artifact>/...`` (license texts of vendored
        artifacts) belongs to ``<artifact>``, so it ships exactly where
        the vendored artifact does."""
        parts = rel.split("/")
        top = parts[0]
        name: str | None = None
        if top in ("commands", "agents") and len(parts) == 2 and rel.endswith(".md"):
            name = parts[1][:-3]
        elif top == "skills" and len(parts) >= 2:
            name = parts[1]
        elif top == "data" and len(parts) >= 4 and parts[1] == THIRD_PARTY_DIR:
            name = parts[2]
        elif top == "hooks" and len(parts) == 2:
            name = self._file_owners.get((pack, parts[1]))
        if name is None:
            return None
        artifact = self.artifacts.get(name)
        if artifact is None or artifact.pack != pack:
            return None
        return artifact

    def file_ships(self, pack: str, rel: str, harness: str) -> bool:
        owner = self.owner_of(pack, rel)
        return owner is None or owner.ships_to(harness)

    # -- rendering ---------------------------------------------------------

    def _artifact(self, provider: Provider) -> Artifact:
        assert provider.artifact is not None
        return self.artifacts[provider.artifact]

    def provider_name(self, provider: Provider) -> str:
        """The bare identifier of a provider (dispatch name for agents)."""
        if provider.is_artifact:
            artifact = self._artifact(provider)
            if artifact.kind == "agent" and artifact.dispatch:
                return artifact.dispatch
            return artifact.name
        if provider.kind == "builtin-command":
            assert provider.invoke is not None
            return provider.invoke.lstrip("/")
        if provider.kind == "docs":
            return provider.text or ""
        return provider.name or ""

    def _skill_ref(self, provider: Provider, harness: str) -> str:
        if provider.is_artifact:
            return self._artifact(provider).name
        if provider.plugin and harness == "claude":
            # Claude Code namespaces plugin skills as <plugin>:<skill>.
            return f"{provider.plugin}:{provider.name}"
        return provider.name or ""

    def render(self, role_id: str, form: str, harness: str) -> str:
        """Render one ``{{role:<role_id>|<form>}}`` for ``harness``."""
        if form not in FORMS:
            raise RoleRegistryError(
                f"unknown form {form!r} for role {role_id!r}; forms are "
                f"{', '.join(FORMS)}"
            )
        chain = self.chain(role_id, harness)
        if form == "chain":
            return self.chain_sentence(chain, harness)
        provider = chain[0]
        kind = self.effective_kind(provider)
        mismatch = RoleRegistryError(
            f"{{{{role:{role_id}|{form}}}}} on {harness}: the primary provider "
            f"is {_article(kind)} {kind} ({self.provider_name(provider)!r}), which has no "
            f"{form!r} form"
        )
        if form == "display":
            return self.display(provider, harness)
        if form == "invoke":
            if kind in ("skill", "command"):
                if provider.plugin and harness == "claude":
                    return f"/{provider.plugin}:{provider.name}"
                return f"/{self.provider_name(provider)}"
            if kind in ("builtin-command", "builtin-mode") and provider.invoke:
                return provider.invoke
            raise mismatch
        if form == "ref":
            if kind == "skill":
                return self._skill_ref(provider, harness)
            if kind in ("command", "agent", "mcp-tool", "builtin-agent"):
                return self.provider_name(provider)
            raise mismatch
        if form == "ref:skill":
            if kind != "skill":
                raise mismatch
            return self._skill_ref(provider, harness)
        if form == "ref:agent":
            if kind not in ("agent", "builtin-agent"):
                raise mismatch
            return self.provider_name(provider)
        if form == "install":
            if provider.is_artifact:
                return _install_command(
                    harness, self._artifact(provider).plugin, self.marketplace_name
                )
            if provider.plugin and provider.marketplace:
                return _install_command(harness, provider.plugin, provider.marketplace)
            raise mismatch
        raise AssertionError(form)  # pragma: no cover - FORMS is exhaustive

    def effective_kind(self, provider: Provider) -> str:
        if provider.is_artifact:
            return self._artifact(provider).kind
        return provider.kind

    def display(self, provider: Provider, harness: str) -> str:
        """Markdown display phrase for one provider."""
        kind = self.effective_kind(provider)
        if kind == "docs":
            return provider.text or ""
        if kind == "builtin-mode":
            return provider.name or ""
        if kind == "builtin-command":
            return f"`{provider.invoke}`"
        if provider.is_artifact:
            name = self.provider_name(provider)
            return f"`/{name}`" if kind == "command" else f"`{name}`"
        name = provider.name or ""
        if provider.plugin and provider.marketplace:
            shown = f"`/{name}`" if kind == "command" else f"`{name}`"
            return f"{shown} (from the `{provider.plugin}@{provider.marketplace}` plugin)"
        return f"`{name}`"

    def resolve_text(self, text: str, harness: str, source: str | None = None) -> str:
        """Replace every role token in ``text`` with its ``harness`` form.

        Harness-conditional blocks (``{{harness:<names>}}`` ...
        ``{{/harness}}``, see :data:`HARNESS_BLOCK_RE`) are selected first.

        Raises :class:`RoleRegistryError` naming ``source`` for an unknown
        role or form, a kind mismatch, or leftover ``{{role`` text.
        """
        if "{{" not in text:
            return text
        text = select_harness_blocks(text, harness, source)

        def substitute(match: re.Match[str]) -> str:
            role_id = match.group("role").strip()
            form = (match.group("form") or "display").strip()
            try:
                return self.render(role_id, form, harness)
            except RoleRegistryError as exc:
                where = f"{source}: " if source else ""
                raise RoleRegistryError(f"{where}{match.group(0)}: {exc}") from None

        resolved = TOKEN_RE.sub(substitute, text)
        leftover = _LEFTOVER_RE.search(resolved)
        if leftover:
            start = max(0, leftover.start() - 20)
            where = f"{source}: " if source else ""
            raise RoleRegistryError(
                f"{where}malformed role token near "
                f"{resolved[start : leftover.end() + 40]!r}"
            )
        return resolved

    def resolver(self, harness: str) -> Callable[..., str]:
        """``resolve(text, source=None)`` bound to one harness."""

        def resolve(text: str, source: str | None = None) -> str:
            return self.resolve_text(text, harness, source)

        return resolve

    # -- generated data ----------------------------------------------------

    def _provider_json(self, provider: Provider, harness: str) -> dict[str, Any]:
        kind = self.effective_kind(provider)
        out: dict[str, Any] = {
            "kind": kind,
            "name": self.provider_name(provider),
            "display": self.display(provider, harness),
        }
        if provider.is_artifact:
            artifact = self._artifact(provider)
            out["artifact"] = artifact.name
            out["plugin"] = artifact.plugin
            out["marketplace"] = self.marketplace_name
            out["install"] = _install_command(
                harness, artifact.plugin, self.marketplace_name
            )
        elif provider.plugin:
            out["plugin"] = provider.plugin
            out["marketplace"] = provider.marketplace
            out["install"] = _install_command(
                harness, provider.plugin, provider.marketplace or ""
            )
            add = (self.marketplaces.get(provider.marketplace or "") or {}).get(
                harness
            )
            if add:
                out["marketplace_add"] = add
        if kind in ("skill", "command"):
            out["invoke"] = self.render_provider_invoke(provider, harness)
        elif provider.invoke:
            out["invoke"] = provider.invoke
        if provider.url:
            out["url"] = provider.url
        return out

    def chain_sentence(self, chain: tuple[Provider, ...], harness: str) -> str:
        """The ``|chain`` form: "Use X. If it isn't available, use Y."

        Docs providers state a fact rather than name something to use, so
        they render as their own sentence.
        """
        parts: list[str] = []
        for i, provider in enumerate(chain):
            shown = self.display(provider, harness)
            docs = self.effective_kind(provider) == "docs"
            if i == 0:
                parts.append(_sentence(shown) if docs else f"Use {shown}.")
                continue
            lead = "If it isn't available" if i == 1 else "If that isn't available either"
            parts.append(f"{lead}: {shown}." if docs else f"{lead}, use {shown}.")
        return " ".join(parts)

    def render_provider_invoke(self, provider: Provider, harness: str) -> str:
        if provider.plugin and harness == "claude":
            return f"/{provider.plugin}:{provider.name}"
        return f"/{self.provider_name(provider)}"

    def resolved_data(self, harness: str) -> dict[str, Any]:
        roles: dict[str, Any] = {}
        for role_id in sorted(self.roles):
            role = self.roles[role_id]
            chain = role.providers[harness]
            roles[role_id] = {
                "description": role.description,
                "primary": self._provider_json(chain[0], harness),
                "fallbacks": [self._provider_json(p, harness) for p in chain[1:]],
                "chain": self.chain_sentence(chain, harness),
            }
        return {
            "schema": SCHEMA_VERSION,
            "harness": harness,
            "generator": "kitt build-plugins",
            "warning": (
                "Generated from catalog/roles.yaml and catalog/artifacts.yaml. "
                "Do not edit."
            ),
            "roles": roles,
        }

    def resolved_json(self, harness: str) -> str:
        """``roles.resolved.json`` for one harness; deterministic."""
        return json.dumps(self.resolved_data(harness), indent=2, ensure_ascii=False) + "\n"

    def provides(self, pack: str, harness: str) -> list[str]:
        """Roles a pack's artifacts fill on ``harness`` (any chain position)."""
        out: set[str] = set()
        for role in self.roles.values():
            for provider in role.providers[harness]:
                if provider.is_artifact:
                    artifact = self._artifact(provider)
                    if artifact.pack == pack and artifact.ships_to(harness):
                        out.add(role.id)
        return sorted(out)

    def recommends(self, role_ids: Iterable[str], harness: str) -> list[str]:
        """``plugin@marketplace`` of non-kitt plugin providers in the
        chains of ``role_ids``: soft dependencies, never hard ones."""
        out: set[str] = set()
        for role_id in role_ids:
            for provider in self.chain(role_id, harness):
                if provider.plugin and provider.marketplace:
                    out.add(f"{provider.plugin}@{provider.marketplace}")
        return sorted(out)


def _install_command(harness: str, plugin: str, marketplace: str) -> str:
    if harness == "claude":
        return f"/plugin install {plugin}@{marketplace}"
    return f"copilot plugin install {plugin}@{marketplace}"


def _article(word: str) -> str:
    return "an" if word[:1] in "aeiou" else "a"


def _sentence(text: str) -> str:
    text = text.strip()
    text = text[:1].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def roles_in(text: str) -> set[str]:
    """Role ids named by tokens in ``text`` (unvalidated)."""
    return {m.group("role").strip() for m in TOKEN_RE.finditer(text)}


def load_registry(
    catalog_root: Path,
    *,
    roles_path: Path | None = None,
    artifacts_path: Path | None = None,
    check_catalog: bool = True,
) -> RoleRegistry:
    """Load and validate the registry beside ``catalog_root``'s packs.

    With ``check_catalog`` (the default) the ledger is also held against
    the catalog on disk: every component is in the ledger with the right
    kind and pack, every artifact that still ships somewhere exists, and
    every fully retired one is gone.
    """
    from .product import MARKETPLACE_NAME

    roles_path = roles_path or catalog_root / ROLES_FILE
    artifacts_path = artifacts_path or catalog_root / ARTIFACTS_FILE
    roles_data = _load_yaml(roles_path)
    roles = _parse_roles(roles_data, roles_path)
    artifacts = _parse_artifacts(_load_yaml(artifacts_path), artifacts_path, roles)

    marketplaces = roles_data.get("marketplaces") or {}
    if not isinstance(marketplaces, dict):
        raise RoleRegistryError(f"{roles_path}: marketplaces must be a mapping")

    registry = RoleRegistry(
        roles=roles,
        artifacts=artifacts,
        marketplaces={str(k): dict(v or {}) for k, v in marketplaces.items()},
        marketplace_name=MARKETPLACE_NAME,
    )
    if check_catalog:
        _check_against_catalog(registry, catalog_root)
    _check_chains(registry)
    return registry


def _check_against_catalog(registry: RoleRegistry, catalog_root: Path) -> None:
    found = scan_catalog_artifacts(catalog_root)
    problems: list[str] = []
    for name, (kind, pack, _src) in sorted(found.items()):
        artifact = registry.artifacts.get(name)
        if artifact is None:
            problems.append(
                f"  {kind} {name!r} (pack {pack}) is in the catalog but not in "
                f"{ARTIFACTS_FILE}"
            )
            continue
        if artifact.kind != kind or artifact.pack != pack:
            problems.append(
                f"  {name!r}: ledger says {artifact.kind} in {artifact.pack}, "
                f"catalog has {kind} in {pack}"
            )
        if not artifact.live:
            problems.append(
                f"  {name!r} is retired everywhere but still in the catalog"
            )
    for name, artifact in sorted(registry.artifacts.items()):
        if artifact.live and name not in found:
            problems.append(
                f"  {name!r} ships to {list(artifact.ships)} but is not in the "
                "catalog; retire it in the ledger instead of deleting the entry"
            )
    if problems:
        raise RoleRegistryError(
            "artifact ledger disagrees with the catalog:\n" + "\n".join(problems)
        )

    # Enrich: agent dispatch names, hook handlers and file ownership.
    enriched: dict[str, Artifact] = {}
    for name, artifact in registry.artifacts.items():
        if name not in found:
            enriched[name] = artifact
            continue
        _kind, pack, source = found[name]
        if artifact.kind == "agent":
            dispatch = _frontmatter(source).get("name")
            enriched[name] = _replace(
                artifact, dispatch=dispatch.strip() if isinstance(dispatch, str) else None
            )
        elif artifact.kind == "hook":
            spec = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
            handler = spec.get("handler")
            targets = spec.get("targets") or {}
            for harness in artifact.ships:
                if harness not in targets:
                    raise RoleRegistryError(
                        f"hook {name!r} ships to {harness} but {source.name} "
                        f"declares no {harness} target"
                    )
            owned = [source.name, *( [handler] if handler else []), *artifact.extra_files]
            for file_name in owned:
                key = (pack, file_name)
                if key in registry._file_owners:
                    raise RoleRegistryError(
                        f"hooks/{file_name} in {pack} is claimed by both "
                        f"{registry._file_owners[key]!r} and {name!r}"
                    )
                if not (source.parent / file_name).is_file():
                    raise RoleRegistryError(
                        f"hook {name!r} claims hooks/{file_name}, which is missing"
                    )
                registry._file_owners[key] = name
            enriched[name] = _replace(artifact, handler=handler)
        else:
            enriched[name] = artifact
    registry.artifacts = enriched


def _replace(artifact: Artifact, **changes: Any) -> Artifact:
    from dataclasses import replace

    return replace(artifact, **changes)


def _check_chains(registry: RoleRegistry) -> None:
    problems: list[str] = []
    claimed: dict[str, set[str]] = {}
    for role in registry.roles.values():
        for harness in HARNESSES:
            chain = role.providers[harness]
            for i, provider in enumerate(chain):
                where = f"  role {role.id!r} {harness}[{i}]"
                if provider.is_artifact:
                    artifact = registry.artifacts.get(provider.artifact or "")
                    if artifact is None:
                        problems.append(
                            f"{where}: artifact {provider.artifact!r} is not in "
                            f"{ARTIFACTS_FILE}"
                        )
                        continue
                    if artifact.kind != provider.kind:
                        problems.append(
                            f"{where}: kind mismatch: provider says "
                            f"{provider.kind}, ledger says {artifact.kind} for "
                            f"{artifact.name!r}"
                        )
                    if not artifact.ships_to(harness):
                        problems.append(
                            f"{where}: {artifact.name!r} does not ship to {harness}"
                        )
                    claimed.setdefault(artifact.name, set()).add(role.id)
            if not chain[-1].is_terminal():
                problems.append(
                    f"  role {role.id!r} {harness}: the chain must end in a "
                    "terminal provider (built-in, shipped kitt artifact, or docs)"
                )
        for harness, candidates in role.candidates.items():
            for i, provider in enumerate(candidates):
                if provider.is_artifact:
                    problems.append(
                        f"  role {role.id!r} candidates.{harness}[{i}]: "
                        "candidates are external providers; kitt artifacts go "
                        "in the chain"
                    )
    for name, artifact in registry.artifacts.items():
        listed = set(artifact.roles)
        actual = claimed.get(name, set())
        if artifact.live and listed != actual:
            problems.append(
                f"  ledger roles for {name!r} are {sorted(listed)} but the role "
                f"chains that name it are {sorted(actual)}"
            )
    if problems:
        raise RoleRegistryError("role registry is invalid:\n" + "\n".join(problems))


# ---------------------------------------------------------------------------
# Repo-default registry (converters and tests)
# ---------------------------------------------------------------------------


def find_catalog_root(start: Path | None = None) -> Path:
    here = (start or Path(__file__)).resolve()
    for candidate in [here, *here.parents]:
        if (candidate / "catalog" / ROLES_FILE).is_file():
            return candidate / "catalog"
    raise RoleRegistryError(
        f"no catalog/{ROLES_FILE} above {here}; role tokens resolve only in "
        "a kitt repo checkout"
    )


@lru_cache(maxsize=1)
def default_registry() -> RoleRegistry:
    """The registry of the repo checkout this module lives in (cached)."""
    return load_registry(find_catalog_root())

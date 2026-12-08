"""Which provider fills each role on this machine: kitt-doctor's "Role providers" check.

Pure functions plus a small command line, standard library only, so the
kitt-doctor skill can run this file straight out of an installed plugin
(``python3 <kitt-core>/server/src/kitt/role_providers.py``) without the
server's virtual environment.

Inputs:

* the generated ``<kitt-core>/data/roles.resolved.json`` for the harness
  (``kitt.roles.RoleRegistry.resolved_data``);
* the installed plugin list: ``claude plugin list --json`` (a JSON array
  of ``{"id": "name@marketplace", "enabled": bool, ...}``) or the text
  ``copilot plugin list`` prints, from which every ``name@marketplace``
  token is read and a line saying ``disabled`` counts as disabled;
* optionally, the names of skills found in skill directories
  (``~/.copilot/skills``, ``.github/skills``, ``.claude/skills``, ...),
  which covers skills installed outside any plugin, such as
  ``npx skills add``.

For each role the report says whether the primary provider is present,
whether the role is falling back to a later provider (and which), or
whether nothing in the chain is present, with the install hint for the
primary. Built-ins and docs providers are always present: they need no
install. A kitt artifact is present when its kitt plugin is installed;
an external one when its plugin is installed and enabled, or, for a
skill, when a skill of that name sits in a scanned skill directory.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

PRESENT = "primary"
FALLBACK = "fallback"
MISSING = "missing"

_ALWAYS_PRESENT_KINDS = frozenset(
    {"builtin-command", "builtin-agent", "builtin-mode", "docs"}
)
_PLUGIN_ID_RE = re.compile(r"(?<![\w.-])([a-z0-9][a-z0-9._-]*)@([a-z0-9][a-z0-9._-]*)", re.I)


@dataclass
class RoleStatus:
    """One row of the report."""

    role: str
    status: str
    primary: str
    active: str | None
    install: str | None = None
    marketplace_add: str | None = None
    notes: list[str] = field(default_factory=list)


def parse_plugin_list(text: str) -> dict[str, bool]:
    """``{plugin_name: enabled}`` from either harness's plugin list output.

    Keys are bare plugin names: a plugin counts as installed whichever
    marketplace it came from, because local marketplace names vary.
    """
    text = text.strip()
    installed: dict[str, bool] = {}
    if not text:
        return installed
    if text.startswith("["):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                ident = str(item.get("id") or item.get("name") or "")
                name = ident.split("@", 1)[0]
                if name:
                    enabled = item.get("enabled", True) is not False
                    installed[name] = installed.get(name, False) or enabled
            return installed
    for line in text.splitlines():
        disabled = "disabled" in line.lower()
        for match in _PLUGIN_ID_RE.finditer(line):
            name = match.group(1)
            installed[name] = installed.get(name, False) or not disabled
    return installed


def scan_skill_dirs(dirs: Iterable[Path]) -> set[str]:
    """Names of skills (``<dir>/<name>/SKILL.md``) under each directory."""
    names: set[str] = set()
    for directory in dirs:
        if not directory.is_dir():
            continue
        names.update(p.parent.name for p in directory.glob("*/SKILL.md"))
    return names


def _present(
    provider: Mapping[str, Any], plugins: Mapping[str, bool], skills: set[str]
) -> tuple[bool, str | None]:
    """Whether ``provider`` is usable here, and a note when it is not obvious."""
    kind = provider.get("kind")
    if kind in _ALWAYS_PRESENT_KINDS:
        return True, None
    plugin = provider.get("plugin")
    if plugin and plugins.get(plugin):
        return True, None
    if kind == "skill" and provider.get("name") in skills:
        return True, "found in a skill directory"
    if plugin and plugin in plugins:
        return False, f"{plugin} is installed but disabled"
    return False, None


def role_report(
    resolved: Mapping[str, Any],
    plugins: Mapping[str, bool],
    skills: Iterable[str] = (),
) -> list[RoleStatus]:
    """Per-role status from ``roles.resolved.json`` data and what is installed."""
    skill_names = set(skills)
    rows: list[RoleStatus] = []
    for role_id, role in sorted((resolved.get("roles") or {}).items()):
        primary = role.get("primary") or {}
        chain = [primary, *(role.get("fallbacks") or [])]
        notes: list[str] = []
        active: Mapping[str, Any] | None = None
        for provider in chain:
            ok, note = _present(provider, plugins, skill_names)
            if note:
                notes.append(note)
            if ok:
                active = provider
                break
        if active is primary:
            status = PRESENT
        elif active is not None:
            status = FALLBACK
        else:
            status = MISSING
        rows.append(
            RoleStatus(
                role=role_id,
                status=status,
                primary=str(primary.get("display") or primary.get("name") or ""),
                active=None if active is None else str(active.get("display") or active.get("name")),
                install=None if status == PRESENT else primary.get("install"),
                marketplace_add=None if status == PRESENT else primary.get("marketplace_add"),
                notes=notes,
            )
        )
    return rows


def render_markdown(rows: list[RoleStatus]) -> str:
    """The report as a Markdown table, gaps first."""
    order = {MISSING: 0, FALLBACK: 1, PRESENT: 2}
    lines = [
        "| Role | Status | Primary | In use | Install |",
        "|------|--------|---------|--------|---------|",
    ]
    for row in sorted(rows, key=lambda r: (order[r.status], r.role)):
        install = row.install or ""
        if row.marketplace_add:
            install = f"{row.marketplace_add}; then {install}" if install else row.marketplace_add
        if row.notes:
            install = f"{install} ({'; '.join(row.notes)})" if install else "; ".join(row.notes)
        lines.append(
            f"| `{row.role}` | {row.status} | {row.primary} | {row.active or 'none'} | {install} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Report which provider fills each kitt role on this machine."
    )
    parser.add_argument("--resolved", required=True, type=Path,
                        help="path to kitt-core/data/roles.resolved.json")
    parser.add_argument("--plugins", default="-",
                        help="plugin list output file, or - for stdin (default)")
    parser.add_argument("--skills-dir", action="append", default=[], type=Path,
                        help="a skill directory to scan; repeatable")
    parser.add_argument("--json", action="store_true", help="print JSON, not Markdown")
    args = parser.parse_args(argv)

    resolved = json.loads(args.resolved.read_text(encoding="utf-8"))
    if args.plugins == "-":
        text = sys.stdin.read()
    else:
        text = Path(args.plugins).read_text(encoding="utf-8")
    rows = role_report(
        resolved,
        parse_plugin_list(text),
        scan_skill_dirs(p.expanduser() for p in args.skills_dir),
    )
    if args.json:
        print(json.dumps([asdict(r) for r in rows], indent=2))
    else:
        print(render_markdown(rows), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Stdlib-only GitHub Copilot CLI hook registration for the bespoke
configure scripts (``configure_prompt_log.py``, ``configure_git_guard.py``).

Those scripts run under a bare ``uv run script.py`` with no ``kitt``
package on the path, so they cannot import ``kitt.hook_manifest``. This
module reproduces exactly the Copilot half of it: the same file location
(``.github/hooks/kitt-<hook>.json``), the same flat entry shape
(``{"type": "command", "bash": ..., "powershell": ...}`` under
``{"version": 1, "hooks": {<event>: [...]}}``), and the same
upsert-by-identity (the handler filename), searched across every
``*.json`` in the hooks directory so a registration under another file
name is reconciled where it is rather than duplicated.
tests/test_copilot_hook_configure.py holds the two implementations to the
same output.

Copilot CLI loads every ``.github/hooks/*.json`` when it starts, plus
``~/.copilot/hooks/*.json`` for the user (docs.github.com, "Using hooks
with GitHub Copilot CLI" and the hooks reference).
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import tempfile
from pathlib import Path
from typing import Any

SHELLS = ("bash", "powershell")


class CopilotHookError(ValueError):
    """The existing hook file cannot be safely updated."""


def copilot_hooks_dir(project_root: Path) -> Path:
    return project_root / ".github" / "hooks"


def copilot_config_path(project_root: Path, hook_name: str) -> Path:
    return copilot_hooks_dir(project_root) / f"kitt-{hook_name}.json"


def bash_command(interpreter: str, handler: Path) -> str:
    return f"{interpreter} {shlex.quote(str(handler))}"


def powershell_command(interpreter: str, handler: Path) -> str:
    return f'{interpreter} "' + str(handler).replace('"', '`"') + '"'


def render_entry(bash: str | None, powershell: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": "command"}
    if bash is not None:
        entry["bash"] = bash
    if powershell is not None:
        entry["powershell"] = powershell
    return entry


def _load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise CopilotHookError(
            f"{path} contains invalid JSON: {e}. Fix it before re-running; "
            "refusing to overwrite it."
        ) from e
    if not isinstance(data, dict):
        raise CopilotHookError(f"{path} is not a JSON object")
    return data


def _registers(data: Any, event: str, identity: str) -> bool:
    hooks = data.get("hooks") if isinstance(data, dict) else None
    entries = hooks.get(event) if isinstance(hooks, dict) else None
    if not isinstance(entries, list):
        return False
    return any(
        isinstance(e, dict) and any(identity in str(e.get(s, "")) for s in SHELLS) for e in entries
    )


def _locate(default: Path, event: str, identity: str) -> Path:
    if not default.parent.is_dir():
        return default
    for candidate in sorted(default.parent.glob("*.json")):
        if candidate == default:
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if _registers(data, event, identity):
            return candidate
    return default


def upsert(config: dict[str, Any], event: str, identity: str, entry: dict[str, Any]) -> str:
    """Insert or reconcile ``entry`` (identified by ``identity``) in place."""
    config.setdefault("version", 1)
    hooks = config.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise CopilotHookError("'hooks' is not a JSON object")
    entries = hooks.setdefault(event, [])
    if not isinstance(entries, list):
        raise CopilotHookError(f"hooks.{event} is not a JSON array")
    for existing in entries:
        if not isinstance(existing, dict):
            continue
        if any(identity in str(existing.get(s, "")) for s in SHELLS):
            before = dict(existing)
            existing.update(entry)
            for shell in SHELLS:
                if shell not in entry:
                    existing.pop(shell, None)
            return "updated" if existing != before else "unchanged"
    entries.append(entry)
    return "registered"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def register(
    project_root: Path,
    hook_name: str,
    event: str,
    handler: Path,
    entry: dict[str, Any],
    dry_run: bool,
) -> tuple[str, Path]:
    """Register one hook. Returns ``(result, path)``; result is
    ``registered``, ``updated`` or ``unchanged``."""
    default = copilot_config_path(project_root, hook_name)
    path = _locate(default, event, handler.name)
    config = _load(path)
    result = upsert(config, event, handler.name, entry)
    if not dry_run and result != "unchanged":
        _atomic_write(path, json.dumps(config, indent=2) + "\n")
    return result, path

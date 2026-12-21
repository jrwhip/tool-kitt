#!/usr/bin/env python3
"""approval-guard-hook.py

Pre-tool-use hook for Claude Code (``PreToolUse``) and GitHub Copilot CLI
(``preToolUse``). It denies a model's ordinary routes to writing a
requirement approval, the ``approved: sha256:<hex>`` stamp that
``kitt approve-reqs`` records after the operator confirms on a terminal:

* a file-writing tool call that adds or changes an ``approved`` key line
  (quoted or unquoted, any indentation) in a ``.md`` file. Edit-style
  calls compare the replaced text with the replacement; a whole-file
  write compares the new content's frontmatter ``approved`` value with
  the file on disk, so a write that keeps or removes the stamp passes;
* a shell command that names ``approve-reqs`` / ``approve_reqs`` in any
  form, or that contains both ``approved`` and ``sha256:``.

Every other call passes with no output. It is a guardrail, not a seal: a
model that deliberately disguises the command (an encoded string, a
script file, an interpreter one-liner that builds the text) gets past it.

Tool names: Claude Code's ``Bash``, ``Edit``, ``MultiEdit`` and ``Write``
(the manifest's matcher). Copilot CLI's camelCase ``preToolUse`` has no
matcher, so the handler filters itself on ``bash``, ``powershell``,
``edit``, ``str_replace_editor``, ``create`` and ``apply_patch``. GitHub
does not document the file tools' argument names, so both spellings are
read (``file_path``/``path``, ``old_string``/``old_str``,
``new_string``/``new_str``, ``content``/``file_text``).

On an internal error the call is allowed and a one-line warning goes to
stderr: a bug in the guard must never block every shell command.

Stdlib only: it runs under whatever ``python3`` the harness finds.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitt_hook_harness import HookPayload, deny_output, normalize

DENY_REASON = (
    "approval-guard: approvals are recorded by the operator in a terminal. "
    "Do not write or stamp an approval; ask the operator to run the approve line."
)

SHELL_TOOLS = frozenset({"Bash", "bash", "powershell"})
EDIT_TOOLS = frozenset({"Edit", "edit", "str_replace_editor"})
MULTI_EDIT_TOOLS = frozenset({"MultiEdit"})
WRITE_TOOLS = frozenset({"Write", "create"})
PATCH_TOOLS = frozenset({"apply_patch"})

_APPROVE_COMMAND = re.compile(r"approve[-_]reqs", re.IGNORECASE)
_APPROVED_LINE = re.compile(r"""^[ \t]*(["']?)approved\1[ \t]*:(.*)$""", re.MULTILINE)
_TRAILING_COMMENT = re.compile(r"[ \t]+#.*$")


def _text(args: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = args.get(key)
        if isinstance(value, str):
            return value
    return ""


def _approved_values(text: str) -> set[str]:
    """Every ``approved`` key line's value in ``text``, comment and quotes dropped."""
    values = set()
    for match in _APPROVED_LINE.finditer(text):
        value = _TRAILING_COMMENT.sub("", match.group(2)).strip().strip("'\"")
        values.add(value)
    return values


def _adds_approval(old: str, new: str) -> bool:
    """True when ``new`` carries an ``approved`` value that ``old`` does not."""
    return bool(_approved_values(new) - _approved_values(old))


def _frontmatter(text: str) -> str:
    """The frontmatter block of a markdown file, or ``""`` when it has none."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "\n".join(lines[1:i])
    return ""


def _is_markdown(path: str) -> bool:
    return path.lower().endswith(".md")


def _resolve(path: str, cwd: str) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute() and cwd:
        candidate = Path(cwd) / candidate
    return candidate


def _write_adds_approval(path: Path, content: str) -> bool:
    new = _approved_values(_frontmatter(content))
    if not new:
        return False
    try:
        existing = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return True
    return bool(new - _approved_values(_frontmatter(existing)))


def _patch_adds_approval(patch: str) -> bool:
    """An ``apply_patch`` body that touches a ``.md`` file and adds an ``approved`` line."""
    if ".md" not in patch.lower():
        return False
    added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+"))
    removed = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("-"))
    return _adds_approval(removed, added)


def _shell_writes_approval(command: str) -> bool:
    if _APPROVE_COMMAND.search(command):
        return True
    return "approved" in command and "sha256:" in command


def should_deny(payload: HookPayload) -> bool:
    tool = payload.tool_name
    args = payload.tool_input
    if tool in SHELL_TOOLS:
        return _shell_writes_approval(_text(args, "command"))
    if tool in PATCH_TOOLS:
        return any(_patch_adds_approval(v) for v in args.values() if isinstance(v, str))
    path = _text(args, "file_path", "path")
    if not _is_markdown(path):
        return False
    if tool in EDIT_TOOLS:
        return _adds_approval(
            _text(args, "old_string", "old_str"), _text(args, "new_string", "new_str")
        )
    if tool in MULTI_EDIT_TOOLS:
        edits = args.get("edits")
        return isinstance(edits, list) and any(
            isinstance(edit, dict)
            and _adds_approval(
                _text(edit, "old_string", "old_str"), _text(edit, "new_string", "new_str")
            )
            for edit in edits
        )
    if tool in WRITE_TOOLS:
        return _write_adds_approval(
            _resolve(path, payload.cwd), _text(args, "content", "file_text")
        )
    return False


def main() -> int:
    try:
        raw = json.loads(sys.stdin.read())
        if not isinstance(raw, dict):
            raise ValueError("payload is not a JSON object")
        payload = normalize(raw)
        if should_deny(payload):
            print(json.dumps(deny_output(payload.harness, DENY_REASON)))
    except Exception as e:  # a guard bug must not block every tool call
        warning = f"approval-guard: check skipped, call allowed ({type(e).__name__}: {e})"
        print(warning.replace("\n", " "), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

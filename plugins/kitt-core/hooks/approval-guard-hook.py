#!/usr/bin/env python3
"""approval-guard-hook.py

Pre-tool-use hook for Claude Code (``PreToolUse``) and GitHub Copilot CLI
(``preToolUse``). It denies a model's ordinary routes to writing a
requirement approval, the ``approved: sha256:<hex>`` stamp that
``kitt approve-reqs`` records after the operator confirms on a terminal:

* a file-writing tool call on a ``.md`` path that sets the frontmatter
  ``approved`` value to anything other than what the file holds. The
  handler reads the file (a missing file is empty), applies the call to
  it, and compares the ``approved`` value before and after, so a call
  that keeps or removes the stamp passes and one that changes only the
  hash is denied. An ``apply_patch`` section that moves a file counts
  when its source or its destination is a ``.md`` path, and compares
  the destination's current text with the patched source. When the text
  after the call cannot be computed (the replaced text is not in the
  file, the file cannot be read), the call is denied if its text
  carries an ``approved`` key line or a hash;
* a shell command that runs the approve command: a segment whose
  command is ``approve-reqs.sh`` or ``kitt approve-reqs`` (past kitt's
  top-level options; for either, ``--help`` and ``--dry-run`` before
  any bare ``--`` pass), behind any wrapper, ``-c`` or ``--command``
  string, ``eval``, ``watch``, ``find -exec``, command substitution
  (also one assigned to a variable that a later segment runs) or
  heredoc fed to a shell, or interpreter code (a ``-c``/``-e`` string, or a
  heredoc the interpreter reads on stdin) that names ``approve_reqs``.
  Reading, searching, syntax-checking (``bash -n``) or naming the
  script passes;
* a shell command that writes into a ``.md`` file (an unquoted
  redirect operator onto a ``.md`` file or a ``.md.`` temp name,
  ``tee``, an in-place ``sed`` or ``perl`` edit, ``mv``, ``cp``,
  ``install``, ``ln -f`` or ``rsync`` onto a ``.md`` path, ``dd of=``,
  interpreter code that names a ``.md`` file) and whose text, heredoc
  bodies included, carries an ``approved`` key line (see
  :data:`_SHELL_APPROVED`);
* an in-place ``sed`` or ``perl`` edit of a ``.md`` file (``sed -i``,
  ``--in-place``, ``perl -pi``, ``-0pi`` and the like) whose text holds
  ``approved`` followed by a colon anywhere (see
  :data:`_INLINE_APPROVED`) together with a ``sha256:`` or 64-hex
  token anywhere, as in ``sed -i "/^status:/a approved: sha256:..."``.

A hash on its own is not a stamp, so a command that writes a digest
into a document, or rewrites only the hash of an existing stamp,
passes.

Copilot CLI's ``powershell`` commands get the same checks, read with
PowerShell's quoting, the call operator ``&`` and dot-sourcing, plus the
writing cmdlets: ``Set-Content``, ``Add-Content``, ``Out-File`` (and the
aliases ``sc``, ``ac``), ``New-Item -Value``, and ``Copy-Item`` or
``Move-Item`` onto a ``.md`` path.

Every other call passes with no output. It is a guardrail, not a seal: a
model that deliberately disguises the command (an encoded string, a
script file, an interpreter one-liner that builds the text) gets past it.

Tool names: Claude Code's ``Bash``, ``Edit``, ``MultiEdit`` and ``Write``
(the manifest's matcher). Copilot CLI's camelCase ``preToolUse`` has no
matcher, so the handler filters itself on ``bash``, ``powershell``,
``edit``, ``str_replace_editor``, ``create`` and ``apply_patch``. GitHub
does not document the file tools' argument names, so both spellings are
read (``file_path``/``path``, ``old_string``/``old_str``,
``new_string``/``new_str``, ``content``/``file_text``), and
``str_replace_editor`` follows its ``command`` (``create``,
``str_replace``, ``insert``).

On an internal error the call is allowed and a one-line warning goes to
stderr: a bug in the guard must never block every shell command.

Stdlib only: it runs under whatever ``python3`` the harness finds.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitt_hook_harness import HookPayload, deny_output, normalize

DENY_REASON = (
    "approval-guard: approvals are recorded by the operator in a terminal. "
    "Do not write or stamp an approval; ask the operator to run the approve line."
)

SHELL_TOOLS = frozenset({"Bash", "bash"})
POWERSHELL_TOOLS = frozenset({"powershell"})
EDIT_TOOLS = frozenset({"Edit", "edit", "str_replace_editor"})
MULTI_EDIT_TOOLS = frozenset({"MultiEdit"})
WRITE_TOOLS = frozenset({"Write", "create"})
PATCH_TOOLS = frozenset({"apply_patch"})

# A key line: the key, quoted or not, then a colon that ends the line or
# is followed by whitespace (``approved:x: y`` is a different key).
_APPROVED_LINE = re.compile(r"""^([ \t]*)(["']?)approved\2[ \t]*:(?=\s|$)(.*)$""")
_APPROVED_ANYWHERE = re.compile(r"""^[ \t]*(["']?)approved\1[ \t]*:(?=\s|$)""", re.MULTILINE)
_TRAILING_COMMENT = re.compile(r"[ \t]+#.*$")
_STAMP_TOKEN = re.compile(r"sha256:|(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")
# An ``approved`` key line in a shell command's text: the key, quoted or
# not, then a colon not followed by a letter, digit, ``_`` or ``-``
# (``approved:x`` is a different key), where a line of the written text
# can start: at a line start (a heredoc body), after a ``\n`` or ``\r``
# escape (or PowerShell's `` `n ``), after a regular expression's ``^``
# anchor, or at the start of a quoted string (``'approved: sha256:...'``).
_SHELL_APPROVED = re.compile(
    r"""(?:^|\\[nr]|`[nr]|[\^'"])[ \t]*(["']?)approved\1[ \t]*:(?![\w-])""", re.MULTILINE
)
# ``approved`` and a colon anywhere in an in-place edit's text, where an
# edit script can put a line that starts with it (``a approved: ...``,
# ``2i approved: ...``, a ``perl`` substitution's replacement).
_INLINE_APPROVED = re.compile(r"approved[ \t]*:")
_APPROVE_NAME = re.compile(r"approve[-_]reqs", re.IGNORECASE)


class _Unknown(Exception):
    """The text after a file-writing call cannot be computed."""


# ---------------------------------------------------------------------------
# File tools
# ---------------------------------------------------------------------------


def _text(args: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = args.get(key)
        if isinstance(value, str):
            return value
    return ""


def _frontmatter_lines(text: str) -> list[str]:
    """The frontmatter lines of a markdown file, or ``[]`` when it has none."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return lines[1:i]
    return []


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _approved_values(text: str) -> set[str]:
    """Every frontmatter ``approved`` value in ``text``.

    A value is its key line's text plus the continuation lines under it
    (more indented than the key, or a ``-`` entry under a key at the
    margin), joined by single spaces, with comments and quotes dropped.
    """
    lines = _frontmatter_lines(text)
    values = set()
    for i, line in enumerate(lines):
        match = _APPROVED_LINE.match(line)
        if not match:
            continue
        indent = len(match.group(1))
        parts = [_TRAILING_COMMENT.sub("", match.group(3)).strip()]
        for following in lines[i + 1 :]:
            if not following.strip():
                continue
            nested = _indent(following) > indent or (
                indent == 0 and following.lstrip().startswith("-") and _indent(following) == 0
            )
            if not nested:
                break
            parts.append(_TRAILING_COMMENT.sub("", following).strip())
        values.add(" ".join(p for p in parts if p).strip("'\" "))
    return values


def _stamp_changed(before: str, after: str) -> bool:
    """True when ``after`` sets a non-empty ``approved`` value that ``before`` lacks."""
    return bool({v for v in _approved_values(after) if v} - _approved_values(before))


def _looks_like_stamp(*texts: str) -> bool:
    return any(_APPROVED_ANYWHERE.search(t) or _STAMP_TOKEN.search(t) for t in texts)


def _is_markdown(path: str) -> bool:
    return path.lower().endswith(".md")


def _resolve(path: str, cwd: str) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute() and cwd:
        candidate = Path(cwd) / candidate
    return candidate


def _read(path: Path) -> str:
    """The file's text; ``""`` when it does not exist."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as e:
        raise _Unknown from e


def _replace(text: str, old: str, new: str, replace_all: bool = False) -> str:
    if old == "":
        if text:
            raise _Unknown
        return new
    if old not in text:
        raise _Unknown
    return text.replace(old, new) if replace_all else text.replace(old, new, 1)


def _insert(text: str, line_number: Any, new: str) -> str:
    lines = text.splitlines(keepends=True)
    if not isinstance(line_number, int) or not 0 <= line_number <= len(lines):
        raise _Unknown
    if line_number and not lines[line_number - 1].endswith("\n"):
        lines[line_number - 1] += "\n"
    lines.insert(line_number, new if new.endswith("\n") else new + "\n")
    return "".join(lines)


def _edit_denied(path: Path, apply: Any, *call_text: str, source: Path | None = None) -> bool:
    """Compare the stamp in ``path`` before and after the call; fall back on the call's text.

    The text after the call is ``apply`` run on ``path``'s current text,
    or on ``source``'s when the call writes another file's text onto
    ``path`` (a patch that moves a file).
    """
    try:
        before = _read(path)
        return _stamp_changed(before, apply(_read(source) if source else before))
    except _Unknown:
        return _looks_like_stamp(*call_text)


def _file_tool_denied(tool: str, args: dict[str, Any], path: Path) -> bool:
    old = _text(args, "old_string", "old_str")
    new = _text(args, "new_string", "new_str")
    content = _text(args, "content", "file_text")
    command = _text(args, "command")
    if tool in WRITE_TOOLS or command == "create":
        return _edit_denied(path, lambda _before: content, content)
    if command == "insert":
        line_number = args.get("insert_line")
        return _edit_denied(path, lambda before: _insert(before, line_number, new), new)
    if tool in MULTI_EDIT_TOOLS:
        edits = args.get("edits")
        if not isinstance(edits, list):
            return False
        edits = [e for e in edits if isinstance(e, dict)]

        def apply_all(text: str) -> str:
            for e in edits:
                text = _replace(
                    text,
                    _text(e, "old_string", "old_str"),
                    _text(e, "new_string", "new_str"),
                    bool(e.get("replace_all")),
                )
            return text

        call_text = [v for e in edits for v in e.values() if isinstance(v, str)]
        return _edit_denied(path, apply_all, *call_text)
    if command in ("", "str_replace"):
        replace_all = bool(args.get("replace_all"))
        return _edit_denied(path, lambda before: _replace(before, old, new, replace_all), old, new)
    return False


# apply_patch bodies in the ``*** Begin Patch`` format: per-file sections,
# each update made of hunks whose `` ``/``-`` lines are the text replaced
# and whose `` ``/``+`` lines are its replacement. An update may carry a
# ``*** Move to:`` line naming the path its result is written to.
_PATCH_FILE = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$")
_PATCH_MOVE = re.compile(r"^\*\*\* Move to: (.+)$")


@dataclass
class _PatchSection:
    action: str
    path: str
    destination: str = ""
    body: list[str] = field(default_factory=list)


def _patch_sections(patch: str) -> list[_PatchSection]:
    sections: list[_PatchSection] = []
    for line in patch.splitlines():
        match = _PATCH_FILE.match(line)
        move = _PATCH_MOVE.match(line)
        if match:
            sections.append(_PatchSection(match.group(1), match.group(2).strip()))
        elif sections and move:
            sections[-1].destination = move.group(1).strip()
        elif sections and not line.startswith("*** "):
            sections[-1].body.append(line)
    return sections


def _apply_hunks(text: str, body: list[str]) -> str:
    hunks: list[list[str]] = [[]]
    for line in body:
        if line.startswith("@@"):
            hunks.append([])
        else:
            hunks[-1].append(line)
    for hunk in hunks:
        if not hunk:
            continue
        old = "".join(line[1:] + "\n" for line in hunk if line[:1] in (" ", "-", ""))
        new = "".join(line[1:] + "\n" for line in hunk if line[:1] in (" ", "+", ""))
        text = _replace(text, old, new)
    return text


def _patch_denied(patch: str, cwd: str) -> bool:
    sections = _patch_sections(patch)
    if not sections:
        if ".md" not in patch.lower():
            return False
        added = [line[1:] for line in patch.splitlines() if line.startswith("+")]
        return _looks_like_stamp("\n".join(added))
    for section in sections:
        destination = section.destination or section.path
        if section.action == "Delete" or not (
            _is_markdown(section.path) or _is_markdown(destination)
        ):
            continue
        added = "\n".join(line[1:] for line in section.body if line.startswith("+"))
        if section.action == "Add":
            if _stamp_changed("", added + "\n"):
                return True
        elif _edit_denied(
            _resolve(destination, cwd),
            lambda text, body=section.body: _apply_hunks(text, body),
            added,
            source=_resolve(section.path, cwd) if section.destination else None,
        ):
            return True
    return False


# ---------------------------------------------------------------------------
# Shell
# ---------------------------------------------------------------------------

_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PLACEHOLDER = re.compile(r"KITTSUBST(\d+)X")
_VARIABLE = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")
_INTERPRETER = re.compile(r"^(python[0-9.]*|node|perl|ruby)$")
# ``<<WORD``, ``<<-WORD``, ``<<'WORD'``, ``<<"WORD"``: the heredoc operator
# and its delimiter word, quotes and backslashes included.
_HEREDOC = re.compile(r"""<<(-?)[ \t]*((?:'[^'\n]*'|"[^"\n]*"|\\.|[^\s;&|()<>'"\\])+)""")
# Characters that may lead a redirect operator: a file descriptor, or
# the ``&`` of ``&>``.
_REDIRECT_PREFIX = frozenset("0123456789&")
_RESERVED = frozenset({"!", "{", "}", "if", "then", "elif", "else", "do", "while", "until"})
_SHELLS = frozenset({"bash", "sh", "zsh"})
_UV_VALUES = frozenset(
    {"--project", "--directory", "--with", "--python", "-p", "--from", "--package"}
)
# Wrapper words, each with the options that take a value.
_WRAPPERS: dict[str, frozenset[str]] = {
    "script": frozenset({"-F", "-t", "-T", "-I", "-O", "-B", "-E", "-m"}),
    "source": frozenset(),
    ".": frozenset(),
    "bash": frozenset({"-o", "-O", "+o", "+O"}),
    "sh": frozenset({"-o", "+o"}),
    "zsh": frozenset({"-o", "+o"}),
    "exec": frozenset({"-a"}),
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),
    "sudo": frozenset({"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"}),
    "doas": frozenset({"-u", "-C", "-a"}),
    "nohup": frozenset(),
    "nice": frozenset({"-n", "--adjustment"}),
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "caffeinate": frozenset({"-t", "-w"}),
    "time": frozenset({"-f", "-o", "--format", "--output"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "xargs": frozenset({"-I", "-n", "-P", "-L", "-s", "-d", "-E", "-a"}),
    "command": frozenset(),
    "eval": frozenset(),
    "watch": frozenset({"-n", "--interval"}),
    "uv": _UV_VALUES,
    "uvx": _UV_VALUES,
    "run": _UV_VALUES,
}
# Wrappers followed by one positional argument before the command:
# ``script``'s output file and ``timeout``'s duration.
_POSITIONAL = frozenset({"script", "timeout"})
# Wrappers that join the rest of their words into a command string.
_JOINED = frozenset({"eval", "watch"})
# ``find`` actions that run a command, which ends at a ``;`` or ``+`` word.
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# kitt's top-level options that take a value (see ``kitt.cli``), and the
# ``approve-reqs`` options with which it stamps nothing.
_KITT_VALUES = frozenset({"-w", "--workspace", "--catalog"})
_APPROVE_NO_STAMP = frozenset({"-h", "--help", "--dry-run"})
_MAX_DEPTH = 8


def _matching_paren(text: str, start: int) -> int:
    """Index of the ``)`` closing a ``(`` that ends just before ``start``."""
    depth, i, quote = 1, start, ""
    while i < len(text):
        c = text[i]
        if quote:
            if c == quote:
                quote = ""
            elif c == "\\" and quote == '"':
                i += 1
        elif c == "\\":
            i += 1
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


@dataclass
class _Segment:
    """One simple command: its text, its heredoc bodies and its redirect targets."""

    text: str
    heredocs: list[str] = field(default_factory=list)
    redirects: list[str] = field(default_factory=list)


def _split(command: str, bodies: list[str]) -> list[_Segment]:
    """The command's segments; each substitution's body is appended to ``bodies``.

    Segments break on ``;``, ``&&``, ``||``, ``|``, ``&``, newlines and
    parentheses outside quotes. Each ``$(...)``, ``<(...)``, ``>(...)``
    or backtick substitution is cut out into its own body and leaves a
    ``KITTSUBST<n>X`` placeholder, ``n`` its index in ``bodies``. Each
    heredoc operator is cut out of its segment, and the lines after the
    next newline, up to the delimiter line, go with that segment as the
    heredoc's body. Each redirect operator outside quotes (``>``,
    ``>>``, ``>|``, ``&>``, ``&>>``, with any file descriptor before it)
    is cut out with its target word, which goes with the segment
    unquoted; a ``>&`` onto a descriptor number or ``-`` writes no file.
    """
    segments: list[_Segment] = []
    current = _Segment("")
    buf: list[str] = []
    pending: list[tuple[_Segment, str, bool]] = []
    quote = ""
    i, n = 0, len(command)

    def substitute(body: str) -> str:
        bodies.append(body)
        return f"KITTSUBST{len(bodies) - 1}X"

    def read_heredocs(i: int) -> int:
        """Read the pending heredoc bodies from ``i``; the index after the last."""
        for segment, delimiter, strip_tabs in pending:
            lines: list[str] = []
            while i < n:
                end = command.find("\n", i)
                end = n if end == -1 else end
                line, i = command[i:end], end + 1
                if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                    break
                lines.append(line)
            segment.heredocs.append("\n".join(lines))
        pending.clear()
        return i

    def read_redirect(i: int) -> int:
        """Read the redirect operator at ``i`` and its target; the index after them."""
        start = len(buf)
        while start and buf[start - 1] in _REDIRECT_PREFIX:
            start -= 1
        if start == 0 or buf[start - 1][-1:].isspace():
            del buf[start:]
        i += 1
        if command[i : i + 1] in (">", "|"):
            i += 1
        duplicate = command[i : i + 1] == "&"
        if duplicate:
            i += 1
        while i < n and command[i] in " \t":
            i += 1
        target: list[str] = []
        inner = ""
        while i < n:
            c = command[i]
            if c == "\\" and inner != "'":
                target.append(command[i + 1 : i + 2])
                i += 2
                continue
            if inner:
                inner = "" if c == inner else inner
                if inner:
                    target.append(c)
            elif command.startswith("$(", i):
                end = _matching_paren(command, i + 2)
                target.append(substitute(command[i + 2 : end]))
                i = end + 1
                continue
            elif c in "'\"":
                inner = c
            elif c.isspace() or c in ";&|()<>":
                break
            else:
                target.append(c)
            i += 1
        word = "".join(target)
        if not (duplicate and (word.isdigit() or word == "-")):
            current.redirects.append(word)
        buf.append(" ")
        return i

    while i < n:
        c = command[i]
        heredoc = None if quote else _HEREDOC.match(command, i)
        if quote == "'":
            buf.append(c)
            quote = "" if c == "'" else quote
            i += 1
        elif c == "\\":
            buf.append(command[i : i + 2])
            i += 2
        elif command.startswith("$(", i) or (
            not quote and c in "<>" and command[i + 1 : i + 2] == "("
        ):
            end = _matching_paren(command, i + 2)
            buf.append(substitute(command[i + 2 : end]))
            i = end + 1
        elif c == "`":
            end = command.find("`", i + 1)
            end = n if end == -1 else end
            buf.append(substitute(command[i + 1 : end]))
            i = end + 1
        elif not quote and command.startswith("<<<", i):
            buf.append("<<<")
            i += 3
        elif heredoc:
            delimiter = re.sub(r"""['"\\]""", "", heredoc.group(2))
            pending.append((current, delimiter, heredoc.group(1) == "-"))
            buf.append(" ")
            i = heredoc.end()
        elif quote == '"' or c in "'\"":
            buf.append(c)
            quote = "" if quote == c else (quote or c)
            i += 1
        elif c == ">":
            i = read_redirect(i)
        elif c in ";\n()|" or (
            c == "&" and command[i + 1 : i + 2] != ">" and (not buf or buf[-1][-1:] not in "<>")
        ):
            current.text = "".join(buf)
            segments.append(current)
            current, buf = _Segment(""), []
            i += 1
            if c == "\n" and pending:
                i = read_heredocs(i)
                continue
            while i < n and command[i] in "&|;":
                i += 1
        else:
            buf.append(c)
            i += 1
    current.text = "".join(buf)
    segments.append(current)
    return [s for s in segments if s.text.strip() or s.redirects]


def _basename(word: str) -> str:
    return re.split(r"[/\\]", word)[-1]


def _short_flag(option: str, letter: str) -> bool:
    """``-<letter>``, or a short-option cluster holding it."""
    return re.fullmatch(rf"-[a-zA-Z]*{letter}[a-zA-Z]*", option) is not None


def _shell_flag(name: str, option: str, letter: str) -> bool:
    """``-<letter>`` (or a short-option cluster holding it) on a shell."""
    return name in _SHELLS and _short_flag(option, letter)


def _command_string(name: str, words: list[str], i: int) -> str | None:
    """The command string ``words[i]`` hands a shell or ``script`` to run, or None.

    A shell's ``-c`` and ``script``'s ``-c`` (alone or in a short-option
    cluster such as ``-qc``) take the next word; ``script``'s
    ``--command`` takes the next word or its ``=`` value.
    """
    option = words[i]
    following = words[i + 1] if i + 1 < len(words) else ""
    if _shell_flag(name, option, "c") or (name == "script" and _short_flag(option, "c")):
        return following
    if name == "script" and option == "--command":
        return following
    if name == "script" and option.startswith("--command="):
        return option.partition("=")[2]
    return None


class _Scan:
    """What a shell command does that the guard cares about.

    ``edits_markdown_in_place`` says a ``sed`` or ``perl`` in-place
    edit writes a ``.md`` file. ``bodies`` holds every substitution cut
    out of the command, at any depth, so a ``KITTSUBST<n>X`` placeholder
    means the same body wherever it turns up. ``approve_variables`` names the variables
    assigned a substitution that names ``approve-reqs.sh``.
    """

    def __init__(self) -> None:
        self.approves = False
        self.writes_markdown = False
        self.edits_markdown_in_place = False
        self.bodies: list[str] = []
        self.approve_variables: set[str] = set()


def _command_words(words: list[str], scan: _Scan, depth: int) -> list[str]:
    """The words from the segment's command on, past assignments and wrappers.

    A ``-c`` or ``--command`` string (see :func:`_command_string`), and
    the words after ``eval`` or ``watch`` joined into one, are scanned
    as a command of their own, and the segment ends there; under
    ``bash -n`` it ends with nothing run. A shell left with no script to
    run (none named, or ``-s``) reads its script from stdin and is
    itself the command.
    """
    i = 0
    while i < len(words):
        word = words[i]
        name = _basename(word)
        if _ASSIGNMENT.match(word) or word in _RESERVED:
            i += 1
            continue
        if name not in _WRAPPERS:
            return words[i:]
        start, values, reads_stdin = i, _WRAPPERS[name], False
        i += 1
        while i < len(words) and (words[i].startswith(("-", "+")) or _ASSIGNMENT.match(words[i])):
            option = words[i]
            command = _command_string(name, words, i)
            if command is not None:
                _scan(command, scan, depth + 1)
                return []
            if (name == "command" and option in ("-v", "-V")) or _shell_flag(name, option, "n"):
                return []
            reads_stdin = reads_stdin or _shell_flag(name, option, "s")
            i += 2 if option in values else 1
        if name in _JOINED:
            _scan(" ".join(words[i:]), scan, depth + 1)
            return []
        if name in _SHELLS and (reads_stdin or i == len(words)):
            return [words[start]]
        if name == "uv" and i < len(words) and words[i] == "tool":
            i += 1
        if name in _POSITIONAL and i < len(words):
            i += 1
    return []


def _option_index(words: list[str], options: tuple[str, ...]) -> int | None:
    """Index of the word after the first of ``options`` (or after a short cluster ending in one)."""
    letters = "".join(o[1:] for o in options)
    for i, word in enumerate(words[:-1]):
        if word in options or re.fullmatch(rf"-[a-zA-Z]*[{letters}]", word):
            return i + 1
    return None


def _approve_stamps(args: list[str]) -> bool:
    """Whether ``approve-reqs`` run with ``args`` stamps.

    ``-h``, ``--help`` and ``--dry-run`` stamp nothing when they come
    before a bare ``--``; after it they are file names.
    """
    if "--" in args:
        args = args[: args.index("--")]
    return not _APPROVE_NO_STAMP & set(args)


def _kitt_stamps(args: list[str]) -> bool:
    """Whether ``kitt`` run with ``args`` stamps through ``approve-reqs``.

    kitt's top-level options come before the subcommand: ``-w``/
    ``--workspace`` and ``--catalog`` with their values, flags, and any
    ``--option=value``. The subcommand's own options are read by
    :func:`_approve_stamps`.
    """
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in _KITT_VALUES else 1
    if i == len(args) or _APPROVE_NAME.fullmatch(args[i]) is None:
        return False
    return _approve_stamps(args[i + 1 :])


def _scan_code(code: str, scan: _Scan) -> None:
    """Interpreter code: a ``-c``/``-e`` string, or a heredoc read on stdin."""
    if _APPROVE_NAME.search(code):
        scan.approves = True
    if ".md" in code.lower():
        scan.writes_markdown = True


def _redirect_target(path: str) -> bool:
    """Whether a redirect onto ``path`` writes markdown: a ``.md`` file or a ``.md.`` temp name."""
    return _is_markdown(path) or ".md." in path.lower()


def _copies_onto_markdown(name: str, rest: list[str]) -> bool:
    """Whether ``mv``, ``cp``, ``install``, ``ln -f``, ``rsync`` or ``dd`` writes a ``.md`` file.

    The destination is the last argument that is not an option, or
    ``dd``'s ``of=``.
    """
    if name == "dd":
        return any(w.startswith("of=") and _is_markdown(w[3:]) for w in rest)
    if name == "ln" and not any(w == "--force" or _short_flag(w, "f") for w in rest):
        return False
    if name not in ("mv", "cp", "install", "ln", "rsync"):
        return False
    operands = [w for w in rest if not w.startswith("-")]
    return bool(operands) and _is_markdown(operands[-1])


def _find_commands(args: list[str]) -> list[list[str]]:
    """The commands ``find`` runs: each ``-exec``-like action's words up to ``;`` or ``+``."""
    commands: list[list[str]] = []
    i = 0
    while i < len(args):
        if args[i] in _FIND_EXEC:
            end = i + 1
            while end < len(args) and args[end] not in (";", "+"):
                end += 1
            commands.append(args[i + 1 : end])
            i = end
        i += 1
    return commands


def _names_approve_script(word: str, scan: _Scan) -> bool:
    """Whether ``word`` (or a substitution in it) names ``approve-reqs.sh``."""
    return "approve-reqs.sh" in word or any(
        "approve-reqs.sh" in scan.bodies[int(n)] for n in _PLACEHOLDER.findall(word)
    )


def _scan_segment(words: list[str], segment: _Segment, scan: _Scan, depth: int) -> None:
    if any(_redirect_target(target) for target in segment.redirects):
        scan.writes_markdown = True
    for word in words:
        if not _ASSIGNMENT.match(word):
            break
        variable, _, value = word.partition("=")
        if _names_approve_script(value, scan):
            scan.approve_variables.add(variable)
    words = _command_words(words, scan, depth)
    if not words:
        return
    first, rest = words[0], words[1:]
    name = _basename(first)
    touches_markdown = any(_is_markdown(w) for w in rest)
    substituted = [scan.bodies[int(n)] for n in _PLACEHOLDER.findall(first)]
    variable = _VARIABLE.match(first)
    in_place = any(
        w == "--in-place" or w.startswith("--in-place=") or re.fullmatch(r"-[a-zA-Z0-9]*i\S*", w)
        for w in rest
    )
    interpreter = _INTERPRETER.match(name) is not None
    code_at = _option_index(rest, ("-c", "-e")) if interpreter else None
    module_at = _option_index(rest, ("-m",)) if name.startswith("python") else None
    module = rest[module_at] if module_at is not None else ""
    script = next((w for w in rest if w == "-" or not w.startswith("-")), "-")
    if (
        name == "approve-reqs.sh"
        or (substituted and _names_approve_script(first, scan))
        or (variable is not None and variable.group(1) in scan.approve_variables)
    ):
        scan.approves = scan.approves or _approve_stamps(rest)
    elif substituted and rest and _APPROVE_NAME.fullmatch(rest[0]):
        scan.approves = scan.approves or _approve_stamps(rest[1:])
    elif name == "kitt":
        scan.approves = scan.approves or _kitt_stamps(rest)
    elif module == "kitt" or module.startswith("kitt."):
        scan.approves = scan.approves or _kitt_stamps(rest[module_at + 1 :])
    if code_at is not None:
        _scan_code(rest[code_at], scan)
    for heredoc in segment.heredocs:
        if name in _SHELLS:
            _scan(heredoc, scan, depth + 1)
        elif interpreter and code_at is None and module_at is None and script == "-":
            _scan_code(heredoc, scan)
    if name == "find":
        for found in _find_commands(rest):
            _scan_segment(found, _Segment(""), scan, depth + 1)
    edits_in_place = name in ("sed", "gsed", "perl") and in_place and touches_markdown
    if edits_in_place:
        scan.edits_markdown_in_place = True
    if (name == "tee" and touches_markdown) or edits_in_place or _copies_onto_markdown(name, rest):
        scan.writes_markdown = True


def _scan(command: str, scan: _Scan, depth: int = 0) -> None:
    if depth > _MAX_DEPTH:
        return
    first_body = len(scan.bodies)
    segments = _split(command, scan.bodies)
    bodies = scan.bodies[first_body:]
    for segment in segments:
        try:
            words = shlex.split(segment.text)
        except ValueError:
            words = segment.text.split()
        _scan_segment(words, segment, scan, depth)
    for body in bodies:
        _scan(body, scan, depth + 1)


def _verdict(scan: _Scan, command: str) -> bool:
    """Deny an approve command or a markdown write whose text carries a stamp.

    Any write carries one when its text holds an ``approved`` key line;
    an in-place edit also when its text holds ``approved`` and a colon
    anywhere along with a ``sha256:`` or 64-hex token.
    """
    if scan.approves:
        return True
    if (
        scan.edits_markdown_in_place
        and _INLINE_APPROVED.search(command)
        and _STAMP_TOKEN.search(command)
    ):
        return True
    return scan.writes_markdown and bool(_SHELL_APPROVED.search(command))


def _shell_denied(command: str) -> bool:
    scan = _Scan()
    _scan(command, scan)
    return _verdict(scan, command)


# ---------------------------------------------------------------------------
# PowerShell
# ---------------------------------------------------------------------------

# Cmdlets (and their aliases) that write their path argument.
_PS_WRITERS = frozenset({"set-content", "add-content", "out-file", "sc", "ac"})
_PS_COPIERS = frozenset({"copy-item", "move-item"})


def _powershell_segments(command: str) -> list[tuple[list[str], list[str]]]:
    """The command's segments as words and redirect targets, read with PowerShell's quoting.

    Segments break on ``;``, ``|``, ``&&``, ``||``, newlines, parentheses
    and braces outside quotes, so a ``$(...)`` subexpression or a
    ``{...}`` script block is a segment of its own. Words break on
    whitespace and lose their quotes; inside single quotes ``''`` is a
    quote, and elsewhere a backtick escapes the next character. A ``>``
    or ``>>`` outside quotes, with any stream number or ``*`` before it,
    makes the next word a redirect target rather than a word; ``>&1``
    and the like merge streams and name no file.
    """
    segments: list[tuple[list[str], list[str]]] = []
    words: list[str] = []
    redirects: list[str] = []
    word: list[str] = []
    started = False
    redirecting = False
    quote = ""
    i, n = 0, len(command)

    def end_word() -> None:
        nonlocal started, redirecting
        if started:
            (redirects if redirecting else words).append("".join(word))
            redirecting = False
        word.clear()
        started = False

    def end_segment() -> None:
        nonlocal words, redirects
        end_word()
        if words or redirects:
            segments.append((words, redirects))
        words, redirects = [], []

    while i < n:
        c = command[i]
        if quote == "'" and command.startswith("''", i):
            word.append("'")
            i += 2
            continue
        if c == "`" and quote != "'" and i + 1 < n:
            word.append(command[i + 1])
            started = True
            i += 2
            continue
        if quote:
            if c == quote:
                quote = ""
            else:
                word.append(c)
        elif c in "'\"":
            quote = c
            started = True
        elif c == ">":
            if all(ch.isdigit() or ch == "*" for ch in word):
                word.clear()
                started = False
            else:
                end_word()
            if command.startswith(">>", i):
                i += 1
            if command[i + 1 : i + 2] == "&":
                i += 2
            else:
                redirecting = True
        elif c in ";|\n(){}" or command.startswith("&&", i):
            end_segment()
            if command.startswith(("&&", "||"), i):
                i += 1
        elif c.isspace():
            end_word()
        else:
            word.append(c)
            started = True
        i += 1
    end_segment()
    return segments


def _powershell_parameter(word: str, name: str) -> bool:
    """Whether ``word`` is the parameter ``-name``, abbreviated or with a ``:value``."""
    given = word.lower().partition(":")[0]
    return len(given) >= 4 and f"-{name}".startswith(given)


def _scan_powershell_segment(words: list[str], redirects: list[str], scan: _Scan) -> None:
    """One PowerShell segment: the shell checks, then the writing cmdlets.

    The call operator ``&`` before the command is dropped (dot-sourcing
    with ``.`` is a wrapper), and the command name is compared without
    regard to case, as PowerShell does.
    """
    if words and words[0].startswith("&"):
        words = [words[0][1:], *words[1:]] if words[0] != "&" else words[1:]
    if words:
        words = [words[0].lower(), *words[1:]]
    _scan_segment(words, _Segment("", redirects=redirects), scan, 0)
    if not words:
        return
    name, rest = words[0], words[1:]
    touches_markdown = any(_is_markdown(w) for w in rest)
    if name in _PS_COPIERS:
        at = next((i for i, w in enumerate(rest) if _powershell_parameter(w, "destination")), None)
        if at is not None and ":" in rest[at]:
            destination = rest[at].partition(":")[2]
        elif at is not None:
            destination = rest[at + 1] if at + 1 < len(rest) else ""
        else:
            operands = [w for w in rest if not w.startswith("-")]
            destination = operands[-1] if operands else ""
        if _is_markdown(destination):
            scan.writes_markdown = True
    elif (name in _PS_WRITERS and touches_markdown) or (
        name in ("new-item", "ni")
        and touches_markdown
        and any(_powershell_parameter(w, "value") for w in rest)
    ):
        scan.writes_markdown = True


def _powershell_denied(command: str) -> bool:
    scan = _Scan()
    for words, redirects in _powershell_segments(command):
        _scan_powershell_segment(words, redirects, scan)
    return _verdict(scan, command)


# ---------------------------------------------------------------------------


def should_deny(payload: HookPayload) -> bool:
    tool = payload.tool_name
    args = payload.tool_input
    if tool in SHELL_TOOLS:
        return _shell_denied(_text(args, "command"))
    if tool in POWERSHELL_TOOLS:
        return _powershell_denied(_text(args, "command"))
    if tool in PATCH_TOOLS:
        return any(_patch_denied(v, payload.cwd) for v in args.values() if isinstance(v, str))
    if tool not in EDIT_TOOLS | MULTI_EDIT_TOOLS | WRITE_TOOLS:
        return False
    path = _text(args, "file_path", "path")
    if not _is_markdown(path):
        return False
    return _file_tool_denied(tool, args, _resolve(path, payload.cwd))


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

#!/usr/bin/env python3
"""CLI entry point for KITT.

Usage:
    kitt                             # Run MCP server (stdio)
    kitt list                        # Show installed packs
    kitt catalog                     # Show all available packs
    kitt help                        # Show help topics
    kitt help packs                  # Help on a specific topic
    kitt build-plugins --out DIR     # Emit the plugin marketplace
    kitt build-plugins --out plugins --marketplace-root .   # hosted from this repo
    kitt learnings append --entry-file -   # Append a LEARNINGS entry
    kitt learnings search --req-id REQ-1   # Retrieve relevant entries
    kitt approve-reqs PATH[@sha256:HEX]... # Operator approves requirement files
    kitt --version                   # Show version

Pack installation is not part of this surface. The prior toolset
deployed catalog content by symlinking it into each CLI's own
directories (``kitt --init``); that machinery is replaced by the
per-pack Claude Code plugins ``kitt build-plugins`` emits.

Parser shape: one subparser per subcommand, with the three workspace
options on a shared parent so they are accepted on either side of the
subcommand (``kitt --workspace X list`` and ``kitt list --workspace X``
both work, as they did under the previous flat parser).
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from . import __version__
from .product import CLI_PROG, HOME_DIRNAME, LOGGER_NAME, PRODUCT_TITLE

logger = logging.getLogger(LOGGER_NAME)


def _configure_logging() -> None:
    """Configure logging so user-facing output matches previous print() style."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    # Prevent duplicate output from root logger
    logger.propagate = False


def _workspace_options(*, suppress_defaults: bool) -> argparse.ArgumentParser:
    """Parent parser holding the options accepted on either side of the verb.

    ``suppress_defaults`` is not a style choice. Since Python 3.9 a
    subparser parses into a fresh namespace and copies every key back
    onto the parent's, defaults included, so a subcommand copy of
    ``--workspace`` silently overwrites the value the top level already
    parsed: ``kitt --workspace X list`` would resolve to the current
    directory. ``SUPPRESS`` keeps unsupplied subcommand options out of
    that copy, so the top-level value survives and an explicit
    subcommand value still wins.
    """
    default = argparse.SUPPRESS if suppress_defaults else None
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--workspace", "-w",
        metavar="PATH",
        default=default,
        help="Workspace path (for a subcommand, or for the MCP server)",
    )
    parent.add_argument(
        "--catalog",
        metavar="PATH",
        default=default,
        help="Path to external catalog directory",
    )
    parent.add_argument(
        "--global", "-g",
        dest="is_global",
        action="store_true",
        default=argparse.SUPPRESS if suppress_defaults else False,
        help=f"Inspect the global install (~/{HOME_DIRNAME}) instead of the workspace",
    )
    return parent


def build_parser() -> argparse.ArgumentParser:
    """Build the full argument parser."""
    top_level = _workspace_options(suppress_defaults=False)
    common = _workspace_options(suppress_defaults=True)
    parser = argparse.ArgumentParser(
        prog=CLI_PROG,
        parents=[top_level],
        description=(
            f"{PRODUCT_TITLE}: a right-sized agent harness for Claude Code. "
            "Runs as an MCP server when given no subcommand."
        ),
    )
    parser.add_argument(
        "--version", "-v",
        action="version",
        version=f"{CLI_PROG} {__version__}",
    )

    subparsers = parser.add_subparsers(dest="subcommand", metavar="SUBCOMMAND")

    subparsers.add_parser(
        "list", parents=[common], help="Show installed packs",
    )
    subparsers.add_parser(
        "catalog", parents=[common], help="Show all available packs",
    )

    help_parser = subparsers.add_parser(
        "help", parents=[common], help="Show help on a topic",
    )
    help_parser.add_argument(
        "topic", nargs="?", help="Help topic (omit for the topic index)",
    )

    build_parser_ = subparsers.add_parser(
        "build-plugins",
        parents=[common],
        help="Generate the Claude Code plugin marketplace from the catalog",
    )
    build_parser_.add_argument(
        "--out",
        metavar="DIR",
        required=True,
        help=(
            "Output directory for the plugin tree. Wiped and rewritten on "
            "every run; refused if it is non-empty and was not generated "
            "by this command."
        ),
    )
    build_parser_.add_argument(
        "--marketplace-root",
        metavar="DIR",
        default=None,
        help=(
            "Write .claude-plugin/marketplace.json under DIR instead of "
            "inside --out, with plugin sources relative to DIR. Use the repo "
            "root to host the marketplace from git; --out must sit inside DIR."
        ),
    )
    build_parser_.add_argument(
        "--copilot-out",
        metavar="DIR",
        default=None,
        help=(
            "Output directory for the GitHub Copilot CLI plugin tree "
            "(default: a sibling of --out named <out>-copilot). Same wipe "
            "rules as --out. With --marketplace-root, its manifest goes to "
            ".github/plugin/marketplace.json under that root."
        ),
    )
    build_parser_.add_argument(
        "--no-copilot",
        action="store_true",
        help="Emit only the Claude Code tree.",
    )

    drift_parser = subparsers.add_parser(
        "provider-drift",
        parents=[common],
        help=(
            "Check roles.yaml's official providers against the live "
            "marketplaces and CLI docs (exit 0 clean, 1 drift, 2 info)"
        ),
    )
    from .provider_drift import add_arguments as _drift_arguments

    _drift_arguments(drift_parser)

    learnings_parser = subparsers.add_parser(
        "learnings",
        parents=[common],
        help="Append to or search the LEARNINGS corpus without the MCP server",
    )
    learnings_sub = learnings_parser.add_subparsers(
        dest="learnings_action", metavar="ACTION",
    )

    append_parser = learnings_sub.add_parser(
        "append", parents=[common], help="Append one LEARNINGS.md entry",
    )
    entry_source = append_parser.add_mutually_exclusive_group(required=True)
    entry_source.add_argument(
        "--entry", metavar="MARKDOWN", help="Entry markdown as a literal string",
    )
    entry_source.add_argument(
        "--entry-file",
        metavar="PATH",
        help="Read the entry from a file, or from stdin with -",
    )
    append_parser.add_argument(
        "--origin",
        default="",
        metavar="SLUG",
        help="Provenance slug recorded in the entry meta block (e.g. crew-auditor)",
    )

    search_parser = learnings_sub.add_parser(
        "search", parents=[common], help="Retrieve the most relevant entries",
    )
    search_parser.add_argument("--req-id", default="", help="Exact REQ id to match")
    search_parser.add_argument(
        "--stack-tags",
        default="",
        metavar="A,B",
        help="Comma-separated stack tags to prefilter on",
    )
    search_parser.add_argument(
        "--max-age-days", type=int, default=180, help="Drop entries older than this",
    )
    search_parser.add_argument(
        "--limit", type=int, default=20, help="Maximum entries to return",
    )
    search_parser.add_argument(
        "--summary",
        default="",
        metavar="TEXT",
        help="REQ summary for the optional semantic pass",
    )

    approve_parser = subparsers.add_parser(
        "approve-reqs",
        parents=[common],
        help="Show requirement files and record the operator's approval of each",
        description=(
            "Print each requirement file and its current hash on the "
            "controlling terminal, ask `Approve <id>? [y/N]` there, and on "
            "y or yes stamp `approved: sha256:<hex>` into its frontmatter. "
            "Every file is confirmed on the terminal, given as PATH or as "
            "PATH@HASH; PATH@HASH is refused without asking when the file no "
            "longer hashes to HASH. Invisible, blank-rendering and control "
            "characters other than newline and tab (variation selectors, "
            "Hangul fillers, a combining mark with no letter under it) are "
            "printed as visible escapes, with a warning naming the file. Run "
            "it yourself in a terminal window: a process with no terminal to "
            "open (a CI job, a model's shell tool as it ordinarily runs, a "
            "command typed with `!` in a Claude Code session) gets every file "
            "refused. The "
            "confirmation blocks a model's ordinary route to a stamp; it does "
            "not make a forged stamp impossible for a model that deliberately "
            "works around it, through a pseudo-terminal for instance. On "
            "Windows it needs a console. Exits non-zero if any file was not "
            "approved."
        ),
    )
    approve_parser.add_argument(
        "reqs",
        nargs="+",
        metavar="PATH[@sha256:HEX]",
        help="Requirement file, relative to the current directory or absolute",
    )
    approve_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print to stdout and report without stamping any file; needs no terminal",
    )

    return parser


def _resolve_workspace(args: argparse.Namespace) -> Path:
    return Path(args.workspace or ".").expanduser().resolve()


def _run_learnings(args: argparse.Namespace) -> int:
    from .learnings_cli import cmd_learnings_append, cmd_learnings_search, read_entry

    workspace = _resolve_workspace(args)

    if args.learnings_action == "append":
        return cmd_learnings_append(
            workspace,
            entry_markdown=read_entry(args.entry, args.entry_file),
            origin=args.origin,
        )
    if args.learnings_action == "search":
        tags = [t.strip() for t in args.stack_tags.split(",") if t.strip()]
        return cmd_learnings_search(
            workspace,
            req_id=args.req_id,
            stack_tags=tags,
            max_age_days=args.max_age_days,
            limit=args.limit,
            req_summary=args.summary,
        )

    print(
        "Error: `kitt learnings` needs an action: append or search. "
        "Run `kitt learnings --help`.",
        file=sys.stderr,
    )
    return 2


def _run_build_plugins(args: argparse.Namespace) -> int:
    from .build_plugins import (
        BuildPluginsError,
        build_plugins,
        find_repo_root,
        format_build_report,
    )

    try:
        marketplace_root = (
            Path(args.marketplace_root).expanduser().resolve()
            if args.marketplace_root
            else None
        )
        out = Path(args.out).expanduser().resolve()
        copilot_out = None
        if not args.no_copilot:
            copilot_out = (
                Path(args.copilot_out).expanduser().resolve()
                if args.copilot_out
                else out.parent / f"{out.name}-copilot"
            )
        result = build_plugins(
            out,
            find_repo_root(),
            marketplace_root=marketplace_root,
            copilot_out=copilot_out,
        )
    except BuildPluginsError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    logger.info("%s", format_build_report(result))
    return 0


def _split_req_arg(arg: str) -> tuple[Path, str | None]:
    """``PATH`` or ``PATH@sha256:<hex>`` as an absolute path and the given hash."""
    from .tools.crew_reqs import HASH_PREFIX

    raw, sep, digest = arg.rpartition("@" + HASH_PREFIX)
    if not sep:
        raw, expected = arg, None
    else:
        expected = HASH_PREFIX + digest
    return Path(raw).expanduser().resolve(), expected


# Characters that do not show as themselves: controls (Cc), format
# characters such as zero-width spaces, bidi controls and tag characters
# (Cf), line and paragraph separators (Zl, Zp), private-use (Co) and
# unassigned (Cn) code points. Any of them could make the printed text
# read differently from the bytes being stamped.
_INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cn"})

# Code points outside those categories that render as nothing or as blank
# space: the combining grapheme joiner, the Hangul fillers, and the blank
# Braille pattern.
_INVISIBLE_CODEPOINTS = frozenset({0x034F, 0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800})


def _is_variation_selector(code: int) -> bool:
    """U+FE00 to U+FE0F, or the supplement U+E0100 to U+E01EF."""
    return 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF


def _escape_char(char: str) -> str:
    """``char`` as a visible escape: ``\\r``, ``\\x1b``, ``\\u202e``, ``\\U000e0041``."""
    if char == "\r":
        return "\\r"
    code = ord(char)
    if code <= 0xFF:
        return f"\\x{code:02x}"
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def _visible_text(text: str) -> tuple[str, bool]:
    """``text`` with every character that does not show as itself escaped.

    Escaped: every character in :data:`_INVISIBLE_CATEGORIES` but newline
    and tab, every code point in :data:`_INVISIBLE_CODEPOINTS`, every
    variation selector, and a nonspacing mark (``Mn``) with nothing
    visible to attach to: at the start of the text or a line, after
    whitespace, or after another mark escaped for that reason. A ``\\r``
    directly before a ``\\n`` is a CRLF line ending and is kept as
    written, and so is a byte order mark that starts the text; a lone
    ``\\r`` and a byte order mark anywhere else are escaped. Returns the
    printable text and whether anything was escaped.
    """
    import unicodedata

    out: list[str] = []
    found = False
    loose_mark = False
    for i, char in enumerate(text):
        kept = (
            char in "\n\t"
            or (char == "\r" and text[i + 1 : i + 2] == "\n")
            or (char == "\ufeff" and i == 0)
        )
        code = ord(char)
        category = unicodedata.category(char)
        loose_mark = category == "Mn" and (i == 0 or text[i - 1].isspace() or loose_mark)
        if not kept and (
            category in _INVISIBLE_CATEGORIES
            or code in _INVISIBLE_CODEPOINTS
            or _is_variation_selector(code)
            or loose_mark
        ):
            out.append(_escape_char(char))
            found = True
        else:
            out.append(char)
    return "".join(out), found


NO_TERMINAL = "approve-reqs needs a terminal: run it yourself in a terminal window"


class _Terminal:
    """The controlling terminal, opened for the operator's confirmation."""

    def __init__(self, reader: TextIO, writer: TextIO) -> None:
        self._reader = reader
        self._writer = writer

    def write(self, text: str) -> None:
        self._writer.write(text)
        self._writer.flush()

    def readline(self) -> str:
        return self._reader.readline()

    def close(self) -> None:
        self._reader.close()
        self._writer.close()


def _open_terminal() -> _Terminal:
    """Open the controlling terminal, or raise :class:`OSError` when there is none.

    ``/dev/tty`` on POSIX, the console (``CONIN$``, ``CONOUT$``) on
    Windows. This is the terminal of the person who ran the command,
    whatever stdin and stdout are connected to; a process without one
    (a CI job, a model's shell tool as it ordinarily runs, a command
    typed with ``!`` in a Claude Code session) cannot open it. A process that runs under a pseudo-terminal (``script``,
    ``expect``) has one, so this separates a terminal from a pipe, not
    the operator from a model.
    """
    if sys.platform == "win32":
        names = ("CONIN$", "CONOUT$")
    else:
        names = ("/dev/tty", "/dev/tty")
    reader = open(names[0], encoding="utf-8", errors="replace")  # noqa: SIM115
    try:
        writer = open(names[1], "w", encoding="utf-8", errors="replace")  # noqa: SIM115
    except OSError:
        reader.close()
        raise
    return _Terminal(reader, writer)


def _show_req(write: Callable[[str], object], path: Path, text: str, current: str) -> None:
    """Write the requirement file and its path as visible text, then its current hash."""
    shown, escaped = _visible_text(text)
    name, _ = _visible_text(str(path))
    write(f"==> {name}\n")
    if escaped:
        write(
            f"warning: {name} contains invisible or control characters, shown below "
            "as escapes such as \\r, \\x1b and \\u200b; the file holds the raw characters\n"
        )
    write(shown if shown.endswith("\n") else shown + "\n")
    write(f"current hash: {current}\n\n")


def _run_approve_reqs(args: argparse.Namespace) -> int:
    """Show each requirement in full on the terminal, then stamp what the operator confirmed.

    Every stamp is confirmed on the controlling terminal (see
    :func:`_open_terminal`), not on stdin: the file and its current hash
    are printed there and ``Approve <id>? [y/N]`` is read from there,
    for a bare PATH and PATH@HASH alike. A process with no terminal,
    which is where a model's shell tool ordinarily runs, gets every file
    refused; one that brings its own pseudo-terminal does not, so the
    confirmation blocks a model's ordinary route to a stamp without
    making a forged one impossible.
    PATH@HASH is refused without asking when the file no longer hashes
    to HASH. The hash printed is computed from the same read of the file
    as the text printed, and is the ``expected_hash`` passed to
    :func:`~kitt.tools.crew_reqs.approve_reqs`, so an edit landing
    between the showing and the stamp is refused rather than approved.
    Characters that do not show as themselves, in the file and in every
    path, id and message printed, are printed escaped (see
    :func:`_visible_text`), so what the operator reads is every
    character being stamped and a file name cannot hide what the
    terminal shows. ``--dry-run`` prints to stdout, stamps nothing, and
    needs no terminal.
    """
    import json

    from .tools import crew_reqs

    terminal: _Terminal | None = None
    if not args.dry_run:
        try:
            terminal = _open_terminal()
        except OSError:
            for arg in args.reqs:
                path, _ = _split_req_arg(arg)
                line = f"error: requirement {path} not approved: {NO_TERMINAL}"
                print(_visible_text(line)[0], file=sys.stderr)
            return 1

    results: list[tuple[str, bool]] = []
    try:
        for arg in args.reqs:
            path, given = _split_req_arg(arg)
            try:
                text = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError) as e:
                results.append((f"error: requirement {path}: cannot read: {e}", False))
                continue
            req = crew_reqs._parse_req(path, text)
            if isinstance(req, crew_reqs._ReqError):
                results.append((f"error: {req.message}", False))
                continue
            current = crew_reqs.requirement_hash(req.frontmatter_text, req.body)
            req_id, _ = _visible_text(str(req.frontmatter.get("id") or path.stem))
            expected = given or current
            mismatch = (
                f"error: requirement {path} does not match the given hash "
                f"(given {expected}, now {current}); not approved"
            )

            if terminal is None:
                _show_req(lambda line: print(line, end=""), path, text, current)
                if expected == current:
                    results.append((f"would approve {req_id} {current}", True))
                else:
                    results.append((mismatch, False))
                continue

            if expected != current:
                results.append((mismatch, False))
                continue
            _show_req(terminal.write, path, text, current)
            terminal.write(f"Approve {req_id}? [y/N] ")
            if terminal.readline().strip().lower() not in ("y", "yes"):
                results.append((f"error: {req_id} not approved; the file is unchanged", False))
                continue

            outcome = json.loads(
                crew_reqs.approve_reqs([{"path": str(path), "expected_hash": expected}])
            )
            if outcome["approved"]:
                stamped = outcome["approved"][0]
                results.append((f"approved {req_id} {stamped['hash']}", True))
            else:
                results.extend((f"error: {message}", False) for message in outcome["errors"])
    finally:
        if terminal is not None:
            terminal.close()

    for line, ok in results:
        print(_visible_text(line)[0], file=sys.stdout if ok else sys.stderr)
    return 0 if all(ok for _, ok in results) else 1


def serve() -> int:
    """Run the MCP server. Entry point of the bundled ``kitt-serve`` script.

    ``kitt`` with no subcommand does the same thing. The plugin bundle
    gets its own console script so the launch contract in the emitted
    ``.mcp.json`` names an action rather than relying on a bare
    ``kitt`` invocation resolving to the server.
    """
    from .server import run_server

    return run_server(None)


def main(argv: list[str] | None = None) -> int:
    """Dispatch one CLI invocation.

    ``argv`` defaults to ``sys.argv[1:]``; passing it explicitly is what
    lets the tests drive the real parser instead of a reimplementation
    of it.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    # CLI paths need user-facing logging; server configures its own
    if args.subcommand:
        _configure_logging()

    if args.subcommand == "list":
        from .manager import cmd_list

        return cmd_list(_resolve_workspace(args), is_global=args.is_global)

    if args.subcommand == "catalog":
        from .manager import cmd_catalog

        return cmd_catalog(args.catalog)

    if args.subcommand == "help":
        from .help import get_help

        print(get_help(args.topic, _resolve_workspace(args)))
        return 0

    if args.subcommand == "build-plugins":
        return _run_build_plugins(args)

    if args.subcommand == "learnings":
        return _run_learnings(args)

    if args.subcommand == "approve-reqs":
        return _run_approve_reqs(args)

    if args.subcommand == "provider-drift":
        from .provider_drift import run as run_provider_drift

        return run_provider_drift(args)

    # Run MCP server
    from .server import run_server

    return run_server(args.workspace)


if __name__ == "__main__":
    raise SystemExit(main())

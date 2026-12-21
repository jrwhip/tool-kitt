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
from pathlib import Path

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
            "Print each requirement file and its current hash, then stamp "
            "`approved: sha256:<hex>` into its frontmatter. Control "
            "characters other than newline and tab are printed as visible "
            "escapes, with a warning naming the file. PATH@HASH stamps only "
            "if the file still hashes to HASH, without asking. A bare PATH "
            "asks `Approve <id>? [y/N]` and stamps the printed text only on "
            "y or yes; when stdin is not a terminal a bare PATH is refused, "
            "and the file is approved by passing PATH@HASH with the hash "
            "printed. Exits non-zero if any file was not approved."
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
        help="Print and report without stamping any file",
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


# Bidirectional embeddings, overrides, and isolates: they reorder how the
# text around them displays, so the printed text could read differently
# from the bytes being stamped.
_BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))


def _escape_control(char: str) -> str:
    """``char`` as a visible escape: ``\\r``, ``\\x1b``, ``\\u202e``."""
    if char == "\r":
        return "\\r"
    code = ord(char)
    return f"\\x{code:02x}" if code <= 0xFF else f"\\u{code:04x}"


def _visible_text(text: str) -> tuple[str, bool]:
    """``text`` with every control character but newline and tab escaped.

    Covers the C0 and C1 controls, DEL, and the Unicode bidi controls. A
    ``\\r`` directly before a ``\\n`` is a CRLF line ending and is kept as
    written; a lone ``\\r`` is escaped. Returns the printable text and
    whether anything was escaped.
    """
    out: list[str] = []
    found = False
    for i, char in enumerate(text):
        code = ord(char)
        line_ending = char == "\r" and text[i + 1 : i + 2] == "\n"
        if (
            char not in "\n\t"
            and not line_ending
            and (code < 0x20 or 0x7F <= code <= 0x9F or char in _BIDI_CONTROLS)
        ):
            out.append(_escape_control(char))
            found = True
        else:
            out.append(char)
    return "".join(out), found


def _confirm(req_id: str) -> bool:
    """Ask the operator at the terminal whether to approve ``req_id``."""
    try:
        answer = input(f"Approve {req_id}? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def _run_approve_reqs(args: argparse.Namespace) -> int:
    """Show each requirement in full, then stamp the text that was shown.

    The hash printed is computed from the same read of the file as the
    text printed, and is the ``expected_hash`` passed to
    :func:`~kitt.tools.crew_reqs.approve_reqs`, so an edit landing
    between the showing and the stamp is refused rather than approved.
    Control characters are printed escaped, so what the operator reads
    is every character being stamped. A bare PATH stamps only after the
    operator answers yes at the terminal; with no terminal it is
    refused, because nobody is there to have read it.
    """
    import json

    from .tools import crew_reqs

    results: list[tuple[str, bool]] = []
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
        current = crew_reqs.requirement_hash(req.frontmatter, req.body)
        req_id, _ = _visible_text(str(req.frontmatter.get("id") or path.stem))

        shown, escaped = _visible_text(text)
        print(f"==> {path}")
        if escaped:
            print(
                f"warning: {path} contains control characters, shown below as escapes "
                "such as \\r and \\x1b; the file holds the raw characters"
            )
        print(shown, end="" if shown.endswith("\n") else "\n")
        print(f"current hash: {current}")
        print()

        expected = given or current
        if args.dry_run:
            if expected == current:
                results.append((f"would approve {req_id} {current}", True))
            else:
                results.append(
                    (
                        f"error: requirement {path} does not match the given hash "
                        f"(given {expected}, now {current}); not approved",
                        False,
                    )
                )
            continue

        if given is None:
            if not sys.stdin.isatty():
                results.append(
                    (
                        f"error: requirement {path}: a bare PATH is confirmed at a "
                        f"terminal, and stdin is not one; to approve the text "
                        f"printed above, pass {path}@{current}",
                        False,
                    )
                )
                continue
            if not _confirm(req_id):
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

    for line, ok in results:
        print(line, file=sys.stdout if ok else sys.stderr)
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

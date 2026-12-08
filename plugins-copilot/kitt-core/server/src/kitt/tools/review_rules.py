"""Write each repository's code-review rules from the stack packs.

Automated reviewers read review instructions from fixed places in a
repository, never from a plugin:

* Claude Code's code review (the local command, and the GitHub Code
  Review service) reads ``REVIEW.md`` at the repository root, from the
  default branch, plus ``CLAUDE.md``. ``@file`` includes resolve only on
  a protected branch, so kitt writes its rules inline. ``REVIEW.md`` and
  its includes must stay under 150,000 bytes, with at most 64 Markdown
  links to repository files.
* GitHub Copilot code review reads ``.github/instructions/**/*.instructions.md``,
  each scoped by an ``applyTo`` glob list in its frontmatter.

Each stack pack ships one rules file, ``catalog/<pack>/review-rules/<pack>.md``:
a checkable distillation of that pack's perfectionist reviewer, with
frontmatter naming the stack, a title, and the Copilot ``apply_to``
globs. :func:`write_review_rules` decides which packs apply to each
repository from ``detect_stack`` and lands:

* ``<repo>/REVIEW.md``: kitt owns only the block between
  :data:`BLOCK_BEGIN` and :data:`BLOCK_END`. Everything outside it is
  the user's and is preserved byte for byte. A missing file is created
  with a short user-owned header above the block.
* ``<repo>/.github/instructions/kitt-<pack>-review.instructions.md``:
  owned wholly by kitt, marked generated, rewritten on every sync. A file
  of that name for a pack that no longer applies is removed, but only
  when it still carries the generated marker.

A workspace root (a ``kitt.yml`` with a ``workspace`` block) is a
directory of member repositories, not a repository: the tool writes to
each member and never to the root. Stacks no pack covers (Java, Go,
React, ...) are reported, not guessed at.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from .._atomic_write import atomic_write_text
from ..product import CONFIG_FILENAME
from ._data_paths import resolve_data_path
from ._kitt_yml_kind import describe_members, load_kitt_yml
from .stack_detect import detect_stack

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

REVIEW_FILENAME = "REVIEW.md"
INSTRUCTIONS_DIR = Path(".github") / "instructions"
BLOCK_BEGIN = "<!-- kitt:review-rules:begin -->"
BLOCK_END = "<!-- kitt:review-rules:end -->"
GENERATED_MARKER = "kitt:review-rules:generated"

REVIEW_MAX_BYTES = 150_000
"""Claude Code review skips ``REVIEW.md`` plus includes at this size."""

REVIEW_MAX_LINKS = 64
"""Past this many repository links the whole root ``REVIEW.md`` is skipped."""

STACK_PACKS: tuple[str, ...] = ("angular", "python", "turbo-jam")
"""Packs that ship ``review-rules/<pack>.md``, in output order."""

REMINDER = (
    "REVIEW.md takes effect only once it is merged to the repository's "
    "default branch: Claude Code review reads it from there (or from a "
    "protected base branch), never from the pull request's own changes. "
    "Copilot reads .github/instructions/ from the branch it reviews."
)

_NEW_FILE_HEADER = (
    "# Review instructions\n"
    "\n"
    "Your own review rules go here, above or below the kitt block. kitt\n"
    "only rewrites the text between the kitt:review-rules markers.\n"
)

_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)")
_EXTERNAL_LINK = ("http://", "https://", "mailto:", "#")


@dataclass(frozen=True)
class RulesFile:
    """One pack's parsed ``review-rules/<pack>.md``."""

    pack: str
    title: str
    apply_to: str
    body: str


def instructions_filename(pack: str) -> str:
    """The Copilot instructions file name kitt owns for ``pack``."""
    return f"kitt-{pack}-review.instructions.md"


def load_rules(pack: str) -> RulesFile | None:
    """Read and parse a pack's rules file, or ``None`` when it is absent."""
    path = resolve_data_path(pack, "review-rules", f"{pack}.md")
    if path is None or not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    front: dict[str, Any] = {}
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            loaded = yaml.safe_load(text[4:end]) or {}
            if isinstance(loaded, dict):
                front = loaded
            body = text[end + 5 :]
    return RulesFile(
        pack=pack,
        title=str(front.get("title") or pack),
        apply_to=str(front.get("apply_to") or "**"),
        body=body.strip() + "\n",
    )


def packs_for_detection(detection: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Which stack packs apply to a ``detect_stack`` result, and what no pack covers.

    Returns ``(packs, uncovered)``: packs in :data:`STACK_PACKS` order,
    and a sorted list of labels (framework, else language) for detected
    targets that no pack covers.
    """
    packs: set[str] = set()
    uncovered: set[str] = set()
    for target in detection.get("targets") or []:
        if not isinstance(target, dict):
            continue
        framework = target.get("framework")
        language = target.get("language")
        if framework == "angular":
            packs.add("angular")
        elif framework == "turbo-jam":
            packs.add("turbo-jam")
        elif language == "python":
            packs.add("python")
        elif framework or language:
            label = str(framework or language)
            if language == "html" and not framework:
                label = "html (plain static site)"
            uncovered.add(label)
    return [p for p in STACK_PACKS if p in packs], sorted(uncovered)


def render_block(rules: list[RulesFile]) -> str:
    """The block of ``REVIEW.md``, markers included."""
    lines = [
        BLOCK_BEGIN,
        f"<!-- {GENERATED_MARKER}: written by kitt from its stack packs' review "
        "rules. Text between these markers is replaced on every sync; put your "
        "own rules outside them. -->",
        "",
    ]
    if rules:
        lines.append("# Stack review rules (kitt)")
        lines.append("")
        lines.append(
            "Apply each section below to the files it names. Each rule says "
            "whether a violation is Important or a Nit."
        )
        lines.append("")
        for rule in rules:
            lines.append(rule.body.rstrip("\n"))
            lines.append("")
    else:
        lines.append("<!-- No kitt stack pack applies to this repository. -->")
        lines.append("")
    lines.append(BLOCK_END)
    return "\n".join(lines) + "\n"


def render_instructions(rule: RulesFile) -> str:
    """A Copilot ``*.instructions.md`` file for one pack."""
    return (
        "---\n"
        f'applyTo: "{rule.apply_to}"\n'
        "---\n"
        f"<!-- {GENERATED_MARKER}: generated by kitt from the kitt-{rule.pack} "
        "pack's review rules. Do not edit: the next sync overwrites this file. "
        "Put your own rules in another .instructions.md file. -->\n"
        "\n"
        f"{rule.body}"
    )


class BlockError(ValueError):
    """An existing ``REVIEW.md`` has unbalanced or repeated kitt markers."""


def merge_review_md(existing: str | None, block: str) -> str:
    """Put ``block`` into ``existing`` REVIEW.md text, preserving the rest.

    A missing file gets the user-owned header and then the block. A file
    with no block gets it appended after one blank line. A file with one
    well-formed block gets that block replaced in place.
    """
    if existing is None:
        return f"{_NEW_FILE_HEADER}\n{block}"
    begins = existing.count(BLOCK_BEGIN)
    ends = existing.count(BLOCK_END)
    if begins == 0 and ends == 0:
        sep = "" if existing.endswith("\n\n") else ("\n" if existing.endswith("\n") else "\n\n")
        if not existing:
            sep = ""
        return f"{existing}{sep}{block}"
    if begins != 1 or ends != 1:
        raise BlockError(
            f"expected one {BLOCK_BEGIN} and one {BLOCK_END}, found "
            f"{begins} and {ends}; fix the markers by hand and re-run"
        )
    start = existing.index(BLOCK_BEGIN)
    end = existing.index(BLOCK_END)
    if end < start:
        raise BlockError(f"{BLOCK_END} appears before {BLOCK_BEGIN}")
    after = existing[end + len(BLOCK_END) :]
    if after.startswith("\n"):
        after = after[1:]
    return existing[:start] + block + after


def count_repo_links(text: str) -> int:
    """Markdown links that count toward the review link limit."""
    return sum(
        1
        for match in _LINK_RE.finditer(text)
        if not match.group(1).startswith(_EXTERNAL_LINK)
    )


def _is_git_root(path: Path) -> bool:
    return (path / ".git").exists()


def _plan_repo(
    repo: Path, extra_packs: list[str], dry_run: bool
) -> dict[str, Any]:
    """Plan (and unless ``dry_run``, apply) the writes for one repository."""
    report: dict[str, Any] = {"path": str(repo)}
    if not _is_git_root(repo):
        report["skipped"] = (
            "not a git repository root; REVIEW.md is read from the root of "
            "the repository that holds the code"
        )
        return report

    detection = json.loads(detect_stack(str(repo)))
    if "error" in detection:
        report["error"] = detection["error"]
        return report
    packs, uncovered = packs_for_detection(detection)
    packs = [p for p in STACK_PACKS if p in set(packs) | set(extra_packs)]
    rules: list[RulesFile] = []
    missing: list[str] = []
    for pack in packs:
        loaded = load_rules(pack)
        if loaded is None:
            missing.append(pack)
        else:
            rules.append(loaded)
    report["packs"] = [r.pack for r in rules]
    report["uncovered_stacks"] = uncovered
    if missing:
        report["missing_rules"] = missing

    files: list[dict[str, Any]] = []
    review_path = repo / REVIEW_FILENAME
    existing = (
        review_path.read_text(encoding="utf-8") if review_path.is_file() else None
    )
    has_block = existing is not None and BLOCK_BEGIN in existing
    if rules or has_block:
        try:
            merged = merge_review_md(existing, render_block(rules))
        except BlockError as e:
            report["error"] = f"{review_path}: {e}"
            return report
        size = len(merged.encode("utf-8"))
        links = count_repo_links(merged)
        if size >= REVIEW_MAX_BYTES:
            report["error"] = (
                f"{review_path} would be {size} bytes; code review skips "
                f"REVIEW.md at {REVIEW_MAX_BYTES} bytes. Shorten your own "
                "rules outside the kitt block, then re-run."
            )
            return report
        if links > REVIEW_MAX_LINKS:
            report["error"] = (
                f"{review_path} would hold {links} repository links; code "
                f"review skips the whole file past {REVIEW_MAX_LINKS}."
            )
            return report
        action = (
            "create"
            if existing is None
            else ("unchanged" if merged == existing else "update")
        )
        files.append(
            {"path": str(review_path), "action": action, "bytes": size, "content": merged}
        )

    instructions_dir = repo / INSTRUCTIONS_DIR
    wanted = {instructions_filename(r.pack) for r in rules}
    for rule in rules:
        path = instructions_dir / instructions_filename(rule.pack)
        content = render_instructions(rule)
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        action = (
            "create" if current is None else ("unchanged" if current == content else "update")
        )
        files.append(
            {
                "path": str(path),
                "action": action,
                "bytes": len(content.encode("utf-8")),
                "content": content,
            }
        )
    if instructions_dir.is_dir():
        for stale in sorted(instructions_dir.glob("kitt-*-review.instructions.md")):
            if stale.name in wanted:
                continue
            text = stale.read_text(encoding="utf-8", errors="replace")
            if GENERATED_MARKER in text:
                files.append({"path": str(stale), "action": "delete"})

    if not dry_run:
        for entry in files:
            path = Path(entry["path"])
            if entry["action"] in ("create", "update"):
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(path, entry["content"])
            elif entry["action"] == "delete":
                path.unlink()
    for entry in files:
        entry.pop("content", None)
    report["files"] = files
    if not files:
        report["skipped"] = "no kitt stack pack applies and REVIEW.md has no kitt block"
    return report


def write_review_rules(
    target_path: str, dry_run: bool = True, packs: str = ""
) -> str:
    """Write each repository's REVIEW.md block and Copilot review instructions.

    Given a single repository root or a workspace root (a ``kitt.yml``
    with a ``workspace`` block), detects each repository's stack and, for
    every kitt stack pack that applies (angular, python, turbo-jam),
    lands the pack's review rules in two places: a block kitt owns
    inside ``<repo>/REVIEW.md`` (read by Claude Code review; text
    outside the block is never touched) and
    ``<repo>/.github/instructions/kitt-<pack>-review.instructions.md``
    (read by Copilot code review; wholly generated). A workspace root is
    never written to; its members are. Stacks with no kitt pack are
    reported under ``uncovered_stacks``.

    Args:
        target_path: Absolute path of a repository root or a workspace root.
        dry_run: When ``True`` (default), report the plan and write
            nothing. Call again with ``False`` to write.
        packs: Optional comma-separated packs to apply in addition to the
            detected ones (``angular,python``), for a stack detection misses.

    Returns:
        JSON: ``mode`` (``single`` or ``workspace``), ``dry_run``, ``root``
        (workspace mode: why the root is not written), ``repos`` (per
        repository: ``packs``, ``uncovered_stacks``, ``files`` with
        ``action`` create/update/unchanged/delete, or ``skipped``/``error``),
        ``uncovered_stacks`` across all repositories, and ``reminder``.
        Or ``{"error": ...}`` on a bad target or pack name.
    """
    if not target_path or not str(target_path).strip():
        return json.dumps({"error": "target_path is required."})
    target = Path(target_path).expanduser()
    if not target.is_absolute():
        return json.dumps({"error": f"target_path {target_path!r} is not absolute."})
    target = target.resolve()
    if not target.is_dir():
        return json.dumps({"error": f"target directory does not exist: {target}"})
    extra = [p.strip() for p in packs.split(",") if p.strip()]
    unknown = [p for p in extra if p not in STACK_PACKS]
    if unknown:
        return json.dumps(
            {
                "error": f"unknown pack(s) {unknown}; packs with review rules: "
                f"{list(STACK_PACKS)}"
            }
        )

    result: dict[str, Any] = {"target": str(target), "dry_run": dry_run}
    info = load_kitt_yml(target / CONFIG_FILENAME)
    repos: list[dict[str, Any]] = []
    if info is not None and info.workspace is not None:
        result["mode"] = "workspace"
        result["root"] = {
            "path": str(target),
            "written": False,
            "reason": (
                "workspace root: review rules live in each member repository"
                if _is_git_root(target)
                else "workspace root is not a git repository; review rules "
                "live in each member repository"
            ),
        }
        for member in describe_members(target, info.workspace):
            if not member.exists:
                repos.append(
                    {"path": str(member.abs_path), "slug": member.slug,
                     "skipped": "declared member is missing on disk"}
                )
                continue
            entry = _plan_repo(member.abs_path, extra, dry_run)
            entry["slug"] = member.slug
            repos.append(entry)
    else:
        result["mode"] = "single"
        repos.append(_plan_repo(target, extra, dry_run))

    result["repos"] = repos
    result["uncovered_stacks"] = sorted(
        {label for repo in repos for label in repo.get("uncovered_stacks", [])}
    )
    result["reminder"] = REMINDER
    return json.dumps(result, indent=2)


def register(mcp: FastMCP) -> None:
    """Register the review-rules writer with the KITT MCP server."""
    mcp.tool()(write_review_rules)

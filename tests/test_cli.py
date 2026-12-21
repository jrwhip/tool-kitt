"""Tests for the ``kitt`` command line surface.

The parser moved from one flat positional to real subparsers when
``build-plugins`` and ``learnings`` landed, so the first class here pins
the invocations that already existed: a regression in argument order or
in a dispatch branch would otherwise only show up when a hook or an
operator hit it.

The ``learnings`` tests exercise the real coroutines, not a mock. The
whole point of the subcommand is that a Bash-capable agent gets the
same validation the MCP tool applies; a test against a stub would prove
nothing about that.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from kitt import cli

VALID_ENTRY = """## LRN-2026-08-21-a: Prefer explicit workspace paths

**Context**: Shell callers have no MCP roots to infer from.

**Lesson**: Pass the workspace explicitly.
"""


class TestParserShape:
    def test_no_subcommand_means_run_the_server(self, monkeypatch: pytest.MonkeyPatch):
        called: list[str | None] = []
        monkeypatch.setattr(
            "kitt.server.run_server", lambda ws: called.append(ws) or 0
        )
        assert cli.main([]) == 0
        assert called == [None]

    def test_workspace_option_is_accepted_before_the_subcommand(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ):
        seen: list[Path] = []
        monkeypatch.setattr(
            "kitt.manager.cmd_list", lambda ws, is_global=False: seen.append(ws) or 0
        )
        assert cli.main(["--workspace", str(tmp_path), "list"]) == 0
        assert seen == [tmp_path.resolve()]

    def test_workspace_option_is_accepted_after_the_subcommand(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ):
        """The old flat parser allowed either order; keep it that way."""
        seen: list[Path] = []
        monkeypatch.setattr(
            "kitt.manager.cmd_list", lambda ws, is_global=False: seen.append(ws) or 0
        )
        assert cli.main(["list", "--workspace", str(tmp_path)]) == 0
        assert seen == [tmp_path.resolve()]

    def test_global_flag_reaches_the_list_command(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        seen: list[bool] = []
        monkeypatch.setattr(
            "kitt.manager.cmd_list",
            lambda ws, is_global=False: seen.append(is_global) or 0,
        )
        assert cli.main(["list", "--global"]) == 0
        assert seen == [True]

    def test_catalog_option_reaches_the_catalog_command(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        seen: list[str | None] = []
        monkeypatch.setattr(
            "kitt.manager.cmd_catalog", lambda path: seen.append(path) or 0
        )
        assert cli.main(["catalog", "--catalog", "/tmp/cat"]) == 0
        assert seen == ["/tmp/cat"]

    def test_retired_skill_usage_subcommand_is_gone(self):
        """Skill telemetry moved to Claude Code's built-in /skill-doctor."""
        with pytest.raises(SystemExit):
            cli.main(["skill-usage", "report"])

    def test_help_topic_is_optional(self, monkeypatch: pytest.MonkeyPatch):
        seen: list[str | None] = []
        monkeypatch.setattr(
            "kitt.help.get_help", lambda topic, ws: seen.append(topic) or ""
        )
        assert cli.main(["help"]) == 0
        assert cli.main(["help", "packs"]) == 0
        assert seen == [None, "packs"]

    def test_version_flag_exits_cleanly(self, capsys: pytest.CaptureFixture[str]):
        with pytest.raises(SystemExit) as excinfo:
            cli.main(["--version"])
        assert excinfo.value.code == 0
        assert "kitt" in capsys.readouterr().out

    def test_serve_entry_point_runs_the_server(self, monkeypatch: pytest.MonkeyPatch):
        """`kitt-serve` is what the generated .mcp.json shim executes."""
        called: list[str | None] = []
        monkeypatch.setattr(
            "kitt.server.run_server", lambda ws: called.append(ws) or 0
        )
        assert cli.serve() == 0
        assert called == [None]


class TestBuildPluginsSubcommand:
    def test_out_is_required(self):
        with pytest.raises(SystemExit) as excinfo:
            cli.main(["build-plugins"])
        assert excinfo.value.code == 2

    def test_generates_the_marketplace(self, tmp_path: Path):
        out = tmp_path / "kitt-plugins"
        assert cli.main(["build-plugins", "--out", str(out)]) == 0
        assert (out / ".claude-plugin" / "marketplace.json").is_file()
        assert (out / "kitt-core" / ".claude-plugin" / "plugin.json").is_file()

    def test_hosts_the_manifest_at_the_marketplace_root(self, tmp_path: Path):
        root = tmp_path / "repo"
        out = root / "plugins"
        assert cli.main(
            ["build-plugins", "--out", str(out), "--marketplace-root", str(root)]
        ) == 0
        assert (root / ".claude-plugin" / "marketplace.json").is_file()
        assert not (out / ".claude-plugin").exists()
        assert (out / "kitt-core" / ".claude-plugin" / "plugin.json").is_file()

    def test_emits_the_copilot_tree_beside_out_by_default(self, tmp_path: Path):
        root = tmp_path / "repo"
        out = root / "plugins"
        assert cli.main(
            ["build-plugins", "--out", str(out), "--marketplace-root", str(root)]
        ) == 0
        copilot = root / "plugins-copilot"
        assert (copilot / "kitt-core" / ".github" / "plugin" / "plugin.json").is_file()
        assert (root / ".github" / "plugin" / "marketplace.json").is_file()

    def test_copilot_out_and_no_copilot(self, tmp_path: Path):
        out = tmp_path / "a"
        chosen = tmp_path / "chosen"
        assert cli.main(
            ["build-plugins", "--out", str(out), "--copilot-out", str(chosen)]
        ) == 0
        assert (chosen / "kitt-core" / ".mcp.json").is_file()
        assert not (tmp_path / "a-copilot").exists()

        only = tmp_path / "b"
        assert cli.main(["build-plugins", "--out", str(only), "--no-copilot"]) == 0
        assert not (tmp_path / "b-copilot").exists()

    def test_rejects_an_out_dir_outside_the_marketplace_root(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        assert cli.main(
            [
                "build-plugins",
                "--out", str(tmp_path / "elsewhere"),
                "--marketplace-root", str(tmp_path / "repo"),
            ]
        ) == 1
        assert "must sit inside" in capsys.readouterr().err

    def test_reports_the_failure_and_exits_nonzero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        out = tmp_path / "not-ours"
        out.mkdir()
        (out / "precious.txt").write_text("keep me", encoding="utf-8")

        assert cli.main(["build-plugins", "--out", str(out)]) == 1

        err = capsys.readouterr().err
        assert "Refusing to write" in err
        assert (out / "precious.txt").is_file()


class TestLearningsAppend:
    def test_appends_to_the_workspace_file(
        self, workspace: Path, capsys: pytest.CaptureFixture[str]
    ):
        (workspace / "kitt.yml").write_text("version: 1\n", encoding="utf-8")

        code = cli.main(
            [
                "learnings", "append",
                "--workspace", str(workspace),
                "--entry", VALID_ENTRY,
            ]
        )

        assert code == 0
        learnings = (workspace / "LEARNINGS.md").read_text(encoding="utf-8")
        assert "LRN-2026-08-21-a" in learnings
        assert "Appended entry to" in capsys.readouterr().out

    def test_records_the_origin_slug(self, workspace: Path):
        (workspace / "kitt.yml").write_text("version: 1\n", encoding="utf-8")

        code = cli.main(
            [
                "learnings", "append",
                "--workspace", str(workspace),
                "--entry", VALID_ENTRY,
                "--origin", "crew-auditor",
            ]
        )

        assert code == 0
        text = (workspace / "LEARNINGS.md").read_text(encoding="utf-8")
        assert "origin: crew-auditor" in text

    def test_rejects_an_entry_without_a_valid_header(
        self, workspace: Path, capsys: pytest.CaptureFixture[str]
    ):
        """Same validation as the MCP tool: this IS the MCP tool."""
        (workspace / "kitt.yml").write_text("version: 1\n", encoding="utf-8")

        code = cli.main(
            [
                "learnings", "append",
                "--workspace", str(workspace),
                "--entry", "## Just a heading\n\nno LRN id\n",
            ]
        )

        assert code == 1
        assert "must start with" in capsys.readouterr().err
        assert not (workspace / "LEARNINGS.md").exists()

    def test_rejects_an_entry_that_leaks_identifying_content(
        self, workspace: Path, capsys: pytest.CaptureFixture[str]
    ):
        (workspace / "kitt.yml").write_text("version: 1\n", encoding="utf-8")

        code = cli.main(
            [
                "learnings", "append",
                "--workspace", str(workspace),
                "--entry",
                "## LRN-2026-08-21-b: Leaky\n\nMail someone@example.com about it.\n",
            ]
        )

        assert code == 1
        assert "rejected" in capsys.readouterr().err

    def test_reads_the_entry_from_a_file(self, workspace: Path, tmp_path: Path):
        (workspace / "kitt.yml").write_text("version: 1\n", encoding="utf-8")
        entry_file = tmp_path / "entry.md"
        entry_file.write_text(VALID_ENTRY, encoding="utf-8")

        code = cli.main(
            [
                "learnings", "append",
                "--workspace", str(workspace),
                "--entry-file", str(entry_file),
            ]
        )

        assert code == 0
        assert "LRN-2026-08-21-a" in (workspace / "LEARNINGS.md").read_text("utf-8")

    def test_reads_the_entry_from_stdin(
        self, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """A heredoc is how a shell caller passes multi-line markdown."""
        (workspace / "kitt.yml").write_text("version: 1\n", encoding="utf-8")
        monkeypatch.setattr("sys.stdin", io.StringIO(VALID_ENTRY))

        code = cli.main(
            [
                "learnings", "append",
                "--workspace", str(workspace),
                "--entry-file", "-",
            ]
        )

        assert code == 0
        assert "LRN-2026-08-21-a" in (workspace / "LEARNINGS.md").read_text("utf-8")

    def test_an_entry_source_is_required(self, workspace: Path):
        with pytest.raises(SystemExit) as excinfo:
            cli.main(["learnings", "append", "--workspace", str(workspace)])
        assert excinfo.value.code == 2

    def test_entry_and_entry_file_are_mutually_exclusive(self, workspace: Path):
        with pytest.raises(SystemExit) as excinfo:
            cli.main(
                [
                    "learnings", "append",
                    "--workspace", str(workspace),
                    "--entry", VALID_ENTRY,
                    "--entry-file", "-",
                ]
            )
        assert excinfo.value.code == 2


class TestLearningsSearch:
    def test_searches_the_workspace_corpus(
        self, workspace: Path, capsys: pytest.CaptureFixture[str]
    ):
        (workspace / "kitt.yml").write_text("version: 1\n", encoding="utf-8")
        (workspace / "LEARNINGS.md").write_text(VALID_ENTRY, encoding="utf-8")

        code = cli.main(
            [
                "learnings", "search",
                "--workspace", str(workspace),
                "--req-id", "REQ-1",
                "--limit", "5",
            ]
        )

        assert code == 0
        assert capsys.readouterr().out.strip()

    def test_parses_comma_separated_stack_tags(
        self, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ):
        seen: dict[str, object] = {}

        async def _fake_search(**kwargs: object) -> str:
            seen.update(kwargs)
            return "ok"

        monkeypatch.setattr("kitt.learnings_cli.learnings_search", _fake_search)

        assert (
            cli.main(
                [
                    "learnings", "search",
                    "--workspace", str(workspace),
                    "--stack-tags", "angular, fastapi ,",
                ]
            )
            == 0
        )
        assert seen["stack_tags"] == ["angular", "fastapi"]

    def test_an_action_is_required(self, capsys: pytest.CaptureFixture[str]):
        assert cli.main(["learnings"]) == 2
        assert "append or search" in capsys.readouterr().err


REQ_TEXT = """---
id: REQ-CLI-1
title: Approve from the terminal
priority: 1
depends_on: []
status: pending
---

## Requirement
Do the thing.
"""


def _req_file(directory: Path) -> Path:
    path = directory / "REQ-CLI-1.md"
    path.write_text(REQ_TEXT, encoding="utf-8")
    return path


def _approval(path: Path) -> dict[str, str]:
    import json

    from kitt.tools.crew_reqs import check_req_approval

    return json.loads(check_req_approval(str(path)))


class _FakeTerminal:
    """A controlling terminal whose operator gives ``answers`` in turn.

    ``output`` is everything written to it; ``prompts`` the questions
    asked. With no answers left ``readline`` returns ``""``, as a real
    terminal does at end of input (Ctrl+D).
    """

    def __init__(self, answers: tuple[str, ...]) -> None:
        self.output = ""
        self.prompts: list[str] = []
        self.closed = False
        self._answers = list(answers)

    def write(self, text: str) -> None:
        self.output += text
        if text.startswith("Approve "):
            self.prompts.append(text)

    def readline(self) -> str:
        return self._answers.pop(0) + "\n" if self._answers else ""

    def close(self) -> None:
        self.closed = True


def _at_terminal(monkeypatch: pytest.MonkeyPatch, *answers: str) -> _FakeTerminal:
    """Run with a controlling terminal whose operator gives ``answers`` in turn."""
    terminal = _FakeTerminal(answers)
    monkeypatch.setattr(cli, "_open_terminal", lambda: terminal)
    return terminal


def _without_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as a model's shell tool does: the controlling terminal cannot be opened."""

    def refuse() -> cli._Terminal:
        raise OSError(6, "Device not configured", "/dev/tty")

    monkeypatch.setattr(cli, "_open_terminal", refuse)


class TestApproveReqs:
    @pytest.mark.parametrize("answer", ["y", "yes", "Y", " YES "])
    def test_bare_path_stamps_the_text_shown_on_the_terminal_on_yes(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        answer: str,
    ):
        path = _req_file(tmp_path)
        digest = _approval(path)["hash"]
        terminal = _at_terminal(monkeypatch, answer)

        assert cli.main(["approve-reqs", str(path)]) == 0

        shown = terminal.output
        assert terminal.prompts == ["Approve REQ-CLI-1? [y/N] "]
        assert REQ_TEXT in shown
        assert f"current hash: {digest}" in shown
        prompt = shown.index("Approve REQ-CLI-1?")
        assert shown.index(REQ_TEXT) < shown.index("current hash:") < prompt
        assert terminal.closed
        out = capsys.readouterr().out
        assert f"approved REQ-CLI-1 {digest}" in out
        assert REQ_TEXT not in out
        assert _approval(path)["state"] == "approved"

    @pytest.mark.parametrize(
        "answers", [("n",), ("",), ("sure",), ()], ids=["n", "empty", "other", "eof"]
    )
    def test_without_yes_on_the_terminal_the_file_is_unchanged(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        answers: tuple[str, ...],
    ):
        path = _req_file(tmp_path)
        _at_terminal(monkeypatch, *answers)

        assert cli.main(["approve-reqs", str(path)]) == 1

        captured = capsys.readouterr()
        assert "REQ-CLI-1 not approved" in captured.err
        assert "approved REQ-CLI-1" not in captured.out
        assert path.read_text(encoding="utf-8") == REQ_TEXT

    def test_matching_hash_still_asks_on_the_terminal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        path = _req_file(tmp_path)
        digest = _approval(path)["hash"]
        terminal = _at_terminal(monkeypatch, "y")

        assert cli.main(["approve-reqs", f"{path}@{digest}"]) == 0

        assert terminal.prompts == ["Approve REQ-CLI-1? [y/N] "]
        assert REQ_TEXT in terminal.output
        assert f"approved REQ-CLI-1 {digest}" in capsys.readouterr().out
        assert _approval(path)["state"] == "approved"

    def test_matching_hash_without_yes_is_not_stamped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        path = _req_file(tmp_path)
        digest = _approval(path)["hash"]
        _at_terminal(monkeypatch, "n")

        assert cli.main(["approve-reqs", f"{path}@{digest}"]) == 1

        assert "REQ-CLI-1 not approved" in capsys.readouterr().err
        assert path.read_text(encoding="utf-8") == REQ_TEXT

    def test_mismatched_hash_is_refused_before_asking(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        path = _req_file(tmp_path)
        terminal = _at_terminal(monkeypatch, "y")

        assert cli.main(["approve-reqs", f"{path}@sha256:{'0' * 64}"]) == 1

        captured = capsys.readouterr()
        assert terminal.prompts == []
        assert "does not match the given hash" in captured.err
        assert "approved REQ-CLI-1" not in captured.out
        assert path.read_text(encoding="utf-8") == REQ_TEXT

    @pytest.mark.parametrize("with_hash", [False, True], ids=["bare", "hash"])
    def test_without_a_terminal_every_file_is_refused(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        with_hash: bool,
    ):
        path = _req_file(tmp_path)
        other = tmp_path / "REQ-CLI-2.md"
        other.write_text(REQ_TEXT.replace("REQ-CLI-1", "REQ-CLI-2"), encoding="utf-8")
        args = [f"{p}@{_approval(p)['hash']}" if with_hash else str(p) for p in (path, other)]
        monkeypatch.setattr("sys.stdin", io.StringIO("y\ny\n"))
        _without_a_terminal(monkeypatch)

        assert cli.main(["approve-reqs", *args]) == 1

        captured = capsys.readouterr()
        refusal = "approve-reqs needs a terminal: run it yourself in a terminal window"
        assert captured.err.count(refusal) == 2
        assert str(path) in captured.err and str(other) in captured.err
        assert REQ_TEXT not in captured.out
        assert path.read_text(encoding="utf-8") == REQ_TEXT
        assert "approved:" not in other.read_text(encoding="utf-8")

    def test_one_failure_fails_the_run_but_stamps_the_rest(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        path = _req_file(tmp_path)
        _at_terminal(monkeypatch, "y")

        assert cli.main(["approve-reqs", str(path), str(tmp_path / "REQ-MISSING.md")]) == 1

        captured = capsys.readouterr()
        assert "approved REQ-CLI-1" in captured.out
        assert "REQ-MISSING.md" in captured.err
        assert _approval(path)["state"] == "approved"

    def test_dry_run_prints_to_stdout_writes_nothing_and_needs_no_terminal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        path = _req_file(tmp_path)
        digest = _approval(path)["hash"]
        _without_a_terminal(monkeypatch)

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert REQ_TEXT in out
        assert f"would approve REQ-CLI-1 {digest}" in out
        assert path.read_text(encoding="utf-8") == REQ_TEXT

    def test_dry_run_reports_a_mismatched_hash(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        path = _req_file(tmp_path)

        assert cli.main(["approve-reqs", "--dry-run", f"{path}@sha256:{'0' * 64}"]) == 1

        assert "does not match the given hash" in capsys.readouterr().err

    def test_control_characters_print_as_escapes_with_a_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        path = tmp_path / "REQ-CLI-1.md"
        hidden = "Do the thing.\x1b[8m and the hidden thing\x1b[0m\r\u202e\u2066\x85\x7f\tdone"
        path.write_bytes(REQ_TEXT.replace("Do the thing.", hidden).encode("utf-8"))

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert f"warning: {path} contains invisible or control characters" in out
        assert (
            "Do the thing.\\x1b[8m and the hidden thing\\x1b[0m\\r\\u202e\\u2066\\x85\\x7f\tdone"
            in out
        )
        for raw in ("\x1b", "\r", "\u202e", "\u2066", "\x85", "\x7f"):
            assert raw not in out

    def test_control_characters_in_a_file_name_print_as_escapes(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ):
        path = tmp_path / "REQ-CLI-1\x1b[8m.md"
        path.write_text(REQ_TEXT.replace("Do the thing.", "Do the thing.\x1b[0m"), "utf-8")
        shown = str(path).replace("\x1b", "\\x1b")

        assert cli.main(["approve-reqs", "--dry-run", f"{path}@sha256:{'0' * 64}"]) == 1
        dry = capsys.readouterr()
        assert f"==> {shown}\n" in dry.out
        assert f"warning: {shown} contains" in dry.out
        assert f"error: requirement {shown} does not match" in dry.err

        terminal = _at_terminal(monkeypatch, "y")
        assert cli.main(["approve-reqs", str(path)]) == 0
        assert f"==> {shown}\n" in terminal.output

        _without_a_terminal(monkeypatch)
        assert cli.main(["approve-reqs", str(path)]) == 1
        refused = capsys.readouterr()
        assert f"error: requirement {shown} not approved" in refused.err

        assert cli.main(["approve-reqs", "--dry-run", f"{tmp_path}/missing\x1b[8m.md"]) == 1
        missing = capsys.readouterr()
        assert "missing\\x1b[8m.md: cannot read" in missing.err

        for output in (dry.out, dry.err, terminal.output, refused.err, missing.err):
            assert "\x1b" not in output

    @pytest.mark.parametrize(
        ("raw", "escape"),
        [
            ("\U000e0049\U000e0047\U000e004e", "\\U000e0049\\U000e0047\\U000e004e"),
            ("\U000e0001", "\\U000e0001"),
            ("\u200b", "\\u200b"),
            ("\u200e", "\\u200e"),
            ("\u2028", "\\u2028"),
            ("\ufeff", "\\ufeff"),
            ("\ufe0f", "\\ufe0f"),
            ("\ufe00", "\\ufe00"),
            ("\U000e0100", "\\U000e0100"),
            ("\U000e01ef", "\\U000e01ef"),
            ("\u034f", "\\u034f"),
            ("\u115f", "\\u115f"),
            ("\u1160", "\\u1160"),
            ("\u3164", "\\u3164"),
            ("\uffa0", "\\uffa0"),
            ("\u2800", "\\u2800"),
        ],
        ids=[
            "tag-characters",
            "language-tag",
            "zero-width-space",
            "lrm",
            "line-separator",
            "bom",
            "variation-selector-16",
            "variation-selector-1",
            "variation-selector-supplement-first",
            "variation-selector-supplement-last",
            "combining-grapheme-joiner",
            "hangul-choseong-filler",
            "hangul-jungseong-filler",
            "hangul-filler",
            "halfwidth-hangul-filler",
            "braille-blank",
        ],
    )
    def test_invisible_characters_print_as_escapes_with_a_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], raw: str, escape: str
    ):
        path = tmp_path / "REQ-CLI-1.md"
        path.write_bytes(REQ_TEXT.replace("Do the thing.", f"Do the{raw} thing.").encode("utf-8"))

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert f"warning: {path} contains invisible or control characters" in out
        assert f"Do the{escape} thing." in out
        assert raw not in out

    @pytest.mark.parametrize(
        ("raw", "escape"),
        [
            ("Do the \u0301\u0301thing.", "Do the \\u0301\\u0301thing."),
            ("Do the\t\u0302 thing.", "Do the\t\\u0302 thing."),
            ("Do the thing.\n\u0300more", "Do the thing.\n\\u0300more"),
        ],
        ids=["after-a-space", "after-a-tab", "at-a-line-start"],
    )
    def test_a_nonspacing_mark_with_no_base_is_escaped(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], raw: str, escape: str
    ):
        path = tmp_path / "REQ-CLI-1.md"
        path.write_bytes(REQ_TEXT.replace("Do the thing.", raw).encode("utf-8"))

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert f"warning: {path} contains invisible or control characters" in out
        assert escape in out

    def test_a_nonspacing_mark_on_a_letter_prints_as_written(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        path = tmp_path / "REQ-CLI-1.md"
        text = REQ_TEXT.replace("Do the thing.", "Do the cafe\u0301 thing.")
        path.write_bytes(text.encode("utf-8"))

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert "warning:" not in out
        assert "cafe\u0301" in out

    def test_a_leading_byte_order_mark_prints_without_a_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        path = tmp_path / "REQ-CLI-1.md"
        path.write_bytes(("\ufeff" + REQ_TEXT).encode("utf-8"))

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert "warning:" not in out
        assert "would approve REQ-CLI-1" in out

    def test_crlf_line_endings_print_as_lines_without_a_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        path = tmp_path / "REQ-CLI-1.md"
        path.write_bytes(REQ_TEXT.replace("\n", "\r\n").encode("utf-8"))

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert "warning:" not in out
        assert "\\r" not in out
        assert "would approve REQ-CLI-1" in out

    def test_a_lone_carriage_return_is_escaped_with_a_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        path = tmp_path / "REQ-CLI-1.md"
        crlf = REQ_TEXT.replace("\n", "\r\n")
        path.write_bytes(crlf.replace("Do the thing.", "Do the\rthing.").encode("utf-8"))

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert f"warning: {path} contains invisible or control characters" in out
        assert "Do the\\rthing." in out
        # The CRLF line endings around it are not escaped.
        assert "\\r\n" not in out

    def test_plain_text_prints_verbatim_without_a_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        path = _req_file(tmp_path)

        assert cli.main(["approve-reqs", "--dry-run", str(path)]) == 0

        out = capsys.readouterr().out
        assert "warning:" not in out
        assert REQ_TEXT in out

    def test_relative_path_resolves_against_the_current_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        req_dir = tmp_path / "requirements"
        req_dir.mkdir()
        path = _req_file(req_dir)
        monkeypatch.chdir(tmp_path)
        terminal = _at_terminal(monkeypatch, "y")

        assert cli.main(["approve-reqs", "requirements/REQ-CLI-1.md"]) == 0

        assert str(path.resolve()) in terminal.output
        assert _approval(path)["state"] == "approved"

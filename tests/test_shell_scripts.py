"""The catalog's shell scripts ship unparsed, and nothing was parsing them.

Every ``*.sh`` under ``catalog/`` is deterministic infrastructure the crew
leans on at run time (see ``catalog/crew/scripts/README.md``), yet no test
so much as fed one through a parser. That gap was not academic either:
``autorun.sh`` carried an apostrophe inside a double-quoted ``${VAR:-...}``
word that bash reads as an opening quote, so the whole file failed
``bash -n`` -- and its resume pipeline reported the trailing ``tee``'s
exit status instead of the CLI's, leaving the Ctrl+C branch dead.

Three things are checked:

a. **Every catalog shell script parses.** ``bash -n`` over each ``*.sh``.
   The scripts target zsh, but they advertise portability ("test before
   running on other shells") and bash is the parser every CI box has.
b. **autorun.sh keeps its exit-status mechanism.** The pipeline's real
   exit status is surfaced via ``set -o pipefail`` (chosen over
   ``PIPESTATUS`` because zsh spells that array differently and pipefail
   is spelled identically in both shells). Losing that line silently
   reverts EXIT_CODE to the last ``tee``'s always-zero status.
c. **autorun.sh stops on the crew's stop record.** A fake
   ``CLI_RESUME_CMD`` prints a canned session and may write
   ``.kitt/crew-stop.json`` as the ``record_crew_stop`` tool does; the exit
   code is asserted. A recorded ``blocked`` exits 3, ``escalated`` 4,
   ``complete`` 5, and a record with no known state 4. A record that exists
   before autorun starts exits the same way without launching a session,
   and stays on disk; once ``clear_crew_stop`` has deleted it, the session
   runs. With no record the auditor's BLOCKED verdict in the output exits
   3, even in a session that was then rate limited, unless the project's
   ``kitt.yml`` sets ``crew.gates.blocker_triage`` to ``orchestrator``
   (bare, quoted, or in a flow mapping; the same key under another
   top-level key does not count): then the rate-limited session waits and
   resumes. Prose that mentions the escalation line does
   not exit 4. A relative ``WORK_DIR`` finds the record the session wrote.
   Run under every available shell the script claims.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from kitt.tools.crew_reqs import clear_crew_stop, record_crew_stop

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG_ROOT = REPO_ROOT / "catalog"

CATALOG_SHELL_SCRIPTS = sorted(CATALOG_ROOT.rglob("*.sh"))

AUTORUN = CATALOG_ROOT / "crew" / "scripts" / "autorun.sh"


def test_the_scan_is_not_vacuous():
    """The parametrized check below passes trivially on an empty list."""
    assert AUTORUN in CATALOG_SHELL_SCRIPTS, CATALOG_SHELL_SCRIPTS


@pytest.mark.parametrize(
    "script",
    CATALOG_SHELL_SCRIPTS,
    ids=lambda path: str(path.relative_to(REPO_ROOT)),
)
def test_every_catalog_shell_script_parses(script: Path):
    result = subprocess.run(
        ["bash", "-n", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"bash -n rejected {script.relative_to(REPO_ROOT)}:\n{result.stderr}"
    )


def test_autorun_surfaces_the_pipeline_exit_status():
    """``set -o pipefail`` is the load-bearing line behind EXIT_CODE.

    autorun.sh captures ``$?`` after a four-element pipeline whose last
    two elements are ``tee``. Without pipefail that is always 0, the
    ``-eq 130`` Ctrl+C branch is unreachable, and every manual interrupt
    is misreported as "reason unclear".
    """
    assert "set -o pipefail" in AUTORUN.read_text(encoding="utf-8")


BLOCKED_LINE = "## PR Readiness Verdict: BLOCKED"

AUTORUN_SHELLS = [shell for shell in ("bash", "zsh") if shutil.which(shell)]


def stop_record(state: str) -> str:
    """A stop record as ``record_crew_stop`` writes it."""
    return json.dumps(
        {
            "state": state,
            "req_id": "REQ-042",
            "reason": "acceptance criteria contradict the spec",
            "recorded_at": "2026-12-20T09:00:00+00:00",
        },
        indent=2,
    )


def run_autorun(
    tmp_path: Path,
    shell: str,
    session: str,
    *,
    record: str | None = None,
    stale_record: str | None = None,
    relative_work_dir: bool = False,
    work_dir_exists: bool = False,
    kitt_yml: str | None = None,
    later_session: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run autorun.sh against a fake CLI that prints ``session``.

    With ``record`` the fake CLI also writes it to ``.kitt/crew-stop.json``
    in its working directory, the session's launch directory. With
    ``stale_record`` that file exists before autorun starts, as if left by
    an earlier session. The fake CLI marks each session it runs in
    ``sessions.txt`` under ``tmp_path``. With ``relative_work_dir`` autorun
    starts in ``tmp_path`` with ``WORK_DIR=work``. With ``work_dir_exists``
    the test has already made ``tmp_path / "work"``. ``osascript`` and
    ``sleep`` are stubbed on PATH, so a stop never raises a real macOS
    notification and a rate-limit wait returns at once. With
    ``later_session`` the fake CLI prints that instead on every session
    after the first. With ``kitt_yml`` that text is the project's
    ``kitt.yml``.
    """
    work_dir = tmp_path / "work"
    work_dir.mkdir(exist_ok=work_dir_exists)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for stub in ("osascript", "sleep"):
        (fake_bin / stub).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (fake_bin / stub).chmod(0o755)
    session_file = tmp_path / "session.txt"
    session_file.write_bytes((session + "\n").encode("utf-8"))
    sessions = tmp_path / "sessions.txt"
    command = f"cat '{session_file}'"
    if later_session is not None:
        later_file = tmp_path / "later-session.txt"
        later_file.write_bytes((later_session + "\n").encode("utf-8"))
        command = f"if [ -e '{sessions}' ]; then cat '{later_file}'; else {command}; fi"
    if record is not None:
        record_file = tmp_path / "record.json"
        record_file.write_text(record, encoding="utf-8")
        command += f"; mkdir -p .kitt && cp '{record_file}' .kitt/crew-stop.json"
    command += f"; echo session >> '{sessions}'"
    if stale_record is not None:
        (work_dir / ".kitt").mkdir()
        (work_dir / ".kitt" / "crew-stop.json").write_text(stale_record, encoding="utf-8")
    if kitt_yml is not None:
        (work_dir / "kitt.yml").write_text(kitt_yml, encoding="utf-8")

    env = {
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "WORK_DIR": "work" if relative_work_dir else str(work_dir),
        "CLI_RESUME_CMD": command,
        "WAIT_TIME": "0",
    }
    return subprocess.run(
        [shell, str(AUTORUN)],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    ("state", "code"),
    [("blocked", 3), ("escalated", 4), ("complete", 5)],
)
def test_autorun_exits_on_the_recorded_crew_stop(tmp_path: Path, shell: str, state: str, code: int):
    result = run_autorun(tmp_path, shell, "working...", record=stop_record(state))
    assert result.returncode == code, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    "record",
    [stop_record("paused"), stop_record("BLOCKED"), "not json at all", ""],
    ids=["unknown-state", "uppercase-state", "garbage", "empty"],
)
def test_autorun_treats_an_unreadable_stop_record_as_an_escalation(
    tmp_path: Path, shell: str, record: str
):
    result = run_autorun(tmp_path, shell, "working...", record=record)
    assert result.returncode == 4, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    ("state", "code"),
    [("blocked", 3), ("escalated", 4), ("complete", 5)],
)
def test_autorun_exits_on_an_existing_stop_record_without_a_session(
    tmp_path: Path, shell: str, state: str, code: int
):
    result = run_autorun(tmp_path, shell, "working...", stale_record=stop_record(state))
    assert result.returncode == code, result.stdout + result.stderr
    assert not (tmp_path / "sessions.txt").exists()
    assert (tmp_path / "work" / ".kitt" / "crew-stop.json").exists()
    assert (
        f"crew is stopped: {state} REQ-042 acceptance criteria contradict the spec; "
        "resolve it in the session, then rerun"
    ) in result.stdout


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_runs_the_session_once_the_stop_record_is_cleared(tmp_path: Path, shell: str):
    """The session writes no record, so it falls through to "reason unclear"."""
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    record_crew_stop(str(work_dir), "escalated", "REQ-042", "spec contradicts the REQ")
    assert json.loads(clear_crew_stop(str(work_dir)))["cleared"] is True
    result = run_autorun(tmp_path, shell, "working...", work_dir_exists=True)
    assert result.returncode == 1, result.stdout + result.stderr
    assert (tmp_path / "sessions.txt").read_text(encoding="utf-8").count("session") == 1


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_leaves_the_stop_record_a_session_wrote(tmp_path: Path, shell: str):
    result = run_autorun(tmp_path, shell, "working...", record=stop_record("escalated"))
    assert result.returncode == 4, result.stdout + result.stderr
    assert (tmp_path / "work" / ".kitt" / "crew-stop.json").exists()


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_exits_3_on_a_blocked_verdict_without_a_stop_record(tmp_path: Path, shell: str):
    result = run_autorun(tmp_path, shell, f"working...\n{BLOCKED_LINE}\nfixing...")
    assert result.returncode == 3, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_does_not_stop_on_escalation_text_without_a_stop_record(tmp_path: Path, shell: str):
    session = "working...\n## Crew Escalation: REQ-042 — acceptance criteria contradict the spec"
    result = run_autorun(tmp_path, shell, session)
    assert result.returncode == 1, result.stdout + result.stderr


RATE_LIMITED_BLOCKED = f"working...\n{BLOCKED_LINE}\nrouting the blocker...\nYou've hit your limit"


def gates_yml(triage: str) -> str:
    return (
        f"kind: project\ncrew:\n  gates:\n    blocker_triage: {triage}   # who assigns blockers\n"
    )


def _yaml_reader_available() -> bool:
    """Whether autorun can read kitt.yml as YAML: python3 with PyYAML, or uv."""
    python3 = shutil.which("python3")
    if python3 and subprocess.run(
        [python3, "-c", "import yaml"], capture_output=True, check=False
    ).returncode == 0:
        return True
    return shutil.which("uv") is not None


needs_yaml = pytest.mark.skipif(
    not _yaml_reader_available(), reason="neither python3 with PyYAML nor uv is on PATH"
)


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    "kitt_yml",
    [
        None,
        gates_yml("operator"),
        pytest.param(
            "kind: project\nother:\n  gates:\n    blocker_triage: orchestrator\n",
            marks=needs_yaml,
            id="orchestrator-under-another-key",
        ),
    ],
    ids=["missing", "operator", None],
)
def test_autorun_blocked_verdict_stops_a_rate_limited_session(
    tmp_path: Path, shell: str, kitt_yml: str | None
):
    """A BLOCKED verdict in the tail exits 3 before the rate limit is read.

    Were it missed, the rate-limit branch would wait and resume.
    """
    result = run_autorun(tmp_path, shell, RATE_LIMITED_BLOCKED, kitt_yml=kitt_yml)
    assert result.returncode == 3, result.stdout + result.stderr
    assert (tmp_path / "sessions.txt").read_text(encoding="utf-8").count("session") == 1


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    "kitt_yml",
    [
        gates_yml("orchestrator"),
        pytest.param(gates_yml('"orchestrator"'), marks=needs_yaml, id="double-quoted"),
        pytest.param(gates_yml("'orchestrator'"), marks=needs_yaml, id="single-quoted"),
        pytest.param(
            "kind: project\ncrew: {gates: {blocker_triage: orchestrator}}\n",
            marks=needs_yaml,
            id="flow-mapping",
        ),
    ],
    ids=["plain", None, None, None],
)
def test_autorun_under_orchestrator_triage_waits_out_a_blocked_rate_limited_session(
    tmp_path: Path, shell: str, kitt_yml: str
):
    """The orchestrator routed the verdict back to the crew; the stop record decides.

    The second session ends with no record and no match, so "reason unclear".
    """
    result = run_autorun(
        tmp_path,
        shell,
        RATE_LIMITED_BLOCKED,
        kitt_yml=kitt_yml,
        later_session="working...",
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert (tmp_path / "sessions.txt").read_text(encoding="utf-8").count("session") == 2


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_reads_the_stop_record_under_a_relative_work_dir(tmp_path: Path, shell: str):
    result = run_autorun(
        tmp_path, shell, "working...", record=stop_record("complete"), relative_work_dir=True
    )
    assert result.returncode == 5, result.stdout + result.stderr


def run_default_autorun(
    tmp_path: Path, shell: str, first_session: str
) -> tuple[subprocess.CompletedProcess[str], list[str], list[str]]:
    """Run autorun.sh with its default command and patterns.

    A fake ``claude`` on PATH records its arguments and stdin, prints
    ``first_session`` the first time and "done" after that. The clock reads
    08:10. Returns the result, the recorded calls, and the recorded sleeps.
    """
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    calls = tmp_path / "calls.txt"
    sleeps = tmp_path / "sleeps.txt"
    session_file = tmp_path / "session.txt"
    session_file.write_text(first_session + "\n", encoding="utf-8")
    stubs = {
        "osascript": "exit 0",
        "sleep": f"echo \"$1\" >> '{sleeps}'",
        "date": 'case "$1" in +%H) echo 08;; +%M) echo 10;; *) exec /bin/date "$@";; esac',
        "claude": (
            f"[ -e '{calls}' ] && again=1\n"
            f"echo \"$* <$(cat)>\" >> '{calls}'\n"
            f"if [ -n \"${{again:-}}\" ]; then echo done; else cat '{session_file}'; fi"
        ),
    }
    for name, body in stubs.items():
        (fake_bin / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (fake_bin / name).chmod(0o755)
    result = subprocess.run(
        [shell, str(AUTORUN)],
        capture_output=True,
        text=True,
        env={
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "WORK_DIR": str(work_dir),
            "WAIT_TIME": "777",
        },
        cwd=tmp_path,
        timeout=30,
        check=False,
    )

    def lines(path: Path) -> list[str]:
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    return result, lines(calls), lines(sleeps)


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_default_command_resumes_claude_without_a_terminal(tmp_path: Path, shell: str):
    result, calls, _ = run_default_autorun(tmp_path, shell, "working...")
    assert result.returncode == 1, result.stdout + result.stderr
    assert calls == [
        "--continue --print --permission-mode auto --permission-prompts none <continue>"
    ]


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    ("message", "wait"),
    [
        ("You've hit your session limit · resets 11:45am", "13200"),
        ("You've hit your Opus limit · resets 9:08am", "3780"),
        ("You've hit your session limit · resets 9am", "3300"),
        ("You've hit your session limit · resets 12:30pm", "15900"),
        ("You've hit your weekly limit · resets Mon 12:00am", "21600"),
        ("You've hit your monthly spend limit · your session limit resets 11:45am", "13200"),
        ("You've hit your limit", "777"),
    ],
)
def test_autorun_waits_out_a_usage_limit(tmp_path: Path, shell: str, message: str, wait: str):
    """Claude Code's documented limit messages, read at 08:10, plus the 5-minute buffer."""
    result, calls, sleeps = run_default_autorun(tmp_path, shell, message)
    assert sleeps == [wait], result.stdout + result.stderr
    assert len(calls) == 2


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    "message",
    [
        "You've hit your monthly spend limit · raise it at https://claude.ai/settings/usage",
        "You've used 85% of your session limit · resets 11:45am",
    ],
)
def test_autorun_does_not_wait_when_no_reset_will_help(tmp_path: Path, shell: str, message: str):
    result, calls, sleeps = run_default_autorun(tmp_path, shell, message)
    assert result.returncode == 1, result.stdout + result.stderr
    assert sleeps == []
    assert len(calls) == 1

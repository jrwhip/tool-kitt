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
c. **autorun.sh stops on the crew's marker lines, and only on them.** A
   fake ``CLI_RESUME_CMD`` prints a canned session and the exit code is
   asserted: the backlog-complete line exits 5 whatever verdict came
   before it; a BLOCKED latest verdict exits 3 (ahead of the escalation
   line that follows it under operator triage) unless
   ``BLOCKED_STOPS=false``, and a BLOCKED verdict superseded by an
   UNBLOCKED re-audit does not; an escalation line exits 4. Each marker
   matches with or without its ``## `` heading marker and with a CRLF
   ending, prose that mentions a marker mid-sentence matches none of
   them, and the verdict is found anywhere in the session, however much
   report follows it. Run under every available shell the script claims.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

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


ESCALATION_LINE = "## Crew Escalation: REQ-042 — acceptance criteria contradict the spec"
BLOCKED_LINE = "## PR Readiness Verdict: BLOCKED"
UNBLOCKED_LINE = "## PR Readiness Verdict: UNBLOCKED"
COMPLETE_LINE = "## Crew Backlog Complete"

AUTORUN_SHELLS = [shell for shell in ("bash", "zsh") if shutil.which(shell)]


def run_autorun(
    tmp_path: Path, shell: str, session: str, **env_overrides: str
) -> subprocess.CompletedProcess[str]:
    """Run autorun.sh once against a fake CLI that prints ``session``.

    ``osascript`` is stubbed on PATH so a match never raises a real macOS
    notification during the test run.
    """
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    osascript = fake_bin / "osascript"
    osascript.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    osascript.chmod(0o755)
    session_file = tmp_path / "session.txt"
    session_file.write_bytes((session + "\n").encode("utf-8"))

    env = {
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "WORK_DIR": str(work_dir),
        "CLI_RESUME_CMD": f"cat '{session_file}'",
        **env_overrides,
    }
    return subprocess.run(
        [shell, str(AUTORUN)],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_exits_4_on_a_crew_escalation(tmp_path: Path, shell: str):
    result = run_autorun(tmp_path, shell, f"working...\n{ESCALATION_LINE}")
    assert result.returncode == 4, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    ("line", "code"),
    [(ESCALATION_LINE, 4), (BLOCKED_LINE, 3), (COMPLETE_LINE, 5)],
    ids=["escalation", "blocked", "complete"],
)
def test_autorun_matches_a_marker_without_the_heading_marker(
    tmp_path: Path, shell: str, line: str, code: int
):
    result = run_autorun(tmp_path, shell, line.removeprefix("## "))
    assert result.returncode == code, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    ("line", "code"),
    [(ESCALATION_LINE, 4), (BLOCKED_LINE, 3), (COMPLETE_LINE, 5)],
    ids=["escalation", "blocked", "complete"],
)
def test_autorun_matches_a_marker_with_a_crlf_ending(
    tmp_path: Path, shell: str, line: str, code: int
):
    result = run_autorun(tmp_path, shell, f"working...\r\n{line}\r")
    assert result.returncode == code, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
@pytest.mark.parametrize(
    "prose",
    [
        "The auditor ends with a PR Readiness Verdict: BLOCKED heading when a gate fails.",
        "If the spec contradicts the REQ I print Crew Escalation: and stop.",
        "Once every REQ is done I will print Crew Backlog Complete.",
        "  ## PR Readiness Verdict: BLOCKED is the heading the auditor writes.",
    ],
    ids=["verdict", "escalation", "complete", "verdict-in-a-sentence"],
)
def test_autorun_ignores_prose_that_mentions_a_marker(tmp_path: Path, shell: str, prose: str):
    """No marker line in the session: it falls through to "reason unclear"."""
    result = run_autorun(tmp_path, shell, f"working...\n{prose}\ndone.")
    assert result.returncode == 1, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_blocked_verdict_outranks_an_escalation_by_default(tmp_path: Path, shell: str):
    """Under operator triage the orchestrator escalates on BLOCKED; exit 3 says why."""
    result = run_autorun(tmp_path, shell, f"{BLOCKED_LINE}\n{ESCALATION_LINE}")
    assert result.returncode == 3, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_escalation_stops_a_routed_blocked_run(tmp_path: Path, shell: str):
    result = run_autorun(
        tmp_path, shell, f"{BLOCKED_LINE}\n{ESCALATION_LINE}", BLOCKED_STOPS="false"
    )
    assert result.returncode == 4, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_exits_3_on_a_blocked_verdict_by_default(tmp_path: Path, shell: str):
    result = run_autorun(tmp_path, shell, BLOCKED_LINE)
    assert result.returncode == 3, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_reads_only_the_latest_verdict(tmp_path: Path, shell: str):
    """A BLOCKED audit superseded by an UNBLOCKED re-audit is not a stop."""
    result = run_autorun(tmp_path, shell, f"{BLOCKED_LINE}\nfixing...\n{UNBLOCKED_LINE}")
    assert result.returncode != 3, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_prose_after_a_blocked_verdict_does_not_hide_it(tmp_path: Path, shell: str):
    prose = "Once fixed, the re-audit writes PR Readiness Verdict: UNBLOCKED."
    result = run_autorun(tmp_path, shell, f"{BLOCKED_LINE}\n{prose}")
    assert result.returncode == 3, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_finds_a_blocked_verdict_anywhere_in_the_session(tmp_path: Path, shell: str):
    """A long report and a rate-limit message after the verdict still exit 3.

    Were the verdict missed, the rate-limit branch would sleep for hours
    and the run would time out.
    """
    report = "\n".join(f"- finding {n}: details" for n in range(150))
    session = f"{BLOCKED_LINE}\n{report}\nYou've hit your limit · resets 3pm"
    result = run_autorun(tmp_path, shell, session)
    assert result.returncode == 3, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_skips_the_blocked_check_when_blocked_stops_is_false(tmp_path: Path, shell: str):
    """Under orchestrator triage a BLOCKED verdict is routed, not a stop.

    With nothing else in the output the session falls through to the
    "reason unclear" exit, which proves the BLOCKED branch did not fire.
    """
    result = run_autorun(tmp_path, shell, BLOCKED_LINE, BLOCKED_STOPS="false")
    assert result.returncode == 1, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_exits_5_when_the_backlog_is_complete(tmp_path: Path, shell: str):
    result = run_autorun(tmp_path, shell, f"REQ-007 merged\n{COMPLETE_LINE}")
    assert result.returncode == 5, result.stdout + result.stderr


@pytest.mark.parametrize("shell", AUTORUN_SHELLS)
def test_autorun_backlog_complete_outranks_an_earlier_blocked_verdict(tmp_path: Path, shell: str):
    result = run_autorun(tmp_path, shell, f"{BLOCKED_LINE}\nfixing...\n{COMPLETE_LINE}")
    assert result.returncode == 5, result.stdout + result.stderr

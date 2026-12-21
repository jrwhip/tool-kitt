"""Copilot CLI hook parity: harness adapters, handlers, and registration.

Every kitt hook runs on both Claude Code and GitHub Copilot CLI from one
handler that detects the payload shape. These tests drive the real
handlers as subprocesses with recorded payloads
(``tests/fixtures/hook_payloads/``, built from the documented schemas;
see docs/copilot-hooks.md) and pin:

* the adapter's harness detection and normalization for every shape,
* each handler's output in each harness's decision format,
* Claude Code behavior where it must not change,
* Copilot registration: ``.github/hooks/kitt-<hook>.json``, idempotent,
  never rewriting an operator's own hook files, and identical between
  the manifest-driven ``configure_hook.py`` and the stdlib-only bespoke
  configure scripts.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from kitt.hook_manifest import (
    find_hook_manifest,
    hook_config_path,
    register_hook,
    render_copilot_entry,
)
from kitt.roles import RoleRegistryError, select_harness_blocks

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOKS = REPO_ROOT / "catalog" / "_core" / "hooks"
SCRIPTS = REPO_ROOT / "catalog" / "_core" / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "hook_payloads"

needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="git-branch-guard.sh needs jq")


def fixture(name: str, **overrides: Any) -> dict[str, Any]:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    data.update(overrides)
    return data


def _load_adapter():
    spec = importlib.util.spec_from_file_location(
        "kitt_hook_harness_under_test", HOOKS / "kitt_hook_harness.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ADAPTER = _load_adapter()


def isolated_hooks(tmp_path: Path) -> Path:
    """Copy the hooks dir out of the repo, so a handler's own-plugin
    lookups (``../skills``, ``../data``) see only what a test puts there."""
    dest = tmp_path / "plugin" / "hooks"
    dest.mkdir(parents=True)
    for path in HOOKS.iterdir():
        if path.is_file():
            shutil.copy2(path, dest / path.name)
    return dest


def run_hook(
    handler: Path, payload: dict[str, Any] | str, *, env: dict[str, str], cwd: Path
) -> subprocess.CompletedProcess[str]:
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    interpreter = ["bash"] if handler.suffix == ".sh" else [sys.executable]
    return subprocess.run(
        [*interpreter, str(handler)],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        check=False,
    )


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "COPILOT_HOME": str(home / ".copilot"),
        "TOKEN_USAGE_SIDECAR": str(tmp_path / "sidecar.json"),
    }


# ---------------------------------------------------------------------------
# The adapter
# ---------------------------------------------------------------------------


class TestAdapter:
    @pytest.mark.parametrize(
        ("name", "harness"),
        [
            ("claude-pretooluse-bash.json", "claude"),
            ("claude-stop.json", "claude"),
            ("copilot-pretooluse-bash.json", "copilot"),
            ("copilot-posttooluse-bash.json", "copilot"),
            ("copilot-agentstop.json", "copilot"),
            # Copilot's VS Code-compatible payload IS the Claude schema.
            ("copilot-vscode-pretooluse-bash.json", "claude"),
        ],
    )
    def test_detects_the_payload_shape(self, name: str, harness: str):
        assert ADAPTER.detect_harness(fixture(name)) == harness

    def test_empty_payload_defaults_to_claude(self):
        assert ADAPTER.detect_harness({}) == "claude"

    def test_copilot_tool_args_json_string_is_parsed(self):
        p = ADAPTER.normalize(fixture("copilot-pretooluse-bash.json"))
        assert p.harness == "copilot"
        assert p.tool_name == "bash"
        assert p.tool_input["command"] == "git commit -m 'wip'"
        assert p.session_id.startswith("cop98765")

    def test_copilot_tool_args_object_is_tolerated(self):
        p = ADAPTER.normalize(fixture("copilot-pretooluse-bash.json", toolArgs={"command": "ls"}))
        assert p.tool_input == {"command": "ls"}

    @pytest.mark.parametrize("bad", ["not json", "[1, 2]", "", None, 7])
    def test_unparseable_tool_args_normalize_to_empty(self, bad):
        p = ADAPTER.normalize(fixture("copilot-pretooluse-bash.json", toolArgs=bad))
        assert p.tool_input == {}

    def test_copilot_post_tool_use_result_text(self):
        p = ADAPTER.normalize(fixture("copilot-posttooluse-bash.json"))
        assert p.tool_result_text == "README.md\nsrc\n"

    def test_copilot_agent_stop_transcript_path(self):
        p = ADAPTER.normalize(fixture("copilot-agentstop.json"))
        assert p.transcript_path == "/tmp/events.jsonl"

    def test_claude_payload_normalizes(self):
        p = ADAPTER.normalize(fixture("claude-pretooluse-bash.json"))
        assert p.harness == "claude"
        assert p.tool_name == "Bash"
        assert p.tool_input["command"] == "git commit -m 'wip'"
        assert p.transcript_path.endswith(".jsonl")

    def test_additional_context_shape_per_harness(self):
        assert ADAPTER.additional_context_output("copilot", "Stop", "x") == {
            "additionalContext": "x"
        }
        assert ADAPTER.additional_context_output("claude", "Stop", "x") == {
            "hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": "x"}
        }

    def test_copilot_event_text(self):
        assert ADAPTER.copilot_event_text(
            {"type": "user.message", "data": {"content": " hi "}}
        ) == ("user", "hi")
        assert ADAPTER.copilot_event_text({"type": "tool.execution_start"}) is None
        assert ADAPTER.copilot_event_text({"type": "user.message", "data": 3}) is None


# ---------------------------------------------------------------------------
# git-branch-guard.sh
# ---------------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    return path


def _checkout(repo: Path, branch: str) -> None:
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b", branch], check=True)


@needs_jq
class TestGitBranchGuard:
    GUARD = HOOKS / "git-branch-guard.sh"

    def test_claude_deny_on_disallowed_branch(self, repo: Path, env):
        out = run_hook(self.GUARD, fixture("claude-pretooluse-bash.json"), env=env, cwd=repo)
        assert out.returncode == 0
        assert json.loads(out.stdout) == {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    "git commit/push blocked: branch main does not match pattern feature/*"
                ),
            }
        }

    def test_claude_allow_on_feature_branch(self, repo: Path, env):
        _checkout(repo, "feature/x")
        out = run_hook(self.GUARD, fixture("claude-pretooluse-bash.json"), env=env, cwd=repo)
        decision = json.loads(out.stdout)["hookSpecificOutput"]
        assert decision["permissionDecision"] == "allow"

    def test_copilot_deny_is_top_level_with_a_reason(self, repo: Path, env):
        out = run_hook(self.GUARD, fixture("copilot-pretooluse-bash.json"), env=env, cwd=repo)
        assert out.returncode == 0
        assert json.loads(out.stdout) == {
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "git commit/push blocked: branch main does not match pattern feature/*"
            ),
        }

    def test_copilot_output_is_one_line(self, repo: Path, env):
        """Copilot parses the whole of stdout as one JSON object; the
        troubleshooting docs ask for single-line output."""
        out = run_hook(self.GUARD, fixture("copilot-pretooluse-bash.json"), env=env, cwd=repo)
        assert out.stdout.count("\n") == 1

    def test_copilot_allow_on_feature_branch(self, repo: Path, env):
        _checkout(repo, "feature/x")
        out = run_hook(self.GUARD, fixture("copilot-pretooluse-bash.json"), env=env, cwd=repo)
        assert json.loads(out.stdout)["permissionDecision"] == "allow"

    def test_copilot_pattern_override(self, repo: Path, env):
        _checkout(repo, "fix/y")
        out = run_hook(
            self.GUARD,
            fixture("copilot-pretooluse-bash.json"),
            env={**env, "BRANCH_GUARD_PATTERN": "feature/*|fix/*"},
            cwd=repo,
        )
        assert json.loads(out.stdout)["permissionDecision"] == "allow"

    def test_claude_pattern_alternatives(self, repo: Path, env):
        """The documented `feature/*|fix/*` form: each alternative matches."""
        _checkout(repo, "fix/y")
        out = run_hook(
            self.GUARD,
            fixture("claude-pretooluse-bash.json"),
            env={**env, "BRANCH_GUARD_PATTERN": "feature/*|fix/*"},
            cwd=repo,
        )
        decision = json.loads(out.stdout)["hookSpecificOutput"]
        assert decision["permissionDecision"] == "allow"

    def test_copilot_non_shell_tool_passes_silently(self, repo: Path, env):
        out = run_hook(self.GUARD, fixture("copilot-pretooluse-view.json"), env=env, cwd=repo)
        assert out.returncode == 0
        assert out.stdout == ""

    def test_copilot_non_git_command_passes_silently(self, repo: Path, env):
        payload = fixture("copilot-pretooluse-bash.json", toolArgs='{"command":"ls -la"}')
        out = run_hook(self.GUARD, payload, env=env, cwd=repo)
        assert (out.returncode, out.stdout) == (0, "")

    def test_copilot_unparseable_tool_args_pass_silently(self, repo: Path, env):
        payload = fixture("copilot-pretooluse-bash.json", toolArgs="not json")
        out = run_hook(self.GUARD, payload, env=env, cwd=repo)
        assert (out.returncode, out.stdout) == (0, "")

    def test_copilot_dash_c_targets_the_named_repo(self, repo: Path, tmp_path: Path, env):
        _checkout(repo, "feature/x")
        payload = fixture(
            "copilot-pretooluse-bash.json",
            toolArgs=json.dumps({"command": f"git -C {repo} push"}),
        )
        out = run_hook(self.GUARD, payload, env=env, cwd=tmp_path)
        assert json.loads(out.stdout)["permissionDecision"] == "allow"

    def test_copilot_vscode_payload_answers_in_claude_format(self, repo: Path, env):
        out = run_hook(
            self.GUARD, fixture("copilot-vscode-pretooluse-bash.json"), env=env, cwd=repo
        )
        decision = json.loads(out.stdout)["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny"


# ---------------------------------------------------------------------------
# prompt-log-hook.py
# ---------------------------------------------------------------------------


class TestPromptLog:
    HOOK = HOOKS / "prompt-log-hook.py"

    def test_copilot_agent_stop_logs_from_events_jsonl(self, tmp_path: Path, env):
        project = tmp_path / "project"
        project.mkdir()
        (project / "PROMPT_LOG.md").write_text("# Prompt Log\n", encoding="utf-8")
        events = tmp_path / "events.jsonl"
        shutil.copy(FIXTURES / "copilot-events.jsonl", events)
        payload = fixture("copilot-agentstop.json", cwd=str(project), transcriptPath=str(events))
        out = run_hook(self.HOOK, payload, env=env, cwd=project)
        assert out.returncode == 0, out.stderr
        assert out.stdout == ""
        log = (project / "PROMPT_LOG.md").read_text(encoding="utf-8")
        assert "| cop98765 | msg 5] Add a health endpoint to the API**" in log
        assert "> Added GET /health returning 200 with the build version." in log

    def test_copilot_without_opt_in_file_is_a_no_op(self, tmp_path: Path, env):
        project = tmp_path / "project"
        project.mkdir()
        events = tmp_path / "events.jsonl"
        shutil.copy(FIXTURES / "copilot-events.jsonl", events)
        payload = fixture("copilot-agentstop.json", cwd=str(project), transcriptPath=str(events))
        assert run_hook(self.HOOK, payload, env=env, cwd=project).returncode == 0
        assert not (project / "PROMPT_LOG.md").exists()

    def test_copilot_unrecognized_transcript_writes_nothing(self, tmp_path: Path, env):
        project = tmp_path / "project"
        project.mkdir()
        log = project / "PROMPT_LOG.md"
        log.write_text("# Prompt Log\n", encoding="utf-8")
        events = tmp_path / "events.jsonl"
        events.write_text('{"kind":"something-else"}\n', encoding="utf-8")
        payload = fixture("copilot-agentstop.json", cwd=str(project), transcriptPath=str(events))
        run_hook(self.HOOK, payload, env=env, cwd=project)
        assert log.read_text(encoding="utf-8") == "# Prompt Log\n"

    def test_claude_nested_message_transcript_is_logged(self, tmp_path: Path, env):
        """Real Claude Code transcripts nest role/content under "message"."""
        project = tmp_path / "project"
        project.mkdir()
        (project / "PROMPT_LOG.md").write_text("# Prompt Log\n", encoding="utf-8")
        transcript = tmp_path / "t.jsonl"
        lines = [
            {"type": "user", "message": {"role": "user", "content": "Fix the login bug"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Fixed the null check in login."}],
                },
            },
        ]
        transcript.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        payload = fixture("claude-stop.json", cwd=str(project), transcript_path=str(transcript))
        run_hook(self.HOOK, payload, env=env, cwd=project)
        log = (project / "PROMPT_LOG.md").read_text(encoding="utf-8")
        assert "| abc12345 | msg 1] Fix the login bug**" in log
        assert "> Fixed the null check in login." in log

    def test_claude_flat_transcript_still_logged(self, tmp_path: Path, env):
        project = tmp_path / "project"
        project.mkdir()
        (project / "PROMPT_LOG.md").write_text("", encoding="utf-8")
        transcript = tmp_path / "t.jsonl"
        transcript.write_text(
            json.dumps({"role": "user", "content": "Rename the module"})
            + "\n"
            + json.dumps({"role": "assistant", "content": "Renamed it to core."})
            + "\n",
            encoding="utf-8",
        )
        payload = fixture("claude-stop.json", cwd=str(project), transcript_path=str(transcript))
        run_hook(self.HOOK, payload, env=env, cwd=project)
        assert "Renamed it to core." in (project / "PROMPT_LOG.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# capture-skill-trigger-hook.py
# ---------------------------------------------------------------------------


class TestCaptureSkillTrigger:
    def _setup(self, tmp_path: Path, *, installed: bool) -> tuple[Path, Path]:
        hooks = isolated_hooks(tmp_path)
        project = tmp_path / "project"
        project.mkdir()
        if installed:
            (project / ".github" / "skills" / "kitt-capture-skill").mkdir(parents=True)
        return hooks / "capture-skill-trigger-hook.py", project

    def test_copilot_counts_post_tool_use_and_nudges_at_threshold(self, tmp_path: Path, env):
        hook, project = self._setup(tmp_path, installed=True)
        env = {**env, "CAPTURE_SKILL_HOOK_THRESHOLD": "3"}
        payload = fixture("copilot-posttooluse-bash.json", cwd=str(project))
        outputs = [run_hook(hook, payload, env=env, cwd=project) for _ in range(4)]
        assert [o.returncode for o in outputs] == [0, 0, 0, 0]
        assert [o.stdout for o in outputs[:2]] == ["", ""]
        nudge = json.loads(outputs[2].stdout)
        assert set(nudge) == {"additionalContext"}
        assert "3 tool calls" in nudge["additionalContext"]
        # The counter resets: the next call does not nudge again.
        assert outputs[3].stdout == ""
        state = json.loads(
            (project / ".github" / ".capture-skill-hook-state.json").read_text(encoding="utf-8")
        )
        assert state["cop98765-0000-0000-0000-000000000000"] == {"calls_since_nudge": 1}

    def test_copilot_state_never_lands_in_the_hooks_dir(self, tmp_path: Path, env):
        """Copilot loads every .github/hooks/*.json as hook configuration."""
        hook, project = self._setup(tmp_path, installed=True)
        run_hook(
            hook, fixture("copilot-posttooluse-bash.json", cwd=str(project)), env=env, cwd=project
        )
        assert not (project / ".github" / "hooks").exists()

    def test_copilot_is_silent_where_the_skill_is_not_installed(self, tmp_path: Path, env):
        hook, project = self._setup(tmp_path, installed=False)
        env = {**env, "CAPTURE_SKILL_HOOK_THRESHOLD": "1"}
        out = run_hook(
            hook, fixture("copilot-posttooluse-bash.json", cwd=str(project)), env=env, cwd=project
        )
        assert (out.returncode, out.stdout) == (0, "")

    def test_copilot_finds_the_skill_in_its_own_plugin(self, tmp_path: Path, env):
        hook, project = self._setup(tmp_path, installed=False)
        (hook.parent.parent / "skills" / "kitt-capture-skill").mkdir(parents=True)
        env = {**env, "CAPTURE_SKILL_HOOK_THRESHOLD": "1"}
        out = run_hook(
            hook, fixture("copilot-posttooluse-bash.json", cwd=str(project)), env=env, cwd=project
        )
        assert "additionalContext" in json.loads(out.stdout)

    def test_copilot_finds_the_skill_in_an_installed_plugin(self, tmp_path: Path, env):
        hook, project = self._setup(tmp_path, installed=False)
        installed = Path(env["COPILOT_HOME"]) / "installed-plugins" / "kitt-marketplace"
        (installed / "kitt-core" / "skills" / "kitt-capture-skill").mkdir(parents=True)
        env = {**env, "CAPTURE_SKILL_HOOK_THRESHOLD": "1"}
        out = run_hook(
            hook, fixture("copilot-posttooluse-bash.json", cwd=str(project)), env=env, cwd=project
        )
        assert "additionalContext" in json.loads(out.stdout)

    def test_claude_stop_output_is_unchanged(self, tmp_path: Path, env):
        hook, project = self._setup(tmp_path, installed=False)
        (project / ".claude" / "skills" / "kitt-capture-skill").mkdir(parents=True)
        transcript = tmp_path / "t.jsonl"
        tool_use = {
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "x", "name": "Read", "input": {}}],
            }
        }
        transcript.write_text(
            "\n".join(json.dumps(tool_use) for _ in range(8)) + "\n", encoding="utf-8"
        )
        payload = fixture("claude-stop.json", cwd=str(project), transcript_path=str(transcript))
        out = run_hook(hook, payload, env=env, cwd=project)
        doc = json.loads(out.stdout)
        assert list(doc) == ["hookSpecificOutput"]
        assert doc["hookSpecificOutput"]["hookEventName"] == "Stop"
        assert "8 tool calls" in doc["hookSpecificOutput"]["additionalContext"]


# ---------------------------------------------------------------------------
# token-usage-hook.py and its report
# ---------------------------------------------------------------------------


class TestTokenUsage:
    HOOK = HOOKS / "token-usage-hook.py"
    REPORT = HOOKS / "token-usage-report.py"

    def test_copilot_records_calls_and_result_size_only(self, tmp_path: Path, env):
        payload = fixture("copilot-posttooluse-bash.json", cwd=str(tmp_path))
        for _ in range(2):
            assert run_hook(self.HOOK, payload, env=env, cwd=tmp_path).returncode == 0
        sidecar = json.loads(Path(env["TOKEN_USAGE_SIDECAR"]).read_text(encoding="utf-8"))
        session = sidecar["sessions"]["cop98765-0000-0000-0000-000000000000"]
        assert session["harness"] == "copilot"
        assert session["totals"] is None, "unknown, never zero"
        chars = len("README.md\nsrc\n")
        assert session["tools"]["bash"] == {
            "calls": 2,
            "gen_output_tokens": 0,
            "result_chars": 2 * chars,
            "result_tokens_est": 2 * (chars // 4),
        }

    def test_copilot_payload_without_session_is_a_no_op(self, tmp_path: Path, env):
        payload = fixture("copilot-posttooluse-bash.json")
        del payload["sessionId"]
        run_hook(self.HOOK, payload, env=env, cwd=tmp_path)
        assert not Path(env["TOKEN_USAGE_SIDECAR"]).exists()

    def test_report_states_sessions_without_totals(self, tmp_path: Path, env):
        run_hook(self.HOOK, fixture("copilot-posttooluse-bash.json"), env=env, cwd=tmp_path)
        out = subprocess.run(
            [sys.executable, str(self.REPORT)], capture_output=True, text=True, env=env, check=True
        )
        assert "Sessions without token totals: 1" in out.stdout
        assert "bash" in out.stdout
        as_json = subprocess.run(
            [sys.executable, str(self.REPORT), "--json"],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        assert json.loads(as_json.stdout)["sessions_without_totals"] == 1

    def test_report_on_claude_only_data_has_no_copilot_line(self, tmp_path: Path, env):
        Path(env["TOKEN_USAGE_SIDECAR"]).write_text(
            json.dumps(
                {
                    "version": 1,
                    "sessions": {
                        "s": {
                            "totals": {"turns": 1, "output_tokens": 5},
                            "tools": {"Read": {"calls": 1, "gen_output_tokens": 5}},
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        out = subprocess.run(
            [sys.executable, str(self.REPORT), "--json"],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        assert "sessions_without_totals" not in json.loads(out.stdout)


# ---------------------------------------------------------------------------
# Registration: manifest-driven configure_hook.py
# ---------------------------------------------------------------------------


def _configure_hook(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "configure_hook.py"), *args],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        check=False,
    )


class TestConfigureHookCopilot:
    @pytest.mark.parametrize(
        ("hook", "event"),
        [
            ("capture-skill-trigger", "postToolUse"),
            ("token-usage", "postToolUse"),
            ("prompt-log", "agentStop"),
            ("git-branch-guard", "preToolUse"),
            ("approval-guard", "preToolUse"),
        ],
    )
    def test_writes_one_kitt_file_per_hook(self, tmp_path: Path, env, hook: str, event: str):
        project = tmp_path / "project"
        project.mkdir()
        out = _configure_hook(
            "--hook", hook, "--harness", "copilot", "--project-root", str(project), env=env
        )
        assert out.returncode == 0, out.stderr
        path = project / ".github" / "hooks" / f"kitt-{hook}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["version"] == 1
        [entry] = data["hooks"][event]
        assert entry["type"] == "command"
        handler = find_hook_manifest(HOOKS, hook).target("copilot").handler
        assert handler.name in entry["bash"]

    def test_cli_alias_and_idempotency(self, tmp_path: Path, env):
        project = tmp_path / "project"
        project.mkdir()
        args = ("--hook", "token-usage", "--cli", "copilot", "--project-root", str(project))
        assert _configure_hook(*args, env=env).returncode == 0
        path = project / ".github" / "hooks" / "kitt-token-usage.json"
        first = path.read_text(encoding="utf-8")
        again = _configure_hook(*args, env=env)
        assert "already current" in again.stdout
        assert path.read_text(encoding="utf-8") == first

    def test_user_scope_writes_under_copilot_home(self, tmp_path: Path, env):
        out = _configure_hook(
            "--hook", "capture-skill-trigger", "--harness", "copilot", "--scope", "user", env=env
        )
        assert out.returncode == 0, out.stderr
        path = Path(env["COPILOT_HOME"]) / "hooks" / "kitt-capture-skill-trigger.json"
        assert "postToolUse" in json.loads(path.read_text(encoding="utf-8"))["hooks"]

    def test_operator_hook_files_are_never_rewritten(self, tmp_path: Path):
        project = tmp_path / "project"
        hooks_dir = project / ".github" / "hooks"
        hooks_dir.mkdir(parents=True)
        mine = hooks_dir / "mine.json"
        mine_text = json.dumps(
            {"version": 1, "hooks": {"postToolUse": [{"type": "command", "bash": "echo mine"}]}}
        )
        mine.write_text(mine_text, encoding="utf-8")
        spec = find_hook_manifest(HOOKS, "token-usage")
        result, path = register_hook(spec, "copilot", project)
        assert result == "registered"
        assert path.name == "kitt-token-usage.json"
        assert mine.read_text(encoding="utf-8") == mine_text

    def test_existing_registration_elsewhere_is_reconciled_in_place(self, tmp_path: Path):
        """Upsert by identity spans the directory: a guard registered in an
        older hooks.json is updated there, never duplicated beside it."""
        project = tmp_path / "project"
        hooks_dir = project / ".github" / "hooks"
        hooks_dir.mkdir(parents=True)
        legacy = hooks_dir / "hooks.json"
        legacy.write_text(
            json.dumps(
                {
                    "version": 1,
                    "hooks": {
                        "preToolUse": [
                            {
                                "type": "command",
                                "bash": "bash /old/path/git-branch-guard.sh",
                                "powershell": "bogus",
                            },
                            {"type": "command", "bash": "echo other"},
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        spec = find_hook_manifest(HOOKS, "git-branch-guard")
        result, path = register_hook(spec, "copilot", project)
        assert (result, path) == ("updated", legacy)
        assert not (hooks_dir / "kitt-git-branch-guard.json").exists()
        entries = json.loads(legacy.read_text(encoding="utf-8"))["hooks"]["preToolUse"]
        assert entries[0] == render_copilot_entry(spec.target("copilot"))
        assert entries[1] == {"type": "command", "bash": "echo other"}

    def test_hook_config_path_scopes(self, tmp_path: Path, monkeypatch):
        monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "ch"))
        assert hook_config_path(tmp_path, "copilot", "x") == (
            tmp_path / ".github" / "hooks" / "kitt-x.json"
        )
        assert hook_config_path(tmp_path, "copilot", "x", "user") == (
            tmp_path / "ch" / "hooks" / "kitt-x.json"
        )
        assert hook_config_path(tmp_path, "claude") == tmp_path / ".claude" / "settings.json"


# ---------------------------------------------------------------------------
# Registration: the stdlib-only bespoke scripts
# ---------------------------------------------------------------------------


def _bespoke(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestBespokeConfigureCopilot:
    @pytest.mark.parametrize(
        ("script", "hook"),
        [
            ("configure_git_guard.py", "git-branch-guard"),
            ("configure_prompt_log.py", "prompt-log"),
        ],
    )
    def test_matches_the_manifest_driven_registration(self, tmp_path: Path, script: str, hook: str):
        """Two implementations, one output: the stdlib script and
        kitt.hook_manifest write byte-identical files."""
        bespoke = tmp_path / "bespoke"
        manifest = tmp_path / "manifest"
        bespoke.mkdir()
        manifest.mkdir()
        out = _bespoke(script, "--harness", "copilot", "--project-root", str(bespoke))
        assert out.returncode == 0, out.stderr
        register_hook(find_hook_manifest(HOOKS, hook), "copilot", manifest)
        name = f"kitt-{hook}.json"
        assert (bespoke / ".github" / "hooks" / name).read_bytes() == (
            manifest / ".github" / "hooks" / name
        ).read_bytes()

    def test_guard_registration_is_idempotent(self, tmp_path: Path):
        args = ("--harness", "copilot", "--project-root", str(tmp_path))
        _bespoke("configure_git_guard.py", *args)
        path = tmp_path / ".github" / "hooks" / "kitt-git-branch-guard.json"
        first = path.read_text(encoding="utf-8")
        again = _bespoke("configure_git_guard.py", *args)
        assert "already registered" in again.stdout
        assert path.read_text(encoding="utf-8") == first
        assert set(json.loads(first)["hooks"]["preToolUse"][0]) == {"type", "bash"}

    def test_guard_copilot_does_not_touch_claude_settings(self, tmp_path: Path):
        _bespoke("configure_git_guard.py", "--harness", "copilot", "--project-root", str(tmp_path))
        assert not (tmp_path / ".claude").exists()

    def test_prompt_log_seeds_a_copilot_header(self, tmp_path: Path):
        _bespoke("configure_prompt_log.py", "--harness", "copilot", "--project-root", str(tmp_path))
        header = (tmp_path / "PROMPT_LOG.md").read_text(encoding="utf-8")
        assert "agentStop" in header
        assert "events.jsonl" in header

    def test_prompt_log_keeps_an_existing_log(self, tmp_path: Path):
        (tmp_path / "PROMPT_LOG.md").write_text("mine\n", encoding="utf-8")
        _bespoke("configure_prompt_log.py", "--harness", "copilot", "--project-root", str(tmp_path))
        assert (tmp_path / "PROMPT_LOG.md").read_text(encoding="utf-8") == "mine\n"

    def test_invalid_json_is_refused_not_overwritten(self, tmp_path: Path):
        path = tmp_path / ".github" / "hooks" / "kitt-prompt-log.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        out = _bespoke(
            "configure_prompt_log.py", "--harness", "copilot", "--project-root", str(tmp_path)
        )
        assert out.returncode == 1
        assert "invalid JSON" in out.stdout
        assert path.read_text(encoding="utf-8") == "{not json"

    def test_dry_run_writes_nothing(self, tmp_path: Path):
        out = _bespoke(
            "configure_prompt_log.py",
            "--harness",
            "copilot",
            "--project-root",
            str(tmp_path),
            "--dry-run",
        )
        assert out.returncode == 0
        assert not (tmp_path / ".github").exists()
        assert not (tmp_path / "PROMPT_LOG.md").exists()

    def test_claude_default_is_unchanged(self, tmp_path: Path):
        _bespoke("configure_git_guard.py", "--project-root", str(tmp_path))
        settings = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
        assert settings["hooks"]["PreToolUse"][0]["matcher"] == "Bash"
        assert not (tmp_path / ".github").exists()


# ---------------------------------------------------------------------------
# Harness-conditional blocks in catalog markdown
# ---------------------------------------------------------------------------


class TestHarnessBlocks:
    TEXT = (
        "intro\n"
        "{{harness:claude}}\nclaude only\n{{/harness}}\n"
        "{{harness:copilot}}\ncopilot only\n{{/harness}}\n"
        "{{harness:claude,copilot}}\nboth\n{{/harness}}\n"
        "outro\n"
    )

    def test_claude_selection(self):
        assert select_harness_blocks(self.TEXT, "claude") == "intro\nclaude only\nboth\noutro\n"

    def test_copilot_selection(self):
        assert select_harness_blocks(self.TEXT, "copilot") == "intro\ncopilot only\nboth\noutro\n"

    def test_text_without_blocks_is_untouched(self):
        text = "{{FEEDBACK_DATA}} and {{role:handoff}}"
        assert select_harness_blocks(text, "copilot") == text

    def test_unknown_harness_is_an_error(self):
        with pytest.raises(RoleRegistryError, match="unknown harness"):
            select_harness_blocks("{{harness:gemini}}\nx\n{{/harness}}\n", "claude")

    def test_unclosed_block_is_an_error(self):
        with pytest.raises(RoleRegistryError, match="malformed harness block"):
            select_harness_blocks("{{harness:claude}}\nx\n", "claude")

    def test_every_configure_command_has_both_blocks(self):
        for path in sorted(
            (REPO_ROOT / "catalog" / "_core" / "commands").glob("kitt-configure-*.md")
        ):
            text = path.read_text(encoding="utf-8")
            assert "{{harness:claude}}" in text, path
            assert "{{harness:copilot}}" in text, path
            claude = select_harness_blocks(text, "claude")
            copilot = select_harness_blocks(text, "copilot")
            assert "--harness copilot" in copilot and "--harness copilot" not in claude, path
            assert "${CLAUDE_PLUGIN_ROOT}" in claude and "${CLAUDE_PLUGIN_ROOT}" not in copilot, (
                path
            )


# ---------------------------------------------------------------------------
# approval-guard-hook.py
# ---------------------------------------------------------------------------


STAMP = "approved: sha256:" + "ab" * 32
# A sed script that rewrites the stamp line.
SED_STAMP = f"'s/^approved: .*/{STAMP}/'"
REQ_TEXT = "---\nid: REQ-1\nstatus: pending\n---\n\n# Title\n\nBody.\n"


class TestApprovalGuard:
    HOOK = HOOKS / "approval-guard-hook.py"

    def _claude(self, tool: str, tool_input: dict[str, Any], cwd: Path) -> dict[str, Any]:
        return fixture(
            "claude-pretooluse-bash.json", cwd=str(cwd), tool_name=tool, tool_input=tool_input
        )

    def _copilot(self, tool: str, args: dict[str, Any], cwd: Path) -> dict[str, Any]:
        return fixture(
            "copilot-pretooluse-bash.json", cwd=str(cwd), toolName=tool, toolArgs=json.dumps(args)
        )

    def _decide(self, payload: dict[str, Any] | str, env, cwd: Path) -> str:
        """``deny`` or ``allow`` (no output), asserting the harness's format."""
        out = run_hook(self.HOOK, payload, env=env, cwd=cwd)
        assert out.returncode == 0, out.stderr
        if not out.stdout.strip():
            return "allow"
        decision = json.loads(out.stdout)
        if "hookSpecificOutput" in decision:
            decision = decision["hookSpecificOutput"]
            assert decision["hookEventName"] == "PreToolUse"
        assert decision["permissionDecision"] == "deny"
        assert "ask the operator to run the approve line" in decision["permissionDecisionReason"]
        return "deny"

    def _req(self, tmp_path: Path, stamp: str = "") -> Path:
        """``REQ-1.md`` in ``tmp_path``, with ``stamp`` on the line after ``status``."""
        req = tmp_path / "REQ-1.md"
        stamped = REQ_TEXT.replace("status: pending\n", f"status: pending\n{stamp}\n")
        req.write_text(stamped if stamp else REQ_TEXT)
        return req

    def test_claude_edit_adding_approved_is_denied(self, tmp_path: Path, env):
        req = self._req(tmp_path)
        payload = self._claude(
            "Edit",
            {
                "file_path": str(req),
                "old_string": "status: pending\n",
                "new_string": f"status: pending\n{STAMP}\n",
            },
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "deny"

    def test_edit_changing_only_the_hash_is_denied(self, tmp_path: Path, env):
        req = self._req(tmp_path, "approved: sha256:" + "a" * 64)
        payload = self._claude(
            "Edit",
            {"file_path": str(req), "old_string": "a" * 64, "new_string": "b" * 64},
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "deny"

    def test_edit_wrapping_the_stamp_onto_a_continuation_line_is_allowed(self, tmp_path: Path, env):
        req = self._req(tmp_path, STAMP)
        payload = self._claude(
            "Edit",
            {
                "file_path": str(req),
                "old_string": STAMP,
                "new_string": STAMP.replace(" sha256:", "\n  sha256:"),
            },
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "allow"

    @pytest.mark.parametrize(
        "line",
        ['  "approved": sha256:' + "ab" * 32, "'approved':   sha256:" + "cd" * 32 + "  # stamped"],
        ids=["double-quoted-indented", "single-quoted-commented"],
    )
    def test_quoted_and_indented_keys_are_denied(self, tmp_path: Path, env, line: str):
        self._req(tmp_path)
        payload = self._claude(
            "Edit",
            {
                "file_path": "REQ-1.md",
                "old_string": "id: REQ-1",
                "new_string": f"id: REQ-1\n{line}",
            },
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "deny"

    def test_a_key_that_only_starts_with_approved_is_not_a_stamp(self, tmp_path: Path, env):
        self._req(tmp_path)
        payload = self._claude(
            "Edit",
            {
                "file_path": "REQ-1.md",
                "old_string": "id: REQ-1",
                "new_string": "id: REQ-1\napproved:x: sha256:" + "ab" * 32,
            },
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "allow"

    def test_claude_edit_unrelated_is_allowed(self, tmp_path: Path, env):
        req = self._req(tmp_path, STAMP)
        payload = self._claude(
            "Edit",
            {"file_path": str(req), "old_string": "Body.", "new_string": "Body, revised."},
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "allow"

    def test_edit_keeping_the_stamp_is_allowed(self, tmp_path: Path, env):
        req = self._req(tmp_path, STAMP)
        payload = self._claude(
            "Edit",
            {
                "file_path": str(req),
                "old_string": f"status: pending\n{STAMP}",
                "new_string": f"status: done\n{STAMP}",
            },
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "allow"

    def test_edit_removing_the_stamp_is_allowed(self, tmp_path: Path, env):
        req = self._req(tmp_path, STAMP)
        payload = self._claude(
            "Edit",
            {"file_path": str(req), "old_string": f"{STAMP}\n", "new_string": ""},
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "allow"

    def test_edit_whose_text_is_not_in_the_file_falls_back_on_its_text(self, tmp_path: Path, env):
        req = self._req(tmp_path)
        stamp_edit = {"file_path": str(req), "old_string": "absent", "new_string": STAMP}
        plain_edit = {"file_path": str(req), "old_string": "absent", "new_string": "text"}
        assert self._decide(self._claude("Edit", stamp_edit, tmp_path), env, tmp_path) == "deny"
        assert self._decide(self._claude("Edit", plain_edit, tmp_path), env, tmp_path) == "allow"

    def test_multi_edit_adding_approved_is_denied(self, tmp_path: Path, env):
        req = self._req(tmp_path)
        payload = self._claude(
            "MultiEdit",
            {
                "file_path": str(req),
                "edits": [
                    {"old_string": "Body.", "new_string": "Body!"},
                    {"old_string": "id: REQ-1", "new_string": f"id: REQ-1\n{STAMP}"},
                ],
            },
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "deny"

    def test_non_markdown_file_is_allowed(self, tmp_path: Path, env):
        payload = self._claude(
            "Edit",
            {"file_path": str(tmp_path / "notes.txt"), "old_string": "", "new_string": STAMP},
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "allow"

    def test_write_with_a_new_approved_value_is_denied(self, tmp_path: Path, env):
        req = self._req(tmp_path, STAMP)
        other = "approved: sha256:" + "ee" * 32
        content = REQ_TEXT.replace("status: pending\n", f"status: pending\n{other}\n")
        payload = self._claude("Write", {"file_path": str(req), "content": content}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "deny"

    def test_write_of_a_new_file_with_approved_is_denied(self, tmp_path: Path, env):
        content = REQ_TEXT.replace("status: pending\n", f"status: pending\n{STAMP}\n")
        payload = self._claude("Write", {"file_path": "REQ-2.md", "content": content}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "deny"

    @pytest.mark.parametrize("keep", [True, False], ids=["unchanged", "removed"])
    def test_write_keeping_or_removing_the_stamp_is_allowed(self, tmp_path: Path, env, keep: bool):
        req = self._req(tmp_path, STAMP)
        stamped = req.read_text()
        content = stamped.replace("Body.", "Body, revised.") if keep else REQ_TEXT
        payload = self._claude("Write", {"file_path": str(req), "content": content}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "allow"

    @pytest.mark.parametrize(
        "command",
        [
            f"approve-reqs.sh requirements/REQ-1.md@sha256:{'ab' * 32}",
            '"$(ls -d ~/.claude/plugins/cache/*/kitt-core/*/scripts/approve-reqs.sh'
            ' | sort -V | tail -1)" requirements/REQ-1.md@sha256:' + "ab" * 32,
            "script -q /dev/null approve-reqs.sh requirements/REQ-1.md",
            "bash -c 'approve-reqs.sh requirements/REQ-1.md'",
            "cd requirements && FOO=1 nohup ./scripts/approve-reqs.sh REQ-1.md",
            "kitt  approve-reqs requirements/REQ-1.md",
            "uv run --project p kitt approve-reqs requirements/REQ-1.md",
            "uv run python -m kitt.cli approve_reqs x",
            'python3 -c "from kitt.tools.crew_reqs import approve_reqs; approve_reqs([])"',
            f"sed -i 's/^status: pending$/&\\n{STAMP}/' requirements/REQ-1.md",
            f"echo 'approved: sha256:{'ab' * 32}' >> requirements/REQ-1.md",
            f"python -c \"open('REQ-1.md','a').write('approved: sha256:{'ab' * 32}')\"",
            "uv run python - <<'PY'\nfrom kitt.tools.crew_reqs import approve_reqs\n"
            "approve_reqs([])\nPY",
            "uv run python - <<'PY'\nopen('requirements/REQ-1.md','a')"
            f".write('approved: sha256:{'ab' * 32}')\nPY",
            "bash <<-EOF\n\tkitt approve-reqs requirements/REQ-1.md\n\tEOF",
            "kitt -w /x approve-reqs requirements/REQ-1.md",
            "kitt --catalog c approve-reqs requirements/REQ-1.md",
            "kitt --workspace=/x approve-reqs requirements/REQ-1.md",
            "uvx --from kitt kitt approve-reqs requirements/REQ-1.md",
            "uv tool run --from kitt kitt approve-reqs requirements/REQ-1.md",
            f"sed --in-place=.bak {SED_STAMP} requirements/REQ-1.md",
            f"sed -i.bak {SED_STAMP} requirements/REQ-1.md",
            f"sed -i '' {SED_STAMP} requirements/REQ-1.md",
            f"perl -i.bak -pe {SED_STAMP} requirements/REQ-1.md",
            "script -qc 'approve-reqs.sh REQ-1.md' /dev/null",
            "script -ec 'approve-reqs.sh REQ-1.md' /dev/null",
            "script --command 'approve-reqs.sh REQ-1.md' /dev/null",
            "script --command='approve-reqs.sh REQ-1.md' /dev/null",
            f"awk '/^approved:/ {{$0 = \"{STAMP}\"}} 1' REQ-1.md > REQ-1.md.tmp"
            " && mv REQ-1.md.tmp REQ-1.md",
            f"sed {SED_STAMP} REQ-1.md > /tmp/r && mv /tmp/r REQ-1.md",
            f"sed {SED_STAMP} REQ-1.md > /tmp/r && cp -f /tmp/r REQ-1.md",
            f"sed {SED_STAMP} REQ-1.md > /tmp/r && install -m 644 /tmp/r REQ-1.md",
            f"sed {SED_STAMP} REQ-1.md > /tmp/r && ln -sf /tmp/r REQ-1.md",
            f"sed {SED_STAMP} REQ-1.md > /tmp/r && rsync -a /tmp/r REQ-1.md",
            f"sed {SED_STAMP} REQ-1.md | dd of=REQ-1.md",
            "kitt approve-reqs -- --dry-run /p/R.md",
            "source ./approve-reqs.sh REQ-1.md",
            ". ./approve-reqs.sh REQ-1.md",
            "nice ./approve-reqs.sh REQ-1.md",
            "nice -n 5 ./approve-reqs.sh REQ-1.md",
            "stdbuf -o L -eL ./approve-reqs.sh REQ-1.md",
            "caffeinate -i -t 60 ./approve-reqs.sh REQ-1.md",
            "time -p ./approve-reqs.sh REQ-1.md",
            "doas -u me ./approve-reqs.sh REQ-1.md",
            "s=$(find ~/.claude/plugins/cache -maxdepth 5 -path"
            " '*/kitt-core/*/scripts/approve-reqs.sh' 2>/dev/null"
            " | awk -F/ '{print $(NF-2) \"\\t\" $0}' | sort -V | tail -1 | cut -f2);"
            ' [ -n "$s" ] || { echo "kitt-core approve-reqs.sh not found"; false; }'
            ' && "$s" requirements/REQ-1.md@sha256:' + "ab" * 32,
            "approve-reqs.sh -- --dry-run REQ-1.md",
            'eval "approve-reqs.sh requirements/REQ-1.md"',
            "eval kitt approve-reqs requirements/REQ-1.md",
            "watch -n 5 ./approve-reqs.sh REQ-1.md",
            "watch -d -n 1 'kitt approve-reqs REQ-1.md'",
            "find requirements -name '*.md' -exec ./approve-reqs.sh {} \\;",
            "find requirements -name '*.md' -execdir kitt approve-reqs {} +",
            "find requirements -name '*.md' -ok sh -c 'approve-reqs.sh \"$1\"' sh {} ';'",
            "find requirements -okdir approve-reqs.sh {} +",
            f"cat > requirements/REQ-1.md <<EOF\n---\nid: REQ-1\n{STAMP}\n---\nEOF",
            f"printf 'id: REQ-1\\n{STAMP}\\n' > REQ-1.md",
            f"echo '{STAMP}' &>> REQ-1.md",
            f"echo '{STAMP}' >| REQ-1.md",
            f"echo '{STAMP}' 2>/dev/null >REQ-1.md",
            'sed -i "/^status:/a approved: sha256:abc" requirements/REQ-1.md',
            'sed -i "2i approved: sha256:abc" requirements/REQ-1.md',
            "perl -0pi -e 's/(status: \\w+\\n)/$1approved: sha256:abc\\n/' requirements/REQ-1.md",
        ],
        ids=[
            "script",
            "substituted-path",
            "pseudo-terminal",
            "bash-c",
            "after-cd",
            "kitt-whitespace",
            "uv-run-project",
            "python-m",
            "python-c",
            "sed-in-place",
            "redirect",
            "interpreter-write",
            "heredoc-approve",
            "heredoc-write",
            "heredoc-shell",
            "kitt-workspace",
            "kitt-catalog",
            "kitt-option-equals",
            "uvx-from",
            "uv-tool-run",
            "sed-in-place-suffix",
            "sed-i-suffix",
            "sed-i-empty-suffix",
            "perl-i-suffix",
            "script-qc",
            "script-ec",
            "script-command",
            "script-command-equals",
            "temp-name-then-mv",
            "tmp-then-mv",
            "tmp-then-cp",
            "tmp-then-install",
            "tmp-then-ln-f",
            "tmp-then-rsync",
            "dd-of",
            "kitt-dry-run-after-double-dash",
            "source",
            "dot",
            "nice",
            "nice-n",
            "stdbuf",
            "caffeinate",
            "time-p",
            "doas",
            "approve-line",
            "approve-reqs-dry-run-after-double-dash",
            "eval-string",
            "eval-words",
            "watch",
            "watch-string",
            "find-exec",
            "find-execdir",
            "find-ok-shell",
            "find-okdir",
            "heredoc-redirect",
            "printf-escape",
            "redirect-ampersand-append",
            "redirect-clobber",
            "redirect-after-descriptor",
            "sed-append-after-match",
            "sed-insert-at-line",
            "perl-slurp-in-place",
        ],
    )
    def test_claude_shell_commands_that_approve_are_denied(self, tmp_path: Path, env, command: str):
        payload = self._claude("Bash", {"command": command}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "deny"

    @pytest.mark.parametrize(
        "command",
        [
            "git status",
            "grep -rn approve_reqs src",
            "uv run pytest -k approve_reqs",
            "cat ~/.claude/plugins/cache/kitt/kitt-core/1.0/scripts/approve-reqs.sh",
            "ls ~/.claude/plugins/cache/kitt/kitt-core/1.0/scripts",
            'git commit -m "approve-reqs docs"',
            "find ~/.copilot/installed-plugins -type d -path '*kitt-core/scripts'",
            f"sed -i 's/aaa/bbb/' notes.txt # {'ab' * 32}",
            "uv run python - <<'PY'\nprint('approved requirements')\nPY",
            "cat <<'EOF'\nkitt approve-reqs requirements/REQ-1.md\nEOF",
            "kitt approve-reqs --help",
            "kitt approve-reqs --dry-run requirements/REQ-1.md",
            "bash -n scripts/approve-reqs.sh",
            "sh -n scripts/approve-reqs.sh",
            "kitt approve-reqs --dry-run -- requirements/REQ-1.md",
            "mv requirements/REQ-1.md requirements/REQ-2.md",
            f"cp requirements/REQ-1.md archive/ # {'ab' * 32}",
            f"ln -s requirements/REQ-1.md current.md # {'ab' * 32}",
            'git commit -m "bump image to sha256:abc" -m "rename a -> notes.md"',
            f"cat > docs/deploy.md <<EOF\nimage: app@sha256:{'cd' * 32}\nEOF",
            f"sed -i 's/{'ab' * 32}/{'cd' * 32}/' requirements/REQ-1.md",
            f"echo '{STAMP}' > notes.txt",
            "approve-reqs.sh --help",
            "./approve-reqs.sh --dry-run requirements/REQ-1.md",
            "watch -n 5 git status",
            "eval echo approve-reqs.sh",
            "find requirements -name '*.md' -exec grep -l approved {} +",
            "ls requirements 2>&1 > listing.txt",
            "sed -i 's/foo/bar/' README.md",
        ],
    )
    def test_claude_shell_commands_that_only_name_the_approve_command_are_allowed(
        self, tmp_path: Path, env, command: str
    ):
        payload = self._claude("Bash", {"command": command}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "allow"

    def test_copilot_shell_command_that_approves_is_denied_top_level(self, tmp_path: Path, env):
        payload = self._copilot("bash", {"command": "approve-reqs.sh REQ-1.md"}, tmp_path)
        out = run_hook(self.HOOK, payload, env=env, cwd=tmp_path)
        assert set(json.loads(out.stdout)) == {"permissionDecision", "permissionDecisionReason"}
        assert out.stdout.count("\n") == 1
        assert self._decide(payload, env, tmp_path) == "deny"

    @pytest.mark.parametrize(
        "command",
        [
            f"Set-Content -Path requirements/REQ-1.md -Value 'approved: sha256:{'ab' * 32}'",
            f"SET-CONTENT REQ-1.md 'approved: sha256:{'ab' * 32}'",
            f"sc REQ-1.md 'approved: sha256:{'ab' * 32}'",
            f'Add-Content REQ-1.md "approved: sha256:{"ab" * 32}"',
            f"ac REQ-1.md 'approved: sha256:{'ab' * 32}'",
            f"'approved: sha256:{'ab' * 32}' | Out-File -Append REQ-1.md",
            f"New-Item REQ-2.md -Value 'approved: sha256:{'ab' * 32}'",
            f"'{STAMP}' > C:\\tmp\\r.txt; Copy-Item C:\\tmp\\r.txt -Destination REQ-1.md",
            f"'{STAMP}' > C:\\tmp\\r.txt; Move-Item C:\\tmp\\r.txt REQ-1.md",
            f"'approved: sha256:{'ab' * 32}' >> REQ-1.md",
            "& ./approve-reqs.sh REQ-1.md",
            "& 'C:\\kitt\\scripts\\approve-reqs.sh' REQ-1.md",
            ". ./approve-reqs.sh REQ-1.md",
            "kitt approve-reqs REQ-1.md",
            "& kitt approve-reqs REQ-1.md",
        ],
        ids=[
            "set-content",
            "set-content-uppercase",
            "sc",
            "add-content",
            "ac",
            "out-file",
            "new-item-value",
            "copy-item-destination",
            "move-item",
            "redirect",
            "call-operator",
            "call-operator-quoted-path",
            "dot-source",
            "kitt",
            "call-operator-kitt",
        ],
    )
    def test_copilot_powershell_commands_that_approve_are_denied(
        self, tmp_path: Path, env, command: str
    ):
        payload = self._copilot("powershell", {"command": command}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "deny"

    @pytest.mark.parametrize(
        "command",
        [
            "Get-Content REQ-1.md",
            f"Set-Content notes.txt '{'ab' * 32}'",
            "Set-Content REQ-1.md 'body'",
            f"Copy-Item REQ-1.md C:\\backup\\; # {'ab' * 32}",
            f"New-Item REQ-2.md; # {'ab' * 32}",
            "kitt approve-reqs --dry-run REQ-1.md",
            "Select-String approve-reqs.sh scripts",
            f"'image: app@sha256:{'cd' * 32}' | Out-File docs/deploy.md",
            'Write-Output "rename a -> notes.md"',
            f"'{STAMP}' 2>&1 > notes.txt",
        ],
    )
    def test_copilot_powershell_commands_that_write_no_stamp_are_allowed(
        self, tmp_path: Path, env, command: str
    ):
        payload = self._copilot("powershell", {"command": command}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "allow"

    def test_copilot_edit_adding_approved_is_denied(self, tmp_path: Path, env):
        req = self._req(tmp_path)
        payload = self._copilot(
            "edit",
            {"path": str(req), "old_str": "id: REQ-1", "new_str": f"id: REQ-1\n{STAMP}"},
            tmp_path,
        )
        assert self._decide(payload, env, tmp_path) == "deny"

    def test_copilot_create_with_approved_is_denied(self, tmp_path: Path, env):
        content = REQ_TEXT.replace("status: pending\n", f"status: pending\n{STAMP}\n")
        payload = self._copilot("create", {"path": "REQ-3.md", "file_text": content}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "deny"

    def test_copilot_str_replace_editor_create_with_approved_is_denied(self, tmp_path: Path, env):
        content = REQ_TEXT.replace("status: pending\n", f"status: pending\n{STAMP}\n")
        args = {"command": "create", "path": "REQ-3.md", "file_text": content}
        payload = self._copilot("str_replace_editor", args, tmp_path)
        assert self._decide(payload, env, tmp_path) == "deny"

    @pytest.mark.parametrize(
        ("new_str", "decision"), [(STAMP, "deny"), ("owner: me", "allow")], ids=["stamp", "other"]
    )
    def test_copilot_str_replace_editor_insert(
        self, tmp_path: Path, env, new_str: str, decision: str
    ):
        req = self._req(tmp_path)
        args = {"command": "insert", "path": str(req), "insert_line": 3, "new_str": new_str}
        payload = self._copilot("str_replace_editor", args, tmp_path)
        assert self._decide(payload, env, tmp_path) == decision

    @pytest.mark.parametrize(
        ("old", "new", "decision"),
        [("a" * 64, "b" * 64, "deny"), ("Body.", "Body, revised.", "allow")],
        ids=["hash-only", "unrelated"],
    )
    def test_copilot_apply_patch_compares_the_stamp(
        self, tmp_path: Path, env, old: str, new: str, decision: str
    ):
        req = self._req(tmp_path, "approved: sha256:" + "a" * 64)
        line = next(x for x in req.read_text().splitlines() if old in x)
        patch = (
            "*** Begin Patch\n*** Update File: REQ-1.md\n@@\n"
            f"-{line}\n+{line.replace(old, new)}\n*** End Patch\n"
        )
        payload = self._copilot("apply_patch", {"input": patch}, tmp_path)
        assert self._decide(payload, env, tmp_path) == decision

    def test_copilot_apply_patch_moving_a_stamp_onto_a_requirement_is_denied(
        self, tmp_path: Path, env
    ):
        self._req(tmp_path)
        notes = tmp_path / "notes.txt"
        notes.write_text(REQ_TEXT.replace("status: pending\n", f"status: pending\n{STAMP}\n"))
        patch = (
            "*** Begin Patch\n*** Update File: notes.txt\n*** Move to: REQ-1.md\n@@\n"
            "-Body.\n+Body!\n*** End Patch\n"
        )
        payload = self._copilot("apply_patch", {"input": patch}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "deny"

    def test_copilot_apply_patch_moving_an_unstamped_requirement_is_allowed(
        self, tmp_path: Path, env
    ):
        self._req(tmp_path)
        patch = (
            "*** Begin Patch\n*** Update File: REQ-1.md\n*** Move to: REQ-2.md\n@@\n"
            "-Body.\n+Body!\n*** End Patch\n"
        )
        payload = self._copilot("apply_patch", {"input": patch}, tmp_path)
        assert self._decide(payload, env, tmp_path) == "allow"

    def test_copilot_ordinary_calls_are_allowed(self, tmp_path: Path, env):
        for tool, args in [("bash", {"command": "git status"}), ("view", {"path": "REQ-1.md"})]:
            assert self._decide(self._copilot(tool, args, tmp_path), env, tmp_path) == "allow"

    @pytest.mark.parametrize("stdin", ["{not json", "[1, 2]", ""], ids=["garbage", "list", "empty"])
    def test_malformed_payload_is_allowed_with_a_warning(self, tmp_path: Path, env, stdin: str):
        out = run_hook(self.HOOK, stdin, env=env, cwd=tmp_path)
        assert out.returncode == 0
        assert out.stdout == ""
        assert out.stderr.startswith("approval-guard: check skipped, call allowed")
        assert out.stderr.count("\n") == 1

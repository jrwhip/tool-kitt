"""kitt-doctor's "Role providers" helper."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from kitt.role_providers import (
    FALLBACK,
    MISSING,
    PRESENT,
    parse_plugin_list,
    render_markdown,
    role_report,
    scan_skill_dirs,
)
from kitt.roles import load_registry

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY = load_registry(REPO_ROOT / "catalog")

CLAUDE_LIST = json.dumps(
    [
        {"id": "kitt-core@kitt-marketplace", "enabled": True, "scope": "user"},
        {"id": "plugin-dev@claude-plugins-official", "enabled": False},
    ]
)


def _by_role(rows):
    return {row.role: row for row in rows}


class TestParsePluginList:
    def test_claude_json(self):
        assert parse_plugin_list(CLAUDE_LIST) == {"kitt-core": True, "plugin-dev": False}

    def test_copilot_text(self):
        text = (
            "Installed plugins:\n"
            "  kitt-core@kitt-marketplace (v1.2.0)\n"
            "  skill-creator@claude-plugins-official  disabled\n"
        )
        assert parse_plugin_list(text) == {"kitt-core": True, "skill-creator": False}

    def test_empty(self):
        assert parse_plugin_list("") == {}
        assert parse_plugin_list("No plugins installed.") == {}


class TestRoleReport:
    def test_claude_primary_fallback_and_builtins(self):
        rows = _by_role(
            role_report(REGISTRY.resolved_data("claude"), parse_plugin_list(CLAUDE_LIST))
        )
        # skill-creator is not installed: kitt's cross-harness skill fills in.
        skill = rows["skill-authoring"]
        assert skill.status == FALLBACK
        assert "kitt-cross-harness-authoring" in (skill.active or "")
        assert skill.install == "/plugin install skill-creator@claude-plugins-official"
        # plugin-dev is installed but disabled.
        hooks = rows["hook-authoring"]
        assert hooks.status == FALLBACK
        assert any("disabled" in note for note in hooks.notes)
        # Built-ins need no install.
        assert rows["code-review"].status == PRESENT
        assert rows["code-review"].install is None
        assert rows["handoff"].status == PRESENT

    def test_primary_present_once_installed(self):
        plugins = {"kitt-core": True, "skill-creator": True}
        rows = _by_role(role_report(REGISTRY.resolved_data("claude"), plugins))
        assert rows["skill-authoring"].status == PRESENT

    def test_a_skill_dir_counts(self):
        rows = _by_role(
            role_report(
                REGISTRY.resolved_data("claude"),
                {"kitt-core": True},
                skills={"skill-creator"},
            )
        )
        assert rows["skill-authoring"].status == PRESENT
        assert rows["skill-authoring"].notes == ["found in a skill directory"]

    def test_missing_when_no_provider_plugin_is_installed(self):
        rows = _by_role(role_report(REGISTRY.resolved_data("copilot"), {}))
        assert rows["turbo-jam-stack-reference"].status == MISSING
        assert rows["turbo-jam-stack-reference"].install == (
            "copilot plugin install kitt-turbo-jam@kitt-marketplace"
        )
        assert rows["review-rules"].status == MISSING

    def test_markdown_puts_gaps_first(self):
        rows = role_report(REGISTRY.resolved_data("copilot"), {"kitt-core": True})
        table = render_markdown(rows)
        body = table.splitlines()[2:]
        statuses = [line.split("|")[2].strip() for line in body]
        assert statuses == sorted(
            statuses, key=lambda s: {MISSING: 0, FALLBACK: 1, PRESENT: 2}[s]
        )


def test_scan_skill_dirs(tmp_path: Path):
    (tmp_path / "a" / "skill-creator").mkdir(parents=True)
    (tmp_path / "a" / "skill-creator" / "SKILL.md").write_text("x", encoding="utf-8")
    (tmp_path / "a" / "not-a-skill").mkdir()
    assert scan_skill_dirs([tmp_path / "a", tmp_path / "missing"]) == {"skill-creator"}


def test_runs_as_a_standalone_script(tmp_path: Path):
    """kitt-doctor runs the file from an installed plugin, outside the venv."""
    resolved = tmp_path / "roles.resolved.json"
    resolved.write_text(REGISTRY.resolved_json("claude"), encoding="utf-8")
    script = REPO_ROOT / "src" / "kitt" / "role_providers.py"
    out = subprocess.run(
        [sys.executable, "-I", str(script), "--resolved", str(resolved), "--plugins", "-"],
        input=CLAUDE_LIST,
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
    ).stdout
    assert out.startswith("| Role | Status |")
    assert "`skill-authoring` | fallback" in out

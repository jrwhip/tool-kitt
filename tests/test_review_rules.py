"""write_review_rules: REVIEW.md blocks and Copilot instructions per repository."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kitt.tools import review_rules
from kitt.tools.review_rules import (
    BLOCK_BEGIN,
    BLOCK_END,
    GENERATED_MARKER,
    REVIEW_MAX_BYTES,
    STACK_PACKS,
    count_repo_links,
    instructions_filename,
    load_rules,
    merge_review_md,
    packs_for_detection,
    write_review_rules,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _git(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / ".git").mkdir()
    return path


def _angular(path: Path) -> Path:
    _git(path)
    (path / "package.json").write_text(
        json.dumps({"dependencies": {"@angular/core": "^20.0.0"}}), encoding="utf-8"
    )
    return path


def _python(path: Path) -> Path:
    _git(path)
    (path / "pyproject.toml").write_text(
        '[project]\nname = "api"\ndependencies = ["fastapi"]\n', encoding="utf-8"
    )
    return path


def _go(path: Path) -> Path:
    _git(path)
    (path / "go.mod").write_text("module example.com/svc\n", encoding="utf-8")
    return path


def _run(target: Path, **kwargs) -> dict:
    return json.loads(write_review_rules(str(target), **kwargs))


def _workspace(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "kitt.yml").write_text(
        "workspace:\n"
        "  slug: product\n"
        "  projects:\n"
        "    - path: frontend\n"
        "      role: frontend\n"
        "    - path: api\n"
        "      role: backend\n"
        "    - path: gateway\n"
        "      role: other\n",
        encoding="utf-8",
    )
    _angular(root / "frontend")
    _python(root / "api")
    _go(root / "gateway")
    return root


class TestRulesFiles:
    @pytest.mark.parametrize("pack", STACK_PACKS)
    def test_every_stack_pack_ships_a_parseable_rules_file(self, pack: str):
        rules = load_rules(pack)
        assert rules is not None, pack
        assert rules.apply_to and rules.apply_to != "**"
        assert rules.body.startswith("## ")
        assert "perfectionist reviewer" in rules.body
        source = REPO_ROOT / "catalog" / pack / "review-rules" / f"{pack}.md"
        assert source.stat().st_size < 8 * 1024
        assert "Important" in rules.body
        assert "{{" not in source.read_text(encoding="utf-8")

    def test_copilot_globs(self):
        assert load_rules("angular").apply_to == "**/*.ts,**/*.html,**/*.scss"
        assert load_rules("python").apply_to == "**/*.py"
        assert load_rules("turbo-jam").apply_to == "**/*.html,**/*.css,**/*.js"


class TestDetectionMapping:
    def test_maps_frameworks_and_languages(self):
        packs, uncovered = packs_for_detection(
            {
                "targets": [
                    {"framework": "angular", "language": "typescript"},
                    {"framework": "flask", "language": "python"},
                    {"framework": None, "language": "go"},
                    {"framework": "spring-boot", "language": "java"},
                    {"framework": None, "language": "html"},
                    {"framework": None, "language": None},
                ]
            }
        )
        assert packs == ["angular", "python"]
        assert uncovered == ["go", "html (plain static site)", "spring-boot"]


class TestSingleRepo:
    def test_dry_run_writes_nothing(self, tmp_path: Path):
        repo = _angular(tmp_path / "app")
        result = _run(repo)
        assert result["mode"] == "single"
        assert result["dry_run"] is True
        (entry,) = result["repos"]
        assert entry["packs"] == ["angular"]
        actions = {Path(f["path"]).name: f["action"] for f in entry["files"]}
        assert actions == {
            "REVIEW.md": "create",
            instructions_filename("angular"): "create",
        }
        assert not (repo / "REVIEW.md").exists()
        assert not (repo / ".github").exists()
        assert "default branch" in result["reminder"]

    def test_writes_review_md_and_copilot_file(self, tmp_path: Path):
        repo = _angular(tmp_path / "app")
        _run(repo, dry_run=False)
        review = (repo / "REVIEW.md").read_text(encoding="utf-8")
        assert review.startswith("# Review instructions\n")
        assert review.count(BLOCK_BEGIN) == 1 and review.count(BLOCK_END) == 1
        assert "## Angular" in review
        assert "OnPush" in review
        # Rules are inline: an @include resolves only on protected branches.
        assert not [line for line in review.splitlines() if line.startswith("@")]
        copilot = (
            repo / ".github" / "instructions" / instructions_filename("angular")
        ).read_text(encoding="utf-8")
        assert copilot.startswith('---\napplyTo: "**/*.ts,**/*.html,**/*.scss"\n---\n')
        assert GENERATED_MARKER in copilot
        assert "## Angular" in copilot
        assert "---" not in copilot.split("## Angular", 1)[1].split("\n", 1)[0]

    def test_rerun_is_idempotent(self, tmp_path: Path):
        repo = _python(tmp_path / "api")
        _run(repo, dry_run=False)
        before = (repo / "REVIEW.md").read_bytes()
        result = _run(repo, dry_run=False)
        assert {f["action"] for f in result["repos"][0]["files"]} == {"unchanged"}
        assert (repo / "REVIEW.md").read_bytes() == before

    def test_preserves_user_content_around_the_block(self, tmp_path: Path):
        repo = _python(tmp_path / "api")
        user_top = "# Our rules\n\nReport at most five Nits per review.\n"
        (repo / "REVIEW.md").write_text(user_top, encoding="utf-8")
        _run(repo, dry_run=False)
        text = (repo / "REVIEW.md").read_text(encoding="utf-8")
        assert text.startswith(user_top)
        # The user adds more below the block, and the block goes stale.
        stale = text.replace("## Python", "## Python (old)")
        user_bottom = "\n## Always check\n\n- Migrations are reversible.\n"
        (repo / "REVIEW.md").write_text(stale + user_bottom, encoding="utf-8")
        result = _run(repo, dry_run=False)
        assert result["repos"][0]["files"][0]["action"] == "update"
        refreshed = (repo / "REVIEW.md").read_text(encoding="utf-8")
        assert refreshed.startswith(user_top)
        assert refreshed.endswith(user_bottom)
        assert "## Python (old)" not in refreshed
        assert refreshed.count(BLOCK_BEGIN) == 1

    def test_broken_markers_are_an_error_not_a_rewrite(self, tmp_path: Path):
        repo = _python(tmp_path / "api")
        original = f"# Mine\n{BLOCK_BEGIN}\nno end marker\n"
        (repo / "REVIEW.md").write_text(original, encoding="utf-8")
        result = _run(repo, dry_run=False)
        assert "error" in result["repos"][0]
        assert (repo / "REVIEW.md").read_text(encoding="utf-8") == original

    def test_byte_limit_is_enforced(self, tmp_path: Path):
        repo = _python(tmp_path / "api")
        huge = "# Mine\n\n" + ("x" * 99 + "\n") * (REVIEW_MAX_BYTES // 100)
        (repo / "REVIEW.md").write_text(huge, encoding="utf-8")
        result = _run(repo, dry_run=False)
        assert "bytes" in result["repos"][0]["error"]
        assert (repo / "REVIEW.md").read_text(encoding="utf-8") == huge
        assert not (repo / ".github").exists()

    def test_link_limit_is_enforced(self, tmp_path: Path):
        repo = _python(tmp_path / "api")
        links = "".join(f"- [doc {i}](docs/d{i}.md)\n" for i in range(65))
        links += "- [web](https://example.com)\n"
        assert count_repo_links(links) == 65
        (repo / "REVIEW.md").write_text(links, encoding="utf-8")
        result = _run(repo, dry_run=False)
        assert "links" in result["repos"][0]["error"]

    def test_not_a_git_root_is_skipped(self, tmp_path: Path):
        plain = tmp_path / "plain"
        plain.mkdir()
        (plain / "pyproject.toml").write_text("dependencies=['x']\n", encoding="utf-8")
        result = _run(plain, dry_run=False)
        assert "git repository" in result["repos"][0]["skipped"]
        assert not (plain / "REVIEW.md").exists()

    def test_stale_generated_copilot_file_is_removed_hand_written_kept(
        self, tmp_path: Path
    ):
        repo = _python(tmp_path / "api")
        instructions = repo / ".github" / "instructions"
        instructions.mkdir(parents=True)
        stale = instructions / instructions_filename("angular")
        stale.write_text(f"---\napplyTo: x\n---\n<!-- {GENERATED_MARKER} -->\n", encoding="utf-8")
        mine = instructions / instructions_filename("turbo-jam")
        mine.write_text("hand written\n", encoding="utf-8")
        _run(repo, dry_run=False)
        assert not stale.exists()
        assert mine.exists()
        assert (instructions / instructions_filename("python")).exists()

    def test_pack_override_and_unknown_pack(self, tmp_path: Path):
        repo = _go(tmp_path / "svc")
        result = _run(repo, packs="python")
        assert result["repos"][0]["packs"] == ["python"]
        assert "error" in _run(repo, packs="java")


class TestWorkspace:
    def test_writes_each_member_and_never_the_root(self, tmp_path: Path):
        root = _workspace(tmp_path / "product")
        result = _run(root, dry_run=False)
        assert result["mode"] == "workspace"
        assert result["root"]["written"] is False
        assert "not a git repository" in result["root"]["reason"]
        assert not (root / "REVIEW.md").exists()
        assert not (root / ".github").exists()

        by_slug = {r["slug"]: r for r in result["repos"]}
        assert by_slug["frontend"]["packs"] == ["angular"]
        assert by_slug["api"]["packs"] == ["python"]
        assert by_slug["gateway"]["packs"] == []
        assert by_slug["gateway"]["uncovered_stacks"] == ["go"]
        assert "skipped" in by_slug["gateway"]
        assert result["uncovered_stacks"] == ["go"]

        assert "## Angular" in (root / "frontend" / "REVIEW.md").read_text(encoding="utf-8")
        api_review = (root / "api" / "REVIEW.md").read_text(encoding="utf-8")
        assert "## Python" in api_review and "## Angular" not in api_review
        assert not (root / "gateway" / "REVIEW.md").exists()

    def test_missing_member_is_reported(self, tmp_path: Path):
        root = _workspace(tmp_path / "product")
        import shutil

        shutil.rmtree(root / "gateway")
        result = _run(root)
        gateway = next(r for r in result["repos"] if r["slug"] == "gateway")
        assert "missing" in gateway["skipped"]


class TestMergeHelper:
    def test_appends_to_a_file_without_a_newline(self):
        merged = merge_review_md("mine", f"{BLOCK_BEGIN}\nx\n{BLOCK_END}\n")
        assert merged.startswith("mine\n\n" + BLOCK_BEGIN)


def test_bad_targets(tmp_path: Path):
    assert "error" in json.loads(write_review_rules(""))
    assert "error" in json.loads(write_review_rules("relative/path"))
    assert "error" in json.loads(write_review_rules(str(tmp_path / "nope")))


def test_module_registers_one_tool():
    names: list[str] = []

    class _Fake:
        def tool(self):
            def deco(fn):
                names.append(fn.__name__)
                return fn

            return deco

    review_rules.register(_Fake())  # type: ignore[arg-type]
    assert names == ["write_review_rules"]

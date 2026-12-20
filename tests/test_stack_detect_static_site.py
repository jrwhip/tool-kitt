"""Stack detection for static sites: Turbo JAM and plain HTML.

A Turbo JAM site is plain HTML, CSS and ES modules with Hotwire Turbo
for navigation and no build step. Detection needs a root ``index.html``
plus Turbo evidence (``@hotwired/turbo`` in package.json, a vendored
``turbo*.js``, or a root page that references Turbo) and no other
framework. A root ``index.html`` with no Turbo evidence and no other
marker is a plain static site.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from kitt.tools.stack_detect import detect_stack

TURBO_BANNER = (
    "/*!\nTurbo 8.0.4\nCopyright © 2024 37signals LLC\n */\n"
    "export function visit() {}\n"
)

INDEX_HTML = (
    "<!doctype html>\n<html><head><title>Site</title>"
    '<link rel="stylesheet" href="css/site.css"></head>'
    "<body><h1>Hello</h1></body></html>\n"
)


def _detect(root: Path) -> dict[str, Any]:
    result = json.loads(detect_stack(str(root)))
    assert "error" not in result, result
    return result


def _root_target(root: Path) -> dict[str, Any]:
    result = _detect(root)
    targets = {t["target_path"]: t for t in result["targets"]}
    assert "." in targets, result
    return targets["."]


def _mk_site(root: Path, *, index: str = INDEX_HTML) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text(index, encoding="utf-8")
    return root


def _vendor_turbo(root: Path, rel: str = "vendor/turbo.es2017-esm.js") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TURBO_BANNER, encoding="utf-8")


def _write_package_json(root: Path, **blocks: dict[str, str]) -> None:
    (root / "package.json").write_text(
        json.dumps({"name": "site", "private": True, **blocks}), encoding="utf-8"
    )


class TestTurboJamWithoutPackageJson:
    def test_vendored_turbo_file_makes_a_turbo_jam_site(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _vendor_turbo(site)
        target = _root_target(site)
        assert target["language"] == "html"
        assert target["framework"] == "turbo-jam"
        assert target["framework_version"] == "8.0.4"
        assert target["package_manager"] is None
        assert target["test_runner"] is None
        assert target["openapi_role"] is None

    def test_index_html_import_map_references_turbo(self, tmp_path: Path):
        site = _mk_site(
            tmp_path / "site",
            index=(
                '<!doctype html><html><head><script type="importmap">'
                '{"imports": {"@hotwired/turbo": '
                '"https://cdn.jsdelivr.net/npm/@hotwired/turbo@8.0.12/dist/turbo.es2017-esm.js"}}'
                '</script><script type="module">import "@hotwired/turbo";</script>'
                "</head><body></body></html>"
            ),
        )
        target = _root_target(site)
        assert target["framework"] == "turbo-jam"
        assert target["framework_version"] == "8.0.12"

    def test_index_html_script_src_references_turbo(self, tmp_path: Path):
        site = _mk_site(
            tmp_path / "site",
            index=(
                "<!doctype html><html><head>"
                '<script type="module" src="/js/turbo.min.js"></script>'
                "</head><body></body></html>"
            ),
        )
        target = _root_target(site)
        assert target["framework"] == "turbo-jam"
        assert target["framework_version"] is None

    def test_vendored_file_three_levels_down_is_found(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _vendor_turbo(site, "assets/js/vendor/turbo.mjs")
        assert _root_target(site)["framework"] == "turbo-jam"

    def test_vendored_file_below_the_depth_bound_is_ignored(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _vendor_turbo(site, "a/b/c/d/turbo.js")
        assert _root_target(site)["framework"] is None

    def test_turbo_under_node_modules_or_a_dot_dir_is_not_evidence(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _vendor_turbo(site, "node_modules/turbo.js")
        _vendor_turbo(site, ".cache-x/turbo.js")
        assert _root_target(site)["framework"] is None


class TestTurboJamWithPackageJson:
    def test_dev_tools_only_package_json_plus_vendored_turbo(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _vendor_turbo(site)
        _write_package_json(site, devDependencies={"@playwright/test": "^1.50.0"})
        (site / "package-lock.json").write_text("{}", encoding="utf-8")
        target = _root_target(site)
        assert target["language"] == "html"
        assert target["framework"] == "turbo-jam"
        assert target["framework_version"] == "8.0.4"
        assert target["package_manager"] == "npm"
        assert target["test_runner"] == "playwright"

    def test_hotwired_turbo_dependency(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _write_package_json(site, dependencies={"@hotwired/turbo": "^8.0.4"})
        target = _root_target(site)
        assert target["language"] == "html"
        assert target["framework"] == "turbo-jam"
        assert target["framework_version"] == "^8.0.4"
        assert target["test_runner"] is None

    def test_recognised_framework_wins_over_turbo_evidence(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _vendor_turbo(site)
        _write_package_json(site, dependencies={"@angular/core": "^21.0.0"})
        target = _root_target(site)
        assert target["framework"] == "angular"
        assert target["language"] in {"typescript", "javascript"}

    def test_package_json_without_turbo_evidence_stays_a_node_target(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _write_package_json(site, devDependencies={"@playwright/test": "^1.50.0"})
        target = _root_target(site)
        assert target["language"] == "javascript"
        assert target["framework"] is None
        assert target["test_runner"] == "playwright"


class TestPlainStaticSite:
    def test_index_html_alone_is_a_plain_static_site(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        (site / "css").mkdir()
        (site / "css" / "site.css").write_text("body{}", encoding="utf-8")
        result = _detect(site)
        assert result["project_type"] == "single-app"
        target = result["targets"][0]
        assert target["target_path"] == "."
        assert target["language"] == "html"
        assert target["framework"] is None
        assert target["package_manager"] is None

    def test_directory_without_index_html_is_not_a_site(self, tmp_path: Path):
        root = tmp_path / "loose"
        root.mkdir()
        (root / "about.html").write_text("<html></html>", encoding="utf-8")
        assert _detect(root)["targets"] == []


class TestTurborepoIsNotTurboJam:
    def test_turbo_json_and_dot_turbo_are_not_evidence(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        (site / "turbo.json").write_text('{"pipeline": {}}', encoding="utf-8")
        _vendor_turbo(site, ".turbo/turbo-build.js")
        result = _detect(site)
        assert result["monorepo_type"] == "turbo"
        assert all(t["framework"] != "turbo-jam" for t in result["targets"])


class TestLookalikeNamesAreNotTurbo:
    """Only a Turbo build's own file name is evidence, not any name containing "turbo"."""

    def test_lookalike_vendored_files_are_not_evidence(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _vendor_turbo(site, "tests/turbo-helpers.js")
        _vendor_turbo(site, "js/turbocharge.js")
        target = _detect(site)["targets"][0]
        assert target["language"] == "html"
        assert target["framework"] is None

    def test_lookalike_script_src_is_not_evidence(self, tmp_path: Path):
        site = _mk_site(
            tmp_path / "site",
            index='<html><head><script src="/js/turbo-helpers.js"></script></head></html>',
        )
        assert _detect(site)["targets"][0]["framework"] is None

    def test_versioned_vendored_build_is_evidence(self, tmp_path: Path):
        site = _mk_site(tmp_path / "site")
        _vendor_turbo(site, "vendor/turbo-8.0.4.js")
        assert _detect(site)["targets"][0]["framework"] == "turbo-jam"

    def test_script_src_with_query_string_is_evidence(self, tmp_path: Path):
        site = _mk_site(
            tmp_path / "site",
            index=(
                '<html><head><script type="module" '
                'src="/js/turbo.min.js?v=3"></script></head></html>'
            ),
        )
        assert _detect(site)["targets"][0]["framework"] == "turbo-jam"


class TestStaticSitesInContainersAndWorkspaces:
    def test_git_less_static_site_child_is_a_container_target(self, tmp_path: Path):
        root = tmp_path / "sites"
        root.mkdir()
        _vendor_turbo(_mk_site(root / "band"))
        _mk_site(root / "brochure")
        result = _detect(root)
        assert result["project_type"] == "container"
        targets = {t["target_path"]: t for t in result["targets"]}
        assert targets["band"]["framework"] == "turbo-jam"
        assert targets["brochure"]["language"] == "html"
        assert targets["brochure"]["framework"] is None

    def test_workspace_member_detected_and_static_child_undeclared(self, tmp_path: Path):
        root = tmp_path / "sites"
        root.mkdir()
        band = _mk_site(root / "band")
        (band / ".git").mkdir()
        _vendor_turbo(band)
        _mk_site(root / "brochure")  # no .git of its own
        (root / "kitt.yml").write_text(
            "workspace:\n"
            "  slug: sites\n"
            "  projects:\n"
            "    - path: band\n"
            "      role: frontend\n",
            encoding="utf-8",
        )
        result = _detect(root)
        assert result["project_type"] == "workspace"
        members = {m["path"]: m for m in result["workspace"]["members"]}
        assert members["band"]["detected"] is True
        assert [t["framework"] for t in result["targets"]] == ["turbo-jam"]
        assert result["workspace"]["undeclared_children"] == ["brochure"]

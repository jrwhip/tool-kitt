"""Tests for the kitt.yml generator (propose + write split).

Covers the deterministic mapping from detection output to proposed YAML
text, the YAML round-trip safety check, and the write side's refusals
(no overwrite by default, no parent-dir auto-create).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from kitt import _atomic_write
from kitt.tools import kitt_yml
from kitt.tools._crew_gates import DEFAULT_GATES, parse_gates
from kitt.tools._kitt_yml_kind import KittYmlInfo, classify_kitt_yml_data

# ``workspace`` and ``fake_mcp`` fixtures live in tests/conftest.py.
from kitt.tools.kitt_yml import (
    propose_kitt_yml,
    write_kitt_yml,
)
from kitt.tools.stack_detect import detect_stack


def _write_spring_boot(workspace: Path) -> None:
    (workspace / "pom.xml").write_text(
        """
<project>
  <groupId>com.example.app</groupId>
  <artifactId>cases</artifactId>
  <version>1.0.0</version>
  <properties>
    <java.version>21</java.version>
  </properties>
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
    <dependency>
      <groupId>org.springdoc</groupId>
      <artifactId>springdoc-openapi-starter-webmvc-ui</artifactId>
    </dependency>
  </dependencies>
</project>
        """.strip(),
        encoding="utf-8",
    )


def _write_angular_nx_app(workspace: Path) -> None:
    (workspace / "nx.json").write_text("{}", encoding="utf-8")
    (workspace / "pnpm-lock.yaml").write_text("lockfileVersion: 9.0", encoding="utf-8")
    (workspace / "package.json").write_text(
        json.dumps({
            "name": "root",
            "dependencies": {"@angular/core": "^21.0.0"},
            "devDependencies": {
                "@openapitools/openapi-generator-cli": "^7.21.0",
                "vitest": "^1.0.0",
                "typescript": "^5.0.0",
            },
        }),
        encoding="utf-8",
    )
    apps = workspace / "apps"
    apps.mkdir()
    app = apps / "example-app"
    app.mkdir()
    (app / "project.json").write_text(
        json.dumps({
            "name": "example-app",
            "projectType": "application",
            "targets": {"build": {"executor": "@angular/build:application"}},
        }),
        encoding="utf-8",
    )


def _write_fastapi_single_app(workspace: Path) -> None:
    (workspace / "pyproject.toml").write_text(
        """
[project]
name = "cases-api"
version = "0.1.0"
dependencies = ["fastapi>=0.110"]
        """.strip(),
        encoding="utf-8",
    )


class TestProposeKittYml:
    def test_invalid_detection_json_returns_error(self, workspace: Path):
        result = propose_kitt_yml("not-json", ".")
        assert result.startswith("Error")

    def test_detection_must_be_a_json_object(self, workspace: Path):
        """A JSON document like `null` or `[]` parses cleanly but is
        not the dict shape detect_stack guarantees. Reject explicitly
        rather than letting `.get()` raise AttributeError."""
        for payload in ("null", "[]", '"a string"', "42"):
            result = propose_kitt_yml(payload, ".")
            assert result.startswith("Error"), payload
            assert "JSON object" in result, payload

    def test_missing_target_returns_error(self, workspace: Path):
        _write_spring_boot(workspace)
        detection = detect_stack(str(workspace))
        result = propose_kitt_yml(detection, "does-not-exist")
        assert result.startswith("Error")

    def test_spring_boot_root_target(self, workspace: Path):
        _write_spring_boot(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["slug"] == "ws"
        assert parsed["project"]["build_file"] == "pom.xml"
        # base_package derived from pom.xml groupId+artifactId.
        assert parsed["project"]["base_package"].startswith("com.example.app")
        # target_source_root reflects the derived package.
        assert parsed["project"]["target_source_root"].startswith("src/main/java/")
        assert parsed["project"]["test_root"] == "src/test/java"
        # OpenAPI producer defaults populated under api_contract.
        assert parsed["api_contract"]["kind"] == "openapi"
        assert parsed["api_contract"]["spec_url"] == "/v3/api-docs"
        assert "springdoc-openapi" in parsed["api_contract"]["pinned_generator_version"]

    def test_angular_nx_app_target(self, workspace: Path):
        _write_angular_nx_app(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, "apps/example-app")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["slug"] == "example-app"
        assert parsed["project"]["build_file"] == "project.json"
        assert parsed["project"]["target_source_root"] == "src/app"
        # Angular target does not get a base_package.
        assert "base_package" not in parsed["project"]
        # Frontend consumer: generator pin lifted from root package.json devDeps.
        assert parsed["api_contract"]["kind"] == "openapi"
        assert parsed["api_contract"]["pinned_generator_version"] == "openapi-generator-cli 7.21.0"

    def test_fastapi_single_app(self, workspace: Path):
        _write_fastapi_single_app(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["build_file"] == "pyproject.toml"
        assert parsed["project"]["test_root"] == "tests"
        # FastAPI serves its own OpenAPI document; the proposal points at it.
        assert parsed["api_contract"]["spec_url"] == "/openapi.json"
        assert "openapi" not in parsed

    def test_output_round_trips_through_yaml_safe_load(self, workspace: Path):
        """Every proposed YAML must parse cleanly. No exotic escaping."""
        _write_spring_boot(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert isinstance(parsed, dict)
        assert "project" in parsed
        assert "specs" in parsed

    def test_output_includes_todo_comments(self, workspace: Path):
        _write_spring_boot(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        assert "TODO" in proposed
        # Spec paths get TODO comments pointing at templates.
        assert "catalog/crew/templates/coder-spec.template.md" in proposed
        assert "catalog/crew/templates/tester-spec.template.md" in proposed

    def test_base_package_ignores_parent_pom_coordinates(self, workspace: Path):
        """Regression: pom.xml's <parent> block carries the upstream POM's
        groupId/artifactId. The proposer must read the project's OWN
        coordinates, not the parent's."""
        (workspace / "pom.xml").write_text(
            """
<project>
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-parent</artifactId>
    <version>3.2.0</version>
  </parent>
  <groupId>com.example.app</groupId>
  <artifactId>cases</artifactId>
  <version>1.0.0</version>
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
  </dependencies>
</project>
            """.strip(),
            encoding="utf-8",
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["base_package"].startswith("com.example.app")
        assert "spring_boot_starter_parent" not in parsed["project"]["base_package"]

    def test_pom_with_dependency_management_before_project_coords(self, workspace: Path):
        """Regression: pom.xml legally has <dependencyManagement> before the
        project's own <groupId>/<artifactId>. The ElementTree-based parser
        must read direct children of <project> only and ignore nested
        groupId/artifactId inside dependencyManagement entries."""
        (workspace / "pom.xml").write_text(
            """
<project>
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-parent</artifactId>
    <version>3.2.0</version>
  </parent>
  <dependencyManagement>
    <dependencies>
      <dependency>
        <groupId>org.junit</groupId>
        <artifactId>junit-bom</artifactId>
        <version>5.10.0</version>
        <type>pom</type>
        <scope>import</scope>
      </dependency>
    </dependencies>
  </dependencyManagement>
  <groupId>com.example.app</groupId>
  <artifactId>cases</artifactId>
  <version>1.0.0</version>
</project>
            """.strip(),
            encoding="utf-8",
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        # Project's own groupId wins, not the parent's and not junit-bom's.
        assert parsed["project"]["base_package"].startswith("com.example.app")
        assert "junit" not in parsed["project"]["base_package"]
        assert "spring_boot_starter_parent" not in parsed["project"]["base_package"]

    def test_pom_with_namespace_declarations(self, workspace: Path):
        """Regression: pom.xml with an explicit xmlns declaration prefixes
        every parsed tag with the namespace URI. The parser must strip
        the namespace when comparing local names."""
        (workspace / "pom.xml").write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example.app</groupId>
  <artifactId>namespaced</artifactId>
  <version>1.0.0</version>
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
  </dependencies>
</project>
            """.strip(),
            encoding="utf-8",
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["base_package"].startswith("com.example.app")

    def test_base_package_falls_back_to_java_source_package(self, workspace: Path):
        """Step 3 of the base-package strategy: when pom.xml exists but
        neither <groupId> nor <artifactId> can be recovered, scan
        src/main/java for the first non-empty `package` declaration."""
        # Pom that parses but declares nothing usable for base_package.
        (workspace / "pom.xml").write_text(
            """
<project>
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-parent</artifactId>
    <version>3.2.0</version>
  </parent>
  <version>1.0.0</version>
</project>
            """.strip(),
            encoding="utf-8",
        )
        # First .java file is package-less (default package); second has
        # a real package declaration. The fallback must skip the first
        # and find the second.
        src = workspace / "src" / "main" / "java"
        src.mkdir(parents=True)
        (src / "Anonymous.java").write_text("public class Anonymous {}\n", encoding="utf-8")
        pkg_dir = src / "gov" / "example" / "fromsource"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "Real.java").write_text(
            "package gov.example.fromsource;\npublic class Real {}\n",
            encoding="utf-8",
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["base_package"] == "gov.example.fromsource"

    def test_base_package_step3_is_deterministic_across_multiple_packages(
        self, workspace: Path
    ):
        """rglob order is filesystem-dependent. The function sorts the
        iterator so multiple .java files with different packages produce
        the same result on every machine (sorted lexicographically by
        path, so `bar` wins over `foo`)."""
        # Pom that parses but has no recoverable coordinates -> step 3.
        (workspace / "pom.xml").write_text(
            "<project><modelVersion>4.0.0</modelVersion></project>",
            encoding="utf-8",
        )
        src = workspace / "src" / "main" / "java"
        # Two real packages. Lexicographic sort puts `bar` before `foo`,
        # so `gov.example.bar` is the expected winner regardless of how
        # the filesystem orders rglob.
        bar = src / "gov" / "example" / "bar"
        foo = src / "gov" / "example" / "foo"
        bar.mkdir(parents=True)
        foo.mkdir(parents=True)
        (bar / "Bar.java").write_text(
            "package gov.example.bar;\npublic class Bar {}\n", encoding="utf-8"
        )
        (foo / "Foo.java").write_text(
            "package gov.example.foo;\npublic class Foo {}\n", encoding="utf-8"
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["base_package"] == "gov.example.bar"

    def test_pom_that_is_a_directory_is_ignored(
        self, workspace: Path, caplog: pytest.LogCaptureFixture
    ):
        """A pom.xml entry that is a directory (hostile workspace, or a
        weird checkout) must not crash the parser AND must not even
        reach the parse step. ``pom.is_file()`` is the guard; this test
        pins that behavior in case the guard ever gets relaxed to
        ``exists()`` (which would then raise IsADirectoryError or log
        a ParseError warning)."""
        # Create a directory named pom.xml.
        (workspace / "pom.xml").mkdir()
        synthetic_detection: dict[str, Any] = {
            "workspace_path": str(workspace),
            "project_type": "single-app",
            "monorepo_type": None,
            "targets": [{
                "target_path": ".",
                "language": "java",
                "framework": "spring-boot",
                "framework_version": None,
                "package_manager": "maven",
                "libraries": [],
                "test_runner": None,
                "openapi_role": None,
            }],
            "kitt_yml_inventory": [],
            "detected_external_signals": [],
        }
        with caplog.at_level("WARNING", logger="kitt"):
            proposed = propose_kitt_yml(json.dumps(synthetic_detection), ".")
        # The parse path must short-circuit on ``pom.is_file()``, so no
        # WARNING-level "failed to parse" record should appear.
        parse_failures = [
            rec for rec in caplog.records
            if "failed to parse" in rec.message
        ]
        assert parse_failures == [], (
            "expected pom.is_file() to short-circuit; got: "
            f"{[r.message for r in parse_failures]}"
        )
        # base_package falls through to TODO because nothing parseable.
        base_line = next(
            line for line in proposed.splitlines() if "base_package" in line
        )
        assert "TODO" in base_line

    def test_base_package_todo_when_java_target_has_no_pom_and_no_sources(
        self, workspace: Path
    ):
        """Coverage for the empty path: language is java but neither
        pom.xml nor src/main/java exists. The function returns
        (None, False) and the proposer emits the TODO line."""
        synthetic_detection: dict[str, Any] = {
            "workspace_path": str(workspace),
            "project_type": "single-app",
            "monorepo_type": None,
            "targets": [{
                "target_path": ".",
                "language": "java",
                "framework": None,
                "framework_version": None,
                "package_manager": "maven",
                "libraries": [],
                "test_runner": None,
                "openapi_role": None,
            }],
            "kitt_yml_inventory": [],
            "detected_external_signals": [],
        }
        proposed = propose_kitt_yml(json.dumps(synthetic_detection), ".")
        base_line = next(
            line for line in proposed.splitlines() if "base_package" in line
        )
        assert "TODO" in base_line
        # Must not emit a literal empty value.
        assert "base_package:  " not in proposed

    def test_base_package_uses_group_when_artifact_matches_suffix(self, workspace: Path):
        """When the groupId already ends with the artifactId, the
        concatenated form `group.artifact` would duplicate the
        artifactId segment. The function returns groupId alone instead."""
        (workspace / "pom.xml").write_text(
            """
<project>
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example.app</groupId>
  <artifactId>app</artifactId>
  <version>1.0.0</version>
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
  </dependencies>
</project>
            """.strip(),
            encoding="utf-8",
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["base_package"] == "com.example.app"
        # Confirm no `com.example.app.app` duplication slipped in.
        assert "app.app" not in proposed

    def test_artifactId_with_hyphens_emits_todo(self, workspace: Path):
        """The hyphen-to-underscore artifactId transform is a guess.
        Surface a TODO so the operator confirms it matches the code."""
        (workspace / "pom.xml").write_text(
            """
<project>
  <groupId>com.example.app</groupId>
  <artifactId>example-program-api</artifactId>
  <version>1.0.0</version>
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
  </dependencies>
</project>
            """.strip(),
            encoding="utf-8",
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        assert "example_program_api" in proposed
        # TODO comment must appear inline with the base_package line.
        base_line = next(
            line for line in proposed.splitlines() if line.startswith("  base_package:")
        )
        assert "TODO" in base_line
        assert "hyphens" in base_line or "underscore" in base_line

    def test_slug_folds_unicode_to_ascii(self, workspace: Path, tmp_path: Path):
        """Project at `apps/café` produces slug `cafe`, not `caf`. The
        prior regex stripped the accented glyph instead of folding it."""
        accented = workspace / "apps" / "café"
        accented.mkdir(parents=True)
        (workspace / "nx.json").write_text("{}", encoding="utf-8")
        (workspace / "pnpm-lock.yaml").write_text("lockfileVersion: 9.0", encoding="utf-8")
        (workspace / "package.json").write_text(
            json.dumps({"name": "root", "dependencies": {"@angular/core": "^21.0.0"}}),
            encoding="utf-8",
        )
        (accented / "project.json").write_text(
            json.dumps({
                "name": "cafe",
                "projectType": "application",
                "targets": {"build": {"executor": "@angular/build:application"}},
            }),
            encoding="utf-8",
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, "apps/café")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["slug"] == "cafe"

    def test_pom_with_empty_groupid_and_artifactid_elements(self, workspace: Path):
        """`<groupId></groupId>` parses but is empty text. Treat empty as
        missing rather than emitting `""` as the base_package."""
        (workspace / "pom.xml").write_text(
            """
<project>
  <modelVersion>4.0.0</modelVersion>
  <groupId></groupId>
  <artifactId>  </artifactId>
  <version>1.0.0</version>
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
  </dependencies>
</project>
            """.strip(),
            encoding="utf-8",
        )
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        # No real coords + no Java sources to fall back to => base_package
        # surfaces a TODO instead of an empty string.
        base_line = next(
            line for line in proposed.splitlines() if "base_package" in line
        )
        assert "TODO" in base_line
        assert "base_package:  " not in proposed  # no empty value emitted

    def test_npm_version_with_garbage_prefix(
        self, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """A devDependency value like `github:foo/bar#v1.2.3` must not be
        mangled by character-set lstripping. The version regex pulls the
        first version-shaped token cleanly."""
        (workspace / "nx.json").write_text("{}", encoding="utf-8")
        (workspace / "package.json").write_text(
            json.dumps({
                "name": "root",
                "dependencies": {"@angular/core": "^21.0.0"},
                "devDependencies": {
                    "@openapitools/openapi-generator-cli": "github:foo/bar#v1.2.3",
                },
            }),
            encoding="utf-8",
        )
        apps = workspace / "apps"
        apps.mkdir()
        app = apps / "consumer"
        app.mkdir()
        (app / "project.json").write_text(
            json.dumps({
                "name": "consumer",
                "projectType": "application",
                "targets": {"build": {"executor": "@angular/build:application"}},
            }),
            encoding="utf-8",
        )
        # Mark this profile as a consumer so the openapi block emits.
        detection_raw = detect_stack(str(workspace))
        detection = json.loads(detection_raw)
        consumer_profile = next(
            t for t in detection["targets"] if t["target_path"] == "apps/consumer"
        )
        consumer_profile["openapi_role"] = "consumer"
        proposed = propose_kitt_yml(json.dumps(detection), "apps/consumer")
        parsed = yaml.safe_load(proposed)
        # The version regex should pull `1.2.3` out of the github specifier
        # cleanly. Pin the exact output so future regex regressions do not
        # silently slip through (`openapi-generator-cli v1.2.3` or
        # `openapi-generator-cli 1.2.3-alpha` would have passed the
        # earlier `"1.2.3" in ...` assertion).
        assert (
            parsed["api_contract"]["pinned_generator_version"]
            == "openapi-generator-cli 1.2.3"
        )

    def test_consumer_with_non_dict_package_json_emits_todo(self, workspace: Path):
        """Regression: a package.json that parses to a non-dict value
        (null, a JSON array, a scalar) must not raise AttributeError on
        `data.get(...)`. The function falls through to the TODO version
        marker so the proposer still produces a valid YAML document."""
        (workspace / "nx.json").write_text("{}", encoding="utf-8")
        # Valid JSON, invalid package.json shape.
        (workspace / "package.json").write_text("null", encoding="utf-8")
        apps = workspace / "apps"
        apps.mkdir()
        app = apps / "consumer"
        app.mkdir()
        (app / "project.json").write_text(
            json.dumps({
                "name": "consumer",
                "projectType": "application",
                "targets": {"build": {"executor": "@angular/build:application"}},
            }),
            encoding="utf-8",
        )
        # Force the profile to consumer role so the openapi block emits
        # (the detector would not set it without devDeps).
        detection = json.loads(detect_stack(str(workspace)))
        consumer = next(
            t for t in detection["targets"] if t["target_path"] == "apps/consumer"
        )
        consumer["openapi_role"] = "consumer"
        proposed = propose_kitt_yml(json.dumps(detection), "apps/consumer")
        # No crash. The version falls through to the TODO marker.
        assert proposed.startswith("# kitt.yml generated")
        parsed = yaml.safe_load(proposed)
        assert (
            parsed["api_contract"]["pinned_generator_version"]
            == "openapi-generator-cli TODO"
        )

    def test_requirements_section_emitted_with_local_default(
        self, workspace: Path
    ):
        """Every proposed kitt.yml includes a `requirements:` section
        with `source: local` and a `local.path: requirements` default
        so the orchestrator has a deterministic place to read REQ
        bodies from on the first crew run.
        """
        _write_spring_boot(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert "requirements" in parsed
        assert parsed["requirements"]["source"] == "local"
        assert parsed["requirements"]["local"]["path"] == "requirements"

    def test_requirements_section_documents_jira_alternative(
        self, workspace: Path
    ):
        """The proposed YAML includes commented-out lines showing how
        to swap `local:` for `jira:`. Operators on a Jira-backed
        workflow uncomment and fill in `project_key`. The cloud_id is
        intentionally absent: the Atlassian site is resolved at
        runtime by the orchestrator via the MCP, not stored in the
        project's `kitt.yml`.
        """
        _write_spring_boot(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        assert "jira:" in proposed
        assert "project_key:" in proposed
        assert "cloud_id" not in proposed, (
            "cloud_id must not appear in the proposed yml; "
            "the orchestrator resolves it from the MCP at runtime"
        )

    def test_requirements_section_round_trips_with_other_sections(
        self, workspace: Path
    ):
        """Adding the requirements block must not break the YAML
        parser for any of the surrounding sections.
        """
        _write_spring_boot(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        # Every top-level section still present and parseable.
        assert "project" in parsed
        assert "specs" in parsed
        assert "api_contract" in parsed
        assert "crew" in parsed
        assert "requirements" in parsed

    def test_crew_gates_proposed_at_the_attended_defaults(self, workspace: Path):
        """The proposal names both operator gates at their defaults, so
        opting out of either is a visible edit to the committed file.
        """
        _write_spring_boot(workspace)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        crew = yaml.safe_load(proposed)["crew"]
        errors: list[str] = []
        assert parse_gates(crew, errors) == DEFAULT_GATES
        assert errors == []
        assert set(crew["gates"]) == set(DEFAULT_GATES)

    def test_crew_gates_sit_between_api_contract_and_requirements(
        self, workspace: Path
    ):
        _write_spring_boot(workspace)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        lines = proposed.splitlines()
        order = [lines.index(key) for key in ("api_contract:", "crew:", "requirements:")]
        assert order == sorted(order)
        # Each gate carries a TODO comment naming the other value.
        assert "# TODO: pre_approved" in proposed
        assert "# TODO: orchestrator" in proposed

    def test_legacy_migration_block_omitted_by_default(self, workspace: Path):
        _write_angular_nx_app(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, "apps/example-app")
        parsed = yaml.safe_load(proposed)
        assert "legacy-migration" not in parsed


class TestWriteKittYml:
    def test_writes_file_when_dir_exists(self, workspace: Path):
        result = write_kitt_yml(str(workspace), "project:\n  slug: test\n")
        assert result.startswith("Wrote")
        assert (workspace / "kitt.yml").is_file()
        assert (workspace / "kitt.yml").read_text(encoding="utf-8").startswith("project:")

    def test_refuses_to_overwrite_by_default(self, workspace: Path):
        (workspace / "kitt.yml").write_text("existing: true\n", encoding="utf-8")
        result = write_kitt_yml(str(workspace), "project:\n  slug: test\n")
        assert result.startswith("Error")
        # Existing file untouched.
        assert (workspace / "kitt.yml").read_text(encoding="utf-8") == "existing: true\n"

    def test_overwrites_when_explicitly_allowed(self, workspace: Path):
        (workspace / "kitt.yml").write_text("existing: true\n", encoding="utf-8")
        result = write_kitt_yml(
            str(workspace), "project:\n  slug: test\n", overwrite=True
        )
        assert result.startswith("Wrote")
        assert (workspace / "kitt.yml").read_text(encoding="utf-8").startswith("project:")

    def test_refuses_when_target_dir_missing(self, workspace: Path):
        result = write_kitt_yml(str(workspace / "apps/nonexistent"), "project:\n  slug: test\n")
        assert result.startswith("Error")
        # Did not create the parent dir.
        assert not (workspace / "apps").exists()

    def test_rejects_relative_target_dir(self, workspace: Path):
        """The caller passes an absolute path; the function does not
        join onto any pinned workspace. A relative path is a contract
        violation rather than a path resolved against a default."""
        result = write_kitt_yml("apps/example-app", "project:\n  slug: x\n")
        assert result.startswith("Error")
        assert "not absolute" in result

    def test_rejects_empty_target_dir(self):
        """Empty target_dir is a contract violation surfaced as an
        explicit error rather than a silent fallback to anything."""
        result = write_kitt_yml("", "project:\n  slug: x\n")
        assert result.startswith("Error")
        assert "required" in result.lower()

    def test_refuses_when_target_is_file_not_dir(self, workspace: Path):
        (workspace / "afile").write_text("x", encoding="utf-8")
        result = write_kitt_yml(str(workspace / "afile"), "project:\n  slug: test\n")
        assert result.startswith("Error")

    def test_rejects_invalid_yaml(self, workspace: Path):
        result = write_kitt_yml(str(workspace), "not: valid: yaml: : :\n")
        assert result.startswith("Error")
        assert not (workspace / "kitt.yml").exists()

    def test_rejects_empty_yaml(self, workspace: Path):
        """Empty string parses through safe_load as None. Reject it."""
        result = write_kitt_yml(str(workspace), "")
        assert result.startswith("Error")
        assert not (workspace / "kitt.yml").exists()

    def test_rejects_scalar_yaml(self, workspace: Path):
        """`"x"` is technically valid YAML (a bare string). Not a kitt.yml."""
        result = write_kitt_yml(str(workspace), "x\n")
        assert result.startswith("Error")
        assert "mapping" in result.lower() or "must be" in result.lower()
        assert not (workspace / "kitt.yml").exists()

    def test_rejects_list_yaml(self, workspace: Path):
        """A YAML list is valid YAML but not a kitt.yml document."""
        result = write_kitt_yml(str(workspace), "- a\n- b\n")
        assert result.startswith("Error")
        assert not (workspace / "kitt.yml").exists()

    def test_rejects_dict_without_project_block(self, workspace: Path):
        """Top-level mapping is required to declare the `project` block."""
        result = write_kitt_yml(str(workspace), "specs:\n  coder_spec: foo\n")
        assert result.startswith("Error")
        assert "project" in result.lower()
        assert not (workspace / "kitt.yml").exists()

    def test_writes_into_subdir(self, workspace: Path):
        sub = workspace / "apps" / "example-app"
        sub.mkdir(parents=True)
        result = write_kitt_yml(
            str(workspace / "apps/example-app"),
            "project:\n  slug: example-app\n",
        )
        assert result.startswith("Wrote")
        assert (sub / "kitt.yml").is_file()

    def test_overwrite_failure_preserves_original_and_cleans_temp(
        self, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """If os.replace raises mid-overwrite, the original kitt.yml must
        survive untouched and the staging temp file must not linger.
        Verifies the temp file genuinely existed at the moment of
        failure so a future refactor cannot satisfy this test vacuously."""
        original = "project:\n  slug: original\n"
        (workspace / "kitt.yml").write_text(original, encoding="utf-8")

        observed_temps: list[Path] = []

        def _raise(*_args, **_kwargs):
            # Snapshot the workspace before the cleanup runs, so the
            # assertion can prove a temp file was actually staged.
            observed_temps.extend(
                p for p in workspace.iterdir()
                if p.name.startswith(".kitt.yml") and p.name.endswith(".tmp")
            )
            raise OSError("simulated rename failure")

        # os.replace lives in the shared _atomic_write helper since
        # DEMO-123 extracted the atomic-write pattern. Patch it there.
        monkeypatch.setattr(_atomic_write.os, "replace", _raise)

        result = write_kitt_yml(
            str(workspace), "project:\n  slug: replacement\n", overwrite=True
        )
        assert result.startswith("Error")
        # The temp file must have existed at the moment os.replace fired.
        assert observed_temps, "expected a staging temp file before os.replace"
        # The original is untouched.
        assert (workspace / "kitt.yml").read_text(encoding="utf-8") == original
        # No stray temp files left behind for the operator to clean up.
        leftover_temps = [
            p.name for p in workspace.iterdir()
            if p.name.startswith(".kitt.yml") and p.name.endswith(".tmp")
        ]
        assert leftover_temps == []

    def test_accepts_yaml_with_utf8_bom(self, workspace: Path):
        """UTF-8 BOM at the start of yaml_content is harmless and should
        round-trip through safe_load (PyYAML strips it). The file lands
        on disk with the BOM preserved; downstream YAML readers tolerate
        it. The BOM is spelled `"\\ufeff"` rather than embedded as a
        literal character so editors that strip BOMs on save cannot
        silently corrupt the test."""
        bom = "\ufeff"
        content = bom + "project:\n  slug: bom\n"
        result = write_kitt_yml(str(workspace), content)
        assert result.startswith("Wrote")
        written = (workspace / "kitt.yml").read_text(encoding="utf-8")
        assert written.startswith(bom)
        parsed = yaml.safe_load(written)
        assert parsed["project"]["slug"] == "bom"

    def test_rejects_yaml_with_embedded_null_bytes(self, workspace: Path):
        """NUL bytes do not belong in a kitt.yml. The function rejects
        them explicitly via a `"\\x00" in yaml_content` check before
        the parse, so the rejection is part of this function's contract
        and not dependent on PyYAML's grammar quirks (NUL is rejected
        in plain scalars but accepted in some quoted contexts)."""
        # NUL inside a plain scalar; PyYAML would reject anyway.
        result = write_kitt_yml(str(workspace), "project:\n  slug: te\x00st\n")
        assert result.startswith("Error")
        assert "NUL" in result
        assert not (workspace / "kitt.yml").exists()

    def test_rejects_yaml_with_null_byte_in_quoted_value(self, workspace: Path):
        """Defense-in-depth check: PyYAML accepts NUL inside a double-
        quoted scalar. Our explicit NUL gate rejects it regardless of
        whether PyYAML's grammar would let it through."""
        # NUL inside a double-quoted value; PyYAML accepts this.
        result = write_kitt_yml(str(workspace), 'project:\n  slug: "te\x00st"\n')
        assert result.startswith("Error")
        assert "NUL" in result
        assert not (workspace / "kitt.yml").exists()

    def test_rejects_proposer_error_string(self, workspace: Path):
        """If the operator pastes the proposer's `Error: ...` output
        into write, surface a targeted message rather than the YAML
        parser's complaint about a stray colon."""
        result = write_kitt_yml(
            str(workspace),
            "Error: target_path 'apps/nope' not found in detection.",
        )
        assert result.startswith("Error")
        assert "propose_kitt_yml error" in result
        assert not (workspace / "kitt.yml").exists()


class TestPropose_to_WriteRoundTrip:
    """Operator-flow check: propose, then write the proposed string."""

    def test_spring_boot_round_trip(self, workspace: Path):
        _write_spring_boot(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        result = write_kitt_yml(str(workspace), proposed)
        assert result.startswith("Wrote")
        parsed = yaml.safe_load((workspace / "kitt.yml").read_text(encoding="utf-8"))
        assert parsed["project"]["build_file"] == "pom.xml"

    def test_angular_nx_round_trip(self, workspace: Path):
        _write_angular_nx_app(workspace)
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, "apps/example-app")
        result = write_kitt_yml(str(workspace / "apps/example-app"), proposed)
        assert result.startswith("Wrote")
        parsed = yaml.safe_load(
            (workspace / "apps" / "example-app" / "kitt.yml").read_text(encoding="utf-8")
        )
        assert parsed["project"]["slug"] == "example-app"
        assert parsed["project"]["build_file"] == "project.json"


class TestWriteSpecStubs:
    def _angular_detection(self, workspace: Path) -> str:
        """Synthesize a detection payload for an Angular Nx app target."""
        return json.dumps({
            "workspace_path": str(workspace),
            "project_type": "monorepo",
            "monorepo_type": "nx",
            "targets": [
                {
                    "target_path": "apps/example-app",
                    "language": "typescript",
                    "framework": "angular",
                    "framework_version": "21.0.0",
                    "package_manager": "pnpm",
                    "libraries": ["ag-grid"],
                    "test_runner": "vitest",
                    "openapi_role": None,
                },
            ],
            "kitt_yml_inventory": [],
            "detected_external_signals": [],
        })

    def test_rejects_relative_target_dir(self, workspace: Path):
        result = kitt_yml.write_spec_stubs(
            "apps/example-app",
            self._angular_detection(workspace),
            "apps/example-app",
        )
        assert result.startswith("Error")
        assert "not absolute" in result

    def test_rejects_empty_target_dir(self, workspace: Path):
        result = kitt_yml.write_spec_stubs(
            "", self._angular_detection(workspace), "apps/example-app"
        )
        assert result.startswith("Error")
        assert "required" in result.lower()

    def test_writes_angular_specs_when_framework_is_angular(self, workspace: Path):
        app_dir = workspace / "apps" / "example-app"
        app_dir.mkdir(parents=True)
        result = kitt_yml.write_spec_stubs(
            str(app_dir),
            self._angular_detection(workspace),
            "apps/example-app",
        )
        assert result.startswith("Wrote")
        assert "angular" in result
        coder = (app_dir / "specs" / "coder-spec.md").read_text(encoding="utf-8")
        tester = (app_dir / "specs" / "tester-spec.md").read_text(encoding="utf-8")
        # Angular-specific content shipped, not the generic template.
        assert "Vitest" in coder or "vitest" in coder
        assert "Vitest" in tester or "vitest" in tester
        # DEMO-123 regression guard. The Angular coder-spec used to
        # claim `pnpm nx run-many --target=lint --all` performed
        # type-checking. It does not. The default `@nx/eslint:lint`
        # executor runs ESLint, not tsc. The row was dropped because
        # the existing build rows already cover type-checking
        # (`pnpm nx build <app>` invokes tsc via @angular/build).
        assert "Type-check only" not in coder, (
            "Angular coder-spec must not carry the DEMO-123 type-check "
            "row. The 'Nx's lint includes tsc' claim was factually wrong."
        )
        assert "Nx's lint includes tsc" not in coder

    def test_writes_spring_boot_specs_when_framework_matches(self, workspace: Path):
        detection = json.dumps({
            "workspace_path": str(workspace),
            "project_type": "single-app",
            "monorepo_type": None,
            "targets": [{
                "target_path": ".",
                "language": "java",
                "framework": "spring-boot",
                "framework_version": "21",
                "package_manager": "maven",
                "libraries": [],
                "test_runner": None,
                "openapi_role": "producer",
            }],
            "kitt_yml_inventory": [],
            "detected_external_signals": [],
        })
        result = kitt_yml.write_spec_stubs(str(workspace), detection, ".")
        assert result.startswith("Wrote")
        assert "spring-boot" in result
        coder = (workspace / "specs" / "coder-spec.md").read_text(encoding="utf-8")
        # Spring-Boot-specific content shipped.
        assert "Maven" in coder or "mvn" in coder
        assert "Spring Boot" in coder

    def test_falls_back_to_generic_for_unknown_stack(self, workspace: Path):
        detection = json.dumps({
            "workspace_path": str(workspace),
            "project_type": "single-app",
            "monorepo_type": None,
            "targets": [{
                "target_path": ".",
                "language": "rust",
                "framework": None,
                "framework_version": None,
                "package_manager": "cargo",
                "libraries": [],
                "test_runner": None,
                "openapi_role": None,
            }],
            "kitt_yml_inventory": [],
            "detected_external_signals": [],
        })
        result = kitt_yml.write_spec_stubs(str(workspace), detection, ".")
        assert result.startswith("Wrote")
        assert "generic" in result
        # The generic fallback is the top-level skeleton with
        # ``[STACK: ...]`` markers, landed under the canonical name.
        coder = (workspace / "specs" / "coder-spec.md").read_text(encoding="utf-8")
        assert "[STACK:" in coder

    def test_refuses_to_overwrite_existing_spec(self, workspace: Path):
        specs_dir = workspace / "specs"
        specs_dir.mkdir()
        (specs_dir / "coder-spec.md").write_text("custom content", encoding="utf-8")
        result = kitt_yml.write_spec_stubs(
            str(workspace), self._angular_detection(workspace), "apps/example-app"
        )
        # The propose targets apps/example-app so the angular fallback
        # would pick angular; but the target_dir is the workspace
        # itself, so coder-spec.md already exists.
        assert result.startswith("Error")
        assert "already exists" in result
        # Existing content untouched.
        assert (specs_dir / "coder-spec.md").read_text(encoding="utf-8") == "custom content"

    def test_overwrite_true_replaces_specs(self, workspace: Path):
        specs_dir = workspace / "specs"
        specs_dir.mkdir()
        sentinel = "UNIQUE_TEST_SENTINEL_E3X4Z9"
        (specs_dir / "coder-spec.md").write_text(sentinel, encoding="utf-8")
        (specs_dir / "tester-spec.md").write_text(sentinel, encoding="utf-8")
        result = kitt_yml.write_spec_stubs(
            str(workspace),
            self._angular_detection(workspace),
            "apps/example-app",
            overwrite=True,
        )
        assert result.startswith("Wrote")
        new_coder = (specs_dir / "coder-spec.md").read_text(encoding="utf-8")
        assert sentinel not in new_coder
        assert "Angular" in new_coder


class TestStubWriters:
    """The two DEMO-123 stub writers that drop pack-shipped
    templates into a project at init time so role agents never have
    to filesystem-search for them. Each writer reads the project's
    ``kitt.yml`` to honor an operator-declared destination path and
    falls back to a sensible default.
    """

    # ------------------------------------------------------------------
    # write_tracking_doc_stub
    # ------------------------------------------------------------------

    def test_tracking_doc_stub_uses_default_when_yml_omits_path(self, workspace: Path):
        """No declared ``legacy-migration.tracking_doc`` -> default
        filename at the target root."""
        (workspace / "kitt.yml").write_text(
            "project:\n  slug: api\n", encoding="utf-8"
        )
        result = kitt_yml.write_tracking_doc_stub(str(workspace))
        assert result.startswith("Wrote")
        dest = workspace / "implementation-tracking.md"
        assert dest.is_file()
        assert "Implementation Tracking" in dest.read_text(encoding="utf-8")

    def test_tracking_doc_stub_honors_yml_declared_path(self, workspace: Path):
        """Operator-declared ``tracking_doc`` lands at the declared
        path. One migration project used ``CURRENT_REQUIREMENTS.md`` as its
        tracking doc filename; pin that this works."""
        (workspace / "kitt.yml").write_text(
            "project:\n  slug: example\n"
            "legacy-migration:\n"
            "  tracking_doc: CURRENT_REQUIREMENTS.md\n",
            encoding="utf-8",
        )
        result = kitt_yml.write_tracking_doc_stub(str(workspace))
        assert result.startswith("Wrote")
        assert (workspace / "CURRENT_REQUIREMENTS.md").is_file()
        assert not (workspace / "implementation-tracking.md").exists(), (
            "default should NOT be created when the yml declares a path"
        )

    def test_tracking_doc_stub_refuses_to_overwrite_by_default(
        self, workspace: Path
    ):
        (workspace / "kitt.yml").write_text(
            "project:\n  slug: api\n", encoding="utf-8"
        )
        (workspace / "implementation-tracking.md").write_text(
            "pre-existing content", encoding="utf-8"
        )
        result = kitt_yml.write_tracking_doc_stub(str(workspace))
        assert result.startswith("Error")
        assert "already exists" in result
        assert (workspace / "implementation-tracking.md").read_text(
            encoding="utf-8"
        ) == "pre-existing content"

    def test_tracking_doc_stub_overwrite_true_replaces(self, workspace: Path):
        (workspace / "kitt.yml").write_text(
            "project:\n  slug: api\n", encoding="utf-8"
        )
        (workspace / "implementation-tracking.md").write_text("old", encoding="utf-8")
        result = kitt_yml.write_tracking_doc_stub(str(workspace), overwrite=True)
        assert result.startswith("Wrote")
        new_content = (workspace / "implementation-tracking.md").read_text(
            encoding="utf-8"
        )
        assert "old" not in new_content
        assert "Implementation Tracking" in new_content

    def test_tracking_doc_stub_requires_kitt_yml(self, workspace: Path):
        """Init flow guarantees kitt.yml exists before the stub
        writers are called; if missing, fail loudly rather than write
        with default-everything assumptions."""
        result = kitt_yml.write_tracking_doc_stub(str(workspace))
        assert result.startswith("Error")
        assert "kitt.yml not found" in result

    def test_tracking_doc_stub_rejects_relative_target_dir(self):
        result = kitt_yml.write_tracking_doc_stub("relative/path")
        assert result.startswith("Error")
        assert "not absolute" in result

    # ------------------------------------------------------------------
    # write_handoff_contract_stub
    # ------------------------------------------------------------------

    def test_handoff_contract_stub_default_path(self, workspace: Path):
        (workspace / "kitt.yml").write_text(
            "project:\n  slug: api\n", encoding="utf-8"
        )
        result = kitt_yml.write_handoff_contract_stub(str(workspace))
        assert result.startswith("Wrote")
        assert (workspace / "frontend-handoff-contract.md").is_file()

    def test_handoff_contract_stub_honors_yml_path(self, workspace: Path):
        (workspace / "kitt.yml").write_text(
            "project:\n  slug: api\n"
            "legacy-migration:\n"
            "  handoff_contract: docs/handoff.md\n",
            encoding="utf-8",
        )
        result = kitt_yml.write_handoff_contract_stub(str(workspace))
        assert result.startswith("Wrote")
        # Subdirs auto-created.
        assert (workspace / "docs" / "handoff.md").is_file()

class TestRegister:
    def test_register_registers_expected_tools(self, fake_mcp):
        kitt_yml.register(fake_mcp)
        # Stub writers live in tools.stub_writers.
        assert sorted(fake_mcp.registered) == [
            "propose_kitt_yml",
            "write_kitt_yml",
            "write_spec_stubs",
        ]

    def test_stub_writers_register_registers_expected_tools(self, fake_mcp):
        from kitt.tools import stub_writers

        stub_writers.register(fake_mcp)
        # ``write_extracted_requirements_stub`` landed the
        # legacy-migration pack's template; neither crosses over.
        assert sorted(fake_mcp.registered) == [
            "write_handoff_contract_stub",
            "write_tracking_doc_stub",
        ]


class TestApiContractSummary:
    """``_summarize_kitt_yml`` forwards the ``api_contract`` section and
    reads the pre-rename ``openapi:`` section as an alias."""

    def _summary(self, workspace: Path, yml: str) -> dict[str, Any]:
        _write_fastapi_single_app(workspace)
        (workspace / "kitt.yml").write_text(yml, encoding="utf-8")
        detection = json.loads(detect_stack(str(workspace)))
        inventory = detection["kitt_yml_inventory"]
        assert len(inventory) == 1 and inventory[0]["parse_ok"]
        return inventory[0]["summary"]

    def test_graphql_contract_is_forwarded_with_kind(self, workspace: Path):
        summary = self._summary(
            workspace,
            "project: {slug: x}\n"
            "api_contract:\n"
            "  kind: graphql\n"
            "  spec_url: amplify/data/resource.ts\n"
            "  pinned_generator_version: aws-amplify 6.20.0\n",
        )
        assert summary["api_contract"] == {
            "kind": "graphql",
            "spec_url": "amplify/data/resource.ts",
            "pinned_generator_version": "aws-amplify 6.20.0",
        }

    def test_kind_none_stands_alone(self, workspace: Path):
        summary = self._summary(
            workspace, "project: {slug: x}\napi_contract:\n  kind: none\n"
        )
        assert summary["api_contract"] == {"kind": "none"}

    def test_kind_defaults_to_openapi(self, workspace: Path):
        summary = self._summary(
            workspace,
            "project: {slug: x}\napi_contract: {spec_url: /v3/api-docs}\n",
        )
        assert summary["api_contract"]["kind"] == "openapi"

    def test_legacy_openapi_section_is_read_as_alias(self, workspace: Path):
        summary = self._summary(
            workspace,
            "project: {slug: x}\n"
            "openapi:\n"
            "  spec_url: /v3/api-docs\n"
            "  pinned_generator_version: springdoc-openapi 2.7.0\n",
        )
        assert summary["api_contract"] == {
            "kind": "openapi",
            "spec_url": "/v3/api-docs",
            "pinned_generator_version": "springdoc-openapi 2.7.0",
            "legacy_section": "openapi",
        }
        assert "openapi" not in summary

    def test_api_contract_wins_over_legacy_section(self, workspace: Path):
        summary = self._summary(
            workspace,
            "project: {slug: x}\n"
            "openapi: {spec_url: /old}\n"
            "api_contract: {kind: graphql, spec_url: /new}\n",
        )
        assert summary["api_contract"]["spec_url"] == "/new"
        assert "legacy_section" not in summary["api_contract"]

    def test_absent_section_emits_nothing(self, workspace: Path):
        summary = self._summary(workspace, "project: {slug: x}\n")
        assert "api_contract" not in summary


# ---------------------------------------------------------------------------
# Workspace roots: a container of sibling projects with a ``workspace:`` file
# ---------------------------------------------------------------------------

_WORKSPACE_YML = (
    "workspace:\n"
    "  slug: myproduct\n"
    "  projects:\n"
    "    - path: backend\n"
    "      role: backend\n"
    "    - path: frontend\n"
    "      role: frontend\n"
)


class TestWriteKittYmlWorkspaceKind:
    def test_accepts_workspace_kind(self, workspace: Path):
        result = write_kitt_yml(str(workspace), _WORKSPACE_YML)
        assert result.startswith("Wrote")
        assert (workspace / "kitt.yml").read_text(encoding="utf-8") == _WORKSPACE_YML

    def test_rejects_yml_declaring_both_project_and_workspace(self, workspace: Path):
        result = write_kitt_yml(
            str(workspace), "project:\n  slug: a\n" + _WORKSPACE_YML
        )
        assert result.startswith("Error")
        assert "both" in result
        assert not (workspace / "kitt.yml").exists()

    def test_surfaces_classifier_warnings_on_success(self, workspace: Path):
        result = write_kitt_yml(
            str(workspace), _WORKSPACE_YML + "specs:\n  coder_spec: a.md\n"
        )
        assert result.startswith("Wrote")
        assert "Warning:" in result and "`specs`" in result
        assert (workspace / "kitt.yml").is_file()

    def test_no_warning_suffix_on_a_clean_file(self, workspace: Path):
        result = write_kitt_yml(str(workspace), _WORKSPACE_YML)
        assert result == f"Wrote {workspace / 'kitt.yml'}"

    def test_rejects_workspace_with_unknown_role(self, workspace: Path):
        result = write_kitt_yml(
            str(workspace),
            "workspace:\n  slug: p\n  projects:\n    - path: x\n      role: db\n",
        )
        assert result.startswith("Error")
        assert "role" in result


class TestSpecStubsRefuseAtWorkspaceRoot:
    def test_refuses_when_root_file_is_workspace_kind(self, workspace: Path):
        (workspace / "kitt.yml").write_text(_WORKSPACE_YML, encoding="utf-8")
        (workspace / "backend").mkdir()
        _write_fastapi_single_app(workspace / "backend")
        detection = detect_stack(str(workspace))
        result = kitt_yml.write_spec_stubs(str(workspace), detection, ".")
        assert result.startswith("Error")
        assert "workspace root" in result
        assert "backend" in result
        assert not (workspace / "specs").exists()

    def test_refuses_from_detection_alone_before_root_file_exists(
        self, workspace: Path
    ):
        """The init flow calls write_spec_stubs with a detection that may
        predate the root file landing; the detection's own verdict is enough."""
        (workspace / "backend").mkdir()
        _write_fastapi_single_app(workspace / "backend")
        detection = json.loads(detect_stack(str(workspace)))
        detection["project_type"] = "workspace"
        detection["workspace"] = {"members": [{"path": "backend"}]}
        result = kitt_yml.write_spec_stubs(str(workspace), json.dumps(detection), ".")
        assert result.startswith("Error")
        assert "backend" in result

    def test_member_target_still_gets_specs(self, workspace: Path):
        (workspace / "kitt.yml").write_text(_WORKSPACE_YML, encoding="utf-8")
        backend = workspace / "backend"
        backend.mkdir()
        _write_fastapi_single_app(backend)
        detection = detect_stack(str(workspace))
        result = kitt_yml.write_spec_stubs(str(backend), detection, "backend")
        assert result.startswith("Wrote")
        assert (backend / "specs" / "coder-spec.md").is_file()


class TestStubWritersRefuseAtWorkspaceRoot:
    def test_tracking_doc_stub_refuses(self, workspace: Path):
        (workspace / "kitt.yml").write_text(_WORKSPACE_YML, encoding="utf-8")
        result = kitt_yml.write_tracking_doc_stub(str(workspace))
        assert result.startswith("Error")
        assert "workspace kitt.yml" in result
        assert "backend, frontend" in result
        assert not (workspace / "implementation-tracking.md").exists()

    def test_handoff_contract_stub_refuses(self, workspace: Path):
        (workspace / "kitt.yml").write_text(_WORKSPACE_YML, encoding="utf-8")
        result = kitt_yml.write_handoff_contract_stub(str(workspace))
        assert result.startswith("Error")
        assert "workspace kitt.yml" in result
        assert not (workspace / "frontend-handoff-contract.md").exists()

    def test_stub_writers_reject_invalid_project_file(self, workspace: Path):
        (workspace / "kitt.yml").write_text("existing: true\n", encoding="utf-8")
        result = kitt_yml.write_tracking_doc_stub(str(workspace))
        assert result.startswith("Error")
        assert "project" in result


def _write_angular_consumer(app: Path) -> None:
    """A standalone Angular app that consumes an OpenAPI contract."""
    app.mkdir(parents=True, exist_ok=True)
    (app / "package.json").write_text(
        json.dumps({
            "name": "ui",
            "dependencies": {"@angular/core": "^21.0.0"},
            "devDependencies": {
                "@openapitools/openapi-generator-cli": "^7.21.0",
                "vitest": "^1.0.0",
            },
        }),
        encoding="utf-8",
    )


def _classify(text: str) -> KittYmlInfo:
    return classify_kitt_yml_data(yaml.safe_load(text))


class TestYamlScalar:
    @pytest.mark.parametrize(
        "value",
        ["backend", "apps/api", "2024", "1.0", "true", "no", "null", "on", "Yes",
         "- x", "a ", "api: v2", "#hash", "x\ty"],
    )
    def test_round_trips_through_the_parser_as_the_same_string(self, value: str):
        emitted = kitt_yml._yaml_scalar(value)
        assert yaml.safe_load(f"k: {emitted}")["k"] == value

    def test_plain_names_stay_unquoted(self):
        assert kitt_yml._yaml_scalar("backend") == "backend"
        assert kitt_yml._yaml_scalar("apps/api-v2") == "apps/api-v2"


class TestInferMemberRole:
    def test_contract_producer_is_backend_regardless_of_framework(self):
        assert kitt_yml._infer_member_role(
            {"target_path": "svc", "openapi_role": "producer", "framework": "angular"}
        ) == ("backend", None)

    def test_contract_consumer_is_frontend_regardless_of_framework(self):
        assert kitt_yml._infer_member_role(
            {"target_path": "svc", "openapi_role": "consumer", "framework": "fastapi"}
        ) == ("frontend", None)

    @pytest.mark.parametrize("framework", ["spring-boot", "fastapi", "flask", "django"])
    def test_backend_frameworks(self, framework: str):
        assert kitt_yml._infer_member_role(
            {"target_path": "x", "framework": framework}
        ) == ("backend", None)

    @pytest.mark.parametrize("framework", ["angular", "react", "vue", "next"])
    def test_frontend_frameworks(self, framework: str):
        assert kitt_yml._infer_member_role(
            {"target_path": "x", "framework": framework}
        ) == ("frontend", None)

    @pytest.mark.parametrize("framework", ["turbo-jam", None])
    def test_static_sites_are_frontend_whatever_their_test_runner(
        self, framework: str | None
    ):
        assert kitt_yml._infer_member_role(
            {
                "target_path": "site",
                "language": "html",
                "framework": framework,
                "test_runner": "playwright",
            }
        ) == ("frontend", None)

    def test_test_runner_without_framework_is_tests(self):
        assert kitt_yml._infer_member_role(
            {"target_path": "checks", "framework": None, "test_runner": "playwright"}
        ) == ("tests", None)

    @pytest.mark.parametrize("name", ["tests", "e2e", "QA", "acceptance"])
    def test_test_suite_directory_names_are_tests(self, name: str):
        assert kitt_yml._infer_member_role({"target_path": f"a/{name}"}) == ("tests", None)

    def test_unknown_is_other_with_a_todo(self):
        role, todo = kitt_yml._infer_member_role({"target_path": "tool", "language": "rust"})
        assert role == "other"
        assert todo is not None and "could not infer" in todo


class TestProposeWorkspaceYml:
    def test_dot_target_on_container_proposes_workspace_yml(self, workspace: Path):
        (workspace / "backend").mkdir()
        _write_spring_boot(workspace / "backend")
        _write_angular_consumer(workspace / "frontend")
        detection = detect_stack(str(workspace))
        assert json.loads(detection)["project_type"] == "container"

        proposed = propose_kitt_yml(detection, ".")

        assert not proposed.startswith("Error"), proposed
        assert "WORKSPACE file" in proposed
        info = _classify(proposed)
        assert info.kind == "workspace"
        assert info.workspace is not None
        assert info.workspace.slug == "ws"
        roles = {m.path: m.role for m in info.workspace.members}
        assert roles == {"backend": "backend", "frontend": "frontend"}
        # Gates are per project; the workspace file proposes none.
        assert "crew" not in yaml.safe_load(proposed)

    def test_bare_repo_named_like_a_test_suite_gets_the_tests_role(self, workspace: Path):
        e2e = workspace / "e2e"
        e2e.mkdir()
        (e2e / ".git").mkdir()
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        info = _classify(proposed)
        assert info.workspace is not None
        assert info.workspace.members[0].path == "e2e"
        assert info.workspace.members[0].role == "tests"
        assert "TODO: could not infer" not in proposed

    def test_unknown_stack_member_gets_other_with_todo(self, workspace: Path):
        tool = workspace / "tool"
        tool.mkdir()
        (tool / "Cargo.toml").write_text('[package]\nname = "tool"\n', encoding="utf-8")
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        info = _classify(proposed)
        assert info.workspace is not None
        assert info.workspace.members[0].role == "other"
        assert "role: other  # TODO" in proposed

    def test_existing_workspace_keeps_declared_roles_and_flags_gaps(
        self, workspace: Path
    ):
        (workspace / "backend").mkdir()
        _write_spring_boot(workspace / "backend")
        docs = workspace / "docs-site"
        docs.mkdir()
        (docs / "package.json").write_text(json.dumps({"name": "docs"}), encoding="utf-8")
        (workspace / "kitt.yml").write_text(
            "workspace:\n"
            "  slug: declared-slug\n"
            "  name: Declared Name\n"
            "  projects:\n"
            "    - path: backend\n"
            "      slug: the-api\n"
            "      role: tests\n"  # deliberately not what inference would say
            "    - path: gone\n",
            encoding="utf-8",
        )
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")

        info = _classify(proposed)
        assert info.kind == "workspace", proposed
        assert info.workspace is not None
        assert info.workspace.slug == "declared-slug"
        assert info.workspace.name == "Declared Name"
        members = {m.path: m for m in info.workspace.members}
        assert members["backend"].role == "tests"
        assert members["backend"].slug == "the-api"
        # The undeclared child is offered with a TODO; the missing one is commented.
        assert members["docs-site"].role == "other"
        assert "not declared" in proposed
        assert "# - path: gone" in proposed
        assert "gone" not in [m.path for m in info.workspace.members]

    def test_dot_target_on_single_app_still_proposes_project_yml(self, workspace: Path):
        _write_fastapi_single_app(workspace)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        assert _classify(proposed).kind == "project"

    def test_member_target_on_workspace_proposes_project_yml(self, workspace: Path):
        (workspace / "backend").mkdir()
        _write_fastapi_single_app(workspace / "backend")
        (workspace / "kitt.yml").write_text(
            "workspace:\n  slug: p\n  projects:\n    - path: backend\n", encoding="utf-8"
        )
        proposed = propose_kitt_yml(detect_stack(str(workspace)), "backend")
        info = _classify(proposed)
        assert info.kind == "project"
        assert yaml.safe_load(proposed)["project"]["slug"] == "backend"

    def test_quotes_a_member_path_that_needs_quoting(self, workspace: Path):
        odd = workspace / "api: v2"
        odd.mkdir()
        _write_fastapi_single_app(odd)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        info = _classify(proposed)
        assert info.kind == "workspace", proposed
        assert info.workspace is not None
        assert info.workspace.members[0].path == "api: v2"

    def test_members_named_like_yaml_values_round_trip(self, workspace: Path):
        for name in ("2024", "true"):
            (workspace / name).mkdir()
            _write_fastapi_single_app(workspace / name)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        assert write_kitt_yml(str(workspace), proposed).startswith("Wrote"), proposed
        info = _classify(proposed)
        assert info.workspace is not None
        assert sorted(m.path for m in info.workspace.members) == ["2024", "true"]

    def test_refuses_when_every_declared_member_is_missing(self, workspace: Path):
        (workspace / "kitt.yml").write_text(
            "workspace:\n  slug: p\n  projects:\n    - path: gone\n", encoding="utf-8"
        )
        result = propose_kitt_yml(detect_stack(str(workspace)), ".")
        assert result.startswith("Error")
        assert "gone" in result

    def test_container_round_trip_then_detects_as_workspace(self, workspace: Path):
        (workspace / "backend").mkdir()
        _write_spring_boot(workspace / "backend")
        _write_angular_consumer(workspace / "frontend")
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")

        assert write_kitt_yml(str(workspace), proposed).startswith("Wrote")

        after = json.loads(detect_stack(str(workspace)))
        assert after["project_type"] == "workspace"
        assert [m["path"] for m in after["workspace"]["members"]] == ["backend", "frontend"]


class TestApiContractDefaultsForEveryFramework:
    """The crew refuses to run without ``api_contract``; a proposal never omits it."""

    def test_frontend_without_a_generator_still_gets_a_block(self, workspace: Path):
        (workspace / "package.json").write_text(
            json.dumps({"name": "ui", "dependencies": {"@angular/core": "^21.0.0"}}),
            encoding="utf-8",
        )
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["api_contract"]["kind"] == "openapi"
        assert parsed["api_contract"]["spec_url"] is None
        assert parsed["api_contract"]["pinned_generator_version"] == "openapi-generator-cli TODO"
        assert "No OpenAPI client generator found" in proposed

    def test_fastapi_defaults_to_its_served_document(self, workspace: Path):
        _write_fastapi_single_app(workspace)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["api_contract"]["spec_url"] == "/openapi.json"
        assert parsed["api_contract"]["pinned_generator_version"] == "fastapi TODO"

    @pytest.mark.parametrize("framework", ["flask", "django"])
    def test_other_backends_get_a_todo_block(self, workspace: Path, framework: str):
        (workspace / "requirements.txt").write_text(f"{framework}==3.0\n", encoding="utf-8")
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["api_contract"]["spec_url"] is None
        assert parsed["api_contract"]["pinned_generator_version"] == "TODO"
        assert "owns the API contract" in proposed

    def test_unrecognised_stack_gets_no_block(self, workspace: Path):
        (workspace / "Cargo.toml").write_text('[package]\nname = "tool"\n', encoding="utf-8")
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        assert "api_contract" not in yaml.safe_load(proposed)


# ---------------------------------------------------------------------------
# Static sites: Turbo JAM (``api_contract.kind: none``) and plain HTML
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_turbo_jam_site(workspace: Path, *, package_json: bool = False) -> None:
    (workspace / "index.html").write_text(
        '<!doctype html><html><head><script type="module" '
        'src="vendor/turbo.es2017-esm.js"></script></head><body></body></html>\n',
        encoding="utf-8",
    )
    vendor = workspace / "vendor"
    vendor.mkdir()
    (vendor / "turbo.es2017-esm.js").write_text("/*!\nTurbo 8.0.4\n */\n", encoding="utf-8")
    if package_json:
        (workspace / "package.json").write_text(
            json.dumps({"name": "site", "devDependencies": {"@playwright/test": "^1.50.0"}}),
            encoding="utf-8",
        )


class TestTurboJamProposal:
    def test_api_contract_is_kind_none_with_its_note(self, workspace: Path):
        _write_turbo_jam_site(workspace)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["api_contract"] == {"kind": "none"}
        assert "A static site has no API contract" in proposed
        assert "TODO: Set `spec_url`" not in proposed

    def test_roots_and_build_file_without_package_json(self, workspace: Path):
        _write_turbo_jam_site(workspace)
        parsed = yaml.safe_load(propose_kitt_yml(detect_stack(str(workspace)), "."))
        assert parsed["project"]["target_source_root"] == "."
        assert parsed["project"]["test_root"] == "tests"
        assert parsed["project"]["build_file"] == "index.html"

    def test_build_file_is_package_json_when_present(self, workspace: Path):
        _write_turbo_jam_site(workspace, package_json=True)
        parsed = yaml.safe_load(propose_kitt_yml(detect_stack(str(workspace)), "."))
        assert parsed["project"]["build_file"] == "package.json"
        assert parsed["project"]["test_root"] == "tests"
        assert parsed["api_contract"] == {"kind": "none"}

    def test_member_role_is_frontend(self, workspace: Path):
        site = workspace / "site"
        site.mkdir()
        _write_turbo_jam_site(site, package_json=True)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["workspace"]["projects"] == [
            {"path": "site", "slug": "site", "role": "frontend"}
        ]

    def test_kind_none_round_trips_through_write_and_summary(self, workspace: Path):
        _write_turbo_jam_site(workspace)
        proposed = propose_kitt_yml(detect_stack(str(workspace)), ".")
        assert write_kitt_yml(str(workspace), proposed).startswith("Wrote")
        on_disk = yaml.safe_load((workspace / "kitt.yml").read_text(encoding="utf-8"))
        assert on_disk["api_contract"] == {"kind": "none"}
        inventory = json.loads(detect_stack(str(workspace)))["kitt_yml_inventory"]
        assert inventory[0]["summary"]["api_contract"] == {"kind": "none"}

    def test_spec_stubs_come_from_the_turbo_jam_templates(self, workspace: Path):
        _write_turbo_jam_site(workspace)
        result = kitt_yml.write_spec_stubs(
            str(workspace), detect_stack(str(workspace)), "."
        )
        assert result.startswith("Wrote"), result
        assert "stack: turbo-jam" in result
        by_stack = _REPO_ROOT / "catalog" / "crew" / "templates" / "by-stack" / "turbo-jam"
        for name in ("coder-spec.md", "tester-spec.md"):
            assert (workspace / "specs" / name).read_text(encoding="utf-8") == (
                (by_stack / name).read_text(encoding="utf-8")
            )


class TestPlainStaticSiteProposal:
    def test_plain_site_gets_generic_specs_and_a_kind_none_contract(self, workspace: Path):
        """A plain site has no API either; without the block the crew stops at setup."""
        (workspace / "index.html").write_text("<!doctype html><html></html>\n", encoding="utf-8")
        detection = detect_stack(str(workspace))
        proposed = propose_kitt_yml(detection, ".")
        parsed = yaml.safe_load(proposed)
        assert parsed["project"]["target_source_root"] == "."
        assert parsed["project"]["test_root"] == "tests"
        assert parsed["project"]["build_file"] == "index.html"
        assert parsed["api_contract"] == {"kind": "none"}
        assert "A static site has no API contract" in proposed
        result = kitt_yml.write_spec_stubs(str(workspace), detection, ".")
        assert result.startswith("Wrote")
        assert "stack: generic" in result

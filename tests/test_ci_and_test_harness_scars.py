#!/usr/bin/env python3
"""Hermetic contract tests for CI, parallel testing, and toolchain hygiene guidance and scars (GH-672).

Verifies skills/makeflow/references/15_ci_and_test_harness_engineering.md,
SKILL.md linking and context budget, 02_archaeology_and_planning.md three-tier
conditional routing, 04_testing_isolation.md Parallel-Safe Test Invariants,
polyglot Parallel Test commands, docs cross-links, and universal bundled scars
in skills/makeflow/data/scars_registry.db (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-TEST-0050).
"""

import json
import os
import re
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.gates.plugin_gates import check_plugin_files, check_skill_budget
from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    check_scars_db_parity,
    validate_scar_json_record,
)
from lib.scars.candidate import count_words_in_sentence, split_into_sentences
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
)

UNIVERSAL_SCARS_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars", "universal"
)
SCARS_JSON_DIR = os.path.join(REPO_ROOT, "skills", "makeflow", "data", "scars")
UPSTREAM_JSON_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars_upstream"
)

CI_MANUAL_PATH = os.path.join(
    REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "15_ci_and_test_harness_engineering.md",
)
SKILL_MD_PATH = os.path.join(REPO_ROOT, "skills", "makeflow", "SKILL.md")
ARCHAEOLOGY_MANUAL_PATH = os.path.join(
    REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "02_archaeology_and_planning.md",
)
ISOLATION_MANUAL_PATH = os.path.join(
    REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "04_testing_isolation.md",
)
POLYGLOT_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot"
)

_CONTRACTION_RE = re.compile(
    r"\b(?:don't|doesn't|didn't|won't|can't|isn't|aren't|wasn't|weren't|"
    r"haven't|hasn't|hadn't|wouldn't|shouldn't|couldn't|it's|that's|"
    r"there's|let's|you're|we're|they're)\b",
    re.IGNORECASE,
)

POLYGLOT_PARALLEL_TEST_EXPECTATIONS = {
    "bash_shell.md": "bats --jobs",
    "c.md": "ctest",
    "cpp.md": "ctest",
    "csharp.md": "dotnet test",
    "dart_flutter.md": "flutter test -j",
    "dotnet.md": "dotnet test",
    "elixir.md": "mix test",
    "go.md": "go test -race -p <N> -parallel <N> ./...",
    "java.md": "gradlew test --parallel",
    "javascript.md": "vitest run",
    "julia.md": "Pkg.test()",
    "kotlin.md": "gradlew test --parallel",
    "odin.md": "ODIN_TEST_THREADS",
    "perl.md": "prove -j",
    "php.md": "pest --parallel",
    "postgresql.md": "pg_prove -j",
    "python.md": "pytest -n auto --dist worksteal",
    "r.md": 'TESTTHAT_CPUS=<N> Rscript -e "testthat::test_local()"',
    "ruby.md": "parallel_rspec",
    "rust.md": "cargo nextest run",
    "scala.md": "sbt test",
    "sql.md": "dbt test --threads",
    "swift.md": "swift test --parallel",
    "typescript.md": "vitest run",
}


def _extract_standard_commands_section(markdown_text: str) -> str:
  """Extracts the ``## 2. Standard Commands`` section from a polyglot guide."""
  match = re.search(
      r"^## 2\. Standard Commands\s*$(.*?)(?=^## |\Z)",
      markdown_text,
      flags=re.MULTILINE | re.DOTALL,
  )
  return match.group(1) if match else ""


class TestCiManualHooksAndPolyglotCommands(unittest.TestCase):
  """Verify 15_ci_and_test_harness_engineering.md, routing docs, and polyglot commands (GH-672)."""

  def test_ci_manual_covers_stage_one_stage_two_and_forge_examples(self) -> None:
    """15_ci_and_test_harness_engineering.md covers both ladder stages and forge examples."""
    self.assertTrue(os.path.isfile(CI_MANUAL_PATH))
    with open(CI_MANUAL_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()

    for required_token in (
        "# 15. CI and Test Harness Engineering",
        "### Stage 1: Day-1 Defaults",
        "### Stage 2: Scale-Up Patterns",
        "127.0.0.1:0",
        "static-and-validate",
        "hashFiles(",
        "Dependabot",
        "Renovate",
        "Longest Processing Time (LPT)",
        "fail-fast: false",
        "TIMINGS=10",
        "OSError",
        "UnicodeDecodeError",
        "if: always()",
        "min(affinity_cpus, cap)",
        "SCAR-SYS-0008",
        "GitLab CI",
        "Forgejo Actions",
        "GitHub Actions",
        "SCAR-CI-0023",
        "SCAR-CI-0024",
        "SCAR-STORAGE-0018",
        "SCAR-TEST-0051",
        'category="CI"',
    ):
      with self.subTest(required_token=required_token):
        self.assertIn(required_token, content)

  def test_renovate_snippet_uses_valid_manager_specific_matchers(self) -> None:
    """Grouped Renovate snippet parses as JSON with valid per-manager matchers (BLOCKER-1)."""
    with open(CI_MANUAL_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()
    match = re.search(
        r"### Grouped Renovate Configuration.*?```json\s*(.*?)\s*```",
        content,
        flags=re.DOTALL,
    )
    self.assertIsNotNone(match, "Missing Grouped Renovate JSON block")
    assert match is not None
    parsed = json.loads(match.group(1))
    rules = parsed.get("packageRules", [])
    self.assertGreaterEqual(len(rules), 4)

    by_manager = {}
    for rule in rules:
      self.assertEqual(rule.get("groupName"), "ci-and-dev-tooling")
      managers = rule.get("matchManagers", [])
      self.assertEqual(
          len(managers),
          1,
          f"Each Renovate rule must scope one manager for clean matcher parity: {rule}",
      )
      by_manager[managers[0]] = rule

    self.assertEqual(
        by_manager["github-actions"].get("matchDepTypes"), ["action"]
    )
    self.assertEqual(by_manager["npm"].get("matchDepTypes"), ["devDependencies"])
    self.assertEqual(
        by_manager["cargo"].get("matchDepTypes"), ["dev-dependencies"]
    )
    self.assertIn(
        "requirements-dev.txt",
        by_manager["pip_requirements"].get("matchFileNames", []),
    )
    self.assertNotIn("matchDepTypes", by_manager["pip_requirements"])

  def test_ci_manual_prose_obeys_simple_english_rules(self) -> None:
    """Prose lines obey Simple English limits (<=20 words procedural, <=25 descriptive)."""
    with open(CI_MANUAL_PATH, "r", encoding="utf-8") as handle:
      lines = handle.read().splitlines()

    in_fence = False
    in_procedural_list = False
    checked = 0
    for line_no, raw_line in enumerate(lines, start=1):
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or stripped.startswith("#") or stripped.startswith("|"):
        in_procedural_list = False
        continue
      if not stripped:
        in_procedural_list = False
        continue
      is_list_item = bool(re.match(r"^(?:[-*]|\d+\.)\s+", stripped))
      is_indented_cont = raw_line.startswith("   ") and in_procedural_list
      is_procedural = is_list_item or is_indented_cont
      if is_list_item:
        in_procedural_list = True
      elif not is_indented_cont:
        in_procedural_list = False
      word_limit = 20 if (is_procedural or line_no == 4) else 25
      prose = re.sub(r"^(?:[-*]|\d+\.)\s+", "", stripped)
      prose_no_code = re.sub(r"`[^`]+`", "code", prose)
      self.assertNotIn(";", prose_no_code, f"line {line_no} semicolon: {prose}")
      self.assertNotIn(
          "\u2014", prose_no_code, f"line {line_no} em-dash: {prose}"
      )
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_no_code),
          f"line {line_no} contraction: {prose}",
      )
      for sent in split_into_sentences(prose):
        checked += 1
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            word_limit,
            f"15_ci_and_test_harness_engineering.md:{line_no} exceeds {word_limit} words ({wc}): {sent}",
        )
    self.assertGreater(checked, 10)

  def test_skill_md_links_ci_manual_and_passes_budget_and_plugin_gates(
      self,
  ) -> None:
    """SKILL.md links 15_ci_and_test_harness_engineering.md within the byte ceiling."""
    with open(SKILL_MD_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()
    self.assertIn("./references/15_ci_and_test_harness_engineering.md", content)
    self.assertIsNone(check_plugin_files(REPO_ROOT))
    self.assertIsNone(check_skill_budget(REPO_ROOT))

  def test_archaeology_manual_includes_three_tier_conditional_ci_routing(
      self,
  ) -> None:
    """02_archaeology_and_planning.md routes CI manual conditionally with three-tier posture."""
    with open(ARCHAEOLOGY_MANUAL_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()
    for token in (
        "15_ci_and_test_harness_engineering.md",
        "database_migrations.md",
        "11_polyglot_monorepos.md",
        "Stage 1",
        "Stage 2",
        "follow-up ticket",
    ):
      with self.subTest(token=token):
        self.assertIn(token, content)

  def test_testing_isolation_manual_includes_parallel_safe_invariants(
      self,
  ) -> None:
    """04_testing_isolation.md includes concise Parallel-Safe Test Invariants subsection."""
    with open(ISOLATION_MANUAL_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()
    for token in (
        "Parallel-Safe Test Invariants",
        "127.0.0.1:0",
        "15_ci_and_test_harness_engineering.md",
        "SCAR-TEST-0051",
    ):
      with self.subTest(token=token):
        self.assertIn(token, content)

  def test_docs_and_monorepo_manual_cross_link_ci_manual(self) -> None:
    """11_polyglot_monorepos.md, docs/index.md, and docs/polyglot.md link the CI manual."""
    for rel in (
        "skills/makeflow/references/11_polyglot_monorepos.md",
        "docs/index.md",
        "docs/polyglot.md",
    ):
      with self.subTest(rel=rel):
        with open(os.path.join(REPO_ROOT, rel), "r", encoding="utf-8") as fh:
          self.assertIn("15_ci_and_test_harness_engineering.md", fh.read())

  def test_supported_polyglot_guides_include_parallel_test_command(self) -> None:
    """All 24 polyglot guides with verified parallel runners define Parallel Test without fabricated flags."""
    for filename, expected_cmd in sorted(
        POLYGLOT_PARALLEL_TEST_EXPECTATIONS.items()
    ):
      with self.subTest(filename=filename):
        guide_path = os.path.join(POLYGLOT_DIR, filename)
        self.assertTrue(os.path.isfile(guide_path), f"Missing {guide_path}")
        with open(guide_path, "r", encoding="utf-8") as handle:
          section = _extract_standard_commands_section(handle.read())
        self.assertTrue(
            section, f"{filename} missing ## 2. Standard Commands section"
        )
        parallel_lines = [
            line
            for line in section.splitlines()
            if line.strip().startswith("- Parallel Test:")
        ]
        self.assertEqual(
            len(parallel_lines),
            1,
            f"{filename} must define exactly one '- Parallel Test:' command",
        )
        self.assertIn(expected_cmd, parallel_lines[0])

    # Regression checks for Round 1 BLOCKER-2 and BLOCKER-3
    with open(os.path.join(POLYGLOT_DIR, "r.md"), "r", encoding="utf-8") as fh:
      self.assertNotIn("parallel = TRUE", fh.read())
    with open(os.path.join(POLYGLOT_DIR, "nim.md"), "r", encoding="utf-8") as fh:
      nim_section = _extract_standard_commands_section(fh.read())
      self.assertNotIn("--jobs:", nim_section)
      self.assertNotIn("- Parallel Test:", nim_section)


CI_AND_TEST_HARNESS_SCAR_SPECS = (
    ScarContractSpec(
        scar_id="SCAR-CI-0023",
        title="Serial CI Monolith and Brittle Per-Shard Branch Protection",
        category="CI",
        category_slug="ci",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40, 70),
        has_circuit_breaker=True,
        trigger_queries=(
            "github actions matrix sharding",
            "branch protection aggregator job",
            "longest processing time shard",
        ),
        expected_license="MIT",
        require_reference=False,
        exclude_categories=(),
        min_keywords=10,
        max_keywords=12,
    ),
    ScarContractSpec(
        scar_id="SCAR-CI-0024",
        title="Unpinned CI Tooling Breaking Cache Parity and Stale Pin Drift",
        category="CI",
        category_slug="ci",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40, 70),
        has_circuit_breaker=True,
        trigger_queries=(
            "pin ci dev tools",
            "github actions cache hashFiles",
            "dependabot grouped updates",
        ),
        expected_license="MIT",
        require_reference=False,
        exclude_categories=(),
        min_keywords=10,
        max_keywords=12,
    ),
    ScarContractSpec(
        scar_id="SCAR-STORAGE-0018",
        title="Optional Optimization and Timing Manifests Must Degrade Gracefully on Corruption",
        category="STORAGE",
        category_slug="storage",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "optional timing manifest loader",
            "test timings json manifest",
            "best effort cache fallback",
        ),
        expected_license="MIT",
        require_reference=False,
        exclude_categories=("WORKFLOW",),
        min_keywords=10,
        max_keywords=12,
    ),
    ScarContractSpec(
        scar_id="SCAR-TEST-0051",
        title="Parallel-Unsafe Test State and Unbounded Worker Fan-Out",
        category="TEST",
        category_slug="test",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "parallel unit test runner",
            "cpu affinity test workers",
            "ephemeral loopback port binding",
        ),
        expected_license="MIT",
        require_reference=False,
        exclude_categories=("WORKFLOW",),
        min_keywords=10,
        max_keywords=12,
    ),
)


class TestCiAndTestHarnessUniversalScars(unittest.TestCase):
  """Verify JSON source files, SQLite rows, FTS5 recall, and sync survival for GH-672 scars."""

  def test_scar_json_files_exist_with_canonical_keys_and_pass_validation(
      self,
  ) -> None:
    """All four universal scar JSON files exist in canonical order and validate cleanly."""
    for spec in CI_AND_TEST_HARNESS_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        json_path = os.path.join(UNIVERSAL_SCARS_DIR, f"{spec.scar_id}.json")
        self.assertTrue(os.path.isfile(json_path), f"Missing {json_path}")
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(tuple(record.keys()), CANONICAL_SCAR_JSON_FIELDS)
        errors = validate_scar_json_record(
            record, file_path=json_path, scars_dir=SCARS_JSON_DIR
        )
        self.assertEqual(errors, [], f"{spec.scar_id} validation failed: {errors}")

  def test_compiled_sqlite_rows_satisfy_contract_and_negative_falsification(
      self,
  ) -> None:
    """Compiled SQLite rows pass full contract checks and reject mutated variants."""
    for spec in CI_AND_TEST_HARNESS_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_row_contract(self, BUNDLED_SCARS_DB, spec)
        assert_scar_negative_falsification(self, BUNDLED_SCARS_DB, spec.scar_id)

  def test_fts5_and_mcp_queries_recall_all_four_scars(self) -> None:
    """Targeted query_scars and MCP workflow_query_scars calls surface each scar."""
    for spec in CI_AND_TEST_HARNESS_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec)
        args = {
            "query": spec.trigger_queries[0],
            "language": "universal",
            "workflowPhase": "Target 20: plan",
            "dbPath": BUNDLED_SCARS_DB,
            "refreshLoaded": True,
        }
        if spec.exclude_categories:
          args["excludeCategories"] = list(spec.exclude_categories)
        resp = mcp_server.handle_tools_call(
            77, "workflow_query_scars", args
        )
        self.assertFalse(resp["result"].get("isError"), resp)
        payload = json.loads(resp["result"]["content"][0]["text"])
        found_ids = {item["id"] for item in payload.get("scars", ())}
        self.assertIn(spec.scar_id, found_ids)

  def test_bundled_scars_parity_and_upstream_sync_survival(self) -> None:
    """JSON trees match scars_registry.db 1-to-1 and survive isolated upstream sync."""
    report = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        scars_dir=SCARS_JSON_DIR,
        upstream_dir=UPSTREAM_JSON_DIR,
    )
    self.assertTrue(report.in_sync, report.to_dict())
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in CI_AND_TEST_HARNESS_SCAR_SPECS],
    )


if __name__ == "__main__":
  unittest.main()

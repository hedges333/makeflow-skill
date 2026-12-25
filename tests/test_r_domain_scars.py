#!/usr/bin/env python3
"""Hermetic contract tests for R synthetic scars and idiomatic defaults (GH-468).

Verifies skills/makeflow/references/polyglot/r.md strict static-analysis
defaults, Testable Script Pattern (Runner), Idiomatic Design Defaults, and
curated permissive lookup links, docs/polyglot.md synchronization, all 47 R
per-scar JSON files under skills/makeflow/data/scars/r/, bundled SQLite
registry compilation parity, Simple English/probe/keyword/SPDX provenance
contracts, negative falsification, happy-path FTS5 and MCP workflow_query_scars
recall, cross-language isolation, and isolated upstream sync survival
(SCAR-TEST-0008, SCAR-ARCH-0005, SCAR-LANG-PYTHON-DB-0001).
"""

import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
import urllib.parse

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    check_scars_db_parity,
    validate_scar_json_record,
)
from lib.scars.candidate import (
    _CONTRACTION_RE,
    ScarCandidateValidator,
    count_words_in_sentence,
    split_into_sentences,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import (
    init_scars_db_schema,
    query_scars,
    upsert_scar,
    validate_provenance_fields,
)
from lib.scars.spans import _strip_protected_and_inline_code
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_all_scar_rows_readonly,
    fetch_scar_row_readonly,
)

R_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "r.md"
)
POLYGLOT_DOC_PATH = os.path.join(_REPO_ROOT, "docs", "polyglot.md")
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
R_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "r")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Subsetting, Data Frames, and Vector Safety",
    "### Types, Factors, Missing Values, and Comparisons",
    "### Tidy Evaluation, Functions, and Pipes",
    "### Error Handling, Cleanup, and Scoped State",
    "### Performance, Memory, and Vectorization",
    "### Package Structure, Namespaces, and Reproducibility",
    "### Security, Subprocesses, HTTP, and Paths",
    "### Testing, Mocking, and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://style.tidyverse.org/",
    "https://lintr.r-lib.org/reference/index.html",
    "https://rlang.r-lib.org/reference/topic-data-mask.html",
    "https://vctrs.r-lib.org/articles/stability.html",
    "https://tibble.tidyverse.org/articles/invariants.html",
    "https://dplyr.tidyverse.org/articles/programming.html",
    "https://purrr.tidyverse.org/reference/map.html",
    "https://readr.tidyverse.org/reference/read_delim.html",
    "https://lubridate.tidyverse.org/reference/force_tz.html",
    "https://withr.r-lib.org/articles/changing-and-restoring-state.html",
    "https://testthat.r-lib.org/reference/local_mocked_bindings.html",
    "https://processx.r-lib.org/reference/run.html",
    "https://fs.r-lib.org/reference/path_math.html",
    "https://httr2.r-lib.org/reference/req_retry.html",
    "https://rstudio.github.io/renv/articles/renv.html",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "r inferno",
    "advanced r",
    "writing r extensions",
    "r language definition",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _r_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled R scar.

  Args:
    scar_id: Canonical SCAR-LANG-R-* identifier.
    category: Canonical uppercase domain category code.
    mf_targets: Expected Makeflow integer target tuple.
    expected_license: Expected permissive SPDX license identifier.
    trigger_queries: Happy-path FTS5 query strings expected to recall the scar.
    has_circuit_breaker: Whether circuit_breaker must be non-empty.

  Returns:
    Immutable ScarContractSpec instance.
  """
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("r",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=(),
      min_keywords=8,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


R_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # DATA (10)
    _r_spec(
        "SCAR-LANG-R-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("r matrix subsetting", "drop equals FALSE"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("r dollar operator extraction", "warnPartialMatchDollar"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("vctrs::vec_recycle_common", "strict vector recycling"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("base r logical subsetting", "handle NA in row filter"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("r factor to numeric", "as.character before as.numeric"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("r sapply iteration", "vapply FUN.VALUE"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0007",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("seq_len count loop", "empty data frame loop r"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0008",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("sample function length one", "sample.int indexing r"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0009",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("dplyr group_by summarise", "dplyr groups drop"),
    ),
    _r_spec(
        "SCAR-LANG-R-DATA-0010",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("join relationship many-to-one", "na_matches never dplyr"),
    ),
    # TYPE (5)
    _r_spec(
        "SCAR-LANG-R-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("inherits s3 class r", "class_equals_linter"),
    ),
    _r_spec(
        "SCAR-LANG-R-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("ifelse Date POSIXct r", "dplyr::if_else"),
    ),
    _r_spec(
        "SCAR-LANG-R-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("scalar logical guard r", "rlang::is_bool"),
    ),
    _r_spec(
        "SCAR-LANG-R-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("vctrs::vec_c", "combine heterogeneous vectors r"),
    ),
    _r_spec(
        "SCAR-LANG-R-TYPE-0005",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("readr read_csv schema", "readr::problems"),
    ),
    # MATH (3)
    _r_spec(
        "SCAR-LANG-R-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "MIT",
        ("isTRUE all.equal r", "dplyr::near vectorized"),
    ),
    _r_spec(
        "SCAR-LANG-R-MATH-0002",
        "MATH",
        EXEC_TARGETS,
        "MIT",
        ("r min max na.rm TRUE", "return NA_real_ empty vector"),
    ),
    _r_spec(
        "SCAR-LANG-R-MATH-0003",
        "MATH",
        EXEC_TARGETS,
        "MIT",
        ("r mean sum sd na.rm", "missing value policy r"),
    ),
    # AST (3)
    _r_spec(
        "SCAR-LANG-R-AST-0001",
        "AST",
        EXEC_TARGETS,
        "MIT",
        ("rlang data masking pronouns", "dplyr programming .data .env"),
    ),
    _r_spec(
        "SCAR-LANG-R-AST-0002",
        "AST",
        EXEC_TARGETS,
        "MIT",
        ("rlang embrace operator curly curly", "dplyr wrapper function column argument"),
    ),
    _r_spec(
        "SCAR-LANG-R-AST-0003",
        "AST",
        EXEC_TARGETS,
        "MIT",
        ("rlang::check_dots_used", "rlang::check_dots_empty"),
    ),
    # ERR (4)
    _r_spec(
        "SCAR-LANG-R-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("on.exit add TRUE after FALSE", "withr::defer cleanup"),
    ),
    _r_spec(
        "SCAR-LANG-R-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("rlang::try_fetch", "typed condition handler r"),
    ),
    _r_spec(
        "SCAR-LANG-R-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("rlang::caller_env", "cli::cli_abort helper"),
    ),
    _r_spec(
        "SCAR-LANG-R-ERR-0004",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("withr::local_dir", "withr::local_options"),
    ),
    # PERF (4)
    _r_spec(
        "SCAR-LANG-R-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("preallocate vector list r", "purrr::list_rbind"),
    ),
    _r_spec(
        "SCAR-LANG-R-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("r apply on data frame", "matrix_apply_linter"),
    ),
    _r_spec(
        "SCAR-LANG-R-PERF-0003",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("grepl fixed TRUE", "fixed_regex_linter"),
    ),
    _r_spec(
        "SCAR-LANG-R-PERF-0004",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("anyNA fast check r", "anyDuplicated duplicate check r"),
    ),
    # SEC (4)
    _r_spec(
        "SCAR-LANG-R-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("processx::run subprocess", "system2 discrete arguments r"),
    ),
    _r_spec(
        "SCAR-LANG-R-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("readRDS saveRDS serialization r", "avoid workspace overwrite load r"),
    ),
    _r_spec(
        "SCAR-LANG-R-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("fs::path_has_parent containment", "fs::path_real canonical path"),
    ),
    _r_spec(
        "SCAR-LANG-R-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("httr2::req_headers_redacted", "httr2::req_auth_bearer_token"),
    ),
    # ARCH (5)
    _r_spec(
        "SCAR-LANG-R-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("pkg double colon namespace r", "avoid library in R directory"),
    ),
    _r_spec(
        "SCAR-LANG-R-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("new.env parent emptyenv r", "avoid super assignment r"),
    ),
    _r_spec(
        "SCAR-LANG-R-ARCH-0003",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("testable r cli runner", "quit save no status r"),
    ),
    _r_spec(
        "SCAR-LANG-R-ARCH-0004",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("r package onLoad onAttach", "package_hooks_linter"),
    ),
    _r_spec(
        "SCAR-LANG-R-ARCH-0005",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("r triple colon operator", "avoid private package internals r"),
    ),
    # TIME (2)
    _r_spec(
        "SCAR-LANG-R-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "MIT",
        ("lubridate with_tz vs force_tz", "r posixct timezone conversion"),
    ),
    _r_spec(
        "SCAR-LANG-R-TIME-0002",
        "TIME",
        EXEC_TARGETS,
        "MIT",
        ("lubridate add_with_rollback", "lubridate roll_dst force_tz"),
    ),
    # NET (1)
    _r_spec(
        "SCAR-LANG-R-NET-0001",
        "NET",
        EXEC_TARGETS,
        "MIT",
        ("httr2::req_timeout", "httr2::req_retry backoff"),
    ),
    # STORAGE (2)
    _r_spec(
        "SCAR-LANG-R-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "MIT",
        ("r system.file mustWork TRUE", "system_file_linter"),
    ),
    _r_spec(
        "SCAR-LANG-R-STORAGE-0002",
        "STORAGE",
        PLAN_TARGETS,
        "MIT",
        ("withr::local_tempdir", "withr::local_tempfile"),
    ),
    # DEP (1)
    _r_spec(
        "SCAR-LANG-R-DEP-0001",
        "DEP",
        PLAN_TARGETS,
        "MIT",
        ("renv.lock dependency pinning", "renv::restore"),
    ),
    # TEST (3)
    _r_spec(
        "SCAR-LANG-R-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "MIT",
        ("withr::local_seed", "preserve .Random.seed r"),
    ),
    _r_spec(
        "SCAR-LANG-R-TEST-0002",
        "TEST",
        EXEC_TARGETS,
        "MIT",
        ("testthat::local_mocked_bindings", "testthat::skip_if_offline"),
    ),
    _r_spec(
        "SCAR-LANG-R-TEST-0003",
        "TEST",
        EXEC_TARGETS,
        "MIT",
        ("testthat expect_identical vs expect_equal", "strict type assertion testthat"),
    ),
)


class TestRPolyglotGuide(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/r.md structure and defaults."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/r.md as UTF-8 text."""
    with open(R_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_preserves_core_sections_and_strict_static_analysis_tooling(
      self,
  ) -> None:
    """Guide preserves core sections and documents strict R static analysis."""
    text = self._read_guide()
    for heading in (
        "# Polyglot Stack Guide: R",
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Data and Environment Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (Runner)",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ):
      self.assertIn(heading, text, f"Missing heading: {heading}")

    for tool_token in (
        "lintr::lint_package",
        "styler::style_pkg",
        "R CMD check --no-manual",
        "testthat::test_local",
    ):
      self.assertIn(
          tool_token,
          text,
          f"r.md must document strict static-analysis tool token '{tool_token}'",
      )

    self.assertIn(
        "`nzchar(x)` instead of `nchar(x) > 0`",
        text,
        "r.md must compare equivalent predicates nzchar(x) and nchar(x) > 0",
    )
    self.assertNotIn(
        "`nzchar(x)` instead of `nchar(x) == 0`",
        text,
        "r.md must not invert boolean logic between nzchar(x) and nchar(x) == 0",
    )

    with open(POLYGLOT_DOC_PATH, "r", encoding="utf-8") as handle:
      polyglot_doc = handle.read()
    r_row = next(
        (
            line
            for line in polyglot_doc.splitlines()
            if line.startswith("| R |")
        ),
        "",
    )
    for token in ("lintr", "styler", "R CMD check"):
      self.assertIn(
          token,
          r_row,
          f"docs/polyglot.md R row missing static analysis token '{token}'",
      )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"r.md must not cite excluded non-permissive source '{forbidden}'",
      )

  def test_testable_script_pattern_runner_implements_six_stage_lifecycle(
      self,
  ) -> None:
    """Testable Script Pattern (Runner) demonstrates the 6-stage lifecycle."""
    text = self._read_guide()
    marker = "## Testable Script Pattern (Runner)"
    start = text.index(marker)
    next_h2 = text.index("\n## ", start + len(marker))
    section = text[start:next_h2]

    for required_token in (
        "../14_design_patterns_and_architecture.md",
        "stdin",
        "stdout",
        "stderr",
        "parse_args",
        "setup",
        "run",
        "cleanup",
        "tryCatch(",
        "finally =",
        "cli_runner",
        'quit(save = "no", status = exit_code)',
        "commandArgs(trailingOnly = TRUE)",
    ):
      self.assertIn(
          required_token,
          section,
          f"Runner section missing lifecycle token '{required_token}'",
      )

    in_fence = False
    for raw_line in section.splitlines():
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or not stripped or stripped.startswith("#"):
        continue
      prose_only = _strip_protected_and_inline_code(stripped)
      self.assertNotIn(
          ";", prose_only, f"Forbidden semicolon in Runner prose: {stripped}"
      )
      self.assertNotIn(
          "\u2014", prose_only, f"Forbidden em-dash in Runner prose: {stripped}"
      )
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_only),
          f"Forbidden contraction in Runner prose: {stripped}",
      )
      for sent in split_into_sentences(stripped):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"Runner prose sentence exceeds 20-word procedural limit ({wc} words): {sent}",
        )

  def test_idiomatic_design_defaults_bullets_subheadings_and_simple_english(
      self,
  ) -> None:
    """Idiomatic Design Defaults has 8 subheadings, <=80 Simple English bullets, and permissive links."""
    text = self._read_guide()
    defaults_marker = "## Idiomatic Design Defaults"
    resources_marker = "### Authoritative Lookup Resources"
    start = text.index(defaults_marker)
    res_start = text.index(resources_marker, start)
    defaults_body = text[start:res_start]
    resources_body = text[res_start:]

    for subheading in EXPECTED_IDIOMATIC_SUBHEADINGS:
      self.assertIn(
          subheading,
          defaults_body,
          f"Missing idiomatic subheading: {subheading}",
      )

    for url in EXPECTED_LOOKUP_URLS:
      self.assertIn(
          url,
          resources_body,
          f"Missing permissive lookup resource URL: {url}",
      )

    bullets = [
        line.strip()[2:].strip()
        for line in defaults_body.splitlines()
        if line.strip().startswith("- ")
    ]
    self.assertGreaterEqual(len(bullets), 40)
    self.assertLessEqual(len(bullets), 80)

    for bullet_text in bullets:
      prose_only = _strip_protected_and_inline_code(bullet_text)
      self.assertNotIn(
          ";", prose_only, f"Forbidden semicolon in bullet: {bullet_text}"
      )
      self.assertNotIn(
          "\u2014", prose_only, f"Forbidden em-dash in bullet: {bullet_text}"
      )
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_only),
          f"Forbidden contraction in bullet: {bullet_text}",
      )
      for sent in split_into_sentences(bullet_text):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"Imperative bullet sentence exceeds 20-word procedural limit ({wc} words): {sent}",
        )

    for raw_line in resources_body.splitlines():
      stripped = raw_line.strip()
      if not stripped or stripped.startswith("#"):
        continue
      line_text = stripped[2:].strip() if stripped.startswith("- ") else stripped
      prose_only = _strip_protected_and_inline_code(line_text)
      self.assertNotIn(
          ";", prose_only, f"Forbidden semicolon in resources: {line_text}"
      )
      self.assertNotIn(
          "\u2014", prose_only, f"Forbidden em-dash in resources: {line_text}"
      )
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_only),
          f"Forbidden contraction in resources: {line_text}",
      )
      for sent in split_into_sentences(line_text):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            25,
            f"Lookup resource sentence exceeds 25-word limit ({wc} words): {sent}",
        )


class TestRDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 47 R JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-468)."""

  def test_all_r_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 47 R scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(R_SCAR_SPECS), 47)
    self.assertTrue(
        os.path.isdir(R_SCARS_DIR),
        f"Missing R scars dir: {R_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(R_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in R_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in R_SCAR_SPECS:
      json_path = os.path.join(R_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          raw_text = handle.read()
        self.assertTrue(
            raw_text.endswith("\n"),
            f"{json_path} must end with trailing newline",
        )
        record = json.loads(raw_text)
        self.assertEqual(
            tuple(record.keys()),
            CANONICAL_SCAR_JSON_FIELDS,
            f"{spec.scar_id} keys must match CANONICAL_SCAR_JSON_FIELDS order",
        )
        self.assertEqual(
            validate_scar_json_record(
                record,
                file_path=json_path,
                scars_dir=BUNDLED_SCARS_DIR,
                validator=validator,
            ),
            [],
        )

    parity = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        BUNDLED_SCARS_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_r_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every R scar passes row contracts, probe hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(
        r"\b(?:it|they|this|them)\b", re.IGNORECASE
    )
    for spec in R_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        parsed_ref = urllib.parse.urlparse(row["reference_url"])
        self.assertTrue(
            bool(parsed_ref.fragment) or parsed_ref.path not in ("", "/"),
            f"{spec.scar_id} reference_url must cite a specific page or section: {row['reference_url']}",
        )
        probe_prose = _strip_protected_and_inline_code(row["socratic_probe"])
        self.assertIsNone(
            bare_pronoun_re.search(probe_prose),
            f"{spec.scar_id} socratic_probe must avoid bare pronouns: {row['socratic_probe']}",
        )
        if (row.get("circuit_breaker") or "").strip():
          self.assertIsNotNone(
              halt_question_re.search(probe_prose),
              f"{spec.scar_id} circuit_breaker requires halt/stop question: {row['socratic_probe']}",
          )

    r_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "r" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(r_makeflow_rows), 47)

    sec04 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-R-SEC-0004")
    self.assertIsNotNone(sec04)
    assert sec04 is not None
    self.assertIn("X-API-Key", sec04["wound"])
    self.assertNotIn("req_headers(Authorization", sec04["wound"])

    data02 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-R-DATA-0002")
    self.assertIsNotNone(data02)
    assert data02 is not None
    self.assertEqual(
        data02["title"],
        "Silent Partial Name Matching on $, attr(), and Named Arguments",
    )
    self.assertNotIn("[[", data02["title"])

    data03 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-R-DATA-0003")
    self.assertIsNotNone(data03)
    assert data03 is not None
    self.assertEqual(
        data03["reference_url"],
        "https://vctrs.r-lib.org/reference/theory-faq-recycling.html",
    )

    data10 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-R-DATA-0010")
    self.assertIsNotNone(data10)
    assert data10 is not None
    self.assertIn("merge()", data10["wound"])
    self.assertIn("many-to-many", data10["wound"])

    storage01 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-R-STORAGE-0001"
    )
    self.assertIsNotNone(storage01)
    assert storage01 is not None
    self.assertEqual(
        storage01["reference_url"],
        "https://lintr.r-lib.org/reference/nonportable_path_linter.html",
    )

    sample_id = "SCAR-LANG-R-DATA-0001"
    assert_scar_negative_falsification(
        self, BUNDLED_SCARS_DB, sample_id, validator=validator
    )
    sample_row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, sample_id)
    self.assertIsNotNone(sample_row)
    assert sample_row is not None

    semi_errs = validator.validate(
        dict(sample_row, wound=f"{sample_row['wound']}; bad semicolon.")
    )
    self.assertTrue(
        any("semicolon" in err.lower() for err in semi_errs), semi_errs
    )
    emdash_errs = validator.validate(
        dict(sample_row, reflex=f"{sample_row['reflex']} \u2014 bad em-dash.")
    )
    self.assertTrue(
        any("em-dash" in err.lower() for err in emdash_errs), emdash_errs
    )
    probe_errs = validate_socratic_probe("Declarative statement.", sample_id)
    self.assertTrue(any("?" in err for err in probe_errs), probe_errs)
    kw_errs = validate_keywords([], sample_id)
    self.assertTrue(any("keywords" in err.lower() for err in kw_errs), kw_errs)
    for bad_license in (
        "GPL-3.0-only",
        "LGPL-2.1-only",
        "CC-BY-SA-4.0",
        "CC-BY-NC-4.0",
    ):
      with self.subTest(disallowed_license=bad_license):
        lic_errs = validate_provenance_fields(
            bad_license,
            None,
            None,
            scar_id=sample_id,
            require_permissive_license=True,
        )
        self.assertTrue(
            any("allowlist" in err.lower() for err in lic_errs), lic_errs
        )

  def test_all_r_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 47 R scars with zero cross-language leakage."""
    for spec in R_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_r"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "r",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    non_r_queries = (
        ("julia type stability struct", "SCAR-LANG-JULIA-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("elixir GenServer domain logic", "SCAR-LANG-ELIXIR-"),
    )
    for query_text, forbidden_prefix in non_r_queries:
      with self.subTest(isolation_query=query_text):
        r_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="r",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in r_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    for sibling_lang in ("julia", "python", "lua"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="r matrix subsetting",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sibling_hits if r["id"].startswith("SCAR-LANG-R-")],
            [],
        )

  def test_forbidden_tokens_rejects_excluded_r_sources(self) -> None:
    """assert_scar_row_contract rejects excluded non-permissive R sources."""
    sample = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-R-DATA-0001")
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-R-DATA-0099",
        "title": sample["title"],
        "category": sample["category"],
        "category_slug": sample["category_slug"],
        "visibility": "public",
        "workflow_phases": json.loads(sample["workflow_phases"]),
        "ss_targets": json.loads(sample["ss_targets"]),
        "mf_targets": json.loads(sample["mf_targets"]),
        "applies_when": sample["applies_when"],
        "graduation_status": "graduated",
        "raw_wound": sample["raw_wound"],
        "raw_trap": sample["raw_trap"],
        "raw_circuit_breaker": sample["raw_circuit_breaker"],
        "raw_reflex": sample["raw_reflex"],
        "wound": sample["wound"],
        "trap": sample["trap"],
        "circuit_breaker": sample["circuit_breaker"],
        "reflex": sample["reflex"],
        "socratic_probe": sample["socratic_probe"],
        "source": "makeflow",
        "keywords": json.loads(sample["keywords"]),
        "languages": ["r"],
        "frameworks": ["tibble"],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "MIT",
        "reference_source": "tibble Subsetting Invariants Vignette",
        "reference_url": "https://tibble.tidyverse.org/articles/invariants.html",
    }
    spec = _r_spec(
        "SCAR-LANG-R-DATA-0099",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("r matrix subsetting",),
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "provenance_guard_test.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
      finally:
        conn.close()

      upsert_scar(db_path, dict(base_record))
      assert_scar_row_contract(self, db_path, spec)

      for bad_source, expected_token in (
          ("The R Inferno by Patrick Burns", "r inferno"),
          ("Advanced R Second Edition", "advanced r"),
          ("Writing R Extensions Manual", "writing r extensions"),
          ("R Language Definition Manual", "r language definition"),
      ):
        bad_row = dict(base_record, reference_source=bad_source)
        upsert_scar(db_path, bad_row)
        with self.assertRaises(AssertionError) as ctx:
          assert_scar_row_contract(self, db_path, spec)
        self.assertIn(expected_token, str(ctx.exception).lower())

  def test_all_r_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 47 R scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in R_SCAR_SPECS],
        etag='"mock-r-etag"',
    )


if __name__ == "__main__":
  unittest.main()

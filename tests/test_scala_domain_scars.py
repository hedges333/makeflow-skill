#!/usr/bin/env python3
"""Hermetic contract tests for Scala synthetic scars and idiomatic defaults (GH-459).

Verifies skills/makeflow/references/polyglot/scala.md strict commands,
immutable ScriptIO Testable Script Pattern (BaseScript), Idiomatic Design
Defaults, and curated permissive lookup links, all 42 Scala per-scar JSON files
under skills/makeflow/data/scars/scala/, bundled SQLite registry compilation
parity, Simple English/probe/keyword/SPDX provenance contracts, Round 1 NBO
regressions, negative falsification, happy-path FTS5 and MCP
workflow_query_scars recall, cross-language isolation, and isolated upstream
sync survival (SCAR-TEST-0008, SCAR-SYS-0005).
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

SCALA_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "scala.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
SCALA_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "scala")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Domain Modeling, ADTs, and Types",
    "### Implicits, Givens, and Typeclasses",
    "### Collections, Views, and Immutability",
    "### Concurrency, Futures, and ExecutionContext",
    "### Error Handling, Option, and Null Safety",
    "### JVM Interop, Initialization, and Performance",
    "### Testing, Tooling, and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://twitter.github.io/effectivescala/",
    "https://www.wartremover.org/doc/warts.html",
    "https://scalacenter.github.io/scalafix/docs/rules/overview.html",
    "https://scalameta.org/scalafmt/docs/configuration.html",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "docs.scala-lang.org",
    "programming in scala",
    "scala in depth",
    "functional programming in scala",
    "scala with cats",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _scala_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Scala scar.

  Args:
    scar_id: Canonical SCAR-LANG-SCALA-* identifier.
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
      languages=("scala",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=(),
      min_keywords=5,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


SCALA_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    _scala_spec(
        "SCAR-LANG-SCALA-ASYNC-0001",
        "ASYNC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala future blocking io", "scala executioncontext global"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ASYNC-0002",
        "ASYNC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala future for comprehension", "scala parallel futures"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ASYNC-0003",
        "ASYNC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala fire and forget future", "scala future oncomplete"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ASYNC-0004",
        "ASYNC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala await result future", "scala await duration inf"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ASYNC-0005",
        "ASYNC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala executioncontext bulkhead", "scala separate cpu io pools"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala lazy val initialization", "scala object singleton init"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala concurrent triemap", "scala map getorelseupdate"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("scala var inside future", "scala closure capture var"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-CONC-0004",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala volatile field publication", "scala thread safe object sharing"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-CONC-0005",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala future threadlocal", "scala slf4j mdc future"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("scala type inference any", "scala product serializable type"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("scala strict equality canequal", "scala option equals comparison"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala sealed trait pattern match", "scala 3 enum adt"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("scala pattern match generic list", "scala type erasure match"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0005",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("scala option to iterable", "scala option2iterable"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0006",
        "TYPE",
        EXEC_TARGETS,
        "BSD-3-Clause",
        ("scala explicit return type", "scalafix explicitresulttypes"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0007",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("scala final sealed subtype", "scala sealed hierarchy final"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0008",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("scala enumeration vs sealed trait", "scala 2 enum modeling"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-TYPE-0009",
        "TYPE",
        EXEC_TARGETS,
        "BSD-3-Clause",
        ("scala auto tupling", "scalafix noautotupling"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("scala immutable seq", "scala 2 12 seq mutable"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("scala collection view", "scala map mapvalues view"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("scala final case class", "scala case class inheritance"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("scala case class array byte", "scala array equality case class"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("scala set map sum", "scala set map deduplicate"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("scala map withdefaultvalue", "scala map getorelse"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-API-0001",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("scala option get vs getorelse", "scala headoption reduceoption"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-API-0002",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("scala return inside foreach", "scala early return lambda"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-API-0003",
        "API",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("scala implicit resolution scope", "scala 3 given instance"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-API-0004",
        "API",
        PLAN_TARGETS,
        "BSD-3-Clause",
        ("scala implicit class anyval", "scala value class private val"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-API-0005",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("scala value discard warning", "scala nonunitstatements"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-API-0006",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("scala string concatenation plus any", "wartremover stringplusany"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-API-0007",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("scala default arguments binary compatibility", "wartremover defaultarguments"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-API-0008",
        "API",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("scala call by name parameter", "scala by name lazy val"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala try catch nonfatal", "scala catch throwable"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        ("scala option vs some", "scala wrap nullable java"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala val pattern destructuring", "scala for comprehension pattern match"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("scala trait val initialization", "scala override val null"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("scala implicit conversion", "scala 3 conversion given"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala list vs vector", "scala list append performance"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala structural types", "scala duck typing reflection"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-PERF-0003",
        "PERF",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala tailrec annotation", "scala foldleft vs recursion"),
    ),
    _scala_spec(
        "SCAR-LANG-SCALA-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("scala java collection interop", "scala asscala immutable copy"),
    ),
)


def _extract_h2_section(markdown: str, heading: str) -> str:
  """Extract text under an H2 heading up to the next H2 heading or EOF.

  Args:
    markdown: Full Markdown document text.
    heading: Exact H2 heading line to match.

  Returns:
    Section body string, or empty string when absent.
  """
  pattern = re.compile(
      rf"^{re.escape(heading)}[ \t]*\n([\s\S]*?)(?=^## |\Z)",
      re.MULTILINE,
  )
  match = pattern.search(markdown)
  return match.group(1) if match else ""


class TestScalaPolyglotIdiomaticDefaults(unittest.TestCase):
  """Verify polyglot/scala.md BaseScript, Idiomatic Design Defaults, and links (GH-459)."""

  def _read_scala_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/scala.md as UTF-8."""
    with open(SCALA_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_standard_commands_and_legacy_contracts_preserved(self) -> None:
    """Guide preserves sbt/scalafmt/scalafix/Scaladoc contracts and adds strict analysis tools."""
    guide = self._read_scala_guide()
    section = _extract_h2_section(guide, "## 2. Standard Commands")
    self.assertTrue(section, "Missing '## 2. Standard Commands' section")
    for token in (
        'sbt "testOnly <ClassName>"',
        "sbt scalafmtCheck",
        'sbt "scalafix --check"',
        "scalac -Xfatal-warnings",
        "WartRemover",
    ):
      with self.subTest(command_token=token):
        self.assertIn(token, section)

    for legacy_token in (
        "build.sbt",
        "SmokeTest.scala",
        "jdbc:h2:mem:testdb",
        "src/main/scala/",
        "src/test/scala/",
        "Scaladoc",
        "sbt doc",
        "SCAR-PROC-0159",
    ):
      with self.subTest(legacy_token=legacy_token):
        self.assertIn(legacy_token, guide)

  def test_testable_script_pattern_implements_immutable_six_stage_lifecycle(
      self,
  ) -> None:
    """Guide implements BaseScript with immutable ScriptIO, no protected vars, and exitCode=1."""
    guide = self._read_scala_guide()
    section = _extract_h2_section(guide, "## Testable Script Pattern (BaseScript)")
    self.assertTrue(
        section, "Missing '## Testable Script Pattern (BaseScript)' section"
    )
    for required_token in (
        "SCAR-ARCH-0005",
        "14_design_patterns_and_architecture.md",
        "final case class ScriptIO",
        "trait BaseScript[Config]",
        "in: InputStream",
        "out: PrintStream",
        "err: PrintStream",
        "parseArgs",
        "setup(",
        "def run(",
        "cleanup(",
        "NonFatal",
        "finally",
        "var exitCode = 1",
        "execute(",
    ):
      with self.subTest(pattern_token=required_token):
        self.assertIn(required_token, section)

    self.assertNotIn(
        "protected var",
        section,
        "BaseScript must pass immutable ScriptIO rather than storing mutable protected var fields",
    )

    # Round 2 NBO-1 regression check: procedural prose before the code fence stays <= 20 words.
    prose_before_fence = section.split("```", 1)[0].strip()
    self.assertTrue(prose_before_fence)
    for sent in split_into_sentences(prose_before_fence):
      wc = count_words_in_sentence(sent)
      self.assertLessEqual(
          wc,
          20,
          f"BaseScript intro sentence exceeds 20-word procedural limit ({wc} words): {sent}",
      )

  def test_idiomatic_design_defaults_structure_bullet_budget_and_themes(
      self,
  ) -> None:
    """Idiomatic Design Defaults has 7 subheadings, 40-80 bullets, and core Scala themes."""
    guide = self._read_scala_guide()
    section = _extract_h2_section(guide, "## Idiomatic Design Defaults")
    self.assertTrue(section, "Missing '## Idiomatic Design Defaults' section")

    for subheading in EXPECTED_IDIOMATIC_SUBHEADINGS:
      with self.subTest(subheading=subheading):
        self.assertIn(subheading, section)

    self.assertIn("### Authoritative Lookup Resources", section)
    defaults_body = section.split("### Authoritative Lookup Resources", 1)[0]
    bullets = [
        line.strip()
        for line in defaults_body.splitlines()
        if line.strip().startswith("- ")
    ]
    self.assertGreaterEqual(
        len(bullets),
        60,
        f"Expected comprehensive Idiomatic Design Defaults (>=60 bullets), got {len(bullets)}",
    )
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget: got {len(bullets)}",
    )

    # NBO-2 regression check: guide must refer to "Scala CLI scripts", not "`scala.md` CLI scripts".
    self.assertNotIn("`scala.md` CLI scripts", defaults_body)
    self.assertIn("Test Scala CLI scripts in-process", defaults_body)

    lowered_defaults = defaults_body.lower()
    for required_theme in (
        "sealed trait",
        "enum",
        "either",
        "given",
        "executioncontext",
        "blocking",
        "nonfatal",
        "option",
        "vector",
        "view",
        "immutable.seq",
        "scalafix",
        "wartremover",
        "enumeration",
        "noautotupling",
        "nonunitstatements",
        "stringplusany",
        "threadlocal",
        "tailrec",
    ):
      with self.subTest(theme=required_theme):
        self.assertIn(required_theme, lowered_defaults)

  def test_authoritative_lookup_resources_use_permissive_sources_only(
      self,
  ) -> None:
    """Authoritative Lookup Resources cites only permissive URLs and excludes copyleft/books."""
    guide = self._read_scala_guide()
    self.assertIn("### Authoritative Lookup Resources", guide)
    resources_sec = guide.split("### Authoritative Lookup Resources", 1)[1]

    for url in EXPECTED_LOOKUP_URLS:
      with self.subTest(url=url):
        self.assertIn(url, resources_sec)

    lowered_guide = guide.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      with self.subTest(forbidden=forbidden):
        self.assertNotIn(forbidden, lowered_guide)

  def test_idiomatic_defaults_obey_simple_english_limits(self) -> None:
    """Idiomatic Design Defaults bullets stay <= 20 words with zero banned punctuation."""
    guide = self._read_scala_guide()
    section = _extract_h2_section(guide, "## Idiomatic Design Defaults")
    self.assertTrue(section, "Missing '## Idiomatic Design Defaults' section")
    defaults_body, resources_body = section.split(
        "### Authoritative Lookup Resources", 1
    )

    for raw_line in defaults_body.splitlines():
      stripped = raw_line.strip()
      if not stripped.startswith("- "):
        continue
      bullet_text = stripped[2:].strip()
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


class TestScalaDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 42 Scala JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-459)."""

  def test_all_scala_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 42 Scala scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(SCALA_SCAR_SPECS), 42)
    self.assertTrue(
        os.path.isdir(SCALA_SCARS_DIR),
        f"Missing Scala scars dir: {SCALA_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(SCALA_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in SCALA_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in SCALA_SCAR_SPECS:
      json_path = os.path.join(SCALA_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_scala_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every Scala scar passes row contracts, probe hygiene, NBO regressions, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this)\b", re.IGNORECASE)
    for spec in SCALA_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        parsed_ref = urllib.parse.urlparse(row["reference_url"])
        self.assertTrue(
            bool(parsed_ref.fragment)
            or parsed_ref.path
            not in (
                "",
                "/",
                "/effectivescala/",
                "/doc/warts.html",
                "/scalafix/docs/rules/overview.html",
            ),
            f"{spec.scar_id} reference_url must cite a specific rule or section: {row['reference_url']}",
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

    # Round 1 NBO-1 and NBO-3 regression assertions.
    conc01 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-SCALA-CONC-0001"
    )
    self.assertIsNotNone(conc01)
    assert conc01 is not None
    self.assertEqual(
        conc01["reference_url"],
        "https://twitter.github.io/effectivescala/#Concurrency",
    )

    data02 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-SCALA-DATA-0002"
    )
    self.assertIsNotNone(data02)
    assert data02 is not None
    self.assertNotIn("lazylist", data02["applies_when"].lower())

    # Round 2 BLOCKER-1 and NBO-2 regression assertions.
    type09 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-SCALA-TYPE-0009"
    )
    self.assertIsNotNone(type09)
    assert type09 is not None
    self.assertNotIn("List(...)", type09["trap"])
    self.assertNotIn("Set.contains(...)", type09["trap"])
    self.assertIn("Option(...)", type09["trap"])
    self.assertIn("Future(...)", type09["trap"])
    self.assertIn("Seq.contains(...)", type09["trap"])

    api05 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-SCALA-API-0005"
    )
    self.assertIsNotNone(api05)
    assert api05 is not None
    self.assertIn("-Wnonunit-statement", api05["reflex"])
    self.assertIn("NonUnitStatements", api05["reflex"])

    scala_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "scala" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(scala_makeflow_rows), 42)

    sample_id = "SCAR-LANG-SCALA-ASYNC-0001"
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
        "CC-BY-SA-3.0",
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

  def test_all_scala_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 42 Scala scars with zero cross-language leakage."""
    for spec in SCALA_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_scala"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "scala",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    non_scala_queries = (
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("java threadlocal thread pool", "SCAR-LANG-JAVA-"),
    )
    for query_text, forbidden_prefix in non_scala_queries:
      with self.subTest(isolation_query=query_text):
        scala_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="scala",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in scala_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    for sibling_lang in ("java", "kotlin"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="scala future blocking io",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sibling_hits if r["id"].startswith("SCAR-LANG-SCALA-")],
            [],
        )

  def test_forbidden_tokens_rejects_excluded_scala_sources(self) -> None:
    """assert_scar_row_contract rejects docs.scala-lang.org and commercial Scala book tokens."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-SCALA-ASYNC-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-SCALA-ASYNC-0099",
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
        "languages": ["scala"],
        "frameworks": [],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "CC-BY-3.0",
        "reference_source": "Effective Scala (twitter/effectivescala)",
        "reference_url": "https://twitter.github.io/effectivescala/#Concurrency-Futures",
    }
    spec = _scala_spec(
        "SCAR-LANG-SCALA-ASYNC-0099",
        "ASYNC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("scala future blocking io",),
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

      bad_url_row = dict(
          base_record,
          reference_url="https://docs.scala-lang.org/overviews/core/futures.html",
      )
      upsert_scar(db_path, bad_url_row)
      with self.assertRaises(AssertionError) as url_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("docs.scala-lang.org", str(url_ctx.exception).lower())

      bad_book_row = dict(
          base_record,
          reference_source="Programming in Scala Fifth Edition",
      )
      upsert_scar(db_path, bad_book_row)
      with self.assertRaises(AssertionError) as book_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("programming in scala", str(book_ctx.exception).lower())

  def test_all_scala_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 42 Scala scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in SCALA_SCAR_SPECS],
        etag='"mock-scala-etag"',
    )


if __name__ == "__main__":
  unittest.main()

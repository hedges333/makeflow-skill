#!/usr/bin/env python3
"""Hermetic contract tests for Kotlin synthetic scars and idiomatic defaults (GH-458).

Verifies skills/makeflow/references/polyglot/kotlin.md strict static-analysis
defaults, Testable Script Pattern (BaseScript), Idiomatic Design Defaults, and
curated permissive lookup links, all 58 Kotlin per-scar JSON files under
skills/makeflow/data/scars/kotlin/, bundled SQLite registry compilation parity,
Simple English/probe/keyword/SPDX provenance contracts, negative falsification,
happy-path FTS5 and MCP workflow_query_scars recall, cross-language isolation,
and isolated upstream sync survival (SCAR-TEST-0008, SCAR-ARCH-0005,
SCAR-LANG-PYTHON-DB-0001).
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

KOTLIN_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "kotlin.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
KOTLIN_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "kotlin")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Domain Modeling, Sealed Hierarchies, and Null Safety",
    "### Coroutines and Structured Concurrency",
    "### Flows, Channels, and Reactive State",
    "### Data Classes, Immutability, and Value Types",
    "### Collections, Sequences, and Scope Functions",
    "### Java Interoperability and JVM Boundaries",
    "### Serialization, Exceptions, and Security",
    "### Testing and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://kotlinlang.org/docs/home.html",
    "https://kotlinlang.org/docs/coding-conventions.html",
    "https://kotlinlang.org/docs/coroutines-guide.html",
    "https://kotlinlang.org/docs/serialization.html",
    "https://detekt.dev/docs/rules/coroutines/",
    "https://detekt.dev/docs/rules/potential-bugs/",
    "https://pinterest.github.io/ktlint/latest/",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "kotlin in action",
    "effective kotlin",
    "head first kotlin",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _kotlin_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Kotlin scar.

  Args:
    scar_id: Canonical SCAR-LANG-KOTLIN-* identifier.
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
      languages=("kotlin",),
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


KOTLIN_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # ASYNC (16)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0001",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin suspend runCatching", "kotlin coroutine catch exception"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0002",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin GlobalScope launch", "kotlin CoroutineScope lifecycle"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0003",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin Dispatchers.Default withContext", "kotlin Dispatchers.IO blocking"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0004",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin launch SupervisorJob", "kotlin async Job parameter"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0005",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin async coroutineScope await", "kotlin parallel async suspend"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0006",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin suspend loop ensureActive", "kotlin cooperative cancellation yield"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0007",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin finally NonCancellable", "kotlin suspend cleanup finally"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0008",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin flow builder flowOn", "kotlin flow withContext emit"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0009",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin stateIn shareIn SharingStarted", "kotlin SharedFlow replay"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0010",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin runBlocking inside suspend", "kotlin coroutine bridge runBlocking"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0011",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin withTimeoutOrNull resource", "kotlin coroutine timeout close"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0012",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin callbackFlow awaitClose", "kotlin channel producer close"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0013",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin CoroutineExceptionHandler child", "kotlin async CoroutineExceptionHandler"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0014",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin flow catch operator collect", "kotlin flow onEach catch upstream"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0015",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin suspendCancellableCoroutine callback", "kotlin invokeOnCancellation suspendCoroutine"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0016",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin flow collectLatest write", "kotlin collect vs collectLatest"),
    ),
    # ARCH (2)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin suspend fun CoroutineScope receiver", "kotlin CoroutineScope extension function"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin exitProcess BaseScript cli", "kotlin testable cli exit code"),
    ),
    # CONC (4)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin synchronized suspend", "kotlin ReentrantLock coroutine"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin LazyThreadSafetyMode NONE", "kotlin by lazy thread safety"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin coroutine shared MutableList", "kotlin concurrent MutableMap"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-CONC-0004",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin coroutine Mutex withLock", "kotlin nested Mutex reentrant"),
    ),
    # DATA (6)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin data class ByteArray equals", "kotlin data class Array hashCode"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin data class private constructor copy", "kotlin ConsistentCopyVisibility"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin data class var HashMap key", "kotlin mutable data class Set"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin data class body property", "kotlin data class primary constructor equals"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin MutableList exposed as List", "kotlin defensive copy toList"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin data class destructuring componentN", "kotlin positional destructuring"),
    ),
    # DB (1)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-DB-0001",
        "DB",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin jpa entity data class", "kotlin hibernate allopen proxy"),
    ),
    # MATH (2)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin BigDecimal equals compareTo", "kotlin BigDecimal equality operator"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-MATH-0002",
        "MATH",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin Double NaN boxed collection", "kotlin Float negative zero Any equality"),
    ),
    # STORAGE (1)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin File useLines Sequence", "kotlin readLines streaming large file"),
    ),
    # TIME (1)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin TimeSource Monotonic markNow", "kotlin elapsed Duration currentTimeMillis"),
    ),
    # I18N (1)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin String format Locale ROOT", "kotlin format Locale getDefault"),
    ),
    # REGEX (1)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin Regex matches containsMatchIn", "kotlin regex full string vs substring"),
    ),
    # INTEROP (5)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin java platform type null", "kotlin explicit type java interop"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-INTEROP-0002",
        "INTEROP",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin Throws annotation java", "kotlin checked exception java caller"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-INTEROP-0003",
        "INTEROP",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin JvmWildcard JvmSuppressWildcards", "kotlin declaration variance java"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-INTEROP-0004",
        "INTEROP",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin JvmStatic JvmOverloads", "kotlin companion object java interop"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-INTEROP-0005",
        "INTEROP",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin JvmInline value class java", "kotlin inline value class boxing"),
    ),
    # TYPE (5)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin lateinit var isInitialized", "kotlin lateinit property"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin open property init block", "kotlin base class constructor override"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin inline lambda return crossinline", "kotlin non-local return label"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin reified generic typeOf", "kotlin inline reified List erasure"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-TYPE-0005",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin enum entries vs values", "kotlin enum iteration allocation"),
    ),
    # API (5)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-API-0001",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin collection asSequence map filter", "kotlin lazy sequence pipeline"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-API-0002",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin constrainOnce Sequence reuse", "kotlin sequence multiple iteration"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-API-0003",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin scope function also apply let run", "kotlin fluent chain return value"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-API-0004",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin String split Regex delimiter", "kotlin split Char literal"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-API-0005",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin MutableMap getOrPut ConcurrentHashMap", "kotlin computeIfAbsent map"),
    ),
    # WIRE (2)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlinx serialization ignoreUnknownKeys", "kotlinx serialization encodeDefaults"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-WIRE-0002",
        "WIRE",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlinx serialization SerializersModule polymorphic", "kotlin sealed serialization"),
    ),
    # ERR (2)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin not-null assertion operator", "kotlin requireNotNull checkNotNull"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin require vs check precondition", "kotlin domain validation IllegalArgumentException"),
    ),
    # SEC (1)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "Apache-2.0",
        ("kotlin data class toString secret", "kotlin redact password token logging"),
    ),
    # STATE (1)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-STATE-0001",
        "STATE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin MutableStateFlow update immutable", "kotlin StateFlow equality conflation"),
    ),
    # TEST (2)
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin runTest StandardTestDispatcher", "kotlin coroutine unit test delay"),
    ),
    _kotlin_spec(
        "SCAR-LANG-KOTLIN-TEST-0002",
        "TEST",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin runTest backgroundScope Flow", "kotlin test infinite flow collector"),
    ),
)


class TestKotlinPolyglotGuide(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/kotlin.md structure and defaults."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/kotlin.md as UTF-8 text."""
    with open(KOTLIN_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_preserves_core_sections_and_strict_static_analysis_tooling(
      self,
  ) -> None:
    """Guide preserves core sections and documents kotlinc -Werror, detekt, and ktlint."""
    text = self._read_guide()
    for heading in (
        "# Polyglot Stack Guide: Kotlin",
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Database Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (BaseScript)",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ):
      self.assertIn(heading, text, f"Missing heading: {heading}")

    for tool_token in ("detekt", "ktlint", "-Werror"):
      self.assertIn(
          tool_token,
          text,
          f"kotlin.md must document strict static-analysis tool token '{tool_token}'",
      )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"kotlin.md must not cite excluded commercial source '{forbidden}'",
      )

  def test_testable_script_pattern_basescript_implements_six_stage_lifecycle(
      self,
  ) -> None:
    """Testable Script Pattern (BaseScript) demonstrates the 6-stage lifecycle."""
    text = self._read_guide()
    marker = "## Testable Script Pattern (BaseScript)"
    start = text.index(marker)
    next_h2 = text.index("\n## ", start + len(marker))
    section = text[start:next_h2]

    for required_token in (
        "abstract class BaseScript",
        "InputStream",
        "stdin",
        "PrintStream",
        "stdout",
        "stderr",
        "parseArgs",
        "setup",
        "run",
        "cleanup",
        "execute(",
        "finally",
        "exitProcess",
    ):
      self.assertIn(
          required_token,
          section,
          f"BaseScript section missing lifecycle token '{required_token}'",
      )
    self.assertNotIn(
        "lateinit",
        section,
        "BaseScript should initialize stream defaults directly instead of using lateinit var",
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


class TestKotlinDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 58 Kotlin JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-458)."""

  def test_all_kotlin_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 58 Kotlin scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(KOTLIN_SCAR_SPECS), 58)
    self.assertTrue(
        os.path.isdir(KOTLIN_SCARS_DIR),
        f"Missing Kotlin scars dir: {KOTLIN_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(KOTLIN_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in KOTLIN_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in KOTLIN_SCAR_SPECS:
      json_path = os.path.join(KOTLIN_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_kotlin_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every Kotlin scar passes row contracts, probe hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this)\b", re.IGNORECASE)
    for spec in KOTLIN_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        parsed_ref = urllib.parse.urlparse(row["reference_url"])
        self.assertTrue(
            bool(parsed_ref.fragment)
            or parsed_ref.path not in ("", "/", "/docs/home.html"),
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

    # Verify Round 1 & Round 2 blocker/NBO precision invariants and Detekt provenance coverage.
    data01 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-KOTLIN-DATA-0001")
    self.assertIsNotNone(data01)
    assert data01 is not None
    self.assertIn("arrays.html#compare-arrays", data01["reference_url"])

    data04 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-KOTLIN-DATA-0004")
    self.assertIsNotNone(data04)
    assert data04 is not None
    self.assertIn(
        "data-classes.html#properties-declared-in-the-class-body",
        data04["reference_url"],
    )
    self.assertNotIn("arrays", data04["reference_source"].lower())
    for kw in json.loads(data04["keywords"]):
      self.assertNotIn("missing", kw.lower(), f"DATA-0004 keyword '{kw}' must stay happy-path")

    db01 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-KOTLIN-DB-0001")
    self.assertIsNotNone(db01)
    assert db01 is not None
    self.assertIn("no-arg-plugin.html#jpa-support", db01["reference_url"])

    i18n01 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-KOTLIN-I18N-0001")
    self.assertIsNotNone(i18n01)
    assert i18n01 is not None
    self.assertNotIn('"TITLE".lowercase()', i18n01["wound"])
    self.assertIn("String.format", i18n01["reflex"])

    interop04 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-KOTLIN-INTEROP-0004"
    )
    self.assertIsNotNone(interop04)
    assert interop04 is not None
    self.assertNotIn("Companion.INSTANCE", interop04["wound"])

    sec01 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-KOTLIN-SEC-0001")
    self.assertIsNotNone(sec01)
    assert sec01 is not None
    self.assertNotIn("#properties-declared-in-the-class-body", sec01["reference_url"])

    kotlin_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "kotlin" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(kotlin_makeflow_rows), 58)
    detekt_rows = [
        row for row in kotlin_makeflow_rows if "detekt.dev" in (row.get("reference_url") or "")
    ]
    self.assertGreaterEqual(len(detekt_rows), 3)

    sample_id = "SCAR-LANG-KOTLIN-ASYNC-0001"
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

  def test_all_kotlin_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 58 Kotlin scars with zero cross-language leakage."""
    for spec in KOTLIN_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_kotlin"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "kotlin",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    # Verify language='kotlin' never leaks unrelated non-Kotlin scars.
    non_kotlin_queries = (
        ("java threadlocal thread pool", "SCAR-LANG-JAVA-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
    )
    for query_text, forbidden_prefix in non_kotlin_queries:
      with self.subTest(isolation_query=query_text):
        kotlin_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="kotlin",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in kotlin_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    # Verify sibling JVM languages (java, scala) never pull Kotlin-only scars.
    for sibling_lang in ("java", "scala"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="kotlin suspend runCatching",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sibling_hits if r["id"].startswith("SCAR-LANG-KOTLIN-")],
            [],
        )

  def test_forbidden_tokens_rejects_excluded_kotlin_sources(self) -> None:
    """assert_scar_row_contract rejects commercial Kotlin book provenance tokens."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-KOTLIN-ASYNC-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-KOTLIN-ASYNC-0099",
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
        "languages": ["kotlin"],
        "frameworks": ["kotlinx.coroutines"],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "Apache-2.0",
        "reference_source": "Kotlin Coroutines Documentation (Cancellation and Timeouts)",
        "reference_url": "https://kotlinlang.org/docs/cancellation-and-timeouts.html",
    }
    spec = _kotlin_spec(
        "SCAR-LANG-KOTLIN-ASYNC-0099",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("kotlin suspend runCatching",),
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
          ("Kotlin in Action Second Edition", "kotlin in action"),
          ("Effective Kotlin Best Practices", "effective kotlin"),
      ):
        bad_row = dict(base_record, reference_source=bad_source)
        upsert_scar(db_path, bad_row)
        with self.assertRaises(AssertionError) as ctx:
          assert_scar_row_contract(self, db_path, spec)
        self.assertIn(expected_token, str(ctx.exception).lower())

  def test_all_kotlin_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 58 Kotlin scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in KOTLIN_SCAR_SPECS],
        etag='"mock-kotlin-etag"',
    )


if __name__ == "__main__":
  unittest.main()

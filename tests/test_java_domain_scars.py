#!/usr/bin/env python3
"""Hermetic contract tests for Java synthetic scars and idiomatic defaults (GH-457).

Verifies skills/makeflow/references/polyglot/java.md Idiomatic Design Defaults
and curated permissive lookup links, all 45 Java per-scar JSON files under
skills/makeflow/data/scars/java/, bundled SQLite registry compilation parity,
Simple English/probe/keyword/SPDX provenance contracts, negative falsification,
happy-path FTS5 and MCP workflow_query_scars recall, cross-language isolation,
and isolated upstream sync survival (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-LANG-PYTHON-SYS-0005, SCAR-TEST-0050).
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

JAVA_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "java.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
JAVA_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "java")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Domain Modeling, Records, and Types",
    "### Collections, Streams, and Optional",
    "### Strings, Charsets, Locales, and Numbers",
    "### Concurrency, Locks, and Virtual Threads",
    "### Exceptions, Resources, and I/O",
    "### Security, Serialization, and XML",
    "### Time, Networking, and Subprocesses",
    "### Testing and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://wiki.sei.cmu.edu/confluence/display/java/SEI+CERT+Oracle+Coding+Standard+for+Java",
    "https://errorprone.info/bugpatterns",
    "https://google.github.io/styleguide/javaguide.html",
    "https://github.com/diffplug/spotless",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "effective java",
    "spotbugs",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _java_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Java scar.

  Args:
    scar_id: Canonical SCAR-LANG-JAVA-* identifier.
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
      languages=("java",),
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


JAVA_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    _java_spec(
        "SCAR-LANG-JAVA-API-0001",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("java stream iterator adapter", "convert stream to iterable"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-API-0002",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("java optional field parameter", "optional orElse vs orElseGet"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-API-0003",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("java string split trailing empty", "string split limit negative one"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-API-0004",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("java arrays asList add remove", "stream toList vs collectors toList"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java constructor helper method", "java clone method override"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java constructor validation pattern", "java static factory validation"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-ASYNC-0001",
        "ASYNC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java executorservice submit runnable", "threadpoolexecutor afterexecute handler"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-ASYNC-0002",
        "ASYNC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java fixed thread pool nested tasks", "executorservice fan out subtasks"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-ASYNC-0003",
        "ASYNC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("java completablefuture runasync", "scheduledexecutorservice scheduleatfixedrate"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java threadlocal thread pool", "java threadlocal remove finally"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java 21 virtual threads synchronized", "virtual thread blocking io synchronized"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("double checked locking volatile java", "initialization on demand holder java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-CONC-0004",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java synchronized lock object", "lock on boxed integer java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-CONC-0005",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java synchronize static field", "instance lock vs class lock java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-CONC-0006",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java reentrantlock try finally", "readwritelock unlock pattern java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-CONC-0007",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java object wait notify pattern", "condition await signal loop java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-CONC-0008",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java volatile counter increment", "atomicinteger vs volatile java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java override equals hashcode", "hashmap custom key class java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java hashmap mutable key", "immutable map key record java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java getter defensive copy", "return unmodifiable list copyOf java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java record compact constructor copy", "defensive copy constructor parameter java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("java remove items while iterating", "collection removeIf predicate java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-DB-0001",
        "DB",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java jdbc preparedstatement query", "jdbc dynamic where clause java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        ("java catch interruptedexception", "thread currentthread interrupt java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java finally block cleanup", "return inside finally java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("java exception handling best practices", "wrap checked exception cause java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java string getbytes utf8", "standardcharsets utf8 filereader java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-I18N-0002",
        "I18N",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java string tolowercase locale root", "normalize http header java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java bigdecimal currency math", "bigdecimal valueof vs new bigdecimal"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-MATH-0002",
        "MATH",
        EXEC_TARGETS,
        "Apache-2.0",
        ("java bigdecimal compare values", "bigdecimal equals vs compareto"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-MATH-0003",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java math addexact multiplyexact", "math floormod vs math abs java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-NET-0001",
        "NET",
        EXEC_TARGETS,
        "Apache-2.0",
        ("java url vs uri comparison", "store url in hashset hashmap java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java pattern compile user input", "pattern quote literal regex java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java objectinputstream readobject", "objectinputfilter allowlist java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java documentbuilderfactory parse xml", "saxparserfactory xmlinputfactory java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java generate api token", "securerandom session id java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java processbuilder execute command", "java runtime exec arguments"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-SEC-0005",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java cipher getinstance aes", "aes gcm nopadding java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java files lines stream", "try with resources autocloseable java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-STORAGE-0002",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java path resolve user filename", "java extract zipentry directory"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-STORAGE-0003",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java zipinputstream extract archive", "zipentry getsize validation java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-STORAGE-0004",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("java inputstream read byte array", "java readnbytes readallbytes"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "Apache-2.0",
        ("java format parse timestamp", "datetimeformatter vs simpledateformat java"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-TIME-0002",
        "TIME",
        EXEC_TARGETS,
        "Apache-2.0",
        ("java localdate now timezone", "inject java time clock test"),
    ),
    _java_spec(
        "SCAR-LANG-JAVA-TIME-0003",
        "TIME",
        EXEC_TARGETS,
        "Apache-2.0",
        ("java instant plus months years", "add calendar period zoneddatetime java"),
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


class TestJavaPolyglotIdiomaticDefaults(unittest.TestCase):
  """Verify polyglot/java.md Idiomatic Design Defaults and lookup links (GH-457)."""

  def _read_java_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/java.md as UTF-8."""
    with open(JAVA_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_standard_commands_and_legacy_contracts_preserved(self) -> None:
    """Guide preserves Maven, Gradle, Spotless, Checkstyle, Javadoc, and adds strict static tools."""
    guide = self._read_java_guide()
    section = _extract_h2_section(guide, "## 2. Standard Commands")
    self.assertTrue(section, "Missing '## 2. Standard Commands' section")
    for token in (
        "mvn test -Dtest=<ClassName>",
        "./gradlew test --tests <ClassName>",
        "mvn spotless:check",
        "./gradlew checkstyleMain",
        "Error Prone",
        "PMD",
        "javac -Xlint:all",
    ):
      with self.subTest(command_token=token):
        self.assertIn(token, section)

    for legacy_token in (
        "pom.xml",
        "build.gradle",
        "SmokeTest.java",
        "jdbc:h2:mem:testdb",
        "src/main/java/",
        "src/test/java/",
        "Javadoc",
        "mvn javadoc:javadoc",
        "./gradlew javadoc",
        "SCAR-PROC-0159",
    ):
      with self.subTest(legacy_token=legacy_token):
        self.assertIn(legacy_token, guide)

  def test_idiomatic_design_defaults_structure_bullet_budget_and_themes(
      self,
  ) -> None:
    """Idiomatic Design Defaults has topical subheadings, 40-80 bullets, and core Java themes."""
    guide = self._read_java_guide()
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
        40,
        f"Expected comprehensive Idiomatic Design Defaults (>=40 bullets), got {len(bullets)}",
    )
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget: got {len(bullets)}",
    )

    lowered_defaults = defaults_body.lower()
    for required_theme in (
        "record",
        "sealed",
        "java.time",
        "standardcharsets.utf_8",
        "locale.root",
        "try-with-resources",
        "autocloseable",
        "reentrantlock",
        "bigdecimal",
        "optional",
        "support_dtd",
        "is_supporting_external_entities",
    ):
      with self.subTest(theme=required_theme):
        self.assertIn(required_theme, lowered_defaults)

  def test_authoritative_lookup_resources_use_permissive_sources_only(
      self,
  ) -> None:
    """Authoritative Lookup Resources cites only permissive URLs and excludes forbidden books/tools."""
    guide = self._read_java_guide()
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
    guide = self._read_java_guide()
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


class TestJavaDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 45 Java JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-457)."""

  def test_all_java_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 45 Java scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(JAVA_SCAR_SPECS), 45)
    self.assertTrue(
        os.path.isdir(JAVA_SCARS_DIR),
        f"Missing Java scars dir: {JAVA_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(JAVA_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in JAVA_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in JAVA_SCAR_SPECS:
      json_path = os.path.join(JAVA_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_java_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every Java scar passes row contracts, probe hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this)\b", re.IGNORECASE)
    for spec in JAVA_SCAR_SPECS:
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
                "/bugpatterns",
                "/styleguide/javaguide.html",
            ),
            f"{spec.scar_id} reference_url must cite a specific rule or section: {row['reference_url']}",
        )
        if parsed_ref.netloc == "wiki.sei.cmu.edu":
          self.assertIn(
              "-J.+",
              parsed_ref.path,
              f"{spec.scar_id} SEI CERT URL must include full Confluence page title slug: {row['reference_url']}",
          )
        for kw in json.loads(row["keywords"]):
          kw_lower = kw.lower()
          for symptom_word in ("overflow", "pinning", "masking", "toctou"):
            self.assertNotIn(
                symptom_word,
                kw_lower,
                f"{spec.scar_id} keyword '{kw}' must stay neutral happy-path without '{symptom_word}'",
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

    # Verify Round 1 security and technical precision invariants (BLOCKER-1, BLOCKER-2, NBO-1, NBO-3).
    sec02 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-JAVA-SEC-0002")
    self.assertIsNotNone(sec02)
    assert sec02 is not None
    self.assertNotIn("disabling `disallow-doctype-decl`", sec02["circuit_breaker"].lower())
    self.assertNotIn("disable `http://apache.org/xml/features/disallow-doctype-decl`", sec02["reflex"].lower())
    self.assertIn("enable `http://apache.org/xml/features/disallow-doctype-decl`", sec02["reflex"].lower())
    self.assertIn("SUPPORT_DTD", sec02["reflex"])
    self.assertIn("IS_SUPPORTING_EXTERNAL_ENTITIES", sec02["reflex"])
    self.assertIn("ACCESS_EXTERNAL_STYLESHEET", sec02["reflex"])

    sec05 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-JAVA-SEC-0005")
    self.assertIsNotNone(sec05)
    assert sec05 is not None
    self.assertIn("PBKDF2WithHmacSHA256", sec05["reflex"])
    self.assertIn("Argon2id", sec05["reflex"])

    api04 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-JAVA-API-0004")
    self.assertIsNotNone(api04)
    assert api04 is not None
    self.assertIn("MixedMutabilityReturnType", api04["reference_url"])

    conc06 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-JAVA-CONC-0006")
    self.assertIsNotNone(conc06)
    assert conc06 is not None
    self.assertNotIn("stampedlock", conc06["applies_when"].lower())

    java_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "java" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(java_makeflow_rows), 45)

    sample_id = "SCAR-LANG-JAVA-CONC-0001"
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

  def test_all_java_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 45 Java scars with zero cross-language leakage."""
    for spec in JAVA_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_java"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "java",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    # Verify language='java' never leaks unrelated non-Java scars.
    non_java_queries = (
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("nodejs unhandledRejection handler", "SCAR-LANG-JAVASCRIPT-"),
    )
    for query_text, forbidden_prefix in non_java_queries:
      with self.subTest(isolation_query=query_text):
        java_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="java",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in java_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    # Verify sibling JVM languages (kotlin, scala) never pull Java-only scars (NBO-6).
    for sibling_lang in ("kotlin", "scala"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="java threadlocal thread pool",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sibling_hits if r["id"].startswith("SCAR-LANG-JAVA-")],
            [],
        )

  def test_forbidden_tokens_rejects_excluded_java_sources(self) -> None:
    """assert_scar_row_contract rejects Effective Java and SpotBugs provenance tokens."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-JAVA-CONC-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-JAVA-CONC-0099",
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
        "languages": ["java"],
        "frameworks": [],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "CC-BY-4.0",
        "reference_source": "SEI CERT Oracle Coding Standard for Java (TPS04-J)",
        "reference_url": "https://wiki.sei.cmu.edu/confluence/display/java/TPS04-J.+Ensure+ThreadLocal+variables+are+reinitialized+when+using+thread+pools",
    }
    spec = _java_spec(
        "SCAR-LANG-JAVA-CONC-0099",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("java threadlocal thread pool",),
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "provenance_guard_test.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
      finally:
        conn.close()

      # Positive control: permissive SEI CERT provenance passes.
      upsert_scar(db_path, dict(base_record))
      assert_scar_row_contract(self, db_path, spec)

      # Negative falsification: commercial book token must fail with token name.
      bad_book_row = dict(
          base_record,
          reference_source="Effective Java Third Edition",
      )
      upsert_scar(db_path, bad_book_row)
      with self.assertRaises(AssertionError) as book_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("effective java", str(book_ctx.exception).lower())

      # Negative falsification: LGPL-2.1 SpotBugs URL must fail with token name.
      bad_url_row = dict(
          base_record,
          reference_url="https://spotbugs.readthedocs.io/en/stable/bugDescriptions.html",
      )
      upsert_scar(db_path, bad_url_row)
      with self.assertRaises(AssertionError) as url_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("spotbugs", str(url_ctx.exception).lower())

  def test_all_java_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 45 Java scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in JAVA_SCAR_SPECS],
        etag='"mock-java-etag"',
    )


if __name__ == "__main__":
  unittest.main()

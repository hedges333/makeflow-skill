#!/usr/bin/env python3
"""Hermetic contract tests for PHP synthetic scars and idiomatic defaults (GH-464).

Verifies skills/makeflow/references/polyglot/php.md strict static-analysis
defaults, Testable Script Pattern (BaseScript), Idiomatic Design Defaults, and
curated permissive lookup links, all 58 PHP per-scar JSON files under
skills/makeflow/data/scars/php/, bundled SQLite registry compilation parity,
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

PHP_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "php.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
PHP_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "php")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Type Safety and Strict Semantics",
    "### Arrays, References, and Immutability",
    "### Database Access and PDO Safety",
    "### Security, Cryptography, and Serialization",
    "### Timezones, Dates, and Precision Arithmetic",
    "### Strings, UTF-8, and Regular Expressions",
    "### I/O, Concurrency, and Long-Running Workers",
    "### Testing, Static Analysis, and Architecture",
)

EXPECTED_LOOKUP_URLS = (
    "https://www.php.net/manual/en/",
    "https://www.php.net/manual/en/security.php",
    "https://www.php.net/manual/en/types.comparisons.php",
    "https://phpstan.org/user-guide/getting-started",
    "https://github.com/phpstan/phpstan-strict-rules",
    "https://psalm.dev/docs/",
    "https://psalm.dev/docs/security_analysis/",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "php: the right way",
    "phptherightway",
    "cc-by-nc-sa",
    "modern php: new features",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _php_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled PHP scar.

  Args:
    scar_id: Canonical SCAR-LANG-PHP-* identifier.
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
      languages=("php",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=(),
      min_keywords=6,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


PHP_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # TYPE (7)
    _php_spec(
        "SCAR-LANG-PHP-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php comparison operator equality", "php hash string comparison"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php declare strict_types header", "php scalar type declarations"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("php isset vs array_key_exists", "php validate zero string input"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php array key casting rules", "php numeric string map key"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-TYPE-0005",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("php in_array membership check", "php array_search find index"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-TYPE-0006",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php switch statement dispatch", "php match expression syntax"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-TYPE-0007",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php strpos substring check", "php str_contains str_starts_with"),
    ),
    # DATA (7)
    _php_spec(
        "SCAR-LANG-PHP-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php foreach by reference", "php unset reference variable"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php array_merge numeric keys", "php array_replace preserve keys"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php array_filter reindex list", "php array_values json array"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php clone object copy", "php __clone magic method"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php readonly class immutability", "php readonly property dto"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php array_unique deduplicate array", "php array_unique sort flags"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DATA-0007",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php extract array variables", "php template view variable unpacking"),
    ),
    # API (5)
    _php_spec(
        "SCAR-LANG-PHP-API-0001",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("php base64_decode strict mode", "php decode base64 token"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-API-0002",
        "API",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php explode empty string", "php split comma separated list"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-API-0003",
        "API",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php filter_var FILTER_VALIDATE_INT", "php parse integer query parameter"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-API-0004",
        "API",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php str_replace multiple tokens", "php strtr placeholder substitution"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-API-0005",
        "API",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php usort comparator callback", "php spaceship operator sort"),
    ),
    # SEC (8)
    _php_spec(
        "SCAR-LANG-PHP-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("php unserialize payload cookie", "php allowed_classes option"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php hash_equals constant time", "php verify hmac webhook signature"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php random_bytes generate token", "php random_int secure random"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("php htmlspecialchars escape html", "php ENT_QUOTES ENT_SUBSTITUTE"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-SEC-0005",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("php proc_open command array", "php run external cli binary"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-SEC-0006",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("php realpath directory containment", "php phar stream wrapper"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-SEC-0007",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php password_hash user credential", "php password_verify login check"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-SEC-0008",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php DOMDocument loadXML flags", "php LIBXML_NOENT LIBXML_NONET"),
    ),
    # AUTH (2)
    _php_spec(
        "SCAR-LANG-PHP-AUTH-0001",
        "AUTH",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php session_regenerate_id login", "php rotate session cookie"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-AUTH-0002",
        "AUTH",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php setcookie httponly secure samesite", "php session.use_strict_mode ini"),
    ),
    # DB (4)
    _php_spec(
        "SCAR-LANG-PHP-DB-0001",
        "DB",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php PDO ATTR_EMULATE_PREPARES", "php native prepared statements mysql"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DB-0002",
        "DB",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php pdo bindValue PARAM_INT", "php pdo limit offset pagination"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DB-0003",
        "DB",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php pdo beginTransaction commit rollback", "php pdo inTransaction catch block"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-DB-0004",
        "DB",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php pdo mysql dsn charset utf8mb4", "php mysql unicode emoji storage"),
    ),
    # TIME (3)
    _php_spec(
        "SCAR-LANG-PHP-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php DateTimeImmutable vs DateTime", "php date modify add sub"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-TIME-0002",
        "TIME",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php datetime modify next month", "php DateInterval P1M billing cycle"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-TIME-0003",
        "TIME",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php DateTimeZone UTC constructor", "php DateTimeImmutable createFromFormat"),
    ),
    # WIRE (3)
    _php_spec(
        "SCAR-LANG-PHP-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php json_encode flags options", "php JsonException handling"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-WIRE-0002",
        "WIRE",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php json_encode empty object", "php stdClass empty json map"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-WIRE-0003",
        "WIRE",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php json_decode bigint as string", "php parse snowflake id json"),
    ),
    # I18N (3)
    _php_spec(
        "SCAR-LANG-PHP-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php mb_strlen mb_substr utf8", "php grapheme_substr emoji text"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-I18N-0002",
        "I18N",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php intl NumberFormatter currency", "php setlocale formatting numbers"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-I18N-0003",
        "I18N",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php preg_match utf8 modifier u", "php unicode regex pattern properties"),
    ),
    # REGEX (2)
    _php_spec(
        "SCAR-LANG-PHP-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php preg_match full string validation", "php PCRE_DOLLAR_ENDONLY modifier"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-REGEX-0002",
        "REGEX",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php preg_match return value false", "php pcre backtrack limit check"),
    ),
    # ERR (2)
    _php_spec(
        "SCAR-LANG-PHP-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php catch Throwable vs Exception", "php top level exception boundary"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php silence operator at sign", "php convert php warnings to exceptions"),
    ),
    # MATH (2)
    _php_spec(
        "SCAR-LANG-PHP-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php currency money calculation", "php bcmath bcadd bcmul scale"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-MATH-0002",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php PHP_INT_MAX integer bounds", "php intdiv integer division"),
    ),
    # STORAGE (3)
    _php_spec(
        "SCAR-LANG-PHP-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php clearstatcache file metadata", "php filesize filemtime polling"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-STORAGE-0002",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php atomic file write rename", "php tempnam same directory rename"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-STORAGE-0003",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php flock exclusive file lock", "php fopen mode c plus w"),
    ),
    # NET (1)
    _php_spec(
        "SCAR-LANG-PHP-NET-0001",
        "NET",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php curl_setopt timeout options", "php curl ssl verify peer host"),
    ),
    # CONC (2)
    _php_spec(
        "SCAR-LANG-PHP-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php session_write_close unlock", "php session_start read_and_close"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php static property cache worker", "php frankenphp roadrunner swoole state"),
    ),
    # PERF (2)
    _php_spec(
        "SCAR-LANG-PHP-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php array_merge inside loop", "php flatten nested arrays chunks"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php generator yield iterable", "php rewind generator foreach twice"),
    ),
    # ARCH (2)
    _php_spec(
        "SCAR-LANG-PHP-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php exit die cli script", "php testable cli BaseScript pattern"),
    ),
    _php_spec(
        "SCAR-LANG-PHP-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("php late static bindings static vs self", "php named constructor factory method"),
    ),
)


class TestPhpPolyglotGuide(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/php.md structure and defaults."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/php.md as UTF-8 text."""
    with open(PHP_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_preserves_core_sections_and_strict_static_analysis_tooling(
      self,
  ) -> None:
    """Guide preserves core sections and documents phpstan, psalm, phpcs/pint, and php-cs-fixer."""
    text = self._read_guide()
    for heading in (
        "# Polyglot Stack Guide: PHP",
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

    for tool_token in (
        "phpstan",
        "--level=max",
        "psalm",
        "phpcs",
        "pint",
        "php-cs-fixer",
    ):
      self.assertIn(
          tool_token,
          text,
          f"php.md must document strict static-analysis tool token '{tool_token}'",
      )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"php.md must not cite excluded source '{forbidden}'",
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
        "declare(strict_types=1);",
        "abstract class BaseScript",
        "STDIN",
        "STDOUT",
        "STDERR",
        "parseArgs",
        "setup",
        "run",
        "cleanup",
        "execute(",
        "finally",
        "\\Throwable",
        "exit(",
        "bin/sync-task.php",
    ):
      self.assertIn(
          required_token,
          section,
          f"BaseScript section missing lifecycle token '{required_token}'",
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


class TestPhpDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 58 PHP JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-464)."""

  def test_all_php_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 58 PHP scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(PHP_SCAR_SPECS), 58)
    self.assertTrue(
        os.path.isdir(PHP_SCARS_DIR),
        f"Missing PHP scars dir: {PHP_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(PHP_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in PHP_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in PHP_SCAR_SPECS:
      json_path = os.path.join(PHP_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_php_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every PHP scar passes row contracts, probe hygiene, provenance, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this)\b", re.IGNORECASE)
    for spec in PHP_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        parsed_ref = urllib.parse.urlparse(row["reference_url"])
        self.assertTrue(
            bool(parsed_ref.fragment)
            or parsed_ref.path not in ("", "/", "/manual/en/"),
            f"{spec.scar_id} reference_url must cite a specific page or section: {row['reference_url']}",
        )
        if parsed_ref.netloc == "www.php.net" and parsed_ref.path.startswith(
            "/manual/en/"
        ):
          self.assertTrue(
              parsed_ref.path.endswith(".php"),
              f"{spec.scar_id} PHP Manual URL must end with .php: {row['reference_url']}",
          )
        for kw in json.loads(row["keywords"]):
          words = kw.lower().split()
          self.assertFalse(
              len(words) >= 2 and words[0] == "php" and words[-1] == "php",
              f"{spec.scar_id} keyword must not repeat 'php' at both ends: {kw}",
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

    # Verify Round 1 blocker and approved NBO precision invariants.
    time02 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PHP-TIME-0002")
    self.assertIsNotNone(time02)
    assert time02 is not None
    self.assertEqual(
        time02["reference_url"],
        "https://www.php.net/manual/en/datetime.formats.relative.php",
    )

    type02 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PHP-TYPE-0002")
    self.assertIsNotNone(type02)
    assert type02 is not None
    self.assertNotIn("123abc", type02["wound"])

    type03 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PHP-TYPE-0003")
    self.assertIsNotNone(type03)
    assert type03 is not None
    self.assertNotIn("count arrays", type03["reflex"].lower())
    self.assertIn("check empty arrays", type03["reflex"].lower())

    type05 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PHP-TYPE-0005")
    self.assertIsNotNone(type05)
    assert type05 is not None
    self.assertNotIn("10px", type05["wound"])

    data07 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PHP-DATA-0007")
    self.assertIsNotNone(data07)
    assert data07 is not None
    self.assertNotIn("$this", data07["wound"])

    sec06 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PHP-SEC-0006")
    self.assertIsNotNone(sec06)
    assert sec06 is not None
    self.assertIn("php://", sec06["wound"])
    self.assertIn("Phar::getMetadata()", sec06["wound"])

    db01 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PHP-DB-0001")
    self.assertIsNotNone(db01)
    assert db01 is not None
    self.assertIn("PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION", db01["circuit_breaker"])

    # Negative falsification for BLOCKER-1 PHP Manual .php suffix guard.
    bad_php_url = urllib.parse.urlparse(
        "https://www.php.net/manual/en/datetime.formats.html#datetime.formats.relative"
    )
    self.assertEqual(bad_php_url.netloc, "www.php.net")
    self.assertTrue(bad_php_url.path.startswith("/manual/en/"))
    self.assertFalse(bad_php_url.path.endswith(".php"))

    php_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "php" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(php_makeflow_rows), 58)
    phpstan_rows = [
        row
        for row in php_makeflow_rows
        if "phpstan" in (row.get("reference_url") or "")
    ]
    psalm_rows = [
        row
        for row in php_makeflow_rows
        if "psalm.dev" in (row.get("reference_url") or "")
    ]
    self.assertGreaterEqual(len(phpstan_rows), 3)
    self.assertGreaterEqual(len(psalm_rows), 4)

    sample_id = "SCAR-LANG-PHP-TYPE-0001"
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
        "CC-BY-NC-SA-3.0",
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

  def test_all_php_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 58 PHP scars with zero cross-language leakage."""
    for spec in PHP_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_php"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "php",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    non_php_queries = (
        ("kotlin suspend runCatching", "SCAR-LANG-KOTLIN-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
    )
    for query_text, forbidden_prefix in non_php_queries:
      with self.subTest(isolation_query=query_text):
        php_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="php",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in php_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    for sibling_lang in ("python", "ruby", "javascript"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="php PDO ATTR_EMULATE_PREPARES",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sibling_hits if r["id"].startswith("SCAR-LANG-PHP-")],
            [],
        )

  def test_forbidden_tokens_rejects_excluded_php_sources(self) -> None:
    """assert_scar_row_contract rejects excluded non-commercial PHP sources."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-PHP-TYPE-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-PHP-TYPE-0099",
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
        "languages": ["php"],
        "frameworks": [],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "CC-BY-3.0",
        "reference_source": "Official PHP Manual (Comparison Operators)",
        "reference_url": "https://www.php.net/manual/en/language.operators.comparison.php",
    }
    spec = _php_spec(
        "SCAR-LANG-PHP-TYPE-0099",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("php comparison operator equality",),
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
          ("PHP: The Right Way Guide", "php: the right way"),
          ("https://phptherightway.com/#security", "phptherightway"),
      ):
        bad_row = dict(base_record, reference_source=bad_source)
        upsert_scar(db_path, bad_row)
        with self.assertRaises(AssertionError) as ctx:
          assert_scar_row_contract(self, db_path, spec)
        self.assertIn(expected_token, str(ctx.exception).lower())

  def test_all_php_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 58 PHP scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in PHP_SCAR_SPECS],
        etag='"mock-php-etag"',
    )


if __name__ == "__main__":
  unittest.main()

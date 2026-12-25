#!/usr/bin/env python3
"""Hermetic contract tests for Haxe synthetic scars and idiomatic defaults (GH-475).

Verifies skills/makeflow/references/polyglot/haxe.md strict static-analysis
defaults, Testable Script Pattern (BaseScript), Idiomatic Design Defaults, and
curated permissive CC-BY-4.0/MIT lookup links, docs/polyglot.md synchronization,
all 37 Haxe per-scar JSON files under skills/makeflow/data/scars/haxe/, bundled
SQLite registry compilation parity, Simple English/probe/keyword/provenance
contracts, negative falsification, happy-path FTS5 and MCP workflow_query_scars
recall, cross-language isolation, and isolated upstream sync survival
(SCAR-TEST-0008, SCAR-ARCH-0005, SCAR-LANG-PYTHON-DB-0001).
"""

import json
import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    check_scars_db_parity,
    load_scar_json_files,
)
from lib.scars.candidate import (
    _CONTRACTION_RE,
    ScarCandidateValidator,
    count_words_in_sentence,
    split_into_sentences,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import query_scars, validate_provenance_fields
from lib.scars.spans import _strip_protected_and_inline_code
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_scar_row_readonly,
)

HAXE_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "haxe.md"
)
POLYGLOT_DOC_PATH = os.path.join(_REPO_ROOT, "docs", "polyglot.md")
SCARS_ROOT_DIR = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars")
HAXE_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "haxe")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Type Safety, Nullability, and Abstracts",
    "### Cross-Target Numbers, Collections, and Equality",
    "### Macros, Conditional Compilation, and DCE",
    "### Control Flow, Pattern Matching, and Exceptions",
    "### Strings, Unicode, Regex, and Binary I/O",
    "### Serialization, Security, and Subprocesses",
    "### Concurrency, Time, and Platform Adapters",
    "### Testing, Builds, and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://haxe.org/manual/",
    "https://haxe.org/manual/types-nullability.html",
    "https://haxe.org/manual/types-overflow.html",
    "https://haxe.org/manual/types-abstract-implicit-casts.html",
    "https://haxe.org/manual/cr-null-safety.html",
    "https://haxe.org/manual/cr-dce.html",
    "https://haxe.org/manual/macro-context.html",
    "https://haxe.org/manual/lf-pattern-matching.html",
    "https://haxe.org/manual/std-String-unicode.html",
    "https://api.haxe.org/",
    "https://code.haxe.org/",
    "https://github.com/HaxeFoundation/haxe",
    "https://github.com/HaxeCheckstyle/haxe-checkstyle",
    "https://github.com/HaxeCheckstyle/haxe-formatter",
)

ALLOWED_HAXE_SOURCES = (
    "Official Haxe Manual (HaxeFoundation/HaxeManual)",
    "Haxe Standard Library Documentation (HaxeFoundation/haxe)",
)

ALLOWED_HAXE_URL_PREFIXES = (
    "https://haxe.org/manual/",
    "https://api.haxe.org/",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "haxe 2 beginner's guide",
    "packt publishing",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _haxe_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Haxe scar.

  Args:
    scar_id: Canonical SCAR-LANG-HAXE-* identifier.
    category: Canonical uppercase domain category code.
    mf_targets: Expected Makeflow integer target tuple.
    expected_license: Expected SPDX license identifier (CC-BY-4.0 or MIT).
    trigger_queries: Happy-path FTS5 query strings expected to recall the scar.
    has_circuit_breaker: Whether circuit_breaker must be non-empty.

  Returns:
    Immutable ScarContractSpec instance.
  """
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("haxe",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=("WORKFLOW",),
      min_keywords=12,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


HAXE_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # TYPE (6)
    _haxe_spec(
        "SCAR-LANG-HAXE-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe Null<Int> static target", "haxe Null<Bool> default value"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe Dynamic vs Any", "haxe typed enum ADT"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe @:from implicit cast", "haxe abstract runtime erasure"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe Std.downcast class", "haxe unsafe cast expression"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-TYPE-0005",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("haxe Type.enumEq", "haxe parameterized enum comparison"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-TYPE-0006",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe nullSafety StrictThreaded", "haxe --macro nullSafety"),
    ),
    # MATH (2)
    _haxe_spec(
        "SCAR-LANG-HAXE-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe haxe.Int32 arithmetic", "haxe Int overflow"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-MATH-0002",
        "MATH",
        EXEC_TARGETS,
        "MIT",
        ("haxe Std.parseInt", "haxe Std.int float to int"),
    ),
    # DATA (4)
    _haxe_spec(
        "SCAR-LANG-HAXE-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("haxe Array indexing bounds", "haxe haxe.ds.Vector fixed length"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("haxe Reflect.compareMethods", "haxe remove event listener"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("haxe Map.remove during iteration", "haxe Array.splice inside for loop"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("haxe haxe.ds.ObjectMap", "haxe haxe.ds.EnumValueMap"),
    ),
    # AST (3)
    _haxe_spec(
        "SCAR-LANG-HAXE-AST-0001",
        "AST",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe #if macro", "haxe macro classpath separation"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-AST-0002",
        "AST",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe Context.defined", "haxe Context.definedValue"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-AST-0003",
        "AST",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe @:build macro order", "haxe Context.onAfterTyping"),
    ),
    # BUILD (1)
    _haxe_spec(
        "SCAR-LANG-HAXE-BUILD-0001",
        "BUILD",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe -dce full", "haxe @:keep metadata"),
    ),
    # I18N (2)
    _haxe_spec(
        "SCAR-LANG-HAXE-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe UnicodeString", "haxe target.utf16 string"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-I18N-0002",
        "I18N",
        EXEC_TARGETS,
        "MIT",
        ("haxe StringTools.fastCodeAt", "haxe StringTools.isEof"),
    ),
    # PERF (2)
    _haxe_spec(
        "SCAR-LANG-HAXE-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe anonymous structure performance", "haxe @:structInit class"),
        has_circuit_breaker=False,
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("haxe StringBuf", "haxe string concatenation loop"),
        has_circuit_breaker=False,
    ),
    # SYNTAX (2)
    _haxe_spec(
        "SCAR-LANG-HAXE-SYNTAX-0001",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe switch case variable capture", "haxe case var explicit capture"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-SYNTAX-0002",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe IntIterator start end", "haxe reverse for loop countdown"),
        has_circuit_breaker=False,
    ),
    # ERR (2)
    _haxe_spec(
        "SCAR-LANG-HAXE-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe no finally block haxe", "haxe close FileInput on exception"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe haxe.Exception", "haxe wildcard catch (e)"),
        has_circuit_breaker=False,
    ),
    # WIRE (2)
    _haxe_spec(
        "SCAR-LANG-HAXE-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("haxe haxe.Json.parse", "haxe haxe.Json.stringify"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-WIRE-0002",
        "WIRE",
        PLAN_TARGETS,
        "MIT",
        ("haxe bigEndian little endian", "haxe haxe.io.Eof"),
    ),
    # SEC (3)
    _haxe_spec(
        "SCAR-LANG-HAXE-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("haxe haxe.Unserializer", "haxe DEFAULT_RESOLVER"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("haxe Sys.command", "haxe sys.io.Process args"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("haxe Math.random", "haxe generate session token"),
    ),
    # SYS (1)
    _haxe_spec(
        "SCAR-LANG-HAXE-SYS-0001",
        "SYS",
        EXEC_TARGETS,
        "MIT",
        ("haxe process.exitCode", "haxe process.stdout.readAll"),
    ),
    # CONC (1)
    _haxe_spec(
        "SCAR-LANG-HAXE-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("haxe sys.thread.Thread", "haxe sys.thread.Deque"),
    ),
    # TIME (1)
    _haxe_spec(
        "SCAR-LANG-HAXE-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "MIT",
        ("haxe Date.getMonth zero indexed", "haxe haxe.Timer.stamp"),
        has_circuit_breaker=False,
    ),
    # REGEX (1)
    _haxe_spec(
        "SCAR-LANG-HAXE-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe EReg regular expression", "haxe PCRE vs JS RegExp"),
        has_circuit_breaker=False,
    ),
    # ARCH (2)
    _haxe_spec(
        "SCAR-LANG-HAXE-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("haxe Sys.exit testing", "haxe BaseScript CLI pattern"),
    ),
    _haxe_spec(
        "SCAR-LANG-HAXE-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("haxe cross target platform adapter", "haxe isolate #if js #if sys"),
    ),
    # INTEROP (1)
    _haxe_spec(
        "SCAR-LANG-HAXE-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("haxe extern class binding", "haxe js.Syntax.code"),
    ),
    # TEST (1)
    _haxe_spec(
        "SCAR-LANG-HAXE-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("haxe --interp vs compiled target", "haxe multi target test matrix"),
    ),
)


class TestHaxePolyglotGuide(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/haxe.md structure and defaults."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/haxe.md as UTF-8 text."""
    with open(HAXE_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def _extract_h2_section(self, text: str, heading: str) -> str:
    """Extract the body of one H2 Markdown section up to the next H2 heading."""
    self.assertIn(heading, text)
    _, body = text.split(heading, 1)
    next_h2 = re.search(r"(?m)^##\s+", body)
    if next_h2:
      return body[: next_h2.start()]
    return body

  def test_preserves_core_sections_and_strict_static_analysis_tooling(
      self,
  ) -> None:
    """Guide preserves core sections and documents strict Haxe static analysis."""
    text = self._read_guide()
    for heading in (
        "# Polyglot Stack Guide: Haxe",
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation and Game Architecture",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (BaseScript)",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ):
      self.assertIn(heading, text, f"Missing heading: {heading}")

    for compat_token in (
        "build.hxml",
        "test.hxml",
        "haxelib.json",
        "project.xml",
        "src/",
        "Main.hx",
        "Test.hx",
        "utest",
        "munit",
        "-xml",
        "dox",
        "haxelib run dox",
        "checkstyle",
        "formatter",
    ):
      self.assertIn(
          compat_token,
          text,
          f"haxe.md must preserve compatibility token '{compat_token}'",
      )

    for tool_token in (
        "haxe --no-output build.hxml",
        '--macro nullSafety("app", Strict)',
        "haxelib run checkstyle -s src -s test",
        "haxelib run formatter --check -s src -s test",
    ):
      self.assertIn(
          tool_token,
          text,
          f"haxe.md must document strict static-analysis token '{tool_token}'",
      )

    self.assertNotIn(
        'nullSafety("src"',
        text,
        "haxe.md must pass a Haxe package path, never the -cp 'src' directory, to nullSafety()",
    )
    self.assertNotIn(
        "bytes on UTF-8 targets",
        text,
        "haxe.md must not falsely claim String.length counts bytes on Haxe 4 UTF-8 target.unicode targets",
    )

    intro_body = text.split("# Polyglot Stack Guide: Haxe", 1)[1].split(
        "## 1. Detection Markers", 1
    )[0]
    for raw_line in intro_body.splitlines():
      stripped = raw_line.strip()
      if not stripped:
        continue
      prose_only = _strip_protected_and_inline_code(stripped)
      self.assertNotIn(";", prose_only)
      self.assertNotIn("\u2014", prose_only)
      self.assertIsNone(_CONTRACTION_RE.search(prose_only))
      for sent in split_into_sentences(stripped):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            25,
            f"Intro sentence exceeds 25-word descriptive limit ({wc} words): {sent}",
        )

    commands_section = self._extract_h2_section(text, "## 2. Standard Commands")
    for raw_line in commands_section.splitlines():
      stripped = raw_line.strip()
      if not stripped.startswith("- Strict Static Analysis:"):
        continue
      body = stripped.split(":", 1)[1].strip()
      for sent in split_into_sentences(body):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"Section 2 Strict Static Analysis sentence exceeds 20 words ({wc}): {sent}",
        )

    with open(POLYGLOT_DOC_PATH, "r", encoding="utf-8") as handle:
      polyglot_doc = handle.read()
    haxe_row = next(
        (
            line
            for line in polyglot_doc.splitlines()
            if line.startswith("| Haxe |")
        ),
        "",
    )
    for token in (
        "haxe",
        "utest",
        "haxe --no-output",
        "checkstyle",
        "formatter",
    ):
      self.assertIn(
          token,
          haxe_row,
          f"docs/polyglot.md Haxe row missing token '{token}'",
      )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"haxe.md must not cite excluded source '{forbidden}'",
      )

  def test_testable_script_pattern_base_script_implements_six_stage_lifecycle(
      self,
  ) -> None:
    """Testable Script Pattern (BaseScript) demonstrates all six SCAR-ARCH-0005 stages."""
    text = self._read_guide()
    section = self._extract_h2_section(
        text, "## Testable Script Pattern (BaseScript)"
    )

    for required_token in (
        "SCAR-ARCH-0005",
        "../14_design_patterns_and_architecture.md",
        "import haxe.Exception;",
        "import haxe.io.Input;",
        "import haxe.io.Output;",
        "abstract class BaseScript",
        "function new()",
        "this.stdin = Sys.stdin();",
        "this.stdout = Sys.stdout();",
        "this.stderr = Sys.stderr();",
        "function parseArgs(args:Array<String>):Void",
        "function setup():Void",
        "abstract function run():Int;",
        "function cleanup(exitCode:Int):Void",
        "final public function execute(",
        "Sys.stdin()",
        "Sys.stdout()",
        "Sys.stderr()",
        "catch (e:Exception)",
        "class Main",
        "static function main():Void",
        "Sys.exit(code)",
    ):
      self.assertIn(
          required_token,
          section,
          f"BaseScript section missing lifecycle token '{required_token}'",
      )

    code_match = re.search(r"```haxe\s*\n(.*?)```", section, re.DOTALL)
    self.assertIsNotNone(
        code_match, "Expected fenced ```haxe block in BaseScript section"
    )
    assert code_match is not None
    code_body = code_match.group(1)

    self.assertNotRegex(
        code_body,
        r"\bfinally\b",
        "Haxe lacks a finally clause; BaseScript cleanup must not use invalid finally syntax",
    )
    before_main, _, _ = code_body.partition("class Main")
    self.assertNotIn(
        "Sys.exit(",
        before_main,
        "BaseScript business logic and execute must not call Sys.exit() directly",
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
          ";", prose_only, f"Forbidden semicolon in BaseScript prose: {stripped}"
      )
      self.assertNotIn(
          "\u2014",
          prose_only,
          f"Forbidden em-dash in BaseScript prose: {stripped}",
      )
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_only),
          f"Forbidden contraction in BaseScript prose: {stripped}",
      )
      for sent in split_into_sentences(stripped):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"BaseScript prose sentence exceeds 20-word limit ({wc} words): {sent}",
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
    self.assertGreaterEqual(len(bullets), 50)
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
            f"Imperative bullet exceeds 20-word procedural limit ({wc} words): {sent}",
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


class TestHaxeScarsSchemaAndParity(unittest.TestCase):
  """Verify Haxe JSON scar files, SQLite contract invariants, and negative checks (GH-475)."""

  def test_haxe_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every Haxe scar exists as a 24-key JSON file and matches scars_registry.db."""
    self.assertTrue(
        os.path.isdir(HAXE_SCARS_DIR),
        f"Expected Haxe scar directory at {HAXE_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(HAXE_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in HAXE_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in HAXE_SCAR_SPECS:
      json_path = os.path.join(HAXE_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["haxe"])
        self.assertEqual(record["license"], spec.expected_license)
        self.assertIn(record["reference_source"], ALLOWED_HAXE_SOURCES)
        self.assertTrue(
            str(record["reference_url"]).startswith(ALLOWED_HAXE_URL_PREFIXES),
            f"{spec.scar_id} URL {record['reference_url']!r} not in allowed prefixes",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(HAXE_SCAR_SPECS))

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_ROOT_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_haxe_scars_pass_shared_contract_harness(self) -> None:
    """Every Haxe scar row in scars_registry.db passes schema, prose, probe, keyword, and provenance checks."""
    validator = ScarCandidateValidator()
    for spec in HAXE_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertIn(row["reference_source"], ALLOWED_HAXE_SOURCES)
        self.assertTrue(
            str(row["reference_url"]).startswith(ALLOWED_HAXE_URL_PREFIXES)
        )

  def test_negative_falsification_rejects_malformed_haxe_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, and non-permissive licenses with specific messages."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-HAXE-TYPE-0001",
        "SCAR-LANG-HAXE-AST-0002",
        "SCAR-LANG-HAXE-SEC-0001",
        "SCAR-LANG-HAXE-ARCH-0001",
    )
    for scar_id in sample_ids:
      with self.subTest(scar_id=scar_id):
        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, scar_id)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(validator.validate(row), [])

        mutated_semicolon = dict(row)
        mutated_semicolon["wound"] = f"{row['wound']}; bad."
        semi_errors = validator.validate(mutated_semicolon)
        self.assertTrue(
            any("semicolon" in err.lower() for err in semi_errors), semi_errors
        )

        mutated_emdash = dict(row)
        mutated_emdash["reflex"] = f"{row['reflex']} \u2014 bad."
        emdash_errors = validator.validate(mutated_emdash)
        self.assertTrue(
            any("em-dash" in err.lower() for err in emdash_errors),
            emdash_errors,
        )

        probe_errors = validate_socratic_probe(
            "Check target semantics.", scar_id
        )
        self.assertTrue(any("?" in err for err in probe_errors), probe_errors)

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        for bad_lic in ("GPL-3.0-only", "CC-BY-NC-4.0"):
          lic_errors = validate_provenance_fields(
              bad_lic,
              "Official Haxe Manual (HaxeFoundation/HaxeManual)",
              "https://haxe.org/manual/",
              scar_id=scar_id,
              require_permissive_license=True,
          )
          self.assertTrue(
              any("permissive allowlist" in err.lower() for err in lic_errors),
              lic_errors,
          )

    empty_cb_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-HAXE-PERF-0001"
    )
    self.assertIsNotNone(empty_cb_row)
    assert empty_cb_row is not None
    self.assertEqual(validator.validate(empty_cb_row), [])
    mutated_none_cb = dict(empty_cb_row)
    mutated_none_cb["circuit_breaker"] = None
    none_cb_errors = validator.validate(mutated_none_cb)
    self.assertTrue(
        any("circuit_breaker" in err.lower() for err in none_cb_errors),
        none_cb_errors,
    )

  def test_remediated_round1_haxe_semantics_and_accuracy(self) -> None:
    """Remediated Haxe scars reflect exact nullSafety package paths, Eval semantics, and dual-pipe draining."""
    null_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-HAXE-TYPE-0006"
    )
    self.assertIsNotNone(null_row)
    assert null_row is not None
    self.assertNotIn('nullSafety("src"', null_row["reflex"])
    self.assertIn('nullSafety("app", Strict)', null_row["reflex"])

    test_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-HAXE-TEST-0001"
    )
    self.assertIsNotNone(test_row)
    assert test_row is not None
    self.assertNotIn("32-bit `Int` wrapping, or `-dce full`", test_row["wound"])
    self.assertIn("UTF-16", test_row["wound"])

    sys_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-HAXE-SYS-0001"
    )
    self.assertIsNotNone(sys_row)
    assert sys_row is not None
    self.assertIn("sys.thread.Thread", sys_row["reflex"])


class TestHaxeScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, cross-language isolation, and sync survival (GH-475)."""

  def test_query_scars_and_mcp_discover_all_haxe_scars_by_happy_path_queries(
      self,
  ) -> None:
    """Every Haxe scar is recalled via query_scars and MCP workflow_query_scars using happy-path queries."""
    all_haxe = query_scars(
        BUNDLED_SCARS_DB,
        language="haxe",
        exclude_categories=["WORKFLOW"],
        limit=100,
    )
    all_haxe_ids = {row["id"] for row in all_haxe}
    expected_ids = {spec.scar_id for spec in HAXE_SCAR_SPECS}
    self.assertEqual(all_haxe_ids, expected_ids)

    for spec in HAXE_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, check="mcp_discovery"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "haxe",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

  def test_comprehensive_haxe_keywords_rank_precisely_and_isolate_languages(
      self,
  ) -> None:
    """Specific happy-path Haxe queries rank intended scars first while unrelated and foreign queries stay isolated."""
    ranking_cases = (
        ("haxe Null<Int> static target", "SCAR-LANG-HAXE-TYPE-0001"),
        ("haxe Dynamic vs Any", "SCAR-LANG-HAXE-TYPE-0002"),
        ("haxe @:from implicit cast", "SCAR-LANG-HAXE-TYPE-0003"),
        ("haxe Type.enumEq", "SCAR-LANG-HAXE-TYPE-0005"),
        ("haxe nullSafety StrictThreaded", "SCAR-LANG-HAXE-TYPE-0006"),
        ("haxe haxe.Int32 arithmetic", "SCAR-LANG-HAXE-MATH-0001"),
        ("haxe Std.parseInt", "SCAR-LANG-HAXE-MATH-0002"),
        ("haxe Reflect.compareMethods", "SCAR-LANG-HAXE-DATA-0002"),
        ("haxe haxe.ds.ObjectMap", "SCAR-LANG-HAXE-DATA-0004"),
        ("haxe Context.defined", "SCAR-LANG-HAXE-AST-0002"),
        ("haxe @:build macro order", "SCAR-LANG-HAXE-AST-0003"),
        ("haxe -dce full", "SCAR-LANG-HAXE-BUILD-0001"),
        ("haxe UnicodeString", "SCAR-LANG-HAXE-I18N-0001"),
        ("haxe StringTools.fastCodeAt", "SCAR-LANG-HAXE-I18N-0002"),
        ("haxe StringBuf", "SCAR-LANG-HAXE-PERF-0002"),
        ("haxe switch case variable capture", "SCAR-LANG-HAXE-SYNTAX-0001"),
        ("haxe no finally block haxe", "SCAR-LANG-HAXE-ERR-0001"),
        ("haxe haxe.Unserializer", "SCAR-LANG-HAXE-SEC-0001"),
        ("haxe process.exitCode", "SCAR-LANG-HAXE-SYS-0001"),
        ("haxe sys.thread.Deque", "SCAR-LANG-HAXE-CONC-0001"),
        ("haxe Date.getMonth zero indexed", "SCAR-LANG-HAXE-TIME-0001"),
        ("haxe BaseScript CLI pattern", "SCAR-LANG-HAXE-ARCH-0001"),
    )
    for query_text, expected_id in ranking_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="haxe",
            limit=10,
        )
        hit_ids = [row["id"] for row in hits]
        self.assertIn(expected_id, hit_ids)
        self.assertEqual(
            hit_ids[0],
            expected_id,
            f"Specific Haxe query '{query_text}' should rank {expected_id} first, got {hit_ids[:3]}",
        )

    for spec in HAXE_SCAR_SPECS:
      row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, spec.scar_id)
      self.assertIsNotNone(row)
      assert row is not None
      self.assertGreaterEqual(
          len(json.loads(row["keywords"])),
          12,
          f"{spec.scar_id} must carry comprehensive happy-path keywords",
      )

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="haxe",
        limit=10,
    )
    self.assertEqual(unrelated, [])

    other_lang_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="haxe Context.defined",
        language="python",
        limit=10,
    )
    self.assertFalse(
        any(row["id"].startswith("SCAR-LANG-HAXE-") for row in other_lang_hits),
        f"Haxe scars must not leak into python queries: {other_lang_hits}",
    )

    universal_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="haxe Context.defined",
        language="universal",
        exclude_categories=["WORKFLOW"],
        limit=10,
    )
    self.assertFalse(
        any(row["id"].startswith("SCAR-LANG-HAXE-") for row in universal_hits),
        f"Haxe scars must not leak into universal queries: {universal_hits}",
    )

  def test_upstream_sync_preserves_all_haxe_scars(self) -> None:
    """SyncSyntheticScarsScript preserves all 37 Haxe scars on an isolated copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in HAXE_SCAR_SPECS),
        etag='"mock-haxe-scars-etag"',
    )


if __name__ == "__main__":
  unittest.main()

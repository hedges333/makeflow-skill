#!/usr/bin/env python3
"""Hermetic contract tests for Odin synthetic scars and idiomatic defaults (GH-474).

Verifies skills/makeflow/references/polyglot/odin.md strict static-analysis
defaults, Testable Script Pattern (Runner), Idiomatic Design Defaults, and
curated Zlib lookup links, docs/polyglot.md synchronization, all 34 Odin
per-scar JSON files under skills/makeflow/data/scars/odin/, bundled SQLite
registry compilation parity, Simple English/probe/keyword/Zlib provenance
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

ODIN_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "odin.md"
)
POLYGLOT_DOC_PATH = os.path.join(_REPO_ROOT, "docs", "polyglot.md")
SCARS_ROOT_DIR = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars")
ODIN_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "odin")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Memory Management, Allocators, and Lifetimes",
    "### Data Containers, Slices, and Ownership",
    "### Types, Zero Values, Unions, and Control Flow",
    "### Procedures, Error Handling, and Scoping",
    "### C Interoperability and Raw Pointers",
    "### Concurrency, Atomics, and Thread Isolation",
    "### I/O, UTF-8, Security, and Time",
    "### Testing, Builds, and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://odin-lang.org/docs/overview/",
    "https://odin-lang.org/docs/faq/",
    "https://pkg.odin-lang.org/core/mem/",
    "https://pkg.odin-lang.org/core/mem/virtual/",
    "https://pkg.odin-lang.org/core/strings/",
    "https://pkg.odin-lang.org/core/flags/",
    "https://pkg.odin-lang.org/core/c/",
    "https://pkg.odin-lang.org/core/thread/",
    "https://pkg.odin-lang.org/core/sync/",
    "https://pkg.odin-lang.org/core/unicode/utf8/",
    "https://pkg.odin-lang.org/core/crypto/",
    "https://pkg.odin-lang.org/core/time/",
    "https://pkg.odin-lang.org/core/testing/",
    "https://pkg.odin-lang.org/core/encoding/json/",
    "https://github.com/odin-lang/Odin",
)

ALLOWED_ZLIB_SOURCES = (
    "Official Odin Overview and FAQ (odin-lang/odin-lang.org)",
    "Official Odin Core Library Documentation (odin-lang/Odin)",
)

ALLOWED_ZLIB_URL_PREFIXES = (
    "https://odin-lang.org/",
    "https://pkg.odin-lang.org/",
    "https://github.com/odin-lang/Odin/",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "understanding the odin programming language",
    "zylinski.se",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _odin_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Odin scar.

  Args:
    scar_id: Canonical SCAR-LANG-ODIN-* identifier.
    category: Canonical uppercase domain category code.
    mf_targets: Expected Makeflow integer target tuple.
    trigger_queries: Happy-path FTS5 query strings expected to recall the scar.
    has_circuit_breaker: Whether circuit_breaker must be non-empty.

  Returns:
    Immutable ScarContractSpec instance.
  """
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("odin",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license="Zlib",
      require_reference=True,
      exclude_categories=("WORKFLOW",),
      min_keywords=10,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


ODIN_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # DATA (6)
    _odin_spec(
        "SCAR-LANG-ODIN-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        ("odin context.temp_allocator", "odin fmt.tprintf lifetime"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        ("odin dynamic array pointer", "odin generational handle arena"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        ("odin insert into map during loop", "odin map rehash during loop"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        ("odin for loop reference", "odin mutate struct in slice"),
        has_circuit_breaker=False,
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        ("odin struct copy value semantics", "odin slice.clone deep copy"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        ("odin slice local fixed array", "odin fmt.bprintf stack buffer"),
    ),
    # SYS (4)
    _odin_spec(
        "SCAR-LANG-ODIN-SYS-0001",
        "SYS",
        EXEC_TARGETS,
        ("odin defer lexical scope", "odin defer inside if block"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-SYS-0002",
        "SYS",
        EXEC_TARGETS,
        ("odin delete slice allocator", "odin free pointer matching allocator"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-SYS-0003",
        "SYS",
        EXEC_TARGETS,
        ("odin mem.Arena free_all", "odin vmem.arena_temp_begin"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-SYS-0004",
        "SYS",
        EXEC_TARGETS,
        ("odin clear vs delete", "odin reuse dynamic array capacity"),
    ),
    # PERF (2)
    _odin_spec(
        "SCAR-LANG-ODIN-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        ("odin strings.Builder", "odin reserve dynamic array"),
        has_circuit_breaker=False,
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        ("odin game loop temp allocator", "odin server request temp reset"),
    ),
    # TYPE (4)
    _odin_spec(
        "SCAR-LANG-ODIN-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        ("odin zero initialization struct", "odin Maybe optional value"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        ("odin union type assertion", "odin switch v in union"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        ("odin #partial switch enum", "odin exhaustive switch union"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        ("odin map lookup ok", "odin key in map check"),
        has_circuit_breaker=False,
    ),
    # ERR (2)
    _odin_spec(
        "SCAR-LANG-ODIN-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        ("odin or_return cleanup", "odin require_results attribute"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        ("odin assert vs ensure", "odin disable-assert compiler flag"),
    ),
    # SYNTAX (1)
    _odin_spec(
        "SCAR-LANG-ODIN-SYNTAX-0001",
        "SYNTAX",
        EXEC_TARGETS,
        ("odin or_else operator", "odin or_break or_continue"),
    ),
    # MATH (1)
    _odin_spec(
        "SCAR-LANG-ODIN-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        ("odin unsigned integer wrap", "odin #reverse for loop"),
    ),
    # ARCH (2)
    _odin_spec(
        "SCAR-LANG-ODIN-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        ("odin allocator context.allocator", "odin procedure allocator parameter"),
        has_circuit_breaker=False,
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        ("odin flags.parse vs flags.parse_or_exit", "odin testable cli runner"),
    ),
    # INTEROP (4)
    _odin_spec(
        "SCAR-LANG-ODIN-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        ("odin runtime.default_context", "odin calling convention FFI"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-INTEROP-0002",
        "INTEROP",
        PLAN_TARGETS,
        ("odin strings.clone_to_cstring", "odin cstring conversion"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-INTEROP-0003",
        "INTEROP",
        PLAN_TARGETS,
        ("odin multipointer", "odin slice.from_ptr C array"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-INTEROP-0004",
        "INTEROP",
        PLAN_TARGETS,
        ("odin core:c bindings", "odin Windows LLP64 vs LP64"),
    ),
    # CONC (2)
    _odin_spec(
        "SCAR-LANG-ODIN-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        ("odin core:thread init_context", "odin thread.create_and_start"),
    ),
    _odin_spec(
        "SCAR-LANG-ODIN-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        ("odin sync.guard critical section", "odin sync.atomic_load atomic_store"),
    ),
    # I18N (1)
    _odin_spec(
        "SCAR-LANG-ODIN-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        ("odin utf8 string slicing", "odin core:unicode/utf8 rune_count"),
        has_circuit_breaker=False,
    ),
    # SEC (1)
    _odin_spec(
        "SCAR-LANG-ODIN-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        ("odin core:crypto rand_bytes", "odin generate session token"),
    ),
    # TIME (1)
    _odin_spec(
        "SCAR-LANG-ODIN-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        ("odin core:time tick_now", "odin time.tick_since duration"),
        has_circuit_breaker=False,
    ),
    # BUILD (1)
    _odin_spec(
        "SCAR-LANG-ODIN-BUILD-0001",
        "BUILD",
        EXEC_TARGETS,
        ("odin no-bounds-check flag", "odin #no_bounds_check directive"),
    ),
    # TEST (1)
    _odin_spec(
        "SCAR-LANG-ODIN-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        ("odin core:testing", "odin mem.Tracking_Allocator test"),
    ),
    # WIRE (1)
    _odin_spec(
        "SCAR-LANG-ODIN-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        ("odin core:encoding/json unmarshal", "odin json.destroy_value cleanup"),
    ),
)


class TestOdinPolyglotGuide(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/odin.md structure and defaults."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/odin.md as UTF-8 text."""
    with open(ODIN_GUIDE_PATH, "r", encoding="utf-8") as handle:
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
    """Guide preserves core sections and documents strict Odin static analysis."""
    text = self._read_guide()
    for heading in (
        "# Polyglot Stack Guide: Odin",
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation and Memory Safety",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (Runner)",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ):
      self.assertIn(heading, text, f"Missing heading: {heading}")

    for compat_token in (
        "ols.json",
        "package",
        "main :: proc()",
        "_test.odin",
        "//",
        "odin doc",
        "mem.Tracking_Allocator",
    ):
      self.assertIn(
          compat_token,
          text,
          f"odin.md must preserve compatibility token '{compat_token}'",
      )

    for tool_token in (
        "odin check <package_dir> -vet -strict-style -disallow-do",
        "odin test <package_dir> -vet",
        "odinfmt",
        "^os.File",
        "vmem.arena_allocator(&arena)",
    ):
      self.assertIn(
          tool_token,
          text,
          f"odin.md must document strict static-analysis or modern stdlib token '{tool_token}'",
      )

    for obsolete_token in ("os.stream_from_handle", "os.Handle"):
      self.assertNotIn(
          obsolete_token,
          text,
          f"odin.md must not reference deprecated core:os symbol '{obsolete_token}'",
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
    odin_row = next(
        (
            line
            for line in polyglot_doc.splitlines()
            if line.startswith("| Odin |")
        ),
        "",
    )
    for token in (
        "odin test",
        "odin check -vet -strict-style",
        "odinfmt",
    ):
      self.assertIn(
          token,
          odin_row,
          f"docs/polyglot.md Odin row missing token '{token}'",
      )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"odin.md must not cite excluded source '{forbidden}'",
      )

  def test_testable_script_pattern_runner_implements_six_stage_lifecycle(
      self,
  ) -> None:
    """Testable Script Pattern (Runner) demonstrates all six SCAR-ARCH-0005 stages."""
    text = self._read_guide()
    section = self._extract_h2_section(
        text, "## Testable Script Pattern (Runner)"
    )

    for required_token in (
        "SCAR-ARCH-0005",
        "../14_design_patterns_and_architecture.md",
        'import "core:flags"',
        'import "core:io"',
        'import "core:os"',
        "Script_Streams :: struct",
        "stdin:  io.Stream",
        "stdout: io.Stream",
        "stderr: io.Stream",
        "Runner :: struct",
        "parse_args:",
        "setup:",
        "run:",
        "cleanup:",
        "execute :: proc(",
        "os.to_stream(os.stdin)",
        "os.to_stream(os.stdout)",
        "os.to_stream(os.stderr)",
        "flags.parse(",
        "flags.Help_Request",
        "flags.write_usage(streams.stdout, typeid_of(Sync_Config),",
        "defer if setup_ok",
        "main :: proc()",
        "os.exit(code)",
    ):
      self.assertIn(
          required_token,
          section,
          f"Runner section missing lifecycle token '{required_token}'",
      )

    code_match = re.search(r"```odin\s*\n(.*?)```", section, re.DOTALL)
    self.assertIsNotNone(
        code_match, "Expected fenced ```odin block in Runner section"
    )
    assert code_match is not None
    code_body = code_match.group(1)

    self.assertNotIn(
        "flags.parse_or_exit",
        code_body,
        "Runner snippet must use flags.parse instead of flags.parse_or_exit",
    )
    self.assertNotIn(
        "os.stream_from_handle",
        code_body,
        "Runner snippet must use os.to_stream instead of deprecated os.stream_from_handle",
    )
    before_main, _, _ = code_body.partition("main :: proc()")
    self.assertNotIn(
        "os.exit(",
        before_main,
        "Runner business logic and execute must not call os.exit() directly",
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
            f"Runner prose sentence exceeds 20-word limit ({wc} words): {sent}",
        )

  def test_idiomatic_design_defaults_bullets_subheadings_and_simple_english(
      self,
  ) -> None:
    """Idiomatic Design Defaults has 8 subheadings, <=80 Simple English bullets, and Zlib links."""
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


class TestOdinScarsSchemaAndParity(unittest.TestCase):
  """Verify Odin JSON scar files, SQLite contract invariants, and negative checks (GH-474)."""

  def test_odin_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every Odin scar exists as a 24-key JSON file and matches scars_registry.db."""
    self.assertTrue(
        os.path.isdir(ODIN_SCARS_DIR),
        f"Expected Odin scar directory at {ODIN_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(ODIN_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in ODIN_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in ODIN_SCAR_SPECS:
      json_path = os.path.join(ODIN_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["odin"])
        self.assertEqual(record["license"], "Zlib")
        self.assertIn(record["reference_source"], ALLOWED_ZLIB_SOURCES)
        self.assertTrue(
            str(record["reference_url"]).startswith(ALLOWED_ZLIB_URL_PREFIXES),
            f"{spec.scar_id} URL {record['reference_url']!r} not in allowed Zlib prefixes",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(ODIN_SCAR_SPECS))

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_ROOT_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_odin_scars_pass_shared_contract_harness(self) -> None:
    """Every Odin scar row in scars_registry.db passes schema, prose, probe, keyword, and Zlib provenance checks."""
    validator = ScarCandidateValidator()
    for spec in ODIN_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertIn(row["reference_source"], ALLOWED_ZLIB_SOURCES)
        self.assertTrue(
            str(row["reference_url"]).startswith(ALLOWED_ZLIB_URL_PREFIXES)
        )

  def test_negative_falsification_rejects_malformed_odin_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, and non-permissive licenses with specific messages."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-ODIN-DATA-0001",
        "SCAR-LANG-ODIN-SYS-0001",
        "SCAR-LANG-ODIN-INTEROP-0001",
        "SCAR-LANG-ODIN-SEC-0001",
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

        probe_errors = validate_socratic_probe("Check allocator lifetime.", scar_id)
        self.assertTrue(any("?" in err for err in probe_errors), probe_errors)

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        for bad_lic in ("GPL-3.0-only", "CC-BY-NC-4.0"):
          lic_errors = validate_provenance_fields(
              bad_lic,
              "Official Odin Overview and FAQ (odin-lang/odin-lang.org)",
              "https://odin-lang.org/docs/overview/",
              scar_id=scar_id,
              require_permissive_license=True,
          )
          self.assertTrue(
              any("permissive allowlist" in err.lower() for err in lic_errors),
              lic_errors,
          )

    empty_cb_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-ODIN-DATA-0004"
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

  def test_remediated_round1_odin_semantics_and_stdlib_accuracy(self) -> None:
    """Remediated scars reflect exact Odin map tombstone, assert flag, and vmem allocator semantics."""
    map_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-ODIN-DATA-0003"
    )
    self.assertIsNotNone(map_row)
    assert map_row is not None
    self.assertNotIn("shifts bucket layout", map_row["wound"].lower())
    self.assertIn("tombstone", map_row["reflex"].lower())

    err_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-ODIN-ERR-0002"
    )
    self.assertIsNotNone(err_row)
    assert err_row is not None
    self.assertNotIn("-o:speed", err_row["wound"])
    self.assertNotIn("core:runtime", err_row["keywords"])
    self.assertIn("base:runtime", err_row["keywords"])

    wire_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-ODIN-WIRE-0001"
    )
    self.assertIsNotNone(wire_row)
    assert wire_row is not None
    self.assertIn("vmem.arena_allocator(&arena)", wire_row["reflex"])


class TestOdinScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, cross-language isolation, and sync survival (GH-474)."""

  def test_query_scars_and_mcp_discover_all_odin_scars_by_happy_path_queries(
      self,
  ) -> None:
    """Every Odin scar is recalled via query_scars and MCP workflow_query_scars using happy-path queries."""
    all_odin = query_scars(
        BUNDLED_SCARS_DB,
        language="odin",
        exclude_categories=["WORKFLOW"],
        limit=100,
    )
    all_odin_ids = {row["id"] for row in all_odin}
    expected_ids = {spec.scar_id for spec in ODIN_SCAR_SPECS}
    self.assertEqual(all_odin_ids, expected_ids)

    for spec in ODIN_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, check="mcp_discovery"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "odin",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

  def test_comprehensive_odin_keywords_rank_precisely_and_isolate_languages(
      self,
  ) -> None:
    """Specific happy-path Odin queries rank intended scars first while unrelated and foreign queries stay isolated."""
    ranking_cases = (
        ("odin fmt.tprintf lifetime", "SCAR-LANG-ODIN-DATA-0001"),
        ("odin generational handle arena", "SCAR-LANG-ODIN-DATA-0002"),
        ("odin defer inside if block", "SCAR-LANG-ODIN-SYS-0001"),
        ("odin vmem.arena_temp_begin", "SCAR-LANG-ODIN-SYS-0003"),
        ("odin clear vs delete", "SCAR-LANG-ODIN-SYS-0004"),
        ("odin #partial switch enum", "SCAR-LANG-ODIN-TYPE-0003"),
        ("odin require_results attribute", "SCAR-LANG-ODIN-ERR-0001"),
        ("odin flags.parse vs flags.parse_or_exit", "SCAR-LANG-ODIN-ARCH-0002"),
        ("odin runtime.default_context", "SCAR-LANG-ODIN-INTEROP-0001"),
        ("odin strings.clone_to_cstring", "SCAR-LANG-ODIN-INTEROP-0002"),
        ("odin core:thread init_context", "SCAR-LANG-ODIN-CONC-0001"),
        ("odin core:crypto rand_bytes", "SCAR-LANG-ODIN-SEC-0001"),
        ("odin core:time tick_now", "SCAR-LANG-ODIN-TIME-0001"),
        ("odin core:encoding/json unmarshal", "SCAR-LANG-ODIN-WIRE-0001"),
    )
    for query_text, expected_id in ranking_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="odin",
            limit=10,
        )
        hit_ids = [row["id"] for row in hits]
        self.assertIn(expected_id, hit_ids)
        self.assertEqual(
            hit_ids[0],
            expected_id,
            f"Specific Odin query '{query_text}' should rank {expected_id} first, got {hit_ids[:3]}",
        )

    for spec in ODIN_SCAR_SPECS:
      row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, spec.scar_id)
      self.assertIsNotNone(row)
      assert row is not None
      self.assertGreaterEqual(
          len(json.loads(row["keywords"])),
          10,
          f"{spec.scar_id} must carry comprehensive happy-path keywords",
      )

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="odin",
        limit=10,
    )
    self.assertEqual(unrelated, [])

    other_lang_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="odin context.temp_allocator",
        language="python",
        limit=10,
    )
    self.assertFalse(
        any(row["id"].startswith("SCAR-LANG-ODIN-") for row in other_lang_hits),
        f"Odin scars must not leak into python queries: {other_lang_hits}",
    )

  def test_upstream_sync_preserves_all_odin_scars(self) -> None:
    """SyncSyntheticScarsScript preserves all 34 Odin scars on an isolated copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in ODIN_SCAR_SPECS),
        etag='"mock-odin-scars-etag"',
    )


if __name__ == "__main__":
  unittest.main()

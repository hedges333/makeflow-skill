#!/usr/bin/env python3
"""Hermetic contract tests for Nim synthetic scars and idiomatic defaults (GH-472).

Verifies skills/makeflow/references/polyglot/nim.md strict static-analysis
defaults, Testable Script Pattern (Runner), Idiomatic Design Defaults, and
curated permissive lookup links, docs/polyglot.md synchronization, all 56 Nim
per-scar JSON files under skills/makeflow/data/scars/nim/, bundled SQLite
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

NIM_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "nim.md"
)
POLYGLOT_DOC_PATH = os.path.join(_REPO_ROOT, "docs", "polyglot.md")
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
NIM_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "nim")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Memory Management, ARC/ORC, and Move Semantics",
    "### Types, Value Objects, and Data Containers",
    "### Procedures, Effects, and Error Handling",
    "### C Interoperability and Raw Pointers",
    "### Multithreading, Isolation, and Async I/O",
    "### Templates, Macros, and Compile-Time Code",
    "### Security, Networking, I/O, and Unicode",
    "### Testing, Nimble, and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://nim-lang.org/docs/manual.html",
    "https://nim-lang.org/docs/gc.html",
    "https://nim-lang.org/docs/destructors.html",
    "https://nim-lang.org/docs/nep1.html",
    "https://nim-lang.org/docs/nimc.html",
    "https://nim-lang.org/docs/macros.html",
    "https://nim-lang.org/docs/asyncdispatch.html",
    "https://nim-lang.org/docs/isolation.html",
    "https://nim-lang.org/docs/osproc.html",
    "https://nim-lang.org/docs/httpclient.html",
    "https://github.com/nim-lang/db_connector",
    "https://github.com/nim-lang/nimble",
    "https://github.com/arnetheduck/nph",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "nim in action",
    "mastering nim",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _nim_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Nim scar.

  Args:
    scar_id: Canonical SCAR-LANG-NIM-* identifier.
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
      languages=("nim",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=(),
      min_keywords=10,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


NIM_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # PERF (6)
    _nim_spec(
        "SCAR-LANG-NIM-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("nim mm arc ref object", "nim cyclic data structure"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("nim custom destructor destroy hook", "nim wasMoved sink hook"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-PERF-0003",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("nim cursor pragma reference", "nim cursor inference traversal"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-PERF-0004",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("nim trace hook custom container", "nim UncheckedArray ref elements"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-PERF-0005",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("nim sink lent openArray", "nim pass seq by reference"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-PERF-0006",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("nim newStringOfCap loop", "nim newSeqOfCap preallocate"),
    ),
    # DATA (6)
    _nim_spec(
        "SCAR-LANG-NIM-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("nim implicit result variable", "nim early return result"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("nim var parameter aliasing", "nim lent view lifetime"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("nim case object variant", "nim variant kind discriminator"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("nim table iteration delete", "nim hashset loop prune"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("nim seq addr pointer", "nim seq add reallocation"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("nim TableRef value object copy", "nim deepCopy nested ref"),
    ),
    # ARCH (5)
    _nim_spec(
        "SCAR-LANG-NIM-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("nim object vs ref object", "nim stack allocated value type"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("nim quit cli exit code", "nim testable cli runner"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ARCH-0003",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("nim proc vs method dispatch", "nim RootObj inheritance method"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ARCH-0004",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("nim isMainModule entrypoint", "nim module top level import"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ARCH-0005",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("nim func vs proc noSideEffect", "nim strictFuncs pure function"),
    ),
    # INTEROP (6)
    _nim_spec(
        "SCAR-LANG-NIM-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        "MIT",
        ("nim cstring conversion FFI", "nim pass string to C"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-INTEROP-0002",
        "INTEROP",
        PLAN_TARGETS,
        "MIT",
        ("nim C callback user data", "nim GC_ref GC_unref pointer"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-INTEROP-0003",
        "INTEROP",
        PLAN_TARGETS,
        "MIT",
        ("nim importc cdecl bycopy", "nim C struct binding header"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-INTEROP-0004",
        "INTEROP",
        PLAN_TARGETS,
        "MIT",
        ("nim allocShared deallocShared", "nim C malloc free interop"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-INTEROP-0005",
        "INTEROP",
        PLAN_TARGETS,
        "MIT",
        ("nim pass seq to C buffer", "nim openArray pointer length"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-INTEROP-0006",
        "INTEROP",
        PLAN_TARGETS,
        "MIT",
        ("nim exportc callback cdecl", "nim raises pragma FFI"),
    ),
    # CONC (5)
    _nim_spec(
        "SCAR-LANG-NIM-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("nim gcsafe cast pragma", "nim multithreading global state"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("nim std isolation Isolated", "nim share ref across threads"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("nim threadvar pragma", "nim thread local storage worker"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-CONC-0004",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("nim std locks withLock", "nim acquire release mutex"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-CONC-0005",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("nim initLock deinitLock", "nim Channel open close"),
    ),
    # ASYNC (4)
    _nim_spec(
        "SCAR-LANG-NIM-ASYNC-0001",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("nim asyncCheck Future", "nim background async task"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ASYNC-0002",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("nim sleepAsync event loop", "nim AsyncHttpClient asyncfile"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ASYNC-0003",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("nim std sugar capture loop", "nim closure in for loop"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ASYNC-0004",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("nim waitFor asyncdispatch", "nim nested waitFor runForever"),
    ),
    # AST (4)
    _nim_spec(
        "SCAR-LANG-NIM-AST-0001",
        "AST",
        EXEC_TARGETS,
        "MIT",
        ("nim bindSym vs ident macro", "nim genSym hygiene NimNode"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-AST-0002",
        "AST",
        EXEC_TARGETS,
        "MIT",
        ("nim template parameter evaluation", "nim template vs inline proc"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-AST-0003",
        "AST",
        EXEC_TARGETS,
        "MIT",
        ("nim dirty pragma template", "nim inject hygienic template"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-AST-0004",
        "AST",
        EXEC_TARGETS,
        "MIT",
        ("nim nimvm static block", "nim compile time execution VM"),
    ),
    # SYNTAX (2)
    _nim_spec(
        "SCAR-LANG-NIM-SYNTAX-0001",
        "SYNTAX",
        EXEC_TARGETS,
        "MIT",
        ("nim style insensitivity NEP 1", "nim snake case camel case"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-SYNTAX-0002",
        "SYNTAX",
        EXEC_TARGETS,
        "MIT",
        ("nim pure enum pragma", "nim enum naming NEP 1"),
    ),
    # TYPE (3)
    _nim_spec(
        "SCAR-LANG-NIM-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("nim isNil nullable ref", "nim callback proc nil guard"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("nim uint Natural int64", "nim fixed width integers"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("nim JsonNode getOrDefault", "nim parseJson hasKey JObject"),
    ),
    # ERR (3)
    _nim_spec(
        "SCAR-LANG-NIM-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("nim try except hierarchy", "nim specific exception handling"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("nim assert vs doAssert", "nim release build validation"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("nim std options Option get", "nim isSome default fallback"),
    ),
    # BUILD (2)
    _nim_spec(
        "SCAR-LANG-NIM-BUILD-0001",
        "BUILD",
        EXEC_TARGETS,
        "MIT",
        ("nim release vs danger flag", "nim production compiler flags"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-BUILD-0002",
        "BUILD",
        EXEC_TARGETS,
        "BSD-3-Clause",
        ("nimble lockfile requires", "nim dependency pinning CI"),
    ),
    # SEC (4)
    _nim_spec(
        "SCAR-LANG-NIM-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("nim std osproc startProcess", "nim poEvalCommand execCmd"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("nim std sysrand urandom", "nim generate session token"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("nim joinPath normalizedPath", "nim isRelativeTo path check"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("nim httpclient sslContext", "nim verifyMode CVerifyPeer"),
    ),
    # NET (1)
    _nim_spec(
        "SCAR-LANG-NIM-NET-0001",
        "NET",
        EXEC_TARGETS,
        "MIT",
        ("nim newHttpClient timeout", "nim httpclient close socket"),
    ),
    # DB (1)
    _nim_spec(
        "SCAR-LANG-NIM-DB-0001",
        "DB",
        PLAN_TARGETS,
        "MIT",
        ("nim db_connector db_sqlite", "nim sql placeholder question mark"),
    ),
    # I18N (1)
    _nim_spec(
        "SCAR-LANG-NIM-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "MIT",
        ("nim std unicode runeLen", "nim UTF-8 string slicing"),
    ),
    # TIME (1)
    _nim_spec(
        "SCAR-LANG-NIM-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "MIT",
        ("nim std monotimes getMonoTime", "nim measure latency duration"),
    ),
    # TEST (2)
    _nim_spec(
        "SCAR-LANG-NIM-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "MIT",
        ("nim std unittest setup teardown", "nim createTempDir fixture"),
    ),
    _nim_spec(
        "SCAR-LANG-NIM-TEST-0002",
        "TEST",
        EXEC_TARGETS,
        "MIT",
        ("nim test async waitFor", "nim Channel test synchronization"),
    ),
)


class TestNimPolyglotGuide(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/nim.md structure and defaults."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/nim.md as UTF-8 text."""
    with open(NIM_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_preserves_core_sections_and_strict_static_analysis_tooling(
      self,
  ) -> None:
    """Guide preserves core sections and documents strict Nim static analysis."""
    text = self._read_guide()
    for heading in (
        "# Polyglot Stack Guide: Nim",
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (Runner)",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ):
      self.assertIn(heading, text, f"Missing heading: {heading}")

    for compat_token in (
        "src/",
        "isMainModule",
        "tests/t_",
        "##",
        "runnableExamples",
        "nim doc",
    ):
      self.assertIn(
          compat_token,
          text,
          f"nim.md must preserve compatibility token '{compat_token}'",
      )

    for tool_token in (
        "nim check --warningAsError[UnusedImport]:on",
        "--warningAsError[BareExcept]:on",
        "--warningAsError[GcUnsafe]:on",
        "--styleCheck:error",
        "nim c --mm:orc --warningAsError[GcUnsafe]:on",
        "nimble test",
        "testament",
        "nph --check",
        "nimpretty",
    ):
      self.assertIn(
          tool_token,
          text,
          f"nim.md must document strict static-analysis tool token '{tool_token}'",
      )
    self.assertNotIn(
        "--warningsAsErrors",
        text,
        "nim.md must not document the non-existent --warningsAsErrors Nim flag",
    )

    with open(POLYGLOT_DOC_PATH, "r", encoding="utf-8") as handle:
      polyglot_doc = handle.read()
    nim_row = next(
        (
            line
            for line in polyglot_doc.splitlines()
            if line.startswith("| Nim |")
        ),
        "",
    )
    for token in (
        "nim check --warningAsError[UnusedImport]:on --styleCheck:error",
        "nph",
        "nimpretty",
    ):
      self.assertIn(
          token,
          nim_row,
          f"docs/polyglot.md Nim row missing static analysis token '{token}'",
      )
    self.assertNotIn(
        "--warningsAsErrors",
        nim_row,
        "docs/polyglot.md Nim row must not cite non-existent --warningsAsErrors",
    )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"nim.md must not cite excluded commercial source '{forbidden}'",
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
        "std/streams",
        "std/parseopt",
        "stdin",
        "stdout",
        "stderr",
        "parseArgs",
        "if args.len == 0:",
        "initOptParser(args, shortNoVal = {'n'}, longNoVal = @[\"dry-run\"])",
        "setup",
        "run",
        "cleanup",
        "execute",
        "try:",
        "except CatchableError",
        "finally:",
        "when isMainModule:",
        "quit(exitCode)",
    ):
      self.assertIn(
          required_token,
          section,
          f"Runner section missing lifecycle token '{required_token}'",
      )
    self.assertNotIn(
        "{.noSideEffect.}",
        section,
        "Runner snippet must not mark initOptParser-based parseArgs {.noSideEffect.}",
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


class TestNimDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 56 Nim JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-472)."""

  def test_all_nim_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 56 Nim scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(NIM_SCAR_SPECS), 56)
    self.assertTrue(
        os.path.isdir(NIM_SCARS_DIR),
        f"Missing Nim scars dir: {NIM_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(NIM_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in NIM_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in NIM_SCAR_SPECS:
      json_path = os.path.join(NIM_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_nim_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every Nim scar passes row contracts, probe hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(
        r"\b(?:it|they|this|them)\b", re.IGNORECASE
    )
    for spec in NIM_SCAR_SPECS:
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

    nim_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "nim" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(nim_makeflow_rows), 56)

    perf04 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-NIM-PERF-0004"
    )
    self.assertIsNotNone(perf04)
    assert perf04 is not None
    self.assertNotIn(
        "`=trace(dest.data[i], env)`",
        perf04["reflex"],
        "SCAR-LANG-NIM-PERF-0004 must not emit unbackticked =trace(...) call syntax",
    )

    defensive_kw_words = ("avoid", "collision", "panic")
    keyword_counts = set()
    for row in nim_makeflow_rows:
      kws = json.loads(row["keywords"])
      keyword_counts.add(len(kws))
      for kw in kws:
        kw_low = kw.lower()
        for word in defensive_kw_words:
          self.assertNotIn(
              word,
              kw_low,
              f"{row['id']} keyword '{kw}' must stay happy-path without '{word}'",
          )
      for i, a in enumerate(kws):
        for j, b in enumerate(kws):
          if i != j:
            self.assertNotIn(
                a.lower(),
                b.lower(),
                f"{row['id']} has redundant substring keyword pair: '{a}' in '{b}'",
            )
    self.assertGreaterEqual(
        len(keyword_counts),
        4,
        "Nim scar keyword lists must reflect natural per-scar breadth instead of uniform counts",
    )

    sample_id = "SCAR-LANG-NIM-PERF-0001"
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

  def test_all_nim_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 56 Nim scars with zero cross-language leakage."""
    for spec in NIM_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_nim"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "nim",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    non_nim_queries = (
        ("kotlin suspend runCatching", "SCAR-LANG-KOTLIN-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
    )
    for query_text, forbidden_prefix in non_nim_queries:
      with self.subTest(isolation_query=query_text):
        nim_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="nim",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in nim_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    for sibling_lang in ("c", "rust", "python"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="nim mm arc ref object",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sibling_hits if r["id"].startswith("SCAR-LANG-NIM-")],
            [],
        )

  def test_forbidden_tokens_rejects_excluded_nim_sources(self) -> None:
    """assert_scar_row_contract rejects commercial Nim book provenance tokens."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-NIM-PERF-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-NIM-PERF-0099",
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
        "languages": ["nim"],
        "frameworks": [],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "MIT",
        "reference_source": "Official Nim Memory Management Guide (ARC and ORC)",
        "reference_url": "https://nim-lang.org/docs/gc.html",
    }
    spec = _nim_spec(
        "SCAR-LANG-NIM-PERF-0099",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("nim mm arc ref object",),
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
          ("Nim in Action (Manning)", "nim in action"),
          ("Mastering Nim", "mastering nim"),
      ):
        bad_row = dict(base_record, reference_source=bad_source)
        upsert_scar(db_path, bad_row)
        with self.assertRaises(AssertionError) as ctx:
          assert_scar_row_contract(self, db_path, spec)
        self.assertIn(expected_token, str(ctx.exception).lower())

  def test_all_nim_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 56 Nim scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in NIM_SCAR_SPECS],
        etag='"mock-nim-etag"',
    )


if __name__ == "__main__":
  unittest.main()

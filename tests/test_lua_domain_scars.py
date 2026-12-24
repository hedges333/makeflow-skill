#!/usr/bin/env python3
"""Hermetic contract tests for Lua synthetic scars and idiomatic defaults (GH-470).

Verifies skills/makeflow/references/polyglot/lua.md strict static-analysis
defaults, Testable Script Pattern (Runner), Idiomatic Design Defaults, and
curated permissive lookup links, all 57 Lua per-scar JSON files under
skills/makeflow/data/scars/lua/, bundled SQLite registry compilation parity,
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

LUA_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "lua.md"
)
POLYGLOT_DOC_PATH = os.path.join(_REPO_ROOT, "docs", "polyglot.md")
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
LUA_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "lua")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Modules, Scope, and Globals",
    "### Tables, Sequences, and Iteration",
    "### Types, Truthiness, and Functions",
    "### Numbers, Precision, and Strings",
    "### Error Handling, Resources, and Coroutines",
    "### LuaJIT FFI and Performance",
    "### Sandboxing, I/O, and Security",
    "### Busted Testing and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://www.lua.org/manual/5.4/manual.html",
    "https://www.lua.org/manual/5.4/manual.html#6",
    "https://www.lua.org/manual/5.4/manual.html#6.4.1",
    "https://www.lua.org/manual/5.1/manual.html",
    "https://luajit.org/luajit.html",
    "https://luajit.org/ext_ffi_semantics.html",
    "https://luajit.org/ext_ffi_api.html",
    "https://luajit.org/extensions.html",
    "https://luacheck.readthedocs.io/en/stable/warnings.html",
    "https://lunarmodules.github.io/busted/",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "programming in lua",
    "ierusalimschy",
    "lua.org/pil",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _lua_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Lua scar.

  Args:
    scar_id: Canonical SCAR-LANG-LUA-* identifier.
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
      languages=("lua",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license="MIT",
      require_reference=True,
      exclude_categories=(),
      min_keywords=8,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


LUA_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # DATA (9)
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        ("lua length operator sparse table", "lua table.pack explicit count"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        ("lua pairs loop mutate table", "lua next iterator insert key"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        ("lua pairs traversal order", "lua deterministic table serialization"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        ("lua 1-based indexing", "lua table index zero"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        ("lua table.remove in loop", "lua filter array in place"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        ("lua table.sort custom comparator", "lua strict weak ordering sort"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0007",
        "DATA",
        PLAN_TARGETS,
        ("lua metatable __index class prototype", "lua shallow table copy aliasing"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0008",
        "DATA",
        PLAN_TARGETS,
        ("lua table key string vs number", "lua json numeric object keys"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-DATA-0009",
        "DATA",
        PLAN_TARGETS,
        ("lua __index metamethod function", "lua rawget rawset metamethod"),
    ),
    # TYPE (5)
    _lua_spec(
        "SCAR-LANG-LUA-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        ("lua truthiness zero empty string", "lua falsy values false nil"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        ("lua ternary operator and or", "lua conditional expression boolean default"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        ("lua multiple return values", "lua parentheses single result"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        ("lua varargs forward arguments", "lua table.pack table.unpack"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-TYPE-0005",
        "TYPE",
        EXEC_TARGETS,
        ("lua tonumber base 10", "lua string to number conversion"),
    ),
    # MATH (4)
    _lua_spec(
        "SCAR-LANG-LUA-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        ("lua 64-bit integer precision", "luajit 53-bit double limit"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-MATH-0002",
        "MATH",
        EXEC_TARGETS,
        ("lua integer overflow wraparound", "lua floor division operator"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-MATH-0003",
        "MATH",
        EXEC_TARGETS,
        ("lua nan check math.huge", "lua tostring float decimal zero"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-MATH-0004",
        "MATH",
        EXEC_TARGETS,
        ("lua math.randomseed os.time", "lua generate random token uuid"),
    ),
    # ARCH (5)
    _lua_spec(
        "SCAR-LANG-LUA-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        ("lua module pattern local M", "lua global variable _G _ENV"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        ("lua colon vs dot method call", "lua self parameter binding"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-ARCH-0003",
        "ARCH",
        PLAN_TARGETS,
        ("lua require package.loaded cache", "lua circular require dependency"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-ARCH-0004",
        "ARCH",
        PLAN_TARGETS,
        ("lua too many local variables", "lua 200 local limit"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-ARCH-0005",
        "ARCH",
        PLAN_TARGETS,
        ("lua closure capture loop variable", "lua upvalue while repeat loop"),
    ),
    # INTEROP (6)
    _lua_spec(
        "SCAR-LANG-LUA-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        ("luajit ffi cdata lifetime", "luajit ffi.new buffer gc"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-INTEROP-0002",
        "INTEROP",
        PLAN_TARGETS,
        ("luajit ffi.gc finalizer", "luajit disarm ffi.gc nil"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-INTEROP-0003",
        "INTEROP",
        PLAN_TARGETS,
        ("luajit ffi callback function pointer", "luajit callback free slot"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-INTEROP-0004",
        "INTEROP",
        PLAN_TARGETS,
        ("luajit ffi null pointer check", "luajit cdata nil comparison"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-INTEROP-0005",
        "INTEROP",
        PLAN_TARGETS,
        ("luajit ffi array zero based", "luajit ffi.string binary buffer"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-INTEROP-0006",
        "INTEROP",
        PLAN_TARGETS,
        ("luajit ffi.cdef struct declaration", "luajit ffi.typeof guard"),
    ),
    # PERF (5)
    _lua_spec(
        "SCAR-LANG-LUA-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        ("lua string concatenation loop", "lua table.concat buffer"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        ("luajit nyi trace abort", "luajit -jv profile traces"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-PERF-0003",
        "PERF",
        EXEC_TARGETS,
        ("luajit table.new preallocate", "luajit table.clear reuse pool"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-PERF-0004",
        "PERF",
        EXEC_TARGETS,
        ("lua local upvalue cache", "lua cache math.floor local"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-PERF-0005",
        "PERF",
        EXEC_TARGETS,
        ("lua weak table __mode", "lua memoization cache memory"),
    ),
    # CONC (3)
    _lua_spec(
        "SCAR-LANG-LUA-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        ("lua coroutine.resume return value", "lua coroutine scheduler loop"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        ("lua coroutine.yield c boundary", "lua yield inside pcall xpcall"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        ("lua coroutine.status suspended dead", "lua coroutine event dispatcher"),
    ),
    # ERR (4)
    _lua_spec(
        "SCAR-LANG-LUA-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        ("lua xpcall stack traceback", "lua pcall top level boundary"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        ("lua assert string.format hot loop", "lua eager argument evaluation"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        ("lua to-be-closed variable close", "lua guaranteed cleanup finally pattern"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-ERR-0004",
        "ERR",
        EXEC_TARGETS,
        ("lua 5.1 xpcall arguments", "lua portable xpcall wrapper"),
    ),
    # REGEX (3)
    _lua_spec(
        "SCAR-LANG-LUA-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        ("lua string.find plain true", "lua escape magic pattern characters"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-REGEX-0002",
        "REGEX",
        EXEC_TARGETS,
        ("lua string.gsub replacement percent", "lua escape percent in gsub"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-REGEX-0003",
        "REGEX",
        EXEC_TARGETS,
        ("lua pattern vs regex pcre", "lua string.match alternation"),
    ),
    # SEC (4)
    _lua_spec(
        "SCAR-LANG-LUA-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        ("lua load mode text bytecode", "lua loadfile config script"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        ("lua os.execute subprocess", "lua io.popen command output"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        ("lua sandbox untrusted scripts", "lua sethook instruction limit"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        ("lua os.tmpname temporary file", "lua io.tmpfile scratch file"),
    ),
    # STORAGE (2)
    _lua_spec(
        "SCAR-LANG-LUA-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        ("lua io.open binary mode rb wb", "lua check io.open nil return"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-STORAGE-0002",
        "STORAGE",
        PLAN_TARGETS,
        ("lua os.execute exit code", "lua io.popen close status"),
    ),
    # I18N (2)
    _lua_spec(
        "SCAR-LANG-LUA-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        ("lua utf8 string length", "lua utf8.offset substring truncate"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-I18N-0002",
        "I18N",
        EXEC_TARGETS,
        ("lua os.setlocale numeric C", "lua string.format decimal comma"),
    ),
    # SYS (2)
    _lua_spec(
        "SCAR-LANG-LUA-SYS-0001",
        "SYS",
        EXEC_TARGETS,
        ("lua os.exit close true", "lua runner testable cli pattern"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-SYS-0002",
        "SYS",
        EXEC_TARGETS,
        ("lua os.clock vs os.time", "lua monotonic clock timeout"),
    ),
    # API (3)
    _lua_spec(
        "SCAR-LANG-LUA-API-0001",
        "API",
        PLAN_TARGETS,
        ("lua 5.1 vs 5.4 compatibility", "lua table.unpack fallback unpack"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-API-0002",
        "API",
        PLAN_TARGETS,
        ("luacheckrc read_globals vs globals", "luacheck inline ignore directive"),
    ),
    _lua_spec(
        "SCAR-LANG-LUA-API-0003",
        "API",
        PLAN_TARGETS,
        ("luacheck std lua54 luajit", "luacheckrc default std max"),
    ),
)


class TestLuaPolyglotGuideContract(unittest.TestCase):
  """Verify Lua polyglot guide sections, Runner lifecycle, defaults, and links (GH-470)."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/lua.md as UTF-8 text."""
    self.assertTrue(
        os.path.isfile(LUA_GUIDE_PATH),
        f"Missing Lua polyglot guide: {LUA_GUIDE_PATH}",
    )
    with open(LUA_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_guide_preserves_anchors_static_analysis_and_excludes_commercial_sources(
      self,
  ) -> None:
    """Guide preserves existing anchors, defines strict static analysis, and excludes PIL."""
    text = self._read_guide()

    for required_token in (
        "*.rockspec",
        ".luacheckrc",
        "lua/",
        "_spec.lua",
        "LDoc",
        "ldoc",
        "SCAR-PROC-0159",
        "luacheck",
        "--std",
        "stylua --check .",
        "busted",
        "## Testable Script Pattern (Runner)",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ):
      self.assertIn(
          required_token,
          text,
          f"lua.md must document required token '{required_token}'",
      )

    with open(POLYGLOT_DOC_PATH, "r", encoding="utf-8") as handle:
      polyglot_doc = handle.read()
    lua_row = next(
        (
            line
            for line in polyglot_doc.splitlines()
            if line.startswith("| Lua |")
        ),
        "",
    )
    for token in ("busted", "spec/smoke_spec.lua", "luacheck", "stylua"):
      self.assertIn(
          token,
          lua_row,
          f"docs/polyglot.md Lua row missing tool token '{token}'",
      )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"lua.md must not cite excluded commercial source '{forbidden}'",
      )

    strict_line = next(
        (
            line.strip()[2:].strip()
            for line in text.splitlines()
            if line.strip().startswith("- Strict Static Analysis:")
        ),
        "",
    )
    self.assertTrue(strict_line, "lua.md missing Strict Static Analysis bullet")
    for sent in split_into_sentences(strict_line):
      wc = count_words_in_sentence(sent)
      self.assertLessEqual(
          wc,
          20,
          f"Strict Static Analysis sentence exceeds 20-word procedural limit ({wc} words): {sent}",
      )

    self.assertNotIn(
        "math.modf",
        text,
        "lua.md must not prescribe float math.modf(a / b) for 64-bit integer truncation",
    )
    self.assertIn(
        "a % b ~= 0",
        text,
        "lua.md must prescribe exact integer adjustment of a // b for zero-truncating division",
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
        "SCAR-ARCH-0005",
        "stdin",
        "stdout",
        "stderr",
        "parse_args",
        "setup",
        "run",
        "cleanup",
        "Runner.execute",
        "xpcall",
        "debug.traceback",
        "os.exit(code, true)",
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
    """Idiomatic Design Defaults has 8 subheadings, <=80 Simple English bullets, and MIT links."""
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

    bullets = []
    in_fence = False
    for raw_line in defaults_body.splitlines():
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if not in_fence and stripped.startswith("- "):
        bullets.append(stripped[2:].strip())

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


class TestLuaDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 57 Lua JSON scars, DB parity, contracts, and negative falsification (GH-470)."""

  def test_all_lua_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 57 Lua scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(LUA_SCAR_SPECS), 57)
    self.assertTrue(
        os.path.isdir(LUA_SCARS_DIR),
        f"Missing Lua scars dir: {LUA_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(LUA_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in LUA_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in LUA_SCAR_SPECS:
      json_path = os.path.join(LUA_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_lua_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every Lua scar passes row contracts, probe hygiene, provenance, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this|them)\b", re.IGNORECASE)

    for spec in LUA_SCAR_SPECS:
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

    lua_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "lua" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(lua_makeflow_rows), 57)

    luacheck_rows = [
        row
        for row in lua_makeflow_rows
        if "luacheck.readthedocs.io" in (row.get("reference_url") or "")
    ]
    self.assertGreaterEqual(len(luacheck_rows), 2)

    luajit_rows = [
        row
        for row in lua_makeflow_rows
        if "luajit.org" in (row.get("reference_url") or "")
    ]
    self.assertGreaterEqual(len(luajit_rows), 8)

    sec04 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-LUA-SEC-0004"
    )
    self.assertIsNotNone(sec04)
    assert sec04 is not None
    self.assertNotIn(
        "returns only a path string without creating",
        sec04["wound"],
        "SEC-0004 must reflect Lua 5.4 §6.9 POSIX file pre-creation accurately",
    )
    self.assertIn("POSIX", sec04["wound"])
    self.assertIn("Windows", sec04["wound"])

    math02 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-LUA-MATH-0002"
    )
    self.assertIsNotNone(math02)
    assert math02 is not None
    for col in ("reflex", "socratic_probe", "keywords"):
      self.assertNotIn(
          "math.modf",
          math02[col],
          f"MATH-0002 {col} must not prescribe 53-bit float math.modf(a / b)",
      )
    self.assertIn("a % b ~= 0", math02["reflex"])

    perf02 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-LUA-PERF-0002"
    )
    self.assertIsNotNone(perf02)
    assert perf02 is not None
    self.assertNotIn(
        "pcall",
        perf02["title"],
        "PERF-0002 title must align with body and omit LuaJIT 2.1 stitched pcall",
    )

    regex01 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-LUA-REGEX-0001"
    )
    self.assertIsNotNone(regex01)
    assert regex01 is not None
    self.assertNotIn(
        "(%W)",
        regex01["reflex"],
        "REGEX-0001 reflex must avoid locale-sensitive %W escaping",
    )
    self.assertIn("[%^%$%(%)%%%.%[%]%*%+%-%?]", regex01["reflex"])

    sample_id = "SCAR-LANG-LUA-DATA-0001"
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
        "MPL-2.0",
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

  def test_forbidden_tokens_rejects_excluded_lua_sources(self) -> None:
    """assert_scar_row_contract rejects excluded commercial Lua book provenance tokens."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-LUA-DATA-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-LUA-DATA-0099",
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
        "languages": ["lua"],
        "frameworks": [],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "MIT",
        "reference_source": "Official Lua 5.4 Reference Manual (3.4.7 The Length Operator)",
        "reference_url": "https://www.lua.org/manual/5.4/manual.html#3.4.7",
    }
    spec = _lua_spec(
        "SCAR-LANG-LUA-DATA-0099",
        "DATA",
        PLAN_TARGETS,
        ("lua length operator sparse table",),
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

      for bad_source, bad_url, expected_token in (
          (
              "Programming in Lua Fourth Edition",
              "https://www.lua.org/manual/5.4/manual.html#3.4.7",
              "programming in lua",
          ),
          (
              "Roberto Ierusalimschy Book Notes",
              "https://www.lua.org/manual/5.4/manual.html#3.4.7",
              "ierusalimschy",
          ),
          (
              "Official Lua Reference",
              "https://www.lua.org/pil/contents.html",
              "lua.org/pil",
          ),
      ):
        bad_row = dict(
            base_record, reference_source=bad_source, reference_url=bad_url
        )
        upsert_scar(db_path, bad_row)
        with self.assertRaises(AssertionError) as ctx:
          assert_scar_row_contract(self, db_path, spec)
        self.assertIn(expected_token, str(ctx.exception).lower())

  def test_all_lua_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 57 Lua scars with zero cross-language leakage."""
    for spec in LUA_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_lua"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "lua",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    non_lua_queries = (
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("elixir GenServer domain logic", "SCAR-LANG-ELIXIR-"),
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
    )
    for query_text, forbidden_prefix in non_lua_queries:
      with self.subTest(isolation_query=query_text):
        lua_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="lua",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in lua_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    for sibling_lang in ("r", "julia", "c", "python"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="lua length operator sparse table",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [
                r["id"]
                for r in sibling_hits
                if r["id"].startswith("SCAR-LANG-LUA-")
            ],
            [],
        )

  def test_all_lua_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 57 Lua scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in LUA_SCAR_SPECS],
        etag='"mock-lua-etag"',
    )


if __name__ == "__main__":
  unittest.main()

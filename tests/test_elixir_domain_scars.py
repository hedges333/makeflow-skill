#!/usr/bin/env python3
"""Hermetic contract tests for Elixir synthetic scars and idiomatic defaults (GH-465).

Verifies skills/makeflow/references/polyglot/elixir.md strict static-analysis
defaults, Testable Script Pattern (Runner), Idiomatic Design Defaults, and
curated permissive lookup links, all 54 Elixir per-scar JSON files under
skills/makeflow/data/scars/elixir/, bundled SQLite registry compilation parity,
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

ELIXIR_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "elixir.md"
)
POLYGLOT_DOC_PATH = os.path.join(_REPO_ROOT, "docs", "polyglot.md")
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
ELIXIR_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "elixir")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Modules, Structs, and Pattern Matching",
    "### Processes, GenServer, and OTP Supervision",
    "### Tasks, ETS, and Concurrency Boundaries",
    "### Data Types, Collections, and BEAM Memory",
    "### Error Handling, Pipelines, and Control Flow",
    "### Macros, Configuration, and Library Design",
    "### Ecto, Persistence, and Security",
    "### ExUnit Testing and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://hexdocs.pm/elixir/what-anti-patterns.html",
    "https://hexdocs.pm/elixir/code-anti-patterns.html",
    "https://hexdocs.pm/elixir/design-anti-patterns.html",
    "https://hexdocs.pm/elixir/process-anti-patterns.html",
    "https://hexdocs.pm/elixir/macro-anti-patterns.html",
    "https://hexdocs.pm/elixir/library-guidelines.html",
    "https://hexdocs.pm/elixir/naming-conventions.html",
    "https://www.erlang.org/doc/system/efficiency_guide.html",
    "https://hexdocs.pm/ecto/Ecto.html",
    "https://hexdocs.pm/credo/overview.html",
    "https://hexdocs.pm/dialyxir/readme.html",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "programming elixir",
    "elixir in action",
    "designing elixir systems with otp",
    "metaprogramming elixir",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _elixir_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Elixir scar.

  Args:
    scar_id: Canonical SCAR-LANG-ELIXIR-* identifier.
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
      languages=("elixir",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=(),
      min_keywords=7,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


ELIXIR_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # CONC (10)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir GenServer domain logic", "elixir stateless GenServer"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir spawn background job", "elixir Task.Supervisor start_child"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir GenServer.call payload", "elixir Task.async closure capture"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0004",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir GenServer handle_continue", "elixir GenServer init callback"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0005",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir GenServer.cast throughput", "elixir GenServer.call backpressure"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0006",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir Task.async inside GenServer", "elixir Task.Supervisor.async_nolink"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0007",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir Task.yield timeout", "elixir Task.shutdown brutal_kill"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0008",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir GenServer terminate callback", "elixir Process.flag trap_exit"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0009",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir GenServer call infinity", "elixir GenServer self call"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0010",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir ets table owner", "elixir ets heir option"),
    ),
    # PERF (5)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir binary copy", "elixir sub binary slice"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir Enum.reduce accumulate list", "elixir prepend Enum.reverse"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-PERF-0003",
        "PERF",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir iodata iolist", "elixir IO.iodata_to_binary"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-PERF-0004",
        "PERF",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir length guard check", "elixir String.length vs byte_size"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-PERF-0005",
        "PERF",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir defstruct field count", "elixir BEAM flatmap 32 keys"),
    ),
    # SEC (6)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir String.to_atom", "elixir JSON keys to atoms"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir binary_to_term", "elixir external term format ETF"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir System.cmd", "elixir os.cmd subprocess"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir Path.safe_relative", "elixir Path.join user filename"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-SEC-0005",
        "SEC",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir crypto.strong_rand_bytes", "elixir Plug.Crypto.secure_compare"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-SEC-0006",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("elixir System.cmd env option", "elixir sanitize subprocess env"),
    ),
    # ARCH (7)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir GenServer client API", "elixir encapsulate process messaging"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir library configuration design", "elixir Application.get_env library"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ARCH-0003",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir config runtime.exs", "elixir Application.compile_env"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ARCH-0004",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir compile time dependencies", "elixir mix xref graph"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ARCH-0005",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir System.halt vs System.stop", "elixir testable CLI runner"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ARCH-0006",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir module naming namespace", "elixir custom Ecto.Type naming"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ARCH-0007",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir multi clause function design", "elixir defprotocol polymorphism"),
    ),
    # DATA (6)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir compare Date struct", "elixir DateTime.compare Enum.sort"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir map access dot vs bracket", "elixir Map.fetch vs Map.get"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir pattern matching strictness", "elixir truthiness if vs case"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir Keyword.validate options", "elixir Keyword list vs Map"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir struct update syntax", "elixir enforce_keys validation"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir boolean flags state modeling", "elixir atom enum domain mode"),
    ),
    # ERR (4)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir try rescue control flow", "elixir bang function conventions"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir with else expression", "elixir normalize with steps"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir with non matching clause", "elixir with nil false clause"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-ERR-0004",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir function return type design", "elixir option changing return shape"),
    ),
    # AST (3)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-AST-0001",
        "AST",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir defmacro vs def", "elixir DSL functions vs macros"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-AST-0002",
        "AST",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir __using__ macro design", "elixir quote block size"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-AST-0003",
        "AST",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir use vs import", "elixir explicit module imports"),
    ),
    # DB (5)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DB-0001",
        "DB",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir Ecto unique_constraint", "elixir Ecto unsafe_validate_unique"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DB-0002",
        "DB",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir Ecto Repo.transaction", "elixir Ecto.Multi.run external API"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DB-0003",
        "DB",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir Ecto.Changeset.cast", "elixir mass assignment protection"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DB-0004",
        "DB",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir Ecto Repo.preload", "elixir Ecto N+1 query"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-DB-0005",
        "DB",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir Repo.query raw SQL", "elixir Ecto.Adapters.SQL.query"),
    ),
    # STORAGE (1)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir File.stream large file", "elixir Stream.run terminal consumer"),
    ),
    # REGEX (1)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir Regex module attribute", "elixir sigil_r OTP 28"),
    ),
    # TIME (1)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir System.monotonic_time", "elixir measure elapsed duration"),
    ),
    # TEST (3)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir ExUnit async true", "elixir Application.put_env in tests"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-TEST-0002",
        "TEST",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir ExUnit start_supervised", "elixir test GenServer lifecycle"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-TEST-0003",
        "TEST",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir ExUnit assert_receive", "elixir avoid Process.sleep test"),
    ),
    # API (2)
    _elixir_spec(
        "SCAR-LANG-ELIXIR-API-0001",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("elixir library child_spec", "elixir reusable Hex library supervision"),
    ),
    _elixir_spec(
        "SCAR-LANG-ELIXIR-API-0002",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("elixir apply/3 refactor", "elixir behaviour callback dispatch"),
    ),
)


class TestElixirPolyglotGuide(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/elixir.md structure and defaults."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/elixir.md as UTF-8 text."""
    with open(ELIXIR_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_preserves_core_sections_and_strict_static_analysis_tooling(
      self,
  ) -> None:
    """Guide preserves core sections and documents strict Elixir static analysis."""
    text = self._read_guide()
    for heading in (
        "# Polyglot Stack Guide: Elixir",
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Database Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (Runner)",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ):
      self.assertIn(heading, text, f"Missing heading: {heading}")

    for tool_token in (
        "mix compile --warnings-as-errors",
        "mix credo --strict",
        "dialyxir",
        "mix dialyzer",
    ):
      self.assertIn(
          tool_token,
          text,
          f"elixir.md must document strict static-analysis tool token '{tool_token}'",
      )

    self.assertIn(
        "Path.safe_relative/2",
        text,
        "elixir.md must prescribe non-deprecated Path.safe_relative/2",
    )
    self.assertNotIn(
        "Path.safe_relative_to",
        text,
        "elixir.md must not prescribe deprecated Path.safe_relative_to/2",
    )
    self.assertIn(
        "below 32 domain fields",
        text,
        "elixir.md must match BEAM MAP_SMALL_MAP_LIMIT (32 domain fields / 33 keys)",
    )

    with open(POLYGLOT_DOC_PATH, "r", encoding="utf-8") as handle:
      polyglot_doc = handle.read()
    elixir_row = next(
        (
            line
            for line in polyglot_doc.splitlines()
            if line.startswith("| Elixir |")
        ),
        "",
    )
    for token in (
        "mix compile --warnings-as-errors",
        "mix credo --strict",
        "dialyxir",
        "mix format",
    ):
      self.assertIn(
          token,
          elixir_row,
          f"docs/polyglot.md Elixir row missing static analysis token '{token}'",
      )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"elixir.md must not cite excluded commercial source '{forbidden}'",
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
        "@behaviour",
        "stdin",
        "stdout",
        "stderr",
        "parse_args",
        "{_, _, [_ | _] = invalid}",
        "{_, [_ | _] = extra, []}",
        "setup",
        "run",
        "cleanup",
        "execute(",
        "rescue",
        "catch",
        "after",
        "script_mod.cleanup(state)",
        "System.halt(exit_code)",
        "exit({:shutdown, code})",
    ):
      self.assertIn(
          required_token,
          section,
          f"Runner section missing lifecycle token '{required_token}'",
      )
    self.assertNotIn(
        "try do\n      code\n    after",
        section,
        "Runner must enclose script_mod.run/2 directly inside try ... after",
    )
    self.assertNotIn(
        "System.stop(exit_code)",
        section,
        "Escript/Mix.Task entrypoint must not use async System.stop(exit_code)",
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


class TestElixirDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 54 Elixir JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-465)."""

  def test_all_elixir_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 54 Elixir scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(ELIXIR_SCAR_SPECS), 54)
    self.assertTrue(
        os.path.isdir(ELIXIR_SCARS_DIR),
        f"Missing Elixir scars dir: {ELIXIR_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(ELIXIR_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in ELIXIR_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in ELIXIR_SCAR_SPECS:
      json_path = os.path.join(ELIXIR_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_elixir_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every Elixir scar passes row contracts, probe hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(
        r"\b(?:it|they|this|them)\b", re.IGNORECASE
    )
    for spec in ELIXIR_SCAR_SPECS:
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

    elixir_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "elixir" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(elixir_makeflow_rows), 54)
    credo_rows = [
        row
        for row in elixir_makeflow_rows
        if "hexdocs.pm/credo" in (row.get("reference_url") or "")
    ]
    self.assertGreaterEqual(len(credo_rows), 2)

    sec04 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-ELIXIR-SEC-0004"
    )
    self.assertIsNotNone(sec04)
    assert sec04 is not None
    self.assertEqual(
        sec04["reference_url"],
        "https://hexdocs.pm/elixir/Path.html#safe_relative/2",
    )
    self.assertIn("Path.safe_relative/2", sec04["reflex"])
    self.assertNotIn("safe_relative_to", sec04["reflex"])
    self.assertNotIn("safe_relative_to", sec04["socratic_probe"])
    self.assertNotIn("safe_relative_to", sec04["keywords"])

    db05 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-ELIXIR-DB-0005"
    )
    self.assertIsNotNone(db05)
    assert db05 is not None
    self.assertIn("Ecto.Adapters.SQL.query/4", db05["title"])

    perf05 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-ELIXIR-PERF-0005"
    )
    self.assertIsNotNone(perf05)
    assert perf05 is not None
    self.assertIn("32 or more domain fields", perf05["circuit_breaker"])

    sample_id = "SCAR-LANG-ELIXIR-CONC-0001"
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

  def test_all_elixir_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 54 Elixir scars with zero cross-language leakage."""
    for spec in ELIXIR_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_elixir"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "elixir",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    non_elixir_queries = (
        ("kotlin suspend runCatching", "SCAR-LANG-KOTLIN-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
    )
    for query_text, forbidden_prefix in non_elixir_queries:
      with self.subTest(isolation_query=query_text):
        elixir_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="elixir",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in elixir_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    for sibling_lang in ("erlang", "ruby", "python"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="elixir GenServer domain logic",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sibling_hits if r["id"].startswith("SCAR-LANG-ELIXIR-")],
            [],
        )

  def test_forbidden_tokens_rejects_excluded_elixir_sources(self) -> None:
    """assert_scar_row_contract rejects commercial Elixir book provenance tokens."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-ELIXIR-CONC-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-ELIXIR-CONC-0099",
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
        "languages": ["elixir"],
        "frameworks": ["otp"],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "Apache-2.0",
        "reference_source": "Official Elixir Anti-Patterns Guide (Code organization by process)",
        "reference_url": "https://hexdocs.pm/elixir/process-anti-patterns.html#code-organization-by-process",
    }
    spec = _elixir_spec(
        "SCAR-LANG-ELIXIR-CONC-0099",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("elixir GenServer domain logic",),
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
          ("Programming Elixir 1.6", "programming elixir"),
          ("Elixir in Action Third Edition", "elixir in action"),
          (
              "Designing Elixir Systems with OTP",
              "designing elixir systems with otp",
          ),
          ("Metaprogramming Elixir", "metaprogramming elixir"),
      ):
        bad_row = dict(base_record, reference_source=bad_source)
        upsert_scar(db_path, bad_row)
        with self.assertRaises(AssertionError) as ctx:
          assert_scar_row_contract(self, db_path, spec)
        self.assertIn(expected_token, str(ctx.exception).lower())

  def test_all_elixir_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 54 Elixir scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in ELIXIR_SCAR_SPECS],
        etag='"mock-elixir-etag"',
    )


if __name__ == "__main__":
  unittest.main()

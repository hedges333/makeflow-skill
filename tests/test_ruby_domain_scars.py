#!/usr/bin/env python3
"""Hermetic contract tests for Ruby synthetic scars and idiomatic defaults (GH-463).

Verifies skills/makeflow/references/polyglot/ruby.md Idiomatic Design Defaults
and curated permissive lookup links, all 35 Ruby per-scar JSON files under
skills/makeflow/data/scars/ruby/, bundled SQLite registry compilation parity,
Simple English/probe/keyword/SPDX provenance contracts, negative falsification,
happy-path FTS5 and MCP workflow_query_scars recall, language isolation, and
isolated upstream sync survival (SCAR-TEST-0008, SCAR-TEST-0045,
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

RUBY_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "ruby.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
RUBY_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "ruby")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Literals, Immutability, and Value Objects",
    "### Methods, Arguments, and Control Flow",
    "### Collections, Hashing, and Enumeration",
    "### Exceptions, Timeouts, and Resource Teardown",
    "### Regular Expressions, Strings, and Encodings",
    "### Modules, Refinements, and ActiveRecord Boundaries",
    "### Concurrency, Threads, Fibers, and Ractors",
    "### Security, Serialization, Testing, and Tooling",
)

EXPECTED_LOOKUP_URLS = (
    "https://docs.ruby-lang.org/en/master/",
    "https://rubystyle.guide/",
    "https://docs.rubocop.org/rubocop/cops_lint.html",
    "https://docs.rubocop.org/rubocop/cops_security.html",
    "https://api.rubyonrails.org/",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "guides.rubyonrails.org",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _ruby_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Ruby scar.

  Args:
    scar_id: Canonical SCAR-LANG-RUBY-* identifier.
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
      languages=("ruby",),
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


RUBY_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    _ruby_spec(
        "SCAR-LANG-RUBY-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby rescue clause StandardError", "ruby graceful shutdown SIGTERM"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby ensure block cleanup", "begin rescue ensure return value"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby Timeout.timeout deadline", "ruby io timeout deadline"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("Hash.new default value", "Array.new initial value"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby dup vs clone", "ruby freeze constant hash"),
        has_circuit_breaker=False,
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby hash key object", "ruby custom eql? hash"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby strip! downcase!", "ruby gsub! return value"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("frozen_string_literal true", "ruby String.new capacity"),
        has_circuit_breaker=False,
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-SYNTAX-0001",
        "SYNTAX",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby operator precedence assignment", "ruby fallback value assignment"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-SYNTAX-0002",
        "SYNTAX",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby proc vs lambda", "ruby stabby lambda callback"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-SYNTAX-0003",
        "SYNTAX",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby 3 keyword arguments", "ruby delegate wrapper forwarding"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby Regexp.timeout", "ruby Regexp.linear_time?"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-REGEX-0002",
        "REGEX",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby String#gsub replacement", "ruby template placeholder replace"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-REGEX-0003",
        "REGEX",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby regex anchor whole string", "ruby multiline regex anchor"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby YAML.safe_load", "ruby Marshal.load serialization"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby Open3.capture3 subprocess", "ruby File.open vs Kernel#open"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby OpenSSL.fixed_length_secure_compare", "ruby SecureRandom token"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby public_send dynamic dispatch", "ruby const_get factory"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-SEC-0005",
        "SEC",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby File.join path", "ruby File.realpath directory check"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby JSON.parse symbolize_names", "ruby String#to_sym"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby File.foreach stream file", "ruby Enumerator::Lazy pipeline"),
        has_circuit_breaker=False,
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby monkey patch core class", "ruby refine using refinements"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("ruby class variable @@", "ruby class instance variable"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-ARCH-0003",
        "ARCH",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby Module.nesting constant lookup", "ruby compact class namespace"),
        has_circuit_breaker=False,
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby thread safety GVL", "ruby Mutex synchronize shared cache"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby Thread.current request context", "ruby fiber local storage"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby Ractor parallel execution", "ruby Ractor.make_shareable"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-DB-0001",
        "DB",
        PLAN_TARGETS,
        "MIT",
        ("activerecord includes preload eager_load", "activerecord strict_loading"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-DB-0002",
        "DB",
        PLAN_TARGETS,
        "MIT",
        ("activerecord after_save vs after_commit", "activerecord callback ordering"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-DB-0003",
        "DB",
        PLAN_TARGETS,
        "MIT",
        ("activerecord nested transaction requires_new", "rails transaction savepoint"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby force_encoding vs encode", "ruby UTF-8 string encoding"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-NET-0001",
        "NET",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby Net::HTTP.start timeouts", "ruby HTTPS SSL VERIFY_PEER"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby BigDecimal currency money", "ruby integer cents billing"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "BSD-2-Clause",
        ("ruby Process.clock_gettime CLOCK_MONOTONIC", "ruby measure elapsed duration"),
    ),
    _ruby_spec(
        "SCAR-LANG-RUBY-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "BSD-2-Clause",
        ("ruby atomic file write rename", "ruby Tempfile.create cleanup"),
    ),
)


def _extract_h2_section(markdown: str, heading: str) -> str:
  """Return the body of one Markdown H2 section up to the next H2 heading.

  Args:
    markdown: Full Markdown document text.
    heading: Exact H2 heading line such as ``## Idiomatic Design Defaults``.

  Returns:
    Section body string, or an empty string if the heading is absent.
  """
  pattern = re.compile(
      rf"(?m)^{re.escape(heading)}[ \t]*\n([\s\S]*?)(?=^##\s|\Z)"
  )
  match = pattern.search(markdown)
  return match.group(1) if match else ""


class TestRubyPolyglotGuideDefaults(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/ruby.md defaults and links (GH-463)."""

  def _read_ruby_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/ruby.md as UTF-8 text."""
    with open(RUBY_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_idiomatic_design_defaults_structure_budget_and_links(self) -> None:
    """ruby.md defines 8 topical subheadings, <=80 bullets, and permissive lookup links."""
    guide = self._read_ruby_guide()
    for preserved_marker in (
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Database and Network Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
    ):
      with self.subTest(preserved_marker=preserved_marker):
        self.assertIn(preserved_marker, guide)

    section = _extract_h2_section(guide, "## Idiomatic Design Defaults")
    self.assertTrue(section, "Missing '## Idiomatic Design Defaults' section")
    self.assertIn("### Authoritative Lookup Resources", section)
    defaults_body, resources_body = section.split(
        "### Authoritative Lookup Resources", 1
    )

    found_subheadings = tuple(
        re.findall(r"(?m)^###\s+.+$", defaults_body)
    )
    self.assertEqual(found_subheadings, EXPECTED_IDIOMATIC_SUBHEADINGS)

    bullets = re.findall(r"(?m)^-\s+.+$", defaults_body)
    self.assertGreaterEqual(len(bullets), 30)
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget ({len(bullets)} bullets)",
    )

    for url in EXPECTED_LOOKUP_URLS:
      with self.subTest(url=url):
        self.assertIn(url, resources_body)

    lowered_guide = guide.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      with self.subTest(forbidden=forbidden):
        self.assertNotIn(forbidden, lowered_guide)

  def test_idiomatic_defaults_obey_simple_english_limits(self) -> None:
    """Idiomatic Design Defaults bullets stay <= 20 words with zero banned punctuation."""
    guide = self._read_ruby_guide()
    section = _extract_h2_section(guide, "## Idiomatic Design Defaults")
    self.assertTrue(section, "Missing '## Idiomatic Design Defaults' section")
    defaults_body, resources_body = section.split(
        "### Authoritative Lookup Resources", 1
    )

    for raw_line in defaults_body.splitlines():
      stripped = raw_line.strip()
      if not stripped or stripped.startswith("#"):
        continue
      is_bullet = stripped.startswith("- ")
      line_text = stripped[2:].strip() if is_bullet else stripped
      word_limit = 20 if is_bullet else 25
      prose_only = _strip_protected_and_inline_code(line_text)
      self.assertNotIn(
          ";", prose_only, f"Forbidden semicolon in defaults: {line_text}"
      )
      self.assertNotIn(
          "\u2014", prose_only, f"Forbidden em-dash in defaults: {line_text}"
      )
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_only),
          f"Forbidden contraction in defaults: {line_text}",
      )
      for sent in split_into_sentences(line_text):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            word_limit,
            f"Defaults sentence exceeds {word_limit}-word limit ({wc} words): {sent}",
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

  def test_ruby_guide_includes_testable_basescript_pattern(self) -> None:
    """ruby.md includes a SCAR-ARCH-0005 BaseScript pattern obeying Ruby idioms."""
    guide = self._read_ruby_guide()
    section = _extract_h2_section(guide, "## Testable Script Pattern (BaseScript)")
    self.assertTrue(
        section, "Missing '## Testable Script Pattern (BaseScript)' section"
    )
    for token in (
        "SCAR-ARCH-0005",
        "14_design_patterns_and_architecture.md",
        "```ruby",
        "# frozen_string_literal: true",
        "class BaseScript",
        "def parse_args",
        "def setup",
        "def run",
        "def cleanup",
        "def execute",
        "rescue StandardError",
        "ensure",
    ):
      with self.subTest(token=token):
        self.assertIn(token, section)

    prose_section = re.sub(r"```[\s\S]*?```", "", section)
    for raw_line in prose_section.splitlines():
      stripped = raw_line.strip()
      if not stripped:
        continue
      prose_only = _strip_protected_and_inline_code(stripped)
      self.assertNotIn(";", prose_only)
      self.assertNotIn("\u2014", prose_only)
      self.assertIsNone(_CONTRACTION_RE.search(prose_only))
      for sent in split_into_sentences(stripped):
        self.assertLessEqual(count_words_in_sentence(sent), 25)


class TestRubyDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 35 Ruby JSON scars, DB parity, and contract falsification (GH-463)."""

  def test_all_ruby_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 35 Ruby scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(RUBY_SCAR_SPECS), 35)
    self.assertTrue(
        os.path.isdir(RUBY_SCARS_DIR),
        f"Missing Ruby scars dir: {RUBY_SCARS_DIR}",
    )
    disk_files = sorted(
        name
        for name in os.listdir(RUBY_SCARS_DIR)
        if name.endswith(".json")
    )
    expected_files = sorted(
        f"{spec.scar_id}.json" for spec in RUBY_SCAR_SPECS
    )
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in RUBY_SCAR_SPECS:
      json_path = os.path.join(RUBY_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_ruby_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every Ruby scar passes row contracts, probe hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this)\b", re.IGNORECASE)
    for spec in RUBY_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        parsed_ref = urllib.parse.urlparse(row["reference_url"])
        self.assertTrue(
            bool(parsed_ref.fragment)
            or parsed_ref.path not in ("", "/", "/en/master/"),
            f"{spec.scar_id} reference_url must cite a specific page or section: {row['reference_url']}",
        )
        if parsed_ref.netloc == "docs.ruby-lang.org" and parsed_ref.path.startswith(
            "/en/master/"
        ):
          self.assertNotEqual(
              parsed_ref.path,
              "/en/master/BigDecimal.html",
              f"{spec.scar_id} must not cite removed master/BigDecimal.html",
          )
          basename = os.path.basename(parsed_ref.path)
          if basename and basename[0].islower() and basename.endswith(".html"):
            self.assertTrue(
                basename.endswith("_rdoc.html")
                or basename.endswith("_md.html"),
                f"{spec.scar_id} lowercase Ruby master doc URL must use RDoc _rdoc.html or _md.html suffix: {row['reference_url']}",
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

    ruby_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "ruby" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(ruby_makeflow_rows), 35)

    err1_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-RUBY-ERR-0001"
    )
    self.assertIsNotNone(err1_row)
    assert err1_row is not None
    self.assertIn("StandardError", json.loads(err1_row["diagnostic_codes"]))

    sample_id = "SCAR-LANG-RUBY-ERR-0001"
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
    self.assertTrue(
        any("keywords" in err.lower() for err in kw_errs), kw_errs
    )
    for bad_license in ("GPL-3.0-only", "CC-BY-SA-4.0", "CC-BY-NC-4.0"):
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

  def test_forbidden_tokens_rejects_non_permissive_rails_guides_url(
      self,
  ) -> None:
    """assert_scar_row_contract rejects CC-BY-SA guides.rubyonrails.org URLs."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-RUBY-DB-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-RUBY-DB-0099",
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
        "languages": ["ruby"],
        "frameworks": ["rails", "activerecord"],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "MIT",
        "reference_source": "Ruby on Rails API Documentation (rails/rails)",
        "reference_url": "https://api.rubyonrails.org/classes/ActiveRecord/QueryMethods.html#method-i-includes",
    }
    spec = _ruby_spec(
        "SCAR-LANG-RUBY-DB-0099",
        "DB",
        PLAN_TARGETS,
        "MIT",
        ("activerecord includes preload eager_load",),
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "ruby_provenance_guard_test.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
      finally:
        conn.close()

      upsert_scar(db_path, dict(base_record))
      assert_scar_row_contract(self, db_path, spec)

      bad_url_row = dict(
          base_record,
          reference_url="https://guides.rubyonrails.org/active_record_querying.html",
      )
      upsert_scar(db_path, bad_url_row)
      with self.assertRaises(AssertionError) as url_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("guides.rubyonrails.org", str(url_ctx.exception).lower())

  def test_all_ruby_scars_discovered_by_fts5_mcp_and_language_isolation(
      self,
  ) -> None:
    """query_scars and MCP recall all 35 Ruby scars without cross-language leaks."""
    for spec in RUBY_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_ruby"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "ruby",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    ar_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="activerecord includes preload",
        language="ruby",
        framework="activerecord",
        limit=10,
    )
    self.assertIn("SCAR-LANG-RUBY-DB-0001", [r["id"] for r in ar_hits])

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="ruby",
        limit=10,
    )
    self.assertEqual(unrelated, [])

    non_ruby_queries = (
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
    )
    for query_text, forbidden_prefix in non_ruby_queries:
      with self.subTest(isolation_query=query_text):
        ruby_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="ruby",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in ruby_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

  def test_all_ruby_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 35 Ruby scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in RUBY_SCAR_SPECS],
        etag='"mock-ruby-etag"',
    )


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic contract tests for Perl synthetic scars and idiomatic defaults (GH-466).

Verifies skills/makeflow/references/polyglot/perl.md strict static-analysis
defaults, Testable Script Pattern (BaseScript), Idiomatic Design Defaults, and
curated lookup links, all 54 Perl per-scar JSON files under
skills/makeflow/data/scars/perl/, bundled SQLite registry compilation parity,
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

PERL_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "perl.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
PERL_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "perl")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Pragmas, Scoping, and Context Discipline",
    "### Subroutines, Signatures, and Return Values",
    "### Data Structures, References, and Memory Safety",
    "### Unicode, I/O Layers, and File Handling",
    "### Regular Expressions and Text Processing",
    "### Error Handling, Signals, and Process Control",
    "### Databases, Serialization, and Security",
    "### Object Orientation, Modules, and Testing",
)

EXPECTED_LOOKUP_URLS = (
    "https://perldoc.perl.org/",
    "https://perldoc.perl.org/perlstyle",
    "https://perldoc.perl.org/perlunicode",
    "https://perldoc.perl.org/perlsec",
    "https://metacpan.org/pod/Perl::Critic",
    "https://metacpan.org/pod/Perl::Tidy",
    "https://metacpan.org/pod/Test2::V0",
    "https://github.com/eriksjolund/writing-more-secure-perl-cgi-scripts",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "modern perl",
    "chromatic",
    "perl best practices",
    "damian conway",
    "learn_perl_oneliners",
    "cc-by-nc",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _perl_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Perl scar.

  Args:
    scar_id: Canonical SCAR-LANG-PERL-* identifier.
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
      languages=("perl",),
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


PERL_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    # API (8)
    _perl_spec(
        "SCAR-LANG-PERL-API-0001",
        "API",
        PLAN_TARGETS,
        ("perl wantarray return value", "perl subroutine return array"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-API-0002",
        "API",
        PLAN_TARGETS,
        ("perl hash constructor function call", "perl scalar keyword hash value"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-API-0003",
        "API",
        PLAN_TARGETS,
        ("perl while filehandle read lines", "perl default topic variable"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-API-0004",
        "API",
        PLAN_TARGETS,
        ("perl each hash loop", "perl reset hash iterator"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-API-0005",
        "API",
        PLAN_TARGETS,
        ("perl autovivification pragma", "perl exists nested hash key"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-API-0006",
        "API",
        PLAN_TARGETS,
        ("perl delete array index", "perl remove key from hash"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-API-0007",
        "API",
        PLAN_TARGETS,
        ("perl foreach loop variable", "perl non-destructive substitution"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-API-0008",
        "API",
        PLAN_TARGETS,
        ("perl sort across packages", "perl sort block variables"),
    ),
    # ARCH (2)
    _perl_spec(
        "SCAR-LANG-PERL-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        ("perl testable script BaseScript", "perl unit test cli module"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        ("perl EXPORT_OK EXPORT_TAGS", "perl Exporter module design"),
    ),
    # DATA (5)
    _perl_spec(
        "SCAR-LANG-PERL-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        ("perl Scalar::Util weaken", "perl closure capturing self"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        ("perl Storable dclone", "perl copy nested hashref"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        ("perl subroutine signatures v5.36", "perl unpack function parameters"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        ("perl state variable cache", "perl persistent private variable"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        ("perl local vs my scoping", "perl slurp file local input record separator"),
    ),
    # DB (3)
    _perl_spec(
        "SCAR-LANG-PERL-DB-0001",
        "DB",
        PLAN_TARGETS,
        ("perl DBI connect options", "perl DBI transaction begin_work"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-DB-0002",
        "DB",
        PLAN_TARGETS,
        ("perl DBI placeholders bind values", "perl parameterized sql query"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-DB-0003",
        "DB",
        PLAN_TARGETS,
        ("perl DBI InactiveDestroy", "perl fork database connection"),
    ),
    # ERR (4)
    _perl_spec(
        "SCAR-LANG-PERL-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        ("perl Try::Tiny catch", "perl eval block exception"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        ("perl close filehandle check", "perl check pipe child status"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        ("perl OS errno variable", "perl preserve errno during cleanup"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-ERR-0004",
        "ERR",
        EXEC_TARGETS,
        ("perl operator precedence or vs ||", "perl short-circuit assignment"),
    ),
    # FAIL (2)
    _perl_spec(
        "SCAR-LANG-PERL-FAIL-0001",
        "FAIL",
        EXEC_TARGETS,
        ("perl use autodie pragma", "perl autodie system command"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-FAIL-0002",
        "FAIL",
        EXEC_TARGETS,
        ("perl SIG DIE handler", "perl EXCEPTIONS_BEING_CAUGHT"),
    ),
    # I18N (3)
    _perl_spec(
        "SCAR-LANG-PERL-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        ("perl use utf8 pragma", "perl decode ARGV ENV utf8"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-I18N-0002",
        "I18N",
        EXEC_TARGETS,
        ("perl http content-length utf8", "perl utf8 is_utf8 flag"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-I18N-0003",
        "I18N",
        EXEC_TARGETS,
        ("perl Encode FB_CROAK LEAVE_SRC", "perl strict utf8 decoding"),
    ),
    # REGEX (7)
    _perl_spec(
        "SCAR-LANG-PERL-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        ("perl regex capture group", "perl conditional regex match"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-REGEX-0002",
        "REGEX",
        EXEC_TARGETS,
        ("perl regex start end anchor", "perl regex validate whole string"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-REGEX-0003",
        "REGEX",
        EXEC_TARGETS,
        ("perl quotemeta regex escape", "perl dynamic regex interpolation"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-REGEX-0004",
        "REGEX",
        EXEC_TARGETS,
        ("perl reset pos scalar", "perl regex global match loop"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-REGEX-0005",
        "REGEX",
        EXEC_TARGETS,
        ("perl precompile regex qr", "perl regex /o modifier"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-REGEX-0006",
        "REGEX",
        EXEC_TARGETS,
        ("perl regex /a modifier", "perl regex ascii digits"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-REGEX-0007",
        "REGEX",
        EXEC_TARGETS,
        ("perl atomic group possessive quantifier", "perl regex backtracking optimization"),
    ),
    # SEC (5)
    _perl_spec(
        "SCAR-LANG-PERL-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        ("perl double diamond operator", "perl diamond operator cli"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        ("perl indirect object system", "perl IPC::Run3 capture output"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        ("perl Storable freeze thaw", "perl YAML::XS LoadBlessed"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        ("perl Crypt::URandom entropy", "perl constant time string compare"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-SEC-0005",
        "SEC",
        PLAN_TARGETS,
        ("perl Cwd realpath containment", "perl FindBin use lib"),
    ),
    # STORAGE (2)
    _perl_spec(
        "SCAR-LANG-PERL-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        ("perl atomic file write", "perl File::Temp same directory"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-STORAGE-0002",
        "STORAGE",
        PLAN_TARGETS,
        ("perl File::Temp newdir cleanup", "perl unlink_on_destroy File::Temp"),
    ),
    # SYS (3)
    _perl_spec(
        "SCAR-LANG-PERL-SYS-0001",
        "SYS",
        EXEC_TARGETS,
        ("perl POSIX WEXITSTATUS", "perl check system return status"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-SYS-0002",
        "SYS",
        EXEC_TARGETS,
        ("perl POSIX _exit worker", "perl flush stdout before fork"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-SYS-0003",
        "SYS",
        EXEC_TARGETS,
        ("perl signal handler SIGTERM SIGINT", "perl STDOUT autoflush pipe"),
    ),
    # TEST (2)
    _perl_spec(
        "SCAR-LANG-PERL-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        ("perl done_testing plan", "perl Test::More unit test"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-TEST-0002",
        "TEST",
        EXEC_TARGETS,
        ("perl local ENV in test", "perl subtest isolation"),
    ),
    # TIME (2)
    _perl_spec(
        "SCAR-LANG-PERL-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        ("perl Time::Piece strftime", "perl localtime gmtime date"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-TIME-0002",
        "TIME",
        EXEC_TARGETS,
        ("perl Time::HiRes clock_gettime", "perl monotonic clock"),
    ),
    # TYPE (4)
    _perl_spec(
        "SCAR-LANG-PERL-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        ("perl eq vs ==", "perl string equality comparison"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        ("perl string zero truth value", "perl defined vs truthiness"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        ("perl defined-or operator //", "perl fallback zero config"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        ("perl Scalar::Util blessed", "perl5.36 isa operator"),
    ),
    # WIRE (2)
    _perl_spec(
        "SCAR-LANG-PERL-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        ("perl dualvar json", "perl json integer becomes string"),
    ),
    _perl_spec(
        "SCAR-LANG-PERL-WIRE-0002",
        "WIRE",
        PLAN_TARGETS,
        ("perl encode_json filehandle", "perl JSON::PP utf8 method"),
    ),
)


class TestPerlPolyglotGuide(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/perl.md structure and defaults."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/perl.md as UTF-8 text."""
    with open(PERL_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_preserves_core_sections_and_strict_static_analysis_tooling(
      self,
  ) -> None:
    """Guide preserves core sections and documents perl -cw, perlcritic, and perltidy."""
    text = self._read_guide()
    for heading in (
        "# Polyglot Stack Guide: Perl",
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Database and File Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (BaseScript)",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ):
      self.assertIn(heading, text, f"Missing heading: {heading}")

    for tool_token in ("perl -cw", "perlcritic", "perltidy"):
      self.assertIn(
          tool_token,
          text,
          f"perl.md must document strict static-analysis tool token '{tool_token}'",
      )

    self.assertNotIn(
        "sub foo ($$)",
        text,
        "perl.md must not recommend legacy pre-signature ($$) prototype syntax under use v5.36",
    )
    self.assertIn(
        ":prototype($$)",
        text,
        "perl.md must specify valid :prototype($$) syntax when discussing sort prototypes under use v5.36",
    )

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      self.assertNotIn(
          forbidden,
          lowered,
          f"perl.md must not cite excluded or non-permissive source '{forbidden}'",
      )

  def test_testable_script_pattern_basescript_implements_six_stage_lifecycle(
      self,
  ) -> None:
    """Testable Script Pattern (BaseScript) demonstrates the 6-stage lifecycle safely."""
    text = self._read_guide()
    marker = "## Testable Script Pattern (BaseScript)"
    start = text.index(marker)
    next_h2 = text.index("\n## ", start + len(marker))
    section = text[start:next_h2]

    self.assertIn("../14_design_patterns_and_architecture.md", section)
    for required_token in (
        "package BaseScript;",
        "use v5.36;",
        "use Scalar::Util qw(blessed);",
        "GetOptionsFromArray",
        "stdin",
        "stdout",
        "stderr",
        "parse_args",
        "setup",
        "run",
        "cleanup",
        "execute",
        "eval {",
        "blessed($err) && $err->can('exit_code')",
        "my $cleanup_ok = eval { $self->cleanup($exit_code); 1 };",
        "if (!$cleanup_ok)",
        "unless caller",
    ):
      self.assertIn(
          required_token,
          section,
          f"BaseScript section missing lifecycle token '{required_token}'",
      )
    self.assertNotIn(
        "ref($err)",
        section,
        "BaseScript must use Scalar::Util::blessed($err) instead of ref($err) before calling ->can()",
    )

  def test_idiomatic_design_defaults_bullets_subheadings_and_simple_english(
      self,
  ) -> None:
    """Idiomatic Design Defaults has 8 subheadings, 40-80 Simple English bullets, and lookup links."""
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
          f"Missing lookup resource URL: {url}",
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


class TestPerlDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 54 Perl JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-466)."""

  def test_all_perl_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 54 Perl scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(PERL_SCAR_SPECS), 54)
    self.assertTrue(
        os.path.isdir(PERL_SCARS_DIR),
        f"Missing Perl scars dir: {PERL_SCARS_DIR}",
    )
    disk_files = sorted(
        name for name in os.listdir(PERL_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in PERL_SCAR_SPECS)
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in PERL_SCAR_SPECS:
      json_path = os.path.join(PERL_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_perl_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every Perl scar passes row contracts, probe hygiene, URL hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(
        r"\b(?:it|its|they|their|this)\b", re.IGNORECASE
    )
    safe_fragment_re = re.compile(r"^[A-Za-z0-9._~%-]*$")
    perl_word_re = re.compile(r"\bperl\b", re.IGNORECASE)

    keyword_counts: set[int] = set()
    for spec in PERL_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        parsed_ref = urllib.parse.urlparse(row["reference_url"])
        self.assertTrue(
            bool(parsed_ref.fragment) or parsed_ref.path not in ("", "/"),
            f"{spec.scar_id} reference_url must cite a specific page or section: {row['reference_url']}",
        )
        self.assertIsNotNone(
            safe_fragment_re.match(parsed_ref.fragment),
            f"{spec.scar_id} reference_url fragment must be percent-encoded RFC 3986 safe: {row['reference_url']}",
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
        kws = json.loads(row["keywords"])
        keyword_counts.add(len(kws))
        for kw in kws:
          self.assertLessEqual(
              len(perl_word_re.findall(kw)),
              1,
              f"{spec.scar_id} keyword repeats 'perl': {kw}",
          )

    self.assertGreaterEqual(
        len(keyword_counts),
        4,
        f"Perl scar keyword counts should vary naturally instead of a uniform cap: {sorted(keyword_counts)}",
    )

    api08 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PERL-API-0008")
    self.assertIsNotNone(api08)
    assert api08 is not None
    self.assertNotIn("sub by_key ($$)", api08["reflex"])
    self.assertIn(":prototype($$)", api08["reflex"])

    wire01 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PERL-WIRE-0001")
    self.assertIsNotNone(wire01)
    assert wire01 is not None
    self.assertIn("0 + $count", wire01["socratic_probe"])

    perl_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "perl" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
    ]
    self.assertEqual(len(perl_makeflow_rows), 54)

    sample_id = "SCAR-LANG-PERL-API-0001"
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
        "Artistic-1.0",
        "CC-BY-NC-ND-3.0",
        "CC-BY-SA-4.0",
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

  def test_all_perl_scars_discovered_by_fts5_mcp_and_isolated_by_language(
      self,
  ) -> None:
    """query_scars and MCP recall all 54 Perl scars with zero cross-language leakage."""
    for spec in PERL_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_perl"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "perl",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    non_perl_queries = (
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
        ("ruby frozen string literal", "SCAR-LANG-RUBY-"),
        ("bash while read loop array", "SCAR-LANG-BASH-"),
    )
    for query_text, forbidden_prefix in non_perl_queries:
      with self.subTest(isolation_query=query_text):
        perl_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="perl",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in perl_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

    for sibling_lang in ("python", "ruby", "bash"):
      with self.subTest(reverse_isolation_language=sibling_lang):
        sibling_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="perl wantarray return value",
            language=sibling_lang,
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sibling_hits if r["id"].startswith("SCAR-LANG-PERL-")],
            [],
        )

  def test_forbidden_tokens_rejects_excluded_perl_sources(self) -> None:
    """assert_scar_row_contract rejects excluded Perl book provenance tokens."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-PERL-API-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-PERL-API-0099",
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
        "languages": ["perl"],
        "frameworks": [],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "MIT",
        "reference_source": "Original Makeflow synthesis from public Perl 5 semantics (subroutine context)",
        "reference_url": "https://perldoc.perl.org/perlsub",
    }
    spec = _perl_spec(
        "SCAR-LANG-PERL-API-0099",
        "API",
        PLAN_TARGETS,
        ("perl wantarray return value",),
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
          ("Modern Perl by chromatic", "modern perl"),
          ("Perl Best Practices by Damian Conway", "perl best practices"),
          ("learn_perl_oneliners (CC-BY-NC-SA-4.0)", "learn_perl_oneliners"),
      ):
        bad_row = dict(base_record, reference_source=bad_source)
        upsert_scar(db_path, bad_row)
        with self.assertRaises(AssertionError) as ctx:
          assert_scar_row_contract(self, db_path, spec)
        self.assertIn(expected_token, str(ctx.exception).lower())

  def test_all_perl_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 54 Perl scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in PERL_SCAR_SPECS],
        etag='"mock-perl-etag"',
    )


if __name__ == "__main__":
  unittest.main()

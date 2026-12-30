#!/usr/bin/env python3
"""Hermetic contract tests for JavaScript synthetic scars and idiomatic defaults (GH-450).

Verifies skills/makeflow/references/polyglot/javascript.md Idiomatic Design Defaults
and curated permissive lookup links, all 40 JavaScript per-scar JSON files under
skills/makeflow/data/scars/javascript/, bundled SQLite registry compilation parity,
Simple English/probe/keyword/SPDX provenance contracts, negative falsification,
happy-path FTS5 and MCP workflow_query_scars recall, typescript -> javascript
parent inheritance, and isolated upstream sync survival (SCAR-TEST-0008,
SCAR-TEST-0045, SCAR-LANG-PYTHON-SYS-0005, SCAR-TEST-0050).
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
from lib.scars.ontology import is_framework_scar_id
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

JAVASCRIPT_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "javascript.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
JAVASCRIPT_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "javascript")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Variables, Equality, and Functions",
    "### Data Structures, Immutability, and JSON",
    "### Async, Promises, and the Event Loop",
    "### Streams, Backpressure, and EventEmitters",
    "### Modules, ESM/CJS Interop, and Boundaries",
    "### Security, Cryptography, and Filesystem Safety",
    "### HTTP, Subprocesses, and Process Lifecycle",
    "### Testing and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://nodejs.org/api/",
    "https://github.com/airbnb/javascript",
    "https://google.github.io/styleguide/jsguide.html",
    "https://eslint.org/docs/latest/rules/",
    "https://prettier.io/docs/",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "developer.mozilla.org",
    "nodebestpractices",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _js_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled JavaScript scar.

  Args:
    scar_id: Canonical SCAR-LANG-JAVASCRIPT-* identifier.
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
      languages=("javascript",),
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


JAVASCRIPT_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-API-0001",
        "API",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("pass class method as callback", "bind this in event listener"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-API-0002",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("javascript sort numbers array", "Array toSorted numeric order"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-API-0003",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("javascript destructuring default value", "function default parameter null"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-API-0004",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("nullish coalescing vs logical or", "preserve zero config value"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("dual esm commonjs package", "nodejs package exports import require"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("nodejs circular require exports", "javascript barrel index js"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ASYNC-0001",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("nodejs unhandledRejection handler", "store promise before await"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ASYNC-0002",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("Promise allSettled batch operations", "AbortController cancel parallel tasks"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ASYNC-0003",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("fs promises vs readFileSync", "nodejs worker_threads cpu work"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ASYNC-0004",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("nodejs process nextTick vs setImmediate", "yield event loop chunked work"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ASYNC-0005",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("javascript forEach async callback", "sequential async array iteration"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ASYNC-0006",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("nodejs setInterval background timer", "timeout unref graceful shutdown"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("javascript shared state across await", "keyed promise queue serialization"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("structuredClone deep copy nodejs", "object spread shallow copy"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("JSON stringify BigInt javascript", "serialize Map Set to JSON"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("stream promises pipeline nodejs", "nodejs stream pipe transform"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("nodejs EventEmitter listener setup", "net socket event listeners nodejs"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("wrap caught exception with cause", "javascript custom exception class"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "MIT",
        ("Intl Segmenter grapheme count", "javascript truncate unicode string"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "MIT",
        ("javascript currency arithmetic money", "parseInt radix strict validation"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-NET-0001",
        "NET",
        EXEC_TARGETS,
        "MIT",
        ("AbortSignal timeout fetch request", "check fetch response ok status"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-NET-0002",
        "NET",
        EXEC_TARGETS,
        "MIT",
        ("http server requestTimeout headersTimeout", "read IncomingMessage chunks nodejs"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("stream backpressure drain event", "nodejs writable stream write loop"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("nodejs EventEmitter setMaxListeners", "remove event listener emitter off"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        "MIT",
        ("nested quantifiers regex pattern", "linear time regex validation"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-REGEX-0002",
        "REGEX",
        EXEC_TARGETS,
        "MIT",
        ("RegExp test global flag", "regex lastIndex state javascript"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("deep merge json config javascript", "Object create null dictionary"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("nodejs crypto randomBytes api key", "javascript generate session token"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("crypto timingSafeEqual buffer comparison", "nodejs verify webhook hmac signature"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("child process execFile argument array", "nodejs subprocess shell false"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-SEC-0005",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("path relative containment check nodejs", "nodejs resolve user upload path"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-SEC-0006",
        "SEC",
        PLAN_TARGETS,
        "MIT",
        ("Buffer alloc vs Buffer allocUnsafe", "zero initialized buffer nodejs"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "MIT",
        ("fs promises access vs open", "atomic exclusive file creation wx"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-STORAGE-0002",
        "STORAGE",
        PLAN_TARGETS,
        "MIT",
        ("atomic file write rename nodejs", "filehandle sync durable write nodejs"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-SYS-0001",
        "SYS",
        EXEC_TARGETS,
        "MIT",
        ("child process maxBuffer stdout limit", "timeout child process AbortSignal"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-SYS-0002",
        "SYS",
        EXEC_TARGETS,
        "MIT",
        ("process exitCode vs process exit", "graceful shutdown flush stdout nodejs"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "MIT",
        ("nodejs test runner mock method", "isolate process env in tests"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "MIT",
        ("javascript parse ISO date string", "add days across daylight saving time"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-TIME-0002",
        "TIME",
        EXEC_TARGETS,
        "MIT",
        ("performance now vs Date now", "nodejs process hrtime bigint"),
    ),
    _js_spec(
        "SCAR-LANG-JAVASCRIPT-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        "MIT",
        ("JSON parse 64 bit integer ID", "Number MAX_SAFE_INTEGER javascript"),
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


class TestJavaScriptPolyglotIdiomaticDefaults(unittest.TestCase):
  """Verify polyglot/javascript.md Idiomatic Design Defaults and lookup links (GH-450)."""

  def _read_javascript_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/javascript.md as UTF-8."""
    with open(JAVASCRIPT_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_standard_commands_and_legacy_contracts_preserved(self) -> None:
    """Guide preserves eslint, prettier, node --test, JSDoc, module layout, and BaseScript."""
    guide = self._read_javascript_guide()
    section = _extract_h2_section(guide, "## 2. Standard Commands")
    self.assertTrue(section, "Missing '## 2. Standard Commands' section")
    for token in ("node --test", "npx eslint", "npx prettier"):
      with self.subTest(command_token=token):
        self.assertIn(token, section)

    for legacy_token in (
        "src/",
        "index.js",
        ".test.js",
        "jsdoc.json",
        "JSDoc",
        "npx jsdoc",
        "SCAR-PROC-0159",
        "SCAR-ARCH-0005",
        "## Testable Script Pattern (BaseScript)",
    ):
      with self.subTest(legacy_token=legacy_token):
        self.assertIn(legacy_token, guide)

  def test_idiomatic_design_defaults_structure_bullet_budget_and_themes(
      self,
  ) -> None:
    """Idiomatic Design Defaults has topical subheadings, 40-80 bullets, and core themes."""
    guide = self._read_javascript_guide()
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

    for required_theme in (
        "const",
        "===",
        "map",
        "set",
        "async",
        "await",
        "stream.promises.pipeline",
        "esm",
        "json",
    ):
      with self.subTest(theme=required_theme):
        self.assertIn(required_theme, defaults_body.lower())

  def test_authoritative_lookup_resources_use_permissive_sources_only(
      self,
  ) -> None:
    """Authoritative Lookup Resources cites only permissive URLs and excludes copyleft sites."""
    guide = self._read_javascript_guide()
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
    guide = self._read_javascript_guide()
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


class TestJavaScriptDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 40 JavaScript JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-450)."""

  def test_all_javascript_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 40 JavaScript scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(JAVASCRIPT_SCAR_SPECS), 40)
    self.assertTrue(
        os.path.isdir(JAVASCRIPT_SCARS_DIR),
        f"Missing JavaScript scars dir: {JAVASCRIPT_SCARS_DIR}",
    )
    disk_files = sorted(
        name
        for name in os.listdir(JAVASCRIPT_SCARS_DIR)
        if name.endswith(".json")
    )
    expected_files = sorted(
        f"{spec.scar_id}.json" for spec in JAVASCRIPT_SCAR_SPECS
    )
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in JAVASCRIPT_SCAR_SPECS:
      json_path = os.path.join(JAVASCRIPT_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_javascript_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every JavaScript scar passes row contracts, probe hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this)\b", re.IGNORECASE)
    for spec in JAVASCRIPT_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        parsed_ref = urllib.parse.urlparse(row["reference_url"])
        self.assertTrue(
            bool(parsed_ref.fragment)
            or parsed_ref.path not in ("", "/", "/styleguide/jsguide.html"),
            f"{spec.scar_id} reference_url must cite a specific rule or section: {row['reference_url']}",
        )
        if spec.scar_id == "SCAR-LANG-JAVASCRIPT-CONC-0001":
          for kw in json.loads(row["keywords"]):
            self.assertNotIn(
                "race",
                kw.lower(),
                f"{spec.scar_id} keyword '{kw}' must stay purely happy-path without 'race'",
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

    js_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "javascript" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
        and not is_framework_scar_id(row["id"])
    ]
    self.assertEqual(len(js_makeflow_rows), 40)

    sample_id = "SCAR-LANG-JAVASCRIPT-ASYNC-0001"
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

  def test_all_javascript_scars_discovered_by_fts5_mcp_and_typescript_inheritance(
      self,
  ) -> None:
    """query_scars and MCP recall all 40 JavaScript scars for javascript and typescript."""
    for spec in JAVASCRIPT_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_javascript"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "javascript",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

      with self.subTest(scar_id=spec.scar_id, channel="typescript_inheritance"):
        ts_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=spec.trigger_queries[0],
            language="typescript",
            limit=10,
        )
        self.assertIn(
            spec.scar_id,
            [r["id"] for r in ts_hits],
            f"language='typescript' must inherit {spec.scar_id} for '{spec.trigger_queries[0]}'",
        )

    # Verify MCP typescript query inherits JavaScript scars end-to-end.
    ts_mcp_resp = mcp_server.handle_tools_call(
        2,
        "workflow_query_scars",
        {
            "dbPath": BUNDLED_SCARS_DB,
            "query": "deep merge json config javascript",
            "language": "typescript",
            "limit": 10,
            "refreshLoaded": True,
        },
    )
    ts_result = ts_mcp_resp["result"]
    self.assertFalse(ts_result.get("isError"), ts_result)
    ts_payload = json.loads(ts_result["content"][0]["text"])
    self.assertIn(
        "SCAR-LANG-JAVASCRIPT-SEC-0001",
        [s["id"] for s in ts_payload["scars"]],
    )

    # Verify language='javascript' never leaks unrelated non-JavaScript scars.
    non_js_queries = (
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
    )
    for query_text, forbidden_prefix in non_js_queries:
      with self.subTest(isolation_query=query_text):
        js_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="javascript",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in js_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

  def test_forbidden_tokens_rejects_non_permissive_reference_url_and_source(
      self,
  ) -> None:
    """assert_scar_row_contract rejects forbidden_tokens inside reference_url and reference_source."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-JAVASCRIPT-ASYNC-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-JAVASCRIPT-ASYNC-0099",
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
        "languages": ["javascript"],
        "frameworks": [],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "MIT",
        "reference_source": "Node.js Official Documentation",
        "reference_url": "https://nodejs.org/api/process.html#event-unhandledrejection",
    }
    spec = _js_spec(
        "SCAR-LANG-JAVASCRIPT-ASYNC-0099",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("store promise before await",),
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "provenance_guard_test.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
      finally:
        conn.close()

      # Positive control: permissive reference_url and reference_source pass.
      upsert_scar(db_path, dict(base_record))
      assert_scar_row_contract(self, db_path, spec)

      # Negative falsification: forbidden URL in reference_url must fail with token name.
      bad_url_row = dict(
          base_record,
          reference_url="https://developer.mozilla.org/en-US/docs/Web/JavaScript",
      )
      upsert_scar(db_path, bad_url_row)
      with self.assertRaises(AssertionError) as url_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("developer.mozilla.org", str(url_ctx.exception).lower())

      # Negative falsification: forbidden token in reference_source must fail with token name.
      bad_source_row = dict(
          base_record,
          reference_source="goldbergyoni/nodebestpractices",
      )
      upsert_scar(db_path, bad_source_row)
      with self.assertRaises(AssertionError) as src_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("nodebestpractices", str(src_ctx.exception).lower())

  def test_all_javascript_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 40 JavaScript scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in JAVASCRIPT_SCAR_SPECS],
        etag='"mock-javascript-etag"',
    )


if __name__ == "__main__":
  unittest.main()

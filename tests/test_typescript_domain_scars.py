#!/usr/bin/env python3
"""Hermetic contract tests for TypeScript synthetic scars and idiomatic defaults (GH-451).

Verifies skills/makeflow/references/polyglot/typescript.md Idiomatic Design Defaults
and curated permissive lookup links, all 35 TypeScript per-scar JSON files under
skills/makeflow/data/scars/typescript/, bundled SQLite registry compilation parity,
Simple English/probe/keyword/SPDX provenance contracts, negative falsification,
happy-path FTS5 and MCP workflow_query_scars recall, directional typescript ->
javascript inheritance, and isolated upstream sync survival (SCAR-TEST-0008,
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

TYPESCRIPT_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "typescript.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
TYPESCRIPT_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "typescript")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Compiler Strictness and TSConfig",
    "### Types, Unknown, and Narrowing",
    "### Unions, Enums, and Domain Modeling",
    "### Generics, Variance, and Utility Types",
    "### Classes and Runtime Boundaries",
    "### Modules, Resolution, and Bundling",
    "### Declarations and Package Publishing",
    "### Testing and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://www.typescriptlang.org/docs/handbook/intro.html",
    "https://www.typescriptlang.org/tsconfig/",
    "https://basarat.gitbook.io/typescript/",
    "https://google.github.io/styleguide/tsguide.html",
    "https://typescript-eslint.io/rules/",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "effective typescript",
    "programming typescript",
    "oreilly.com",
    "totaltypescript.com",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _ts_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled TypeScript scar.

  Args:
    scar_id: Canonical SCAR-LANG-TYPESCRIPT-* identifier.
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
      languages=("typescript",),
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


TYPESCRIPT_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-API-0001",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("typescript function overloads ordering", "overload resolution order typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-API-0002",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("typescript interface declaration merging", "duplicate interface name typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("typescript d.ts module vs script", "declare global augmentation typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("tsconfig noImplicitOverride", "typescript class override keyword"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-ASYNC-0001",
        "ASYNC",
        EXEC_TARGETS,
        "MIT",
        ("typescript control flow narrowing callback", "capture narrowed value const typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-BUILD-0001",
        "BUILD",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig verbatimModuleSyntax", "typescript import type export type"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-BUILD-0002",
        "BUILD",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig paths alias nodejs", "package json imports subpath typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-BUILD-0003",
        "BUILD",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig moduleResolution nodenext", "typescript esm relative import js extension"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-BUILD-0004",
        "BUILD",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig erasableSyntaxOnly", "nodejs native type stripping typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-BUILD-0005",
        "BUILD",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig skipLibCheck declaration files", "verify emitted d.ts typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-BUILD-0006",
        "BUILD",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig build emit output", "typescript clean js emit tsconfig"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("typescript branded types", "nominal typing string id typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("typescript private vs hash private", "ecmascript private fields typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("typescript satisfies operator", "as const satisfies lookup map"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-DEP-0001",
        "DEP",
        PLAN_TARGETS,
        "MIT",
        ("typescript declare module wildcard", "missing types package shim typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("typescript catch block unknown", "useUnknownInCatchVariables tsconfig"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-PUB-0001",
        "PUB",
        PLAN_TARGETS,
        "MIT",
        ("package.json exports types order", "typescript dual package d.mts d.cts"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-PUB-0002",
        "PUB",
        PLAN_TARGETS,
        "MIT",
        ("tsconfig isolatedDeclarations", "explicit return type exported function typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-SCHEMA-0001",
        "SCHEMA",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("typescript runtime schema validation", "derive typescript type from schema"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-SYNTAX-0001",
        "SYNTAX",
        EXEC_TARGETS,
        "MIT",
        ("typescript enum vs as const", "numeric enum reverse mapping typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-SYNTAX-0002",
        "SYNTAX",
        EXEC_TARGETS,
        "MIT",
        ("typescript const enum", "isolatedModules tsconfig typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-SYNTAX-0003",
        "SYNTAX",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig useDefineForClassFields", "declare class property typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("typescript unit test mock interface", "stub dependency satisfies typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("typescript type assertion as", "JSON parse typed response typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig noUncheckedIndexedAccess", "Record string lookup typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("strictFunctionTypes variance typescript", "method signature vs property syntax"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("typescript excess property checking", "object literal freshness typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0005",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("Object.keys keyof typescript", "Object.entries typed iteration typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0006",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("typescript custom type guard", "user defined type predicate is"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0007",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("typescript discriminated union switch", "never exhaustiveness check typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0008",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("typescript array covariance", "readonly array parameter typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0009",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("typescript readonly property deep", "Readonly utility type immutability"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0010",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("distributive conditional types typescript", "tuple wrap conditional type typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0011",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("tsconfig exactOptionalPropertyTypes", "optional property undefined spread typescript"),
    ),
    _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0012",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("typescript void callback return", "assignability of functions void typescript"),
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


class TestTypeScriptPolyglotIdiomaticDefaults(unittest.TestCase):
  """Verify polyglot/typescript.md Idiomatic Design Defaults and lookup links (GH-451)."""

  def _read_typescript_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/typescript.md as UTF-8."""
    with open(TYPESCRIPT_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_standard_commands_and_legacy_contracts_preserved(self) -> None:
    """Guide preserves strict tsc, typescript-eslint, prettier, TSDoc, layout, and BaseScript."""
    guide = self._read_typescript_guide()
    section = _extract_h2_section(guide, "## 2. Standard Commands")
    self.assertTrue(section, "Missing '## 2. Standard Commands' section")
    for token in (
        "npx tsc --noEmit",
        "npx tsc --noEmit --strict",
        "typescript-eslint",
        "npx eslint",
        "npx prettier",
        "vitest",
        "jest",
    ):
      with self.subTest(command_token=token):
        self.assertIn(token, section)

    for legacy_token in (
        "src/",
        "index.ts",
        ".test.ts",
        "typedoc.json",
        "TSDoc",
        "npx typedoc",
        "SCAR-PROC-0159",
        "SCAR-ARCH-0005",
        "## Testable Script Pattern (BaseScript)",
    ):
      with self.subTest(legacy_token=legacy_token):
        self.assertIn(legacy_token, guide)

  def test_idiomatic_design_defaults_structure_bullet_budget_and_themes(
      self,
  ) -> None:
    """Idiomatic Design Defaults has 8 topical subheadings, 40-80 bullets, and core themes."""
    guide = self._read_typescript_guide()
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
        "strict",
        "nouncheckedindexedaccess",
        "verbatimmodulesyntax",
        "unknown",
        "discriminated union",
        "never",
        "enum",
        "satisfies",
    ):
      with self.subTest(theme=required_theme):
        self.assertIn(required_theme, lowered_defaults)

  def test_authoritative_lookup_resources_use_permissive_sources_only(
      self,
  ) -> None:
    """Authoritative Lookup Resources cites only permissive URLs and excludes commercial books."""
    guide = self._read_typescript_guide()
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
    """Idiomatic Design Defaults intro prose (<= 25 words) and bullets (<= 20 words) obey Simple English."""
    guide = self._read_typescript_guide()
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


class TestTypeScriptDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 35 TypeScript JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-451)."""

  def test_all_typescript_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 35 TypeScript scar JSON files validate in canonical key order and match DB 1-to-1."""
    self.assertEqual(len(TYPESCRIPT_SCAR_SPECS), 35)
    self.assertTrue(
        os.path.isdir(TYPESCRIPT_SCARS_DIR),
        f"Missing TypeScript scars dir: {TYPESCRIPT_SCARS_DIR}",
    )
    disk_files = sorted(
        name
        for name in os.listdir(TYPESCRIPT_SCARS_DIR)
        if name.endswith(".json")
    )
    expected_files = sorted(
        f"{spec.scar_id}.json" for spec in TYPESCRIPT_SCAR_SPECS
    )
    self.assertEqual(disk_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in TYPESCRIPT_SCAR_SPECS:
      json_path = os.path.join(TYPESCRIPT_SCARS_DIR, f"{spec.scar_id}.json")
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

  def test_all_typescript_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every TypeScript scar passes row contracts, probe hygiene, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this)\b", re.IGNORECASE)
    symptom_kw_re = re.compile(
        r"\b(?:pollution|lost|prevent|stale)\b", re.IGNORECASE
    )
    for spec in TYPESCRIPT_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        parsed_ref = urllib.parse.urlparse(row["reference_url"])
        self.assertTrue(
            bool(parsed_ref.fragment)
            or parsed_ref.path
            not in ("", "/", "/tsconfig/", "/styleguide/tsguide.html"),
            f"{spec.scar_id} reference_url must cite a specific rule or section: {row['reference_url']}",
        )
        if spec.scar_id == "SCAR-LANG-TYPESCRIPT-DEP-0001":
          self.assertIn("#wildcard-module-declarations", row["reference_url"])
        for kw in json.loads(row["keywords"]):
          self.assertIsNone(
              symptom_kw_re.search(kw),
              f"{spec.scar_id} keyword '{kw}' must use neutral happy-path phrasing",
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

    ts_makeflow_rows = [
        row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
        if "typescript" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
        and not is_framework_scar_id(row["id"])
    ]
    self.assertEqual(len(ts_makeflow_rows), 35)

    sample_id = "SCAR-LANG-TYPESCRIPT-TYPE-0001"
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

  def test_all_typescript_scars_discovered_by_fts5_mcp_and_directional_isolation(
      self,
  ) -> None:
    """query_scars and MCP recall all 35 TypeScript scars without reverse JS leakage."""
    for spec in TYPESCRIPT_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp_typescript"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "typescript",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    # Verify directional inheritance: language='typescript' inherits JavaScript scars,
    # while language='javascript' never returns SCAR-LANG-TYPESCRIPT-* scars.
    ts_inherits_js = query_scars(
        BUNDLED_SCARS_DB,
        query="deep merge json config javascript",
        language="typescript",
        limit=10,
    )
    self.assertIn(
        "SCAR-LANG-JAVASCRIPT-SEC-0001",
        [r["id"] for r in ts_inherits_js],
    )

    js_no_ts_leak = query_scars(
        BUNDLED_SCARS_DB,
        query="tsconfig noUncheckedIndexedAccess",
        language="javascript",
        limit=25,
    )
    self.assertEqual(
        [
            r["id"]
            for r in js_no_ts_leak
            if r["id"].startswith("SCAR-LANG-TYPESCRIPT-")
        ],
        [],
    )

    # Verify language='typescript' never leaks unrelated non-JS/TS scars.
    non_ts_queries = (
        ("CREATE INDEX CONCURRENTLY", "SCAR-LANG-POSTGRESQL-"),
        ("python sqlite3 context manager", "SCAR-LANG-PYTHON-"),
    )
    for query_text, forbidden_prefix in non_ts_queries:
      with self.subTest(isolation_query=query_text):
        ts_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="typescript",
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in ts_hits if r["id"].startswith(forbidden_prefix)],
            [],
        )

  def test_forbidden_tokens_rejects_commercial_reference_url_and_source(
      self,
  ) -> None:
    """assert_scar_row_contract rejects excluded commercial tokens in provenance fields."""
    sample = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-TYPESCRIPT-TYPE-0001"
    )
    self.assertIsNotNone(sample)
    assert sample is not None

    base_record = {
        "id": "SCAR-LANG-TYPESCRIPT-TYPE-0099",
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
        "languages": ["typescript"],
        "frameworks": [],
        "diagnostic_codes": [],
        "active": 1,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": "active",
        "enforced_by": None,
        "license": "MIT",
        "reference_source": "TypeScript Official Handbook",
        "reference_url": "https://www.typescriptlang.org/docs/handbook/2/everyday-types.html#type-assertions",
    }
    spec = _ts_spec(
        "SCAR-LANG-TYPESCRIPT-TYPE-0099",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("typescript type assertion as",),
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

      # Negative falsification: excluded commercial URL must fail with token name.
      bad_url_row = dict(
          base_record,
          reference_url="https://www.oreilly.com/library/view/effective-typescript/",
      )
      upsert_scar(db_path, bad_url_row)
      with self.assertRaises(AssertionError) as url_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("oreilly.com", str(url_ctx.exception).lower())

      # Negative falsification: excluded commercial book title must fail with token name.
      bad_source_row = dict(
          base_record,
          reference_source="Effective TypeScript (All Rights Reserved)",
      )
      upsert_scar(db_path, bad_source_row)
      with self.assertRaises(AssertionError) as src_ctx:
        assert_scar_row_contract(self, db_path, spec)
      self.assertIn("effective typescript", str(src_ctx.exception).lower())

  def test_all_typescript_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 35 TypeScript scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in TYPESCRIPT_SCAR_SPECS],
        etag='"mock-typescript-etag"',
    )


if __name__ == "__main__":
  unittest.main()

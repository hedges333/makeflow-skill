#!/usr/bin/env python3
"""Hermetic unit and contract tests for Layer 2 framework expansion infrastructure (GH-787).

Verifies SCAR-FW-<FRAMEWORK>-<DOMAIN>-<NNNN> ontology, builder multi-language
parent validation and directory parity, indexing prose-bleed isolation, SQLite
query isolation without bare-language leakage or prose-substring false
positives, lib/reference_manuals.py framework registry alignment with
lib/stack_detect.py, and reusable tests/scar_contract_helpers.py assertions.
"""

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    build_scars_db,
    check_scars_db_parity,
    compile_scar_record,
    validate_scar_json_record,
    write_makeflow_scar_json,
)
from lib.scars.db import (
    enrich_scars_database,
    init_scars_db_schema,
    query_scars,
    upsert_scar,
)
from tests.scar_contract_helpers import BUNDLED_SCARS_DB

EXPECTED_CANONICAL_41_FRAMEWORKS = frozenset({
    # JavaScript & TypeScript (8)
    "react",
    "nextjs",
    "vue",
    "angular",
    "svelte",
    "nodejs",
    "d3",
    "three",
    # Python (6)
    "django",
    "fastapi",
    "sqlalchemy",
    "pytorch",
    "pandas",
    "amaranth",
    # Rust (11)
    "tokio",
    "axum",
    "actixweb",
    "seaorm",
    "rocket",
    "tauri",
    "ratatui",
    "leptos",
    "dioxus",
    "loco",
    "yew",
    # Perl (5)
    "moose",
    "mojolicious",
    "dancer2",
    "catalyst",
    "modperl2",
    # Java & Kotlin (2)
    "spring",
    "android",
    # C# & .NET (1)
    "aspnetcore",
    # Ruby (1)
    "rails",
    # PHP (1)
    "laravel",
    # Elixir (1)
    "phoenix",
    # Swift (1)
    "swiftui",
    # C++ (1)
    "qt",
    # Scala (2)
    "chisel",
    "spinalhdl",
    # Julia (1)
    "makie",
})


def _make_fw_scar_record(
    *,
    scar_id: str = "SCAR-FW-NEXTJS-SSR-0001",
    category: str = "SSR",
    languages: list[str] | None = None,
    frameworks: list[str] | None = None,
    title: str = "App Router Server Component Hydration Mismatch",
    wound: str = (
        "Reading browser window inside a Next.js React component with useEffect "
        "causes hydration mismatch errors during server rendering."
    ),
    trap: str = (
        "Developers treat Next.js server components like client React components "
        "and read browser globals during render."
    ),
    circuit_breaker: str = (
        "If a Next.js component reads window or document during render, stop and "
        "move browser reads into a client effect."
    ),
    reflex: str = (
        "Keep server components free of browser globals and isolate client "
        "React hooks inside explicit use client modules."
    ),
    socratic_probe: str = (
        "Does the Next.js server component read browser globals during render? "
        "Will you stop and isolate client effects cleanly?"
    ),
    keywords: list[str] | None = None,
    license_id: str = "MIT",
    mf_targets: list[int] | None = None,
    workflow_phases: list[str] | None = None,
) -> dict:
  """Builds a valid canonical 24-key framework scar JSON dictionary."""
  default_targets = [20, 30, 40] if category == "SSR" else [15, 20, 30, 40]
  default_phases = (
      ["Target 20: plan", "Target 30: tdd", "Target 40: review"]
      if category == "SSR"
      else [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
          "Target 40: review",
      ]
  )
  return {
      "id": scar_id,
      "original_id": None,
      "title": title,
      "category": category,
      "languages": list(languages if languages is not None else ["javascript", "typescript"]),
      "frameworks": list(frameworks if frameworks is not None else ["nextjs"]),
      "diagnostic_codes": [],
      "mf_targets": list(mf_targets if mf_targets is not None else default_targets),
      "workflow_phases": list(
          workflow_phases if workflow_phases is not None else default_phases
      ),
      "ss_targets": [
          "Target 20: plan",
          "Target 30: tdd",
          "Target 40: review",
      ],
      "applies_when": "Authoring Next.js App Router server and client components.",
      "wound": wound,
      "trap": trap,
      "circuit_breaker": circuit_breaker,
      "reflex": reflex,
      "socratic_probe": socratic_probe,
      "keywords": list(
          keywords
          if keywords is not None
          else [
              "nextjs app router server component",
              "server side rendering hydration boundary",
              "use client directive isolation",
          ]
      ),
      "license": license_id,
      "reference_source": "Next.js Documentation (MIT)",
      "reference_url": "https://github.com/vercel/next.js/blob/canary/docs/01-app/01-getting-started/05-server-and-client-components.mdx",
      "lifecycle": "active",
      "enforced_by": None,
      "active": 1,
      "vetted": 1,
  }


class TestFrameworkOntologyAndBuilder(unittest.TestCase):
  """Verifies SCAR-FW-* ontology, builder validation, and indexing isolation."""

  def test_valid_scar_frameworks_matches_41_alphanumeric_keys_and_parent_languages(
      self,
  ) -> None:
    """VALID_SCAR_FRAMEWORKS aligns 1-to-1 with FRAMEWORK_PARENT_LANGUAGES."""
    from lib.reference_manuals import FRAMEWORK_PARENT_LANGUAGES
    from lib.scars.ontology import VALID_SCAR_FRAMEWORKS, VALID_SCAR_LANGUAGES

    self.assertEqual(VALID_SCAR_FRAMEWORKS, EXPECTED_CANONICAL_41_FRAMEWORKS)
    self.assertEqual(
        set(FRAMEWORK_PARENT_LANGUAGES.keys()),
        set(VALID_SCAR_FRAMEWORKS),
    )
    key_re = re.compile(r"\A[a-z][a-z0-9]*\Z")
    for fw_key, parents in FRAMEWORK_PARENT_LANGUAGES.items():
      with self.subTest(framework=fw_key):
        self.assertIsNotNone(key_re.fullmatch(fw_key))
        self.assertTrue(parents, f"{fw_key} must declare parent languages")
        for lang in parents:
          self.assertIn(lang, VALID_SCAR_LANGUAGES)
          self.assertNotEqual(lang, "universal")

  def test_framework_namespace_parsing_and_backward_compatibility(self) -> None:
    """Parses SCAR-FW-* namespaces while keeping 2-tuple parse_canonical_namespace intact."""
    from lib.scars.ontology import (
        compute_canonical_scar_id,
        is_framework_scar_id,
        normalize_domain_category,
        parse_canonical_framework_namespace,
        parse_canonical_namespace,
        parse_canonical_scar_namespace,
    )

    self.assertTrue(is_framework_scar_id("SCAR-FW-REACT-STATE-0001"))
    self.assertTrue(is_framework_scar_id("scar-fw-modperl2-state-0003"))
    self.assertFalse(is_framework_scar_id("SCAR-LANG-PYTHON-DB-0001"))
    self.assertFalse(is_framework_scar_id("SCAR-ARCH-0008"))

    self.assertEqual(
        parse_canonical_framework_namespace("SCAR-FW-REACT-STATE"),
        ("react", "STATE"),
    )
    self.assertEqual(
        parse_canonical_framework_namespace("SCAR-FW-MODPERL2-CONC"),
        ("modperl2", "CONC"),
    )
    with self.assertRaises(ValueError):
      parse_canonical_framework_namespace("SCAR-FW-BOGUSFW-STATE")
    with self.assertRaises(ValueError):
      parse_canonical_framework_namespace("SCAR-FW-REACT-BADDOMAIN")
    with self.assertRaises(ValueError):
      parse_canonical_framework_namespace("SCAR-FW-REACT-STATE\n")

    self.assertEqual(
        parse_canonical_scar_namespace("SCAR-ARCH"), (None, None, "ARCH")
    )
    self.assertEqual(
        parse_canonical_scar_namespace("SCAR-LANG-PYTHON-DB"),
        ("python", None, "DB"),
    )
    self.assertEqual(
        parse_canonical_scar_namespace("SCAR-FW-ASPNETCORE-AUTH"),
        (None, "aspnetcore", "AUTH"),
    )
    self.assertEqual(parse_canonical_namespace("SCAR-ARCH"), (None, "ARCH"))
    self.assertEqual(
        parse_canonical_namespace("SCAR-LANG-RUST-ASYNC"), ("rust", "ASYNC")
    )

    reserved: set[str] = set()
    allocated = compute_canonical_scar_id(
        "SCAR-FW-REACT-STATE-0007",
        "STATE",
        ["javascript", "typescript"],
        reserved,
        framework="react",
    )
    self.assertEqual(allocated, "SCAR-FW-REACT-STATE-0007")
    self.assertIn(allocated, reserved)

    # NBO-4: SCAR-FW-* prefix category extraction and unknown framework ValueError.
    self.assertEqual(
        normalize_domain_category("", scar_id="SCAR-FW-REACT-STATE-0001"),
        "STATE",
    )
    with self.assertRaises(ValueError):
      compute_canonical_scar_id(
          "SCAR-FW-BOGUS-STATE-0001",
          "STATE",
          ["javascript"],
          set(),
          framework="bogus",
      )

  def test_builder_validates_multilang_framework_paths_and_rejects_bad_parents(
      self,
  ) -> None:
    """Validates frameworks/<fw>/<SCAR-ID>.json and multi-language parents cleanly."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      scars_dir = os.path.join(tmp_dir, "scars")
      nextjs_path = os.path.join(
          scars_dir, "frameworks", "nextjs", "SCAR-FW-NEXTJS-SSR-0001.json"
      )
      rec = _make_fw_scar_record()
      self.assertEqual(tuple(rec.keys()), CANONICAL_SCAR_JSON_FIELDS)
      self.assertEqual(
          validate_scar_json_record(
              rec, file_path=nextjs_path, scars_dir=scars_dir
          ),
          [],
      )

      # Single-language subset of multi-language parent is allowed
      rec_ts_only = _make_fw_scar_record(languages=["typescript"])
      self.assertEqual(
          validate_scar_json_record(
              rec_ts_only, file_path=nextjs_path, scars_dir=scars_dir
          ),
          [],
      )

      # Three-parent framework (tauri: rust, typescript, javascript)
      tauri_path = os.path.join(
          scars_dir, "frameworks", "tauri", "SCAR-FW-TAURI-SEC-0001.json"
      )
      tauri_rec = _make_fw_scar_record(
          scar_id="SCAR-FW-TAURI-SEC-0001",
          category="SEC",
          languages=["rust", "typescript", "javascript"],
          frameworks=["tauri"],
      )
      self.assertEqual(
          validate_scar_json_record(
              tauri_rec, file_path=tauri_path, scars_dir=scars_dir
          ),
          [],
      )

      # Out-of-parent language must fail
      bad_lang = _make_fw_scar_record(languages=["python"])
      errs_lang = validate_scar_json_record(
          bad_lang, file_path=nextjs_path, scars_dir=scars_dir
      )
      self.assertTrue(
          any("parent language" in err.lower() for err in errs_lang), errs_lang
      )

      # Universal language is forbidden for SCAR-FW-*
      bad_univ = _make_fw_scar_record(languages=["universal"])
      errs_univ = validate_scar_json_record(
          bad_univ, file_path=nextjs_path, scars_dir=scars_dir
      )
      self.assertTrue(
          any("parent language" in err.lower() for err in errs_univ), errs_univ
      )

      # Wrong directory path must fail
      wrong_dir_path = os.path.join(
          scars_dir, "javascript", "SCAR-FW-NEXTJS-SSR-0001.json"
      )
      errs_dir = validate_scar_json_record(
          rec, file_path=wrong_dir_path, scars_dir=scars_dir
      )
      self.assertTrue(
          any("frameworks/nextjs/SCAR-FW-NEXTJS-SSR-0001.json" in err for err in errs_dir),
          errs_dir,
      )

      # Extra sibling framework in frameworks list must fail
      bad_fw = _make_fw_scar_record(frameworks=["nextjs", "react"])
      errs_fw = validate_scar_json_record(
          bad_fw, file_path=nextjs_path, scars_dir=scars_dir
      )
      self.assertTrue(
          any("frameworks" in err.lower() for err in errs_fw), errs_fw
      )

      # Empty frameworks list must fail
      empty_fw = _make_fw_scar_record(frameworks=[])
      errs_empty = validate_scar_json_record(
          empty_fw, file_path=nextjs_path, scars_dir=scars_dir
      )
      self.assertTrue(
          any("frameworks" in err.lower() for err in errs_empty), errs_empty
      )

      # Unknown framework ID must fail
      unknown_rec = _make_fw_scar_record(
          scar_id="SCAR-FW-BOGUSFW-SSR-0001", frameworks=["bogusfw"]
      )
      errs_unknown = validate_scar_json_record(unknown_rec)
      self.assertTrue(
          any("bogusfw" in err.lower() for err in errs_unknown), errs_unknown
      )

  def test_compile_build_upsert_enrich_and_parity_prevent_cross_framework_bleed(
      self,
  ) -> None:
    """SCAR-FW-* records never merge prose-extracted meta['frameworks'] across build/upsert/enrich."""
    rec = _make_fw_scar_record()
    compiled = compile_scar_record(rec)
    # Prose explicitly mentions React and useEffect; compiled frameworks must stay exact.
    self.assertEqual(compiled["frameworks"], ["nextjs"])
    self.assertEqual(compiled["languages"], ["javascript", "typescript"])

    with tempfile.TemporaryDirectory() as tmp_dir:
      scars_dir = os.path.join(tmp_dir, "scars")
      written_rel = write_makeflow_scar_json(scars_dir, rec)
      self.assertEqual(written_rel, "frameworks/nextjs/SCAR-FW-NEXTJS-SSR-0001.json")

      db_path = os.path.join(tmp_dir, "scars_registry.db")
      build_res = build_scars_db(
          scars_dir=scars_dir,
          db_path=db_path,
          upstream_dir=None,
      )
      self.assertEqual(build_res.upserted_count, 1)

      conn = sqlite3.connect(db_path)
      try:
        fw_json = conn.execute(
            "SELECT frameworks FROM scars WHERE id = ?",
            ("SCAR-FW-NEXTJS-SSR-0001",),
        ).fetchone()[0]
      finally:
        conn.close()
      self.assertEqual(json.loads(fw_json), ["nextjs"])

      # Re-enriching the database must not reintroduce prose-extracted "react".
      enrich_scars_database(db_path)
      conn = sqlite3.connect(db_path)
      try:
        fw_after_enrich = conn.execute(
            "SELECT frameworks FROM scars WHERE id = ?",
            ("SCAR-FW-NEXTJS-SSR-0001",),
        ).fetchone()[0]
      finally:
        conn.close()
      self.assertEqual(json.loads(fw_after_enrich), ["nextjs"])

      # Parity check between JSON source tree and compiled SQLite DB must pass.
      parity = check_scars_db_parity(
          db_path, scars_dir, upstream_dir=None
      )
      self.assertTrue(parity.in_sync, parity.to_dict())

      # Standalone upsert_scar must also keep exact frameworks for SCAR-FW-*.
      db_upsert = os.path.join(tmp_dir, "upsert.db")
      conn2 = sqlite3.connect(db_upsert)
      try:
        init_scars_db_schema(conn2)
        conn2.commit()
      finally:
        conn2.close()
      upsert_scar(db_upsert, compiled)
      conn2 = sqlite3.connect(db_upsert)
      try:
        fw_upserted = conn2.execute(
            "SELECT frameworks FROM scars WHERE id = ?",
            ("SCAR-FW-NEXTJS-SSR-0001",),
        ).fetchone()[0]
      finally:
        conn2.close()
      self.assertEqual(json.loads(fw_upserted), ["nextjs"])

  def test_indexing_fails_closed_for_scar_fw_missing_empty_malformed_and_duplicate_frameworks(
      self,
  ) -> None:
    """BLOCKER-2: upsert_scar and enrich_scars_database never leak prose frameworks onto SCAR-FW-*."""
    rec = _make_fw_scar_record()
    compiled = compile_scar_record(rec)

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "fail_closed.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        conn.commit()
      finally:
        conn.close()

      # 1. Upserting a SCAR-FW-* record with omitted or empty frameworks must derive ['nextjs'].
      omitted_fw = dict(compiled)
      omitted_fw.pop("frameworks", None)
      upsert_scar(db_path, omitted_fw)

      conn = sqlite3.connect(db_path)
      try:
        val_omitted = conn.execute(
            "SELECT frameworks FROM scars WHERE id = ?",
            ("SCAR-FW-NEXTJS-SSR-0001",),
        ).fetchone()[0]
      finally:
        conn.close()
      self.assertEqual(json.loads(val_omitted), ["nextjs"])

      empty_fw = dict(compiled, frameworks=[])
      upsert_scar(db_path, empty_fw)
      conn = sqlite3.connect(db_path)
      try:
        val_empty = conn.execute(
            "SELECT frameworks FROM scars WHERE id = ?",
            ("SCAR-FW-NEXTJS-SSR-0001",),
        ).fetchone()[0]
      finally:
        conn.close()
      self.assertEqual(json.loads(val_empty), ["nextjs"])

      # 2. enrich_scars_database on NULL, '[]', malformed JSON, or duplicate-case stored frameworks.
      for raw_stored in (None, "", "[]", "{invalid-json", '["NextJS", "nextjs"]'):
        conn = sqlite3.connect(db_path)
        try:
          conn.execute(
              "UPDATE scars SET frameworks = ? WHERE id = ?",
              (raw_stored, "SCAR-FW-NEXTJS-SSR-0001"),
          )
          conn.commit()
        finally:
          conn.close()

        enrich_scars_database(db_path)
        conn = sqlite3.connect(db_path)
        try:
          after_val = conn.execute(
              "SELECT frameworks FROM scars WHERE id = ?",
              ("SCAR-FW-NEXTJS-SSR-0001",),
          ).fetchone()[0]
        finally:
          conn.close()
        self.assertEqual(
            json.loads(after_val),
            ["nextjs"],
            f"Expected ['nextjs'] after enrich for stored frameworks={raw_stored!r}",
        )

      # 3. Unknown SCAR-FW-* namespace fails closed to [] without prose bleed.
      bogus_fw = dict(compiled, id="SCAR-FW-UNKNOWNFW-SSR-0001", frameworks=[])
      upsert_scar(db_path, bogus_fw)
      conn = sqlite3.connect(db_path)
      try:
        bogus_val = conn.execute(
            "SELECT frameworks FROM scars WHERE id = ?",
            ("SCAR-FW-UNKNOWNFW-SSR-0001",),
        ).fetchone()[0]
      finally:
        conn.close()
      self.assertEqual(json.loads(bogus_val), [])


class TestFrameworkQueryIsolation(unittest.TestCase):
  """Verifies SCAR-FW-* exclusion on bare queries and exact framework JSON matching."""

  def _build_query_fixture_db(self, tmp_dir: str) -> str:
    """Builds an isolated SQLite DB containing SCAR-FW-*, SCAR-LANG-*, and SCAR-* rows."""
    db_path = os.path.join(tmp_dir, "query_isolation.db")
    conn = sqlite3.connect(db_path)
    try:
      init_scars_db_schema(conn)
      conn.commit()
    finally:
      conn.close()

    nextjs_rec = compile_scar_record(_make_fw_scar_record())
    react_rec = compile_scar_record(
        _make_fw_scar_record(
            scar_id="SCAR-FW-REACT-STATE-0001",
            category="STATE",
            languages=["javascript", "typescript"],
            frameworks=["react"],
            title="React State Updater Closure Capture",
            wound="Updating React state from a stale closure drops queued updates.",
            trap="Developers call setCount(count + 1) inside an async handler.",
            circuit_breaker="If an async handler updates React state from closed-over state, stop and use a functional updater.",
            reflex="Pass a functional updater callback to setState when deriving next state from previous state.",
            socratic_probe="Does the async React handler read stale state directly? Will you stop and use a functional updater?",
            keywords=[
                "react state updater callback",
                "setState async closure handler",
                "functional state update",
            ],
            mf_targets=[20, 30, 40],
            workflow_phases=[
                "Target 20: plan",
                "Target 30: tdd",
                "Target 40: review",
            ],
        )
    )
    js_lang_rec = compile_scar_record({
        "id": "SCAR-LANG-JAVASCRIPT-API-0001",
        "original_id": None,
        "title": "Unbound Class Method Callback",
        "category": "API",
        "languages": ["javascript"],
        "frameworks": ["react"],
        "diagnostic_codes": [],
        "mf_targets": [15, 20, 30, 40],
        "workflow_phases": [
            "Target 15: archaeology",
            "Target 20: plan",
            "Target 30: tdd",
            "Target 40: review",
        ],
        "ss_targets": ["Target 20: plan", "Target 30: tdd", "Target 40: review"],
        "applies_when": "Passing JavaScript class methods as event callbacks.",
        "wound": "Passing an unbound class method drops the receiver in React callbacks.",
        "trap": "Developers pass obj.handleClick directly to listeners.",
        "circuit_breaker": "If a class method is passed detached as a callback, stop and bind it.",
        "reflex": "Bind class methods explicitly or wrap callbacks in arrow functions.",
        "socratic_probe": "Is the class method detached without binding its receiver? Will you stop and bind it?",
        "keywords": [
            "javascript unbound method callback",
            "event listener bind receiver",
            "arrow function callback wrapper",
        ],
        "license": "MIT",
        "reference_source": "ECMAScript Specification (Clean Room)",
        "reference_url": "https://tc39.es/ecma262/",
        "lifecycle": "active",
        "enforced_by": None,
        "active": 1,
        "vetted": 1,
    })
    univ_three_rec = compile_scar_record({
        "id": "SCAR-ARCH-0001",
        "original_id": None,
        "title": "Three Reactive Steps Architecture Boundary",
        "category": "ARCH",
        "languages": ["universal"],
        "frameworks": [],
        "diagnostic_codes": [],
        "mf_targets": [15, 20, 30, 40],
        "workflow_phases": [
            "Target 15: archaeology",
            "Target 20: plan",
            "Target 30: tdd",
            "Target 40: review",
        ],
        "ss_targets": ["Target 20: plan", "Target 30: tdd", "Target 40: review"],
        "applies_when": "Designing reactive pipelines with three distinct steps.",
        "wound": "Skipping reactive boundaries across three steps couples layers tightly.",
        "trap": "Developers merge three reactive pipeline steps into one monolith.",
        "circuit_breaker": "If three steps collapse into one module, stop and split boundaries.",
        "reflex": "Separate each step behind an explicit module interface.",
        "socratic_probe": "Did three reactive steps merge into one module? Will you stop and split them?",
        "keywords": [
            "three steps module boundary",
            "reactive pipeline separation",
            "architecture layer isolation",
        ],
        "license": "MIT",
        "reference_source": "Makeflow Architecture Guide",
        "reference_url": "https://github.com/hedges333/makeflow-skill",
        "lifecycle": "active",
        "enforced_by": None,
        "active": 1,
        "vetted": 1,
    })

    for rec in (nextjs_rec, react_rec, js_lang_rec, univ_three_rec):
      upsert_scar(db_path, rec)
    return db_path

  def test_omitted_framework_excludes_scar_fw_while_preserving_non_fw_rows(
      self,
  ) -> None:
    """Bare language and blank framework queries hide SCAR-FW-* but keep SCAR-LANG-* rows."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = self._build_query_fixture_db(tmp_dir)

      bare_js = query_scars(db_path, language="javascript", limit=20)
      bare_ids = [r["id"] for r in bare_js]
      self.assertIn("SCAR-LANG-JAVASCRIPT-API-0001", bare_ids)
      self.assertNotIn("SCAR-FW-NEXTJS-SSR-0001", bare_ids)
      self.assertNotIn("SCAR-FW-REACT-STATE-0001", bare_ids)

      blank_fw = query_scars(
          db_path, language="javascript", framework="   ", limit=20
      )
      blank_ids = [r["id"] for r in blank_fw]
      self.assertIn("SCAR-LANG-JAVASCRIPT-API-0001", blank_ids)
      self.assertNotIn("SCAR-FW-NEXTJS-SSR-0001", blank_ids)
      self.assertNotIn("SCAR-FW-REACT-STATE-0001", blank_ids)

      fts_bare = query_scars(
          db_path,
          query="nextjs app router server component",
          language="javascript",
          limit=20,
      )
      self.assertFalse(
          any(r["id"].startswith("SCAR-FW-") for r in fts_bare),
          fts_bare,
      )

  def test_explicit_framework_matches_json_membership_without_prose_false_positives(
      self,
  ) -> None:
    """Framework queries retrieve SCAR-FW-* cleanly and reject prose-substring matches."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = self._build_query_fixture_db(tmp_dir)

      # Universal scar says "three steps" and "reactive" in prose, with frameworks=[].
      three_hits = query_scars(db_path, framework="three", limit=20)
      self.assertEqual(three_hits, [])

      react_hits = query_scars(
          db_path, language="javascript", framework="react", limit=20
      )
      react_ids = [r["id"] for r in react_hits]
      self.assertIn("SCAR-FW-REACT-STATE-0001", react_ids)
      self.assertIn("SCAR-LANG-JAVASCRIPT-API-0001", react_ids)
      self.assertNotIn("SCAR-FW-NEXTJS-SSR-0001", react_ids)
      self.assertNotIn("SCAR-ARCH-0001", react_ids)

      nextjs_hits = query_scars(
          db_path,
          query="nextjs app router server component",
          language="typescript",
          framework="nextjs",
          limit=20,
      )
      self.assertEqual(
          [r["id"] for r in nextjs_hits], ["SCAR-FW-NEXTJS-SSR-0001"]
      )

  def test_stack_detect_framework_aliases_resolve_in_query_scars(self) -> None:
    """Stack-detector aliases ('node', 'actix', 'aspnet', 'efcore') recall canonical SCAR-FW-* rows."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "alias_query.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        conn.commit()
      finally:
        conn.close()

      alias_records = (
          _make_fw_scar_record(
              scar_id="SCAR-FW-NODEJS-ASYNC-0001",
              category="ASYNC",
              languages=["javascript", "typescript"],
              frameworks=["nodejs"],
              title="Nodejs Stream Backpressure Drain",
              wound="Ignoring write return value in Nodejs streams buffers unbounded memory.",
              trap="Developers call stream.write in tight loops without waiting for drain.",
              circuit_breaker="If stream.write returns false in a loop, stop and wait for drain.",
              reflex="Pause writing when stream.write returns false and resume on drain.",
              socratic_probe="Does the Nodejs write loop ignore backpressure? Will you stop and await drain?",
              keywords=["nodejs stream write drain", "backpressure writable stream"],
              mf_targets=[20, 30, 40],
              workflow_phases=["Target 20: plan", "Target 30: tdd", "Target 40: review"],
          ),
          _make_fw_scar_record(
              scar_id="SCAR-FW-ACTIXWEB-ASYNC-0001",
              category="ASYNC",
              languages=["rust"],
              frameworks=["actixweb"],
              title="Actix Web Blocking Call on Worker Thread",
              wound="Running synchronous disk calls on Actix Web workers stalls request throughput.",
              trap="Developers invoke std::fs directly inside an async Actix Web handler.",
              circuit_breaker="If an Actix Web handler runs blocking IO inline, stop and offload via web::block.",
              reflex="Offload blocking work inside Actix Web handlers using web::block.",
              socratic_probe="Does the Actix Web handler run blocking calls on the worker thread? Will you stop and use web::block?",
              keywords=["actix web handler blocking offload", "web block worker thread"],
              mf_targets=[20, 30, 40],
              workflow_phases=["Target 20: plan", "Target 30: tdd", "Target 40: review"],
          ),
          _make_fw_scar_record(
              scar_id="SCAR-FW-ASPNETCORE-AUTH-0001",
              category="AUTH",
              languages=["csharp", "dotnet"],
              frameworks=["aspnetcore"],
              title="ASP.NET Core Middleware Order Before Authorization",
              wound="Placing UseAuthorization before UseAuthentication skips user identity checks.",
              trap="Developers reorder middleware in Program.cs without checking auth pipeline order.",
              circuit_breaker="If UseAuthorization runs before UseAuthentication, stop and fix middleware order.",
              reflex="Register UseAuthentication strictly before UseAuthorization in the ASP.NET Core pipeline.",
              socratic_probe="Does UseAuthorization run before UseAuthentication? Will you stop and fix the order?",
              keywords=["aspnetcore middleware authentication authorization", "efcore request auth pipeline"],
              mf_targets=[15, 20, 30, 40],
              workflow_phases=[
                  "Target 15: archaeology",
                  "Target 20: plan",
                  "Target 30: tdd",
                  "Target 40: review",
              ],
          ),
      )
      for raw in alias_records:
        upsert_scar(db_path, compile_scar_record(raw))

      self.assertEqual(
          [r["id"] for r in query_scars(db_path, framework="node", limit=10)],
          ["SCAR-FW-NODEJS-ASYNC-0001"],
      )
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, framework="actix", limit=10)],
          ["SCAR-FW-ACTIXWEB-ASYNC-0001"],
      )
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, framework="aspnet", limit=10)],
          ["SCAR-FW-ASPNETCORE-AUTH-0001"],
      )
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, framework="efcore", limit=10)],
          ["SCAR-FW-ASPNETCORE-AUTH-0001"],
      )
      # Bare language queries must still exclude all SCAR-FW-* rows.
      self.assertEqual(query_scars(db_path, language="rust", limit=10), [])
      self.assertEqual(query_scars(db_path, language="csharp", limit=10), [])

  def test_legacy_table_without_frameworks_column_returns_empty_for_framework_filter(
      self,
  ) -> None:
    """NBO-4: Legacy SQLite schema lacking frameworks column returns [] on framework filter."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "legacy_no_fw.db")
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            """
            CREATE TABLE scars (
                id TEXT PRIMARY KEY,
                title TEXT,
                category TEXT,
                category_slug TEXT,
                workflow_phases TEXT,
                applies_when TEXT,
                wound TEXT,
                trap TEXT,
                circuit_breaker TEXT,
                reflex TEXT,
                socratic_probe TEXT,
                active INTEGER DEFAULT 1
            )
            """
        )
        conn.execute(
            """
            INSERT INTO scars (
                id, title, category, category_slug, workflow_phases,
                applies_when, wound, trap, circuit_breaker, reflex, socratic_probe, active
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                "SCAR-ARCH-0001",
                "React Reactive Boundary",
                "ARCH",
                "arch",
                '["Target 20: plan"]',
                "React components.",
                "React wound.",
                "React trap.",
                "",
                "React reflex.",
                "Is React isolated?",
            ),
        )
        conn.commit()
      finally:
        conn.close()

      self.assertEqual(query_scars(db_path, framework="react", limit=10), [])

  def test_bundled_db_preserves_existing_auto_extracted_framework_rows_without_filter(
      self,
  ) -> None:
    """Existing non-SCAR-FW rows with auto-extracted frameworks stay visible when framework is None."""
    rust_hits = query_scars(BUNDLED_SCARS_DB, language="rust", limit=100)
    self.assertIn(
        "SCAR-LANG-RUST-ASYNC-0001",
        [r["id"] for r in rust_hits],
    )
    ruby_hits = query_scars(BUNDLED_SCARS_DB, language="ruby", limit=100)
    self.assertIn(
        "SCAR-LANG-RUBY-DB-0001",
        [r["id"] for r in ruby_hits],
    )


class TestFrameworkRegistryStackDetectAndDocs(unittest.TestCase):
  """Verifies framework guide registry, stack_detect alignment, and Layer 2 docs."""

  def test_framework_guide_resolution_aliases_and_stack_detect_alignment(
      self,
  ) -> None:
    """Resolves canonical keys and stack_detect aliases aligned with VALID_SCAR_FRAMEWORKS."""
    from unittest import mock
    from lib.reference_manuals import (
        FRAMEWORK_GUIDE_BY_KEY,
        FRAMEWORK_KEY_ALIASES,
        FRAMEWORK_PARENT_LANGUAGES,
        extract_framework_keys,
        normalize_framework_key,
        resolve_framework_manuals,
        resolve_gate_breadcrumbs,
        resolve_scar_spoke_path,
        resolve_target_breadcrumbs,
    )
    from lib.scars.ontology import VALID_SCAR_FRAMEWORKS

    self.assertIsInstance(FRAMEWORK_GUIDE_BY_KEY, type(FRAMEWORK_KEY_ALIASES))
    self.assertEqual(normalize_framework_key("node"), "nodejs")
    self.assertEqual(normalize_framework_key("actix"), "actixweb")
    self.assertEqual(normalize_framework_key("aspnet"), "aspnetcore")
    self.assertEqual(normalize_framework_key("aspnet-core"), "aspnetcore")
    self.assertEqual(normalize_framework_key("aspnet_core"), "aspnetcore")
    self.assertEqual(normalize_framework_key("efcore"), "aspnetcore")
    self.assertEqual(normalize_framework_key("Next.js"), "nextjs")
    self.assertEqual(normalize_framework_key("REACT"), "react")

    # Every stack_detect framework key for the Layer 2 expansion maps cleanly.
    stack_detect_keys = (
        "react",
        "nextjs",
        "vue",
        "angular",
        "svelte",
        "node",
        "django",
        "fastapi",
        "sqlalchemy",
        "pytorch",
        "pandas",
        "amaranth",
        "tokio",
        "axum",
        "actix",
        "rocket",
        "tauri",
        "yew",
        "leptos",
        "spring",
        "android",
        "aspnet",
        "efcore",
        "rails",
        "laravel",
        "phoenix",
        "chisel",
        "spinalhdl",
        "makie",
    )
    for raw_key in stack_detect_keys:
      norm = normalize_framework_key(raw_key)
      self.assertIn(norm, FRAMEWORK_PARENT_LANGUAGES, raw_key)
      self.assertIn(norm, VALID_SCAR_FRAMEWORKS, raw_key)

    sample_guides = {
        "react": "skills/makeflow/references/frameworks/react.md",
        "nodejs": "skills/makeflow/references/frameworks/nodejs.md",
        "aspnetcore": "skills/makeflow/references/frameworks/aspnetcore.md",
    }
    with tempfile.TemporaryDirectory() as fake_root:
      extracted = extract_framework_keys(
          ["node", "react", "nodejs", "aspnet", "efcore", "unknownfw"],
          guide_map=sample_guides,
      )
      self.assertEqual(extracted, ("nodejs", "react", "aspnetcore"))
      resolved = resolve_framework_manuals(
          ["node", "react", "aspnet", "efcore"],
          plugin_root=fake_root,
          guide_map=sample_guides,
      )
      self.assertEqual(
          resolved,
          (
              os.path.join(
                  fake_root, "skills/makeflow/references/frameworks/nodejs.md"
              ),
              os.path.join(
                  fake_root, "skills/makeflow/references/frameworks/react.md"
              ),
              os.path.join(
                  fake_root,
                  "skills/makeflow/references/frameworks/aspnetcore.md",
              ),
          ),
      )
      spoke = resolve_scar_spoke_path(
          "SCAR-FW-REACT-ARCH-0001", plugin_root=fake_root
      )
      self.assertEqual(
          spoke,
          os.path.join(
              fake_root, "skills/makeflow/references/scars/architecture.md"
          ),
      )
      django_guides = {
          "django": "skills/makeflow/references/frameworks/django.md",
      }
      expected_django_abs = os.path.join(
          fake_root, "skills/makeflow/references/frameworks/django.md"
      )
      with mock.patch(
          "lib.reference_manuals.FRAMEWORK_GUIDE_BY_KEY", django_guides
      ):
        crumbs = resolve_target_breadcrumbs(
            "T15",
            plugin_root=fake_root,
            detected_languages=["python"],
            detected_frameworks=["django"],
        )
        self.assertEqual(crumbs.target, "T15")
        self.assertEqual(crumbs.framework_manuals, (expected_django_abs,))
        self.assertIn(expected_django_abs, crumbs.companion_manuals)
        self.assertEqual(
            crumbs.to_dict()["frameworkManuals"], [expected_django_abs]
        )

        gate_crumbs = resolve_gate_breadcrumbs(
            "archaeology-verified",
            plugin_root=fake_root,
            detected_languages=["python"],
            detected_frameworks=["django"],
        )
        self.assertEqual(gate_crumbs.framework_manuals, (expected_django_abs,))
        self.assertIn(expected_django_abs, gate_crumbs.companion_manuals)
        self.assertEqual(
            gate_crumbs.to_dict()["frameworkManuals"], [expected_django_abs]
        )

        t20_crumbs = resolve_target_breadcrumbs(
            "T20",
            plugin_root=fake_root,
            detected_languages=["python"],
            detected_frameworks=["django"],
        )
        self.assertEqual(t20_crumbs.framework_manuals, ())
        self.assertNotIn("frameworkManuals", t20_crumbs.to_dict())

  def test_stack_detector_exposes_additive_framework_manuals_field(self) -> None:
    """StackDetectionResult includes framework_manuals in dataclass, to_dict, and format_text."""
    from unittest import mock
    from lib.repo_tree import RepoTreeCollector
    from lib.stack_detect import StackDetector

    sample_guides = {
        "fastapi": "skills/makeflow/references/frameworks/fastapi.md",
        "nodejs": "skills/makeflow/references/frameworks/nodejs.md",
    }
    with tempfile.TemporaryDirectory() as tmp_dir:
      os.makedirs(os.path.join(tmp_dir, "api"), exist_ok=True)
      with open(
          os.path.join(tmp_dir, "api", "pyproject.toml"), "w", encoding="utf-8"
      ) as fh:
        fh.write('[project]\ndependencies = ["fastapi>=0.110"]\n')
      os.makedirs(os.path.join(tmp_dir, "web"), exist_ok=True)
      with open(
          os.path.join(tmp_dir, "web", "package.json"), "w", encoding="utf-8"
      ) as fh:
        fh.write('{"dependencies": {"express": "^4.19.0"}}\n')

      collector = RepoTreeCollector(
          tmp_dir,
          runner=lambda cmd, _cwd: subprocess.CompletedProcess(
              cmd,
              0,
              "api/pyproject.toml\0web/package.json\0",
              "",
          ),
      )
      with mock.patch(
          "lib.reference_manuals.FRAMEWORK_GUIDE_BY_KEY", sample_guides
      ):
        result = StackDetector(
            tmp_dir,
            collector=collector,
            plugin_root=tmp_dir,
            pack_discoverer=lambda **_: (),
        ).detect()

      expected_manuals = (
          os.path.join(
              tmp_dir, "skills/makeflow/references/frameworks/fastapi.md"
          ),
          os.path.join(
              tmp_dir, "skills/makeflow/references/frameworks/nodejs.md"
          ),
      )
      self.assertEqual(result.framework_manuals, expected_manuals)
      self.assertEqual(
          result.to_dict()["framework_manuals"], list(expected_manuals)
      )
      formatted = result.format_text()
      self.assertIn("Framework manuals:", formatted)
      self.assertIn("frameworks/fastapi.md", formatted)
      self.assertIn("frameworks/nodejs.md", formatted)

  def test_frameworks_directory_docs_index_and_target15_wiring_exist(self) -> None:
    """skills/makeflow/references/frameworks/, docs/frameworks.md, and manuals are wired."""
    fw_readme = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "references", "frameworks", "README.md"
    )
    docs_fw = os.path.join(_REPO_ROOT, "docs", "frameworks.md")
    docs_index = os.path.join(_REPO_ROOT, "docs", "index.md")
    readme_path = os.path.join(_REPO_ROOT, "README.md")
    ref_02 = os.path.join(
        _REPO_ROOT,
        "skills",
        "makeflow",
        "references",
        "02_archaeology_and_planning.md",
    )
    ref_11 = os.path.join(
        _REPO_ROOT,
        "skills",
        "makeflow",
        "references",
        "11_polyglot_monorepos.md",
    )

    self.assertTrue(os.path.isfile(fw_readme), f"Missing {fw_readme}")
    self.assertTrue(os.path.isfile(docs_fw), f"Missing {docs_fw}")

    with open(docs_fw, "r", encoding="utf-8") as fh:
      docs_fw_text = fh.read()
    self.assertIn("[Back to Documentation Index](index.md)", docs_fw_text)
    self.assertIn("SCAR-FW-", docs_fw_text)
    self.assertIn("workflow_query_scars", docs_fw_text)

    with open(docs_index, "r", encoding="utf-8") as fh:
      self.assertIn("(frameworks.md)", fh.read())
    with open(readme_path, "r", encoding="utf-8") as fh:
      self.assertIn("(docs/frameworks.md)", fh.read())

    for manual_path in (ref_02, ref_11):
      with open(manual_path, "r", encoding="utf-8") as fh:
        manual_text = fh.read()
      self.assertIn("skills/makeflow/references/frameworks/", manual_text)
      self.assertIn("framework_manuals", manual_text)
      self.assertIn("workflow_query_scars", manual_text)


class TestFrameworkContractHarnessHelpers(unittest.TestCase):
  """Verifies reusable Layer 2 framework contract helpers on positive and negative fixtures."""

  def _write_sample_guide(
      self,
      path: str,
      *,
      bullet_count: int = 4,
      extra_bullet: str = "",
      include_resources: bool = True,
  ) -> None:
    """Writes a synthetic framework guide Markdown file for contract testing."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = [
        "# Framework Guide: Next.js",
        "",
        "## 1. Detection Markers",
        "",
        "- `next.config.mjs`, `package.json` (`next`)",
        "",
        "## Idiomatic Design Defaults",
        "",
        "Apply these concise defaults when authoring Next.js applications.",
        "",
        "### Server and Client Components",
        "",
    ]
    for idx in range(bullet_count):
      lines.append(f"- Keep server component rule {idx + 1} free of browser globals.")
    if extra_bullet:
      lines.append(extra_bullet)
    if include_resources:
      lines.extend([
          "",
          "### Authoritative Lookup Resources",
          "",
          "- [Next.js Documentation](https://nextjs.org/docs) (MIT)",
      ])
    with open(path, "w", encoding="utf-8") as fh:
      fh.write("\n".join(lines) + "\n")

  def test_framework_guide_and_registry_contract_helpers_positive_and_negative(
      self,
  ) -> None:
    """assert_framework_guide_contract and assert_framework_registry_contract catch defects."""
    from tests.scar_contract_helpers import (
        FrameworkContractSpec,
        assert_framework_guide_contract,
        assert_framework_registry_contract,
    )

    spec = FrameworkContractSpec(
        framework_key="nextjs",
        guide_relpath="skills/makeflow/references/frameworks/nextjs.md",
        parent_languages=("javascript", "typescript"),
        expected_idiomatic_subheadings=("### Server and Client Components",),
        expected_lookup_urls=("https://nextjs.org/docs",),
        forbidden_tokens=("proprietary-manual.example",),
        aliases=("next", "next.js"),
        sibling_frameworks=("react",),
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      guide_path = os.path.join(tmp_dir, spec.guide_relpath)
      self._write_sample_guide(guide_path, bullet_count=80)
      assert_framework_guide_contract(self, guide_path, spec)

      # Exceeding 80 bullets must fail.
      over_cap = os.path.join(tmp_dir, "over_cap.md")
      self._write_sample_guide(over_cap, bullet_count=81)
      with self.assertRaises(AssertionError):
        assert_framework_guide_contract(self, over_cap, spec)

      # Forbidden semicolon in Idiomatic Design Defaults must fail.
      bad_punct = os.path.join(tmp_dir, "bad_punct.md")
      self._write_sample_guide(
          bad_punct,
          bullet_count=2,
          extra_bullet="- Keep server logic clean; avoid browser globals.",
      )
      with self.assertRaises(AssertionError):
        assert_framework_guide_contract(self, bad_punct, spec)

      # Missing Authoritative Lookup Resources must fail.
      no_res = os.path.join(tmp_dir, "no_res.md")
      self._write_sample_guide(no_res, bullet_count=2, include_resources=False)
      with self.assertRaises(AssertionError):
        assert_framework_guide_contract(self, no_res, spec)

      # Registry contract passes when guide_map includes nextjs.
      guide_map = {"nextjs": spec.guide_relpath}
      assert_framework_registry_contract(
          self, spec, plugin_root=tmp_dir, guide_map=guide_map
      )

      # Missing key in guide_map must fail.
      with self.assertRaises(AssertionError):
        assert_framework_registry_contract(
            self, spec, plugin_root=tmp_dir, guide_map={}
        )

  def test_framework_json_query_isolation_and_sync_survival_contract_helpers(
      self,
  ) -> None:
    """End-to-end reusable framework scar helpers verify schema, isolation, MCP, and sync."""
    from tests.scar_contract_helpers import (
        FrameworkContractSpec,
        ScarContractSpec,
        assert_framework_json_scars_contract,
        assert_framework_scar_query_isolation,
        assert_framework_scars_survive_sync,
    )

    fw_spec = FrameworkContractSpec(
        framework_key="nextjs",
        guide_relpath="skills/makeflow/references/frameworks/nextjs.md",
        parent_languages=("javascript", "typescript"),
        sibling_frameworks=("react", "three"),
    )
    scar_spec = ScarContractSpec(
        scar_id="SCAR-FW-NEXTJS-SSR-0001",
        category="SSR",
        category_slug="ssr",
        languages=("javascript", "typescript"),
        frameworks=("nextjs",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=("nextjs app router server component",),
        source="makeflow",
        expected_license="MIT",
        require_reference=True,
        exclude_categories=(),
        min_keywords=3,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      scars_dir = os.path.join(tmp_dir, "scars")
      db_path = os.path.join(tmp_dir, "scars_registry.db")
      rec = _make_fw_scar_record()
      write_makeflow_scar_json(scars_dir, rec)
      build_scars_db(scars_dir=scars_dir, db_path=db_path, upstream_dir=None)

      assert_framework_json_scars_contract(
          self,
          scars_dir,
          fw_spec,
          (scar_spec,),
          db_path=db_path,
      )
      assert_framework_scar_query_isolation(
          self,
          db_path,
          fw_spec,
          (scar_spec,),
      )
      assert_framework_scars_survive_sync(
          self,
          db_path,
          (scar_spec.scar_id,),
      )

      # Negative check: non-permissive SPDX license in JSON must fail.
      bad_dir = os.path.join(tmp_dir, "bad_scars")
      bad_rec = _make_fw_scar_record(license_id="GPL-3.0-only")
      write_makeflow_scar_json(bad_dir, bad_rec)
      with self.assertRaises(AssertionError):
        assert_framework_json_scars_contract(
            self, bad_dir, fw_spec, (scar_spec,)
        )


if __name__ == "__main__":
  unittest.main()

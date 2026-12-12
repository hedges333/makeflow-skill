#!/usr/bin/env python3
"""Hermetic unit tests for GH-317 lib/scars/ subpackage decomposition.

Verifies frozen ScarQueryFilter value objects, isolated ScarSessionLedger
instances without global leakage, pure text span helpers, anchored PLUGIN_ROOT
scar DB path resolution, relocated scar modules, and lib.scars.db facade
object-identity parity.
"""

from dataclasses import FrozenInstanceError
import os
import sqlite3
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


class TestScarsSubpackageStructure(unittest.TestCase):
  """Verifies lib/scars/ module layout, facade identity parity, and path depth."""

  def test_scars_db_facade_reexports_all_submodule_symbols_by_identity(self) -> None:
    """lib.scars.db re-exports every decomposed submodule symbol with exact identity."""
    from lib.scars import db, indexing, paths, query, schema, session, spans

    expected_identity = {
        "DEFAULT_REGISTRY_URL": schema.DEFAULT_REGISTRY_URL,
        "PERMISSIVE_SCAR_LICENSES": schema.PERMISSIVE_SCAR_LICENSES,
        "RAW_HASH_VERSION": schema.RAW_HASH_VERSION,
        "VALID_SCAR_LIFECYCLES": schema.VALID_SCAR_LIFECYCLES,
        "VALID_QUERY_LIFECYCLES": schema.VALID_QUERY_LIFECYCLES,
        "GraduationAssessment": schema.GraduationAssessment,
        "normalize_lifecycle": schema.normalize_lifecycle,
        "normalize_enforced_by": schema.normalize_enforced_by,
        "normalize_provenance_field": schema.normalize_provenance_field,
        "validate_lifecycle_enforcement": schema.validate_lifecycle_enforcement,
        "validate_provenance_fields": schema.validate_provenance_fields,
        "classify_upstream_lifecycle": schema.classify_upstream_lifecycle,
        "evaluate_graduation_crossover": schema.evaluate_graduation_crossover,
        "build_graduation_prompt": schema.build_graduation_prompt,
        "compute_raw_fields_hash": schema.compute_raw_fields_hash,
        "next_tier_scar_id": schema.next_tier_scar_id,
        "init_scars_db_schema": schema.init_scars_db_schema,
        "update_db_size_meta": schema.update_db_size_meta,
        "backfill_raw_hashes_if_needed": schema.backfill_raw_hashes_if_needed,
        "resolve_scars_db_path": paths.resolve_scars_db_path,
        "resolve_scars_db_paths": paths.resolve_scars_db_paths,
        "populate_scars_fts": indexing.populate_scars_fts,
        "enrich_scars_cursor": indexing.enrich_scars_cursor,
        "enrich_scars_database": indexing.enrich_scars_database,
        "upsert_scar": indexing.upsert_scar,
        "DEFAULT_SCAR_QUERY_LIMIT": query.DEFAULT_SCAR_QUERY_LIMIT,
        "ScarQueryFilter": query.ScarQueryFilter,
        "resolve_scar_query_limit": query.resolve_scar_query_limit,
        "count_scar_pipeline_status": query.count_scar_pipeline_status,
        "select_scars_needing_importer": query.select_scars_needing_importer,
        "select_scars_needing_probe_writer": query.select_scars_needing_probe_writer,
        "select_scars_needing_processing": query.select_scars_needing_processing,
        "select_scars_needing_reconciliation": query.select_scars_needing_reconciliation,
        "select_unvetted_complete_scars": query.select_unvetted_complete_scars,
        "select_scar_row_by_id": query.select_scar_row_by_id,
        "query_scars": query.query_scars,
        "ScarSessionLedger": session.ScarSessionLedger,
        "detect_active_ticket_id": session.detect_active_ticket_id,
        "load_session_scars": session.load_session_scars,
        "save_session_scars": session.save_session_scars,
        "format_loaded_scar_reminder": session.format_loaded_scar_reminder,
        "partition_session_scars": session.partition_session_scars,
        "extract_protected_spans": spans.extract_protected_spans,
        "verify_scar_transformation": spans.verify_scar_transformation,
    }
    for name, expected_obj in expected_identity.items():
      with self.subTest(symbol=name):
        self.assertIs(getattr(db, name), expected_obj)

  def test_relocated_sibling_scar_modules_are_importable_from_lib_scars(self) -> None:
    """All six relocated scar modules live cleanly under lib/scars/."""
    from lib.scars import candidate, maintenance, metadata, miner, ontology, sync

    self.assertTrue(callable(ontology.normalize_domain_category))
    self.assertTrue(callable(metadata.extract_scar_metadata))
    self.assertTrue(hasattr(candidate, "ScarCandidateValidator"))
    self.assertTrue(hasattr(maintenance, "MaintainScarsScript"))
    self.assertTrue(hasattr(miner, "ScarMinerScript"))
    self.assertTrue(hasattr(sync, "SyncSyntheticScarsScript"))

  def test_paths_anchors_bundled_db_to_repository_root(self) -> None:
    """resolve_scars_db_path defaults to <repo_root>/skills/makeflow/data/scars_registry.db."""
    from lib.scars.paths import resolve_scars_db_path

    resolved = resolve_scars_db_path()
    expected = os.path.realpath(
        os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db")
    )
    self.assertEqual(os.path.realpath(resolved), expected)


class TestScarsInjectableSeams(unittest.TestCase):
  """Verifies frozen ScarQueryFilter, isolated ScarSessionLedger, and pure spans."""

  def test_scar_query_filter_is_frozen_and_queries_in_memory_sqlite(self) -> None:
    """ScarQueryFilter rejects mutation and drives in-memory SQLite queries."""
    from lib.scars.indexing import enrich_scars_cursor, populate_scars_fts
    from lib.scars.query import ScarQueryFilter, _query_scars_connection
    from lib.scars.schema import init_scars_db_schema

    qfilter = ScarQueryFilter(query="sqlite", language="python", limit=5)
    with self.assertRaises(FrozenInstanceError):
      qfilter.limit = 10  # type: ignore[misc]

    conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(conn)
      cur = conn.cursor()
      cur.execute(
          "INSERT INTO scars (id, title, category, category_slug, visibility, "
          "workflow_phases, ss_targets, mf_targets, applies_when, graduation_status, "
          "raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash, "
          "wound, trap, circuit_breaker, reflex, socratic_probe, source, "
          "keywords, languages, frameworks, diagnostic_codes, active, vetted, override) "
          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
          (
              "SCAR-LOCAL-TEST-0001",
              "Use SQLite in-memory database for unit tests",
              "TEST",
              "test",
              "local",
              '["Target 30: tdd"]',
              "[]",
              "[30]",
              "Python SQLite testing",
              "local",
              "Live DB mutation",
              "Pointing to prod",
              "",
              "Use :memory: SQLite.",
              "hash1",
              "Tests corrupt live SQLite files.",
              "Tests hardcode production paths.",
              "",
              "Connect unit tests to in-memory SQLite.",
              "Does every unit test isolate SQLite state?",
              "local",
              '["sqlite", "in-memory"]',
              '["python"]',
              '["sqlite"]',
              "[]",
          ),
      )
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      conn.commit()

      rows = _query_scars_connection(conn, query_filter=qfilter)
      self.assertEqual(len(rows), 1)
      self.assertEqual(rows[0]["id"], "SCAR-LOCAL-TEST-0001")

      with self.assertRaises(ValueError):
        _query_scars_connection(
            conn, query_filter=qfilter, language="python"
        )
    finally:
      conn.close()

    with tempfile.TemporaryDirectory() as tmpdir:
      db_file = os.path.join(tmpdir, "scars.db")
      file_conn = sqlite3.connect(db_file)
      try:
        init_scars_db_schema(file_conn)
        cur = file_conn.cursor()
        cur.execute(
            "INSERT INTO scars (id, title, category, category_slug, visibility, "
            "workflow_phases, ss_targets, mf_targets, applies_when, graduation_status, "
            "raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash, "
            "wound, trap, circuit_breaker, reflex, socratic_probe, source, "
            "keywords, languages, frameworks, diagnostic_codes, active, vetted, override) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
            (
                "SCAR-LOCAL-TEST-0002",
                "Use ScarQueryFilter directly",
                "TEST",
                "test",
                "local",
                '["Target 30: tdd"]',
                "[]",
                "[30]",
                "Python SQLite testing",
                "local",
                "Manual filter unpacking",
                "Unpacking fields manually",
                "",
                "Pass query_filter directly to query_scars.",
                "hash2",
                "File db query via ScarQueryFilter.",
                "Unpacking filter fields manually.",
                "",
                "Pass query_filter directly to query_scars.",
                "Does query_scars accept ScarQueryFilter directly?",
                "local",
                '["sqlite", "filter"]',
                '["python"]',
                '["sqlite"]',
                "[]",
            ),
        )
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        file_conn.commit()
      finally:
        file_conn.close()

      from lib.scars.query import query_scars

      file_rows = query_scars(
          db_file,
          query_filter=ScarQueryFilter(
              query="sqlite", language="python", limit=5
          ),
      )
      self.assertEqual(len(file_rows), 1)
      self.assertEqual(file_rows[0]["id"], "SCAR-LOCAL-TEST-0002")

      with self.assertRaises(ValueError):
        query_scars(
            db_file,
            query="sqlite",
            query_filter=ScarQueryFilter(query="sqlite", language="python"),
        )

  def test_query_scars_default_limit_25_config_override_and_explicit_limit(
      self,
  ) -> None:
    """GH-417: Verifies default limit 25, config override, explicit limit, and session default."""
    from lib.scars.indexing import enrich_scars_cursor, populate_scars_fts
    from lib.scars.query import (
        DEFAULT_SCAR_QUERY_LIMIT,
        ScarQueryFilter,
        query_scars,
        resolve_scar_query_limit,
    )
    from lib.scars.schema import init_scars_db_schema
    from lib.scars.session import partition_session_scars

    self.assertEqual(DEFAULT_SCAR_QUERY_LIMIT, 25)
    self.assertEqual(ScarQueryFilter().limit, 25)
    self.assertEqual(resolve_scar_query_limit(None), 25)
    self.assertEqual(resolve_scar_query_limit({}), 25)
    self.assertEqual(resolve_scar_query_limit({"scars": {"queryLimit": 9}}), 9)
    self.assertEqual(
        resolve_scar_query_limit({"scars": {"queryLimit": " 14 "}}), 14
    )
    for bad in (0, -3, True, False, None, "", "bad", ["5"]):
      with self.subTest(bad_config_limit=bad):
        self.assertEqual(
            resolve_scar_query_limit({"scars": {"queryLimit": bad}}), 25
        )

    with tempfile.TemporaryDirectory() as tmpdir:
      db_file = os.path.join(tmpdir, "thirty_scars.db")
      conn = sqlite3.connect(db_file)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        for idx in range(1, 31):
          cur.execute(
              "INSERT INTO scars (id, title, category, category_slug, visibility, "
              "workflow_phases, ss_targets, mf_targets, applies_when, graduation_status, "
              "raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash, "
              "wound, trap, circuit_breaker, reflex, socratic_probe, source, "
              "keywords, languages, frameworks, diagnostic_codes, active, vetted, override) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
              (
                  f"SCAR-LOCAL-TEST-{idx:04d}",
                  f"Limit verification scar {idx}",
                  "TEST",
                  "test",
                  "local",
                  '["Target 30: tdd"]',
                  "[]",
                  "[30]",
                  "Python testing",
                  "local",
                  f"Raw wound {idx}",
                  f"Raw trap {idx}",
                  "",
                  f"Raw reflex {idx}",
                  f"hash-{idx}",
                  f"Wound {idx}.",
                  f"Trap {idx}.",
                  "",
                  f"Reflex {idx}.",
                  f"Did probe {idx} pass?",
                  "local",
                  '["limitprobe", "python"]',
                  '["python"]',
                  "[]",
                  "[]",
              ),
          )
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      # Default limit is 25 when omitted
      default_rows = query_scars(db_file, language="python")
      self.assertEqual(len(default_rows), 25)

      # ScarQueryFilter default limit is 25
      filter_rows = query_scars(
          db_file, query_filter=ScarQueryFilter(language="python")
      )
      self.assertEqual(len(filter_rows), 25)

      # Config override applies when limit is omitted
      cfg_rows = query_scars(
          db_file,
          language="python",
          config={"scars": {"queryLimit": 7}},
      )
      self.assertEqual(len(cfg_rows), 7)

      # Explicit per-call limit overrides configured limit
      explicit_rows = query_scars(
          db_file,
          language="python",
          limit=4,
          config={"scars": {"queryLimit": 7}},
      )
      self.assertEqual(len(explicit_rows), 4)

      # Mixing query_filter with limit or config raises ValueError
      with self.assertRaises(ValueError):
        query_scars(
            db_file,
            limit=25,
            query_filter=ScarQueryFilter(language="python"),
        )
      with self.assertRaises(ValueError):
        query_scars(
            db_file,
            config={"scars": {"queryLimit": 7}},
            query_filter=ScarQueryFilter(language="python"),
        )

      # partition_session_scars defaults to 25 when limit is omitted
      thirty_rows = query_scars(db_file, language="python", limit=30)
      self.assertEqual(len(thirty_rows), 30)
      selected, already, updated = partition_session_scars(thirty_rows, set())
      self.assertEqual(len(selected), 25)
      self.assertEqual(already, [])
      self.assertEqual(len(updated), 25)

  def test_scar_session_ledger_isolates_instances_without_global_leakage(self) -> None:
    """Two ScarSessionLedger instances maintain completely independent memory stores."""
    from lib.scars.session import ScarSessionLedger

    ledger_a = ScarSessionLedger()
    ledger_b = ScarSessionLedger()

    ledger_a.save(["SCAR-ARCH-05", "SCAR-TEST-12"], session_key="ws:alpha")
    self.assertEqual(
        ledger_a.load(session_key="ws:alpha"),
        {"SCAR-ARCH-05", "SCAR-TEST-12"},
    )
    self.assertEqual(ledger_b.load(session_key="ws:alpha"), set())

    with tempfile.TemporaryDirectory() as tmpdir:
      ledger_a.save(["SCAR-DOC-16"], state_dir=tmpdir)
      self.assertEqual(ledger_b.load(state_dir=tmpdir), {"SCAR-DOC-16"})

  def test_query_and_session_reminder_omit_ss_id_fields(self) -> None:
    """Runtime queries (FTS5 and LIKE fallback) and reminders omit ssId/ss_id (GH-418)."""
    from lib.scars.indexing import enrich_scars_cursor, populate_scars_fts
    from lib.scars.query import ScarQueryFilter, _query_scars_connection
    from lib.scars.schema import init_scars_db_schema
    from lib.scars.session import format_loaded_scar_reminder

    reminder = format_loaded_scar_reminder({
        "id": "SCAR-ARCH-0005",
        "ssId": "SCAR-ARCH-05",
        "ss_id": "SCAR-ARCH-05",
        "title": "BaseScript Template",
        "category": "ARCH",
        "categorySlug": "arch",
        "socraticProbe": "Did you subclass BaseScript?",
    })
    self.assertEqual(reminder["id"], "SCAR-ARCH-0005")
    self.assertNotIn("ssId", reminder)
    self.assertNotIn("ss_id", reminder)

    conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(conn)
      cur = conn.cursor()
      cur.execute(
          "INSERT INTO scars (id, ss_id, title, category, category_slug, visibility, "
          "workflow_phases, ss_targets, mf_targets, applies_when, graduation_status, "
          "raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash, "
          "wound, trap, circuit_breaker, reflex, socratic_probe, source, "
          "keywords, languages, frameworks, diagnostic_codes, active, vetted, override) "
          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
          (
              "SCAR-TEST-0042",
              "SCAR-UPSTREAM-ONLY-42",
              "Isolated Seam Guard",
              "TEST",
              "test",
              "public",
              '["Target 30: tdd"]',
              "[]",
              "[30]",
              "Testing seams",
              "graduated",
              "Wound.",
              "Trap.",
              "",
              "Reflex.",
              "hash42",
              "Wound.",
              "Trap.",
              "",
              "Reflex.",
              "Did you isolate the seam?",
              "upstream",
              '["isolated seam"]',
              '["python"]',
              "[]",
              "[]",
          ),
      )
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      conn.commit()

      # FTS5 query by canonical id returns row without ssId or ss_id
      by_id = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="SCAR-TEST-0042", limit=5)
      )
      self.assertEqual([r["id"] for r in by_id], ["SCAR-TEST-0042"])
      self.assertNotIn("ssId", by_id[0])
      self.assertNotIn("ss_id", by_id[0])

      # FTS5 query by ss_id returns zero rows
      by_ssid_fts = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(query="SCAR-UPSTREAM-ONLY-42", limit=5),
      )
      self.assertEqual(by_ssid_fts, [])

      # LIKE fallback (without scars_fts) also returns zero rows for ss_id
      conn.execute("DROP TABLE scars_fts")
      conn.commit()
      by_ssid_like = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(query="SCAR-UPSTREAM-ONLY-42", limit=5),
      )
      self.assertEqual(by_ssid_like, [])
      by_id_like = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="SCAR-TEST-0042", limit=5)
      )
      self.assertEqual([r["id"] for r in by_id_like], ["SCAR-TEST-0042"])
      self.assertNotIn("ssId", by_id_like[0])
      self.assertNotIn("ss_id", by_id_like[0])
    finally:
      conn.close()

  def test_pure_spans_module_extracts_and_verifies_without_sqlite(self) -> None:
    """lib.scars.spans extracts fenced code/math spans and verifies transformation purely."""
    from lib.scars.spans import extract_protected_spans, verify_scar_transformation

    raw = "Keep $x + y$ and ```python\nx = 1\n``` unchanged."
    spans = extract_protected_spans(raw)
    self.assertEqual(spans["fenced_code"], ["```python\nx = 1\n```"])
    self.assertEqual(spans["inline_math"], ["$x + y$"])
    self.assertEqual(spans["display_math"], [])

    raw_row = {
        "raw_wound": "Fails when $x + y$ breaks.",
        "raw_trap": "Assuming ```py\nx = 1\n``` is safe.",
        "raw_circuit_breaker": "",
        "raw_reflex": "Validate inputs.",
    }
    good_row = {
        "wound": "Code fails when $x + y$ breaks.",
        "trap": "Developers assume ```py\nx = 1\n``` is safe.",
        "circuit_breaker": "",
        "reflex": "Validate inputs before running.",
        "socratic_probe": "Did you validate inputs?",
    }
    self.assertEqual(verify_scar_transformation(raw_row, good_row), [])

    bad_row = {
        "wound": "Missing math; bad semicolon.",
        "trap": "Missing fence.",
        "circuit_breaker": "",
        "reflex": "Validate inputs.",
        "socratic_probe": "Not a question",
    }
    errors = verify_scar_transformation(raw_row, bad_row)
    self.assertTrue(any("inline_math" in err for err in errors), errors)
    self.assertTrue(any("fenced_code" in err for err in errors), errors)
    self.assertTrue(any("semicolon" in err for err in errors), errors)
    self.assertTrue(any("end with '?'" in err for err in errors), errors)


if __name__ == "__main__":
  unittest.main()

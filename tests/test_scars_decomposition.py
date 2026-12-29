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
        "LIFECYCLE_ACTIVE": schema.LIFECYCLE_ACTIVE,
        "LIFECYCLE_HYBRID": schema.LIFECYCLE_HYBRID,
        "LIFECYCLE_AUTOMATED": schema.LIFECYCLE_AUTOMATED,
        "LIFECYCLE_DORMANT": schema.LIFECYCLE_DORMANT,
        "ENFORCED_SCAR_LIFECYCLES": schema.ENFORCED_SCAR_LIFECYCLES,
        "LEGACY_LIFECYCLE_ALIASES": schema.LEGACY_LIFECYCLE_ALIASES,
        "VALID_SCAR_LIFECYCLES": schema.VALID_SCAR_LIFECYCLES,
        "VALID_QUERY_LIFECYCLES": schema.VALID_QUERY_LIFECYCLES,
        "AUTOMATION_CROSSOVER_FORMULA": schema.AUTOMATION_CROSSOVER_FORMULA,
        "AUTOMATION_CROSSOVER_QUESTION": schema.AUTOMATION_CROSSOVER_QUESTION,
        "AutomationAssessment": schema.AutomationAssessment,
        "normalize_lifecycle": schema.normalize_lifecycle,
        "normalize_enforced_by": schema.normalize_enforced_by,
        "normalize_provenance_field": schema.normalize_provenance_field,
        "validate_lifecycle_enforcement": schema.validate_lifecycle_enforcement,
        "validate_provenance_fields": schema.validate_provenance_fields,
        "classify_upstream_lifecycle": schema.classify_upstream_lifecycle,
        "evaluate_automation_crossover": schema.evaluate_automation_crossover,
        "build_automation_prompt": schema.build_automation_prompt,
        "compute_raw_fields_hash": schema.compute_raw_fields_hash,
        "next_tier_scar_id": schema.next_tier_scar_id,
        "init_scars_db_schema": schema.init_scars_db_schema,
        "update_db_size_meta": schema.update_db_size_meta,
        "backfill_raw_hashes_if_needed": schema.backfill_raw_hashes_if_needed,
        "normalize_version_scope_field": schema.normalize_version_scope_field,
        "validate_version_scope_fields": schema.validate_version_scope_fields,
        "_VERSION_SCOPE_COLUMN_DEFS": schema._VERSION_SCOPE_COLUMN_DEFS,
        "resolve_scars_db_path": paths.resolve_scars_db_path,
        "resolve_scars_db_paths": paths.resolve_scars_db_paths,
        "populate_scars_fts": indexing.populate_scars_fts,
        "enrich_scars_cursor": indexing.enrich_scars_cursor,
        "enrich_scars_database": indexing.enrich_scars_database,
        "upsert_scar": indexing.upsert_scar,
        "set_scar_lifecycle_in_db": indexing.set_scar_lifecycle_in_db,
        "automate_scar_in_db": indexing.automate_scar_in_db,
        "DEFAULT_SCAR_QUERY_LIMIT": query.DEFAULT_SCAR_QUERY_LIMIT,
        "DEFAULT_SCAR_INCLUDE_DORMANT": query.DEFAULT_SCAR_INCLUDE_DORMANT,
        "DEFAULT_FTS_BM25_COLUMN_WEIGHTS": query.DEFAULT_FTS_BM25_COLUMN_WEIGHTS,
        "DEFAULT_FTS_BM25_FALLBACK_WEIGHT": query.DEFAULT_FTS_BM25_FALLBACK_WEIGHT,
        "FTS_HIGH_SIGNAL_COLUMNS": query.FTS_HIGH_SIGNAL_COLUMNS,
        "build_fts_bm25_sql": query.build_fts_bm25_sql,
        "ScarQueryFilter": query.ScarQueryFilter,
        "resolve_scar_query_limit": query.resolve_scar_query_limit,
        "resolve_scar_include_dormant": query.resolve_scar_include_dormant,
        "count_scar_pipeline_status": query.count_scar_pipeline_status,
        "select_scars_needing_importer": query.select_scars_needing_importer,
        "select_scars_needing_probe_writer": query.select_scars_needing_probe_writer,
        "select_scars_needing_processing": query.select_scars_needing_processing,
        "select_scars_needing_reconciliation": query.select_scars_needing_reconciliation,
        "select_unvetted_complete_scars": query.select_unvetted_complete_scars,
        "select_scar_row_by_id": query.select_scar_row_by_id,
        "query_scars": query.query_scars,
        "format_mcp_scar": query.format_mcp_scar,
        "ScarSessionLedger": session.ScarSessionLedger,
        "detect_active_ticket_id": session.detect_active_ticket_id,
        "load_session_scars": session.load_session_scars,
        "save_session_scars": session.save_session_scars,
        "format_loaded_scar_reminder": session.format_loaded_scar_reminder,
        "format_mcp_scar_reminder": session.format_mcp_scar_reminder,
        "partition_session_scars": session.partition_session_scars,
        "extract_protected_spans": spans.extract_protected_spans,
        "verify_scar_transformation": spans.verify_scar_transformation,
    }
    for name, expected_obj in expected_identity.items():
      with self.subTest(symbol=name):
        self.assertIs(getattr(db, name), expected_obj)

    removed_legacy_symbols = (
        "GRADUATION_CROSSOVER_FORMULA",
        "GRADUATION_CROSSOVER_QUESTION",
        "GraduationAssessment",
        "evaluate_graduation_crossover",
        "build_graduation_prompt",
        "graduate_scar_in_db",
    )
    for legacy_name in removed_legacy_symbols:
      with self.subTest(removed_symbol=legacy_name):
        self.assertFalse(hasattr(db, legacy_name))
        self.assertFalse(hasattr(schema, legacy_name))
        self.assertFalse(hasattr(indexing, legacy_name))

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

  def test_query_scars_unlimited_default_config_override_and_explicit_limit(
      self,
  ) -> None:
    """GH-417 / GH-522: Verifies unlimited default limit, config/per-call caps, multi-tier unlimited, and session partitioning."""
    from lib.scars.indexing import enrich_scars_cursor, populate_scars_fts
    from lib.scars.query import (
        DEFAULT_SCAR_QUERY_LIMIT,
        ScarQueryFilter,
        query_scars,
        resolve_scar_query_limit,
    )
    from lib.scars.schema import init_scars_db_schema
    from lib.scars.session import partition_session_scars

    self.assertIsNone(DEFAULT_SCAR_QUERY_LIMIT)
    self.assertIsNone(ScarQueryFilter().limit)
    self.assertIsNone(resolve_scar_query_limit(None))
    self.assertIsNone(resolve_scar_query_limit({}))
    self.assertEqual(resolve_scar_query_limit({"scars": {"queryLimit": 9}}), 9)
    self.assertEqual(
        resolve_scar_query_limit({"scars": {"queryLimit": " 14 "}}), 14
    )
    for unlimited in (None, 0, "0", " 0 ", "none", "null", "unlimited"):
      with self.subTest(unlimited_config_limit=unlimited):
        self.assertIsNone(
            resolve_scar_query_limit({"scars": {"queryLimit": unlimited}})
        )
    for bad in (-3, True, False, "", "bad", ["5"]):
      with self.subTest(bad_config_limit=bad):
        self.assertIsNone(
            resolve_scar_query_limit({"scars": {"queryLimit": bad}})
        )

    def _seed_db(db_path: str, id_range: range, prefix: str = "SCAR-LOCAL-TEST") -> None:
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        for idx in id_range:
          cur.execute(
              "INSERT INTO scars (id, title, category, category_slug, visibility, "
              "workflow_phases, ss_targets, mf_targets, applies_when, graduation_status, "
              "raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash, "
              "wound, trap, circuit_breaker, reflex, socratic_probe, source, "
              "keywords, languages, frameworks, diagnostic_codes, active, vetted, override) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
              (
                  f"{prefix}-{idx:04d}",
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
                  f"hash-{prefix}-{idx}",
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

    with tempfile.TemporaryDirectory() as tmpdir:
      db_file = os.path.join(tmpdir, "thirty_scars.db")
      _seed_db(db_file, range(1, 31))

      # Default omitted limit returns all 30 scars for both FTS5 search and filter queries
      default_fts_rows = query_scars(
          db_file, query="limitprobe", language="python"
      )
      self.assertEqual(len(default_fts_rows), 30)
      default_filter_rows = query_scars(db_file, language="python")
      self.assertEqual(len(default_filter_rows), 30)

      # ScarQueryFilter default limit=None and explicit limit=0 return all 30 scars
      filter_rows = query_scars(
          db_file,
          query_filter=ScarQueryFilter(query="limitprobe", language="python"),
      )
      self.assertEqual(len(filter_rows), 30)
      filter_zero_rows = query_scars(
          db_file,
          query_filter=ScarQueryFilter(
              query="limitprobe", language="python", limit=0
          ),
      )
      self.assertEqual(len(filter_zero_rows), 30)

      # Configured positive cap applies when limit is omitted
      cfg_rows = query_scars(
          db_file,
          query="limitprobe",
          language="python",
          config={"scars": {"queryLimit": 7}},
      )
      self.assertEqual(len(cfg_rows), 7)

      # Configured unlimited (0 or None) returns all 30 scars
      for unlim_cfg in (0, None):
        with self.subTest(unlim_cfg=unlim_cfg):
          unlim_rows = query_scars(
              db_file,
              query="limitprobe",
              language="python",
              config={"scars": {"queryLimit": unlim_cfg}},
          )
          self.assertEqual(len(unlim_rows), 30)

      # Explicit per-call positive limit overrides configured limit
      explicit_rows = query_scars(
          db_file,
          query="limitprobe",
          language="python",
          limit=4,
          config={"scars": {"queryLimit": 7}},
      )
      self.assertEqual(len(explicit_rows), 4)

      # Explicit per-call limit=0 overrides configured positive limit to unlimited
      explicit_unlim_rows = query_scars(
          db_file,
          query="limitprobe",
          language="python",
          limit=0,
          config={"scars": {"queryLimit": 7}},
      )
      self.assertEqual(len(explicit_unlim_rows), 30)

      # Multi-tier unlimited query collects all non-shadowed scars across tiers
      tier1_file = os.path.join(tmpdir, "tier1_scars.db")
      _seed_db(tier1_file, range(1, 3), prefix="SCAR-LOCAL-TEST")
      conn = sqlite3.connect(tier1_file)
      try:
        cur = conn.cursor()
        for idx in range(1, 9):
          cur.execute(
              "INSERT INTO scars (id, title, category, category_slug, visibility, "
              "workflow_phases, ss_targets, mf_targets, applies_when, graduation_status, "
              "raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash, "
              "wound, trap, circuit_breaker, reflex, socratic_probe, source, "
              "keywords, languages, frameworks, diagnostic_codes, active, vetted, override) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
              (
                  f"SCAR-LOCAL-TIER1-{idx:04d}",
                  f"Tier1 scar {idx}",
                  "TEST",
                  "test",
                  "local",
                  '["Target 30: tdd"]',
                  "[]",
                  "[30]",
                  "Python testing",
                  "local",
                  f"Raw wound t1 {idx}",
                  f"Raw trap t1 {idx}",
                  "",
                  f"Raw reflex t1 {idx}",
                  f"hash-t1-{idx}",
                  f"Wound t1 {idx}.",
                  f"Trap t1 {idx}.",
                  "",
                  f"Reflex t1 {idx}.",
                  f"Did tier1 probe {idx} pass?",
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

      stacked_rows = query_scars(
          [tier1_file, db_file], query="limitprobe", language="python"
      )
      self.assertEqual(len(stacked_rows), 38)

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

      # partition_session_scars defaults to unlimited (None) and accepts limit=0
      for unlim_session in (None, 0):
        with self.subTest(unlim_session=unlim_session):
          selected, already, updated = partition_session_scars(
              default_fts_rows, set(), limit=unlim_session
          )
          self.assertEqual(len(selected), 30)
          self.assertEqual(already, [])
          self.assertEqual(len(updated), 30)

      selected_default, already_default, updated_default = partition_session_scars(
          default_fts_rows, set()
      )
      self.assertEqual(len(selected_default), 30)
      self.assertEqual(already_default, [])
      self.assertEqual(len(updated_default), 30)

      # Unlimited reminders and refresh_loaded preserve all 30 matches
      all_ids = {r["id"] for r in default_fts_rows}
      rem_sel, rem_list, rem_upd = partition_session_scars(
          default_fts_rows, all_ids, limit=None
      )
      self.assertEqual(len(rem_sel), 30)
      self.assertEqual(len(rem_list), 30)
      self.assertEqual(rem_upd, all_ids)

      ref_sel, ref_already, ref_upd = partition_session_scars(
          default_fts_rows, all_ids, limit=None, refresh_loaded=True
      )
      self.assertEqual(len(ref_sel), 30)
      self.assertEqual(ref_already, [])
      self.assertEqual(ref_upd, all_ids)

      # Explicit positive limit still caps partition_session_scars
      capped_sel, capped_already, capped_upd = partition_session_scars(
          default_fts_rows, set(), limit=5
      )
      self.assertEqual(len(capped_sel), 5)
      self.assertEqual(capped_already, [])
      self.assertEqual(len(capped_upd), 5)

  def test_resolve_scar_include_dormant_and_query_scars_config_defaults(
      self,
  ) -> None:
    """GH-527: Verifies default includeDormant True, config override False, per-call overrides, and graduated exclusion."""
    from lib.scars.db import (
        DEFAULT_SCAR_INCLUDE_DORMANT,
        ScarQueryFilter,
        init_scars_db_schema,
        populate_scars_fts,
        query_scars,
        resolve_scar_include_dormant,
        enrich_scars_cursor,
    )

    self.assertIs(DEFAULT_SCAR_INCLUDE_DORMANT, True)
    self.assertIs(ScarQueryFilter().include_dormant, True)
    self.assertIs(resolve_scar_include_dormant(None), True)
    self.assertIs(resolve_scar_include_dormant({}), True)
    self.assertIs(
        resolve_scar_include_dormant({"scars": {"includeDormant": False}}),
        False,
    )
    self.assertIs(
        resolve_scar_include_dormant({"scars": {"includeDormant": True}}),
        True,
    )
    for bad in (0, 1, None, "", "false", "true", ["false"]):
      with self.subTest(bad_config_include_dormant=bad):
        self.assertIs(
            resolve_scar_include_dormant({"scars": {"includeDormant": bad}}),
            True,
        )

    with tempfile.TemporaryDirectory() as tmpdir:
      db_file = os.path.join(tmpdir, "dormant_config.db")
      conn = sqlite3.connect(db_file)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        rows_spec = (
            ("SCAR-LOCAL-TEST-0501", "Active Scar", "active", None, ""),
            (
                "SCAR-LOCAL-TEST-0502",
                "Dormant Scar",
                "dormant",
                None,
                "Dormant (Model-Superseded)",
            ),
            (
                "SCAR-LOCAL-TEST-0503",
                "Automated Scar",
                "automated",
                "lib/guards/ast_scrub.py",
                "Graduated (Enforced)",
            ),
            (
                "SCAR-LOCAL-TEST-0504",
                "Hybrid Scar",
                "hybrid",
                "lib/guards/output_limit_guard.py",
                "graduated",
            ),
        )
        for scar_id, title, lifecycle, enforced_by, grad_status in rows_spec:
          cur.execute(
              "INSERT INTO scars (id, title, category, category_slug, visibility, "
              "workflow_phases, ss_targets, mf_targets, applies_when, graduation_status, "
              "raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash, "
              "wound, trap, circuit_breaker, reflex, socratic_probe, source, "
              "keywords, languages, frameworks, diagnostic_codes, active, vetted, "
              "override, lifecycle, enforced_by) "
              "VALUES (?, ?, 'TEST', 'test', 'local', '[\"Target 30: tdd\"]', '[]', '[30]', "
              "'Python testing', ?, 'Raw wound.', 'Raw trap.', '', 'Raw reflex.', ?, "
              "'Wound.', 'Trap.', '', 'Reflex.', 'Did probe pass?', 'local', "
              "'[\"dormantprobe\", \"python\"]', '[\"python\"]', '[]', '[]', 1, 1, 0, ?, ?)",
              (scar_id, title, grad_status, f"hash-{scar_id}", lifecycle, enforced_by),
          )
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      # Default omits include_dormant -> includes active + hybrid + dormant, excludes automated
      default_rows = query_scars(db_file, language="python")
      self.assertEqual(
          sorted(r["id"] for r in default_rows),
          ["SCAR-LOCAL-TEST-0501", "SCAR-LOCAL-TEST-0502", "SCAR-LOCAL-TEST-0504"],
      )

      # ScarQueryFilter default also includes hybrid + dormant while excluding automated
      filter_rows = query_scars(
          db_file, query_filter=ScarQueryFilter(language="python")
      )
      self.assertEqual(
          sorted(r["id"] for r in filter_rows),
          ["SCAR-LOCAL-TEST-0501", "SCAR-LOCAL-TEST-0502", "SCAR-LOCAL-TEST-0504"],
      )

      # Config override to False excludes dormant rows while keeping active + hybrid
      cfg_false = query_scars(
          db_file,
          language="python",
          config={"scars": {"includeDormant": False}},
      )
      self.assertEqual(
          sorted(r["id"] for r in cfg_false),
          ["SCAR-LOCAL-TEST-0501", "SCAR-LOCAL-TEST-0504"],
      )

      # Explicit include_dormant=False overrides default True and config True
      explicit_false = query_scars(
          db_file,
          language="python",
          include_dormant=False,
          config={"scars": {"includeDormant": True}},
      )
      self.assertEqual(
          sorted(r["id"] for r in explicit_false),
          ["SCAR-LOCAL-TEST-0501", "SCAR-LOCAL-TEST-0504"],
      )

      # Explicit include_dormant=True overrides config False
      explicit_true = query_scars(
          db_file,
          language="python",
          include_dormant=True,
          config={"scars": {"includeDormant": False}},
      )
      self.assertEqual(
          sorted(r["id"] for r in explicit_true),
          ["SCAR-LOCAL-TEST-0501", "SCAR-LOCAL-TEST-0502", "SCAR-LOCAL-TEST-0504"],
      )

      # Explicit lifecycle="active" takes precedence over include_dormant=True
      lifecycle_active = query_scars(
          db_file,
          language="python",
          include_dormant=True,
          lifecycle="active",
      )
      self.assertEqual(
          [r["id"] for r in lifecycle_active], ["SCAR-LOCAL-TEST-0501"]
      )

      # Mixing query_filter with explicit include_dormant raises ValueError
      for flag in (False, True):
        with self.subTest(mixed_include_dormant=flag):
          with self.assertRaises(ValueError):
            query_scars(
                db_file,
                include_dormant=flag,
                query_filter=ScarQueryFilter(language="python"),
            )

  def test_scar_session_ledger_isolates_instances_without_global_leakage(self) -> None:
    """Two ScarSessionLedger instances maintain completely independent memory stores."""
    from lib.scars.session import ScarSessionLedger

    ledger_a = ScarSessionLedger()
    ledger_b = ScarSessionLedger()

    ledger_a.save(["SCAR-ARCH-0005", "SCAR-TEST-0012"], session_key="ws:alpha")
    self.assertEqual(
        ledger_a.load(session_key="ws:alpha"),
        {"SCAR-ARCH-0005", "SCAR-TEST-0012"},
    )
    self.assertEqual(ledger_b.load(session_key="ws:alpha"), set())

    with tempfile.TemporaryDirectory() as tmpdir:
      ledger_a.save(["SCAR-DOC-0016"], state_dir=tmpdir)
      self.assertEqual(ledger_b.load(state_dir=tmpdir), {"SCAR-DOC-0016"})

  def test_query_and_session_reminder_omit_ss_id_fields(self) -> None:
    """Runtime queries (FTS5 and LIKE fallback) and reminders omit ssId/ss_id (GH-418)."""
    from lib.scars.indexing import enrich_scars_cursor, populate_scars_fts
    from lib.scars.query import ScarQueryFilter, _query_scars_connection
    from lib.scars.schema import init_scars_db_schema
    from lib.scars.session import format_loaded_scar_reminder

    reminder = format_loaded_scar_reminder({
        "id": "SCAR-ARCH-0005",
        "ssId": "SCAR-ARCH-0005",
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

  def test_format_mcp_scar_and_reminder_slim_and_metadata_modes(self) -> None:
    """format_mcp_scar and format_mcp_scar_reminder emit slim defaults and clean snake_case metadata (GH-500)."""
    import copy
    from lib.scars.db import (
        format_loaded_scar_reminder,
        format_mcp_scar,
        format_mcp_scar_reminder,
    )

    full_scar = {
        "id": "SCAR-LANG-PYTHON-TEST-0001",
        "title": "Patch Lookup Site Not Definition Site",
        "category": "TEST",
        "categorySlug": "test",
        "visibility": "public",
        "workflowPhases": ["Target 30: tdd"],
        "workflow_phases": ["Target 30: tdd"],
        "ssTargets": ["Target 3"],
        "ss_targets": ["Target 3"],
        "mfTargets": [30],
        "mf_targets": [30],
        "appliesWhen": "Patching symbols in Python tests",
        "graduationStatus": "graduated",
        "lifecycle": "active",
        "enforcedBy": None,
        "enforced_by": None,
        "license": "PSF-2.0",
        "referenceSource": "Python Docs",
        "reference_source": "Python Docs",
        "referenceUrl": "https://docs.python.org/3/library/unittest.mock.html",
        "reference_url": "https://docs.python.org/3/library/unittest.mock.html",
        "wound": "Mocking the definition module leaves imported references untouched.",
        "trap": "Tests patch the module where a helper is defined.",
        "circuitBreaker": "If a patch targets the defining module, stop and target the caller.",
        "reflex": "Patch the attribute in the module that looks it up.",
        "socraticProbe": "Does every mock patch target the module where the symbol is looked up?",
        "socratic_probe": "Does every mock patch target the module where the symbol is looked up?",
        "source": "makeflow",
        "originalId": "SCAR-TEST-01",
        "original_id": "SCAR-TEST-01",
        "rawHash": "hash-abc",
        "raw_hash": "hash-abc",
        "keywords": ["unittest mock patch", "python module lookup"],
        "languages": ["python"],
        "frameworks": ["unittest"],
        "diagnosticCodes": ["AssertionError"],
        "diagnostic_codes": ["AssertionError"],
    }
    snapshot = copy.deepcopy(full_scar)

    # 1. Default slim scar with non-empty circuit_breaker emits exactly 7 keys
    slim = format_mcp_scar(full_scar)
    self.assertEqual(
        set(slim.keys()),
        {"id", "title", "wound", "trap", "circuit_breaker", "reflex", "socratic_probe"},
    )
    self.assertEqual(slim["id"], "SCAR-LANG-PYTHON-TEST-0001")
    self.assertEqual(slim["title"], "Patch Lookup Site Not Definition Site")
    self.assertEqual(
        slim["circuit_breaker"],
        "If a patch targets the defining module, stop and target the caller.",
    )
    self.assertEqual(
        slim["socratic_probe"],
        "Does every mock patch target the module where the symbol is looked up?",
    )
    self.assertEqual(full_scar, snapshot)

    # 2. Default slim scar omits circuit_breaker when empty or whitespace-only
    for empty_cb in ("", "   ", None):
      no_cb_row = dict(full_scar, circuitBreaker=empty_cb)
      slim_no_cb = format_mcp_scar(no_cb_row)
      self.assertEqual(
          set(slim_no_cb.keys()),
          {"id", "title", "wound", "trap", "reflex", "socratic_probe"},
      )
      self.assertNotIn("circuit_breaker", slim_no_cb)

    # 3. include_metadata=True emits 27 canonical snake_case keys and zero camelCase aliases
    meta = format_mcp_scar(full_scar, include_metadata=True)
    expected_meta_keys = {
        "id",
        "title",
        "category",
        "category_slug",
        "visibility",
        "workflow_phases",
        "ss_targets",
        "mf_targets",
        "applies_when",
        "graduation_status",
        "lifecycle",
        "enforced_by",
        "license",
        "reference_source",
        "reference_url",
        "applies_versions",
        "superseded_in",
        "wound",
        "trap",
        "circuit_breaker",
        "reflex",
        "socratic_probe",
        "source",
        "original_id",
        "raw_hash",
        "keywords",
        "languages",
        "frameworks",
        "applications",
        "diagnostic_codes",
    }
    self.assertEqual(set(meta.keys()), expected_meta_keys)
    self.assertEqual(meta["category_slug"], "test")
    self.assertEqual(meta["applies_when"], "Patching symbols in Python tests")
    self.assertEqual(meta["graduation_status"], "graduated")
    self.assertEqual(meta["reference_url"], "https://docs.python.org/3/library/unittest.mock.html")
    self.assertEqual(meta["keywords"], ["unittest mock patch", "python module lookup"])
    self.assertEqual(meta["mf_targets"], [30])
    # Returned list containers must be fresh copies, not aliased to input row
    meta["keywords"].append("mutated")
    self.assertEqual(full_scar["keywords"], ["unittest mock patch", "python module lookup"])

    # 4. Reminder formatting: internal format_loaded_scar_reminder stays intact while MCP formatter slims it
    raw_rem = format_loaded_scar_reminder(full_scar)
    self.assertIn("keywords", raw_rem)
    self.assertIn("socraticProbe", raw_rem)
    rem_snapshot = copy.deepcopy(raw_rem)

    slim_rem = format_mcp_scar_reminder(raw_rem)
    self.assertEqual(
        set(slim_rem.keys()),
        {"id", "title", "alreadyLoaded", "socratic_probe"},
    )
    self.assertEqual(slim_rem["id"], "SCAR-LANG-PYTHON-TEST-0001")
    self.assertEqual(slim_rem["title"], "Patch Lookup Site Not Definition Site")
    self.assertIs(slim_rem["alreadyLoaded"], True)
    self.assertEqual(
        slim_rem["socratic_probe"],
        "Does every mock patch target the module where the symbol is looked up?",
    )
    self.assertEqual(raw_rem, rem_snapshot)

    meta_rem = format_mcp_scar_reminder(raw_rem, include_metadata=True)
    expected_meta_rem_keys = {
        "id",
        "title",
        "category",
        "category_slug",
        "source",
        "original_id",
        "workflow_phases",
        "ss_targets",
        "mf_targets",
        "keywords",
        "languages",
        "frameworks",
        "applications",
        "diagnostic_codes",
        "alreadyLoaded",
        "reminder",
        "socratic_probe",
    }
    self.assertEqual(set(meta_rem.keys()), expected_meta_rem_keys)
    self.assertEqual(meta_rem["category_slug"], "test")
    self.assertEqual(meta_rem["mf_targets"], [30])
    self.assertIs(meta_rem["alreadyLoaded"], True)
    meta_rem["keywords"].append("mutated")
    self.assertEqual(raw_rem["keywords"], ["unittest mock patch", "python module lookup"])


if __name__ == "__main__":
  unittest.main()

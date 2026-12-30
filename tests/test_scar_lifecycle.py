#!/usr/bin/env python3
"""Hermetic unit tests for four-state scar lifecycle and D < N * C automation (GH-391, GH-531, GH-541).

Covers lib/scars/schema.py lifecycle helpers, schema migration, active-only default queries,
opt-in dormant/automated filters, MCP workflow_query_scars, upstream sync
lifecycle classification, scar_miner and maintain_scars D < N * C automation,
and --scars=dormant CLI regression queries using in-memory and TemporaryDirectory
SQLite databases (SCAR-TEST-0008, SCAR-TEST-0045).
"""

from dataclasses import FrozenInstanceError
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.db import (
    ScarQueryFilter,
    compute_raw_fields_hash,
    count_scar_pipeline_status,
    enrich_scars_cursor,
    init_scars_db_schema,
    populate_scars_fts,
    query_scars,
    upsert_scar,
)
from lib.scars.maintenance import MaintainScarsScript
from lib.scars.miner import ScarMinerScript
from lib.scars.query import _query_scars_connection
from lib.scars.sync import SyncSyntheticScarsScript
import mcp.server as mcp_server
from tests.scar_contract_helpers import FakeHttpJsonResponse


def _insert_complete_row(
    cur: sqlite3.Cursor,
    *,
    scar_id: str,
    title: str,
    source: str = "upstream",
    graduation_status: str = "",
    active: int = 1,
    lifecycle: str = "active",
    enforced_by: str = None,
    include_lifecycle_cols: bool = True,
    keywords: str = '["sqlite", "lifecycle", "guard"]',
    languages: str = '["universal"]',
) -> None:
  """Insert one complete scar row into an isolated test SQLite database."""
  if include_lifecycle_cols:
    cur.execute(
        """
        INSERT INTO scars (
            id, ss_id, title, category, category_slug, visibility,
            workflow_phases, ss_targets, mf_targets, applies_when,
            graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
            raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
            socratic_probe, source, original_id, keywords, languages,
            frameworks, diagnostic_codes, active, vetted, override,
            override_notes, lifecycle, enforced_by
        ) VALUES (
            ?, ?, ?, 'TEST', 'test', 'public',
            '["Target 30: tdd"]', '["Target 30: tdd"]', '[30]', 'Testing',
            ?, 'Raw wound.', 'Raw trap.', '', 'Raw reflex.', 'hash',
            'Simple wound.', 'Simple trap.', '', 'Simple reflex.',
            'Did you verify the lifecycle guard?', ?, NULL, ?, ?,
            '[]', '[]', ?, 1, 0, NULL, ?, ?
        )
        """,
        (
            scar_id,
            scar_id if source == "upstream" else None,
            title,
            graduation_status,
            source,
            keywords,
            languages,
            active,
            lifecycle,
            enforced_by,
        ),
    )
  else:
    cur.execute(
        """
        INSERT INTO scars (
            id, ss_id, title, category, category_slug, visibility,
            workflow_phases, ss_targets, mf_targets, applies_when,
            graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
            raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
            socratic_probe, source, original_id, keywords, languages,
            frameworks, diagnostic_codes, active, vetted, override,
            override_notes
        ) VALUES (
            ?, ?, ?, 'TEST', 'test', 'public',
            '["Target 30: tdd"]', '["Target 30: tdd"]', '[30]', 'Testing',
            ?, 'Raw wound.', 'Raw trap.', '', 'Raw reflex.', 'hash',
            'Simple wound.', 'Simple trap.', '', 'Simple reflex.',
            'Did you verify the lifecycle guard?', ?, NULL, ?, ?,
            '[]', '[]', ?, 1, 0, NULL
        )
        """,
        (
            scar_id,
            scar_id if source == "upstream" else None,
            title,
            graduation_status,
            source,
            keywords,
            languages,
            active,
        ),
    )


class TestLifecycleDomainModel(unittest.TestCase):
  """Tests lib/scars/schema.py pure lifecycle helpers and D < N * C evaluation."""

  def test_normalize_and_validate_lifecycle_enforcement(self) -> None:
    """Lifecycle normalization and enforced_by validation enforce four-state invariants."""
    from lib.scars.schema import (
        ENFORCED_SCAR_LIFECYCLES,
        LEGACY_LIFECYCLE_ALIASES,
        LIFECYCLE_AUTOMATED,
        LIFECYCLE_HYBRID,
        VALID_QUERY_LIFECYCLES,
        VALID_SCAR_LIFECYCLES,
        normalize_lifecycle,
        validate_lifecycle_enforcement,
    )

    self.assertEqual(
        VALID_SCAR_LIFECYCLES, ("active", "hybrid", "automated", "dormant")
    )
    self.assertEqual(
        VALID_QUERY_LIFECYCLES,
        ("active", "hybrid", "automated", "dormant", "all"),
    )
    self.assertEqual(ENFORCED_SCAR_LIFECYCLES, ("hybrid", "automated"))
    self.assertEqual(LIFECYCLE_HYBRID, "hybrid")
    self.assertEqual(LIFECYCLE_AUTOMATED, "automated")
    self.assertEqual(LEGACY_LIFECYCLE_ALIASES, {"graduated": "automated"})
    self.assertEqual(normalize_lifecycle(None), "active")
    self.assertEqual(normalize_lifecycle(""), "active")
    self.assertEqual(normalize_lifecycle("  DORMANT "), "dormant")
    self.assertEqual(normalize_lifecycle("  Hybrid "), "hybrid")
    self.assertEqual(normalize_lifecycle("Automated"), "automated")
    self.assertEqual(normalize_lifecycle("Graduated"), "automated")
    with self.assertRaises(ValueError):
      normalize_lifecycle("graduated", allow_legacy=False)
    with self.assertRaises(ValueError):
      normalize_lifecycle("archived")

    self.assertEqual(validate_lifecycle_enforcement("active", None), [])
    self.assertEqual(validate_lifecycle_enforcement("dormant", ""), [])
    self.assertEqual(
        validate_lifecycle_enforcement("hybrid", "lib/guards/output_limit_guard.py"),
        [],
    )
    self.assertEqual(
        validate_lifecycle_enforcement("automated", "lib/guards/ast_scrub.py"),
        [],
    )
    self.assertEqual(
        validate_lifecycle_enforcement("graduated", "lib/guards/ast_scrub.py"),
        [],
    )
    self.assertTrue(validate_lifecycle_enforcement("hybrid", None))
    self.assertTrue(validate_lifecycle_enforcement("hybrid", "   "))
    self.assertTrue(
        validate_lifecycle_enforcement("hybrid", "lib/a.py\nlib/b.py")
    )
    self.assertTrue(validate_lifecycle_enforcement("automated", None))
    self.assertTrue(validate_lifecycle_enforcement("automated", "   "))
    self.assertTrue(
        validate_lifecycle_enforcement("automated", "lib/a.py\nlib/b.py")
    )
    self.assertTrue(validate_lifecycle_enforcement("graduated", None))
    self.assertTrue(
        validate_lifecycle_enforcement("active", "lib/guards/ast_scrub.py")
    )
    self.assertTrue(
        validate_lifecycle_enforcement("dormant", "lib/guards/ast_scrub.py")
    )

  def test_classify_upstream_lifecycle_separates_dormant_graduated_and_legacy(
      self,
  ) -> None:
    """Upstream classification maps Dormant* and code-graduated cleanly while keeping legacy active."""
    from lib.scars.schema import classify_upstream_lifecycle

    self.assertEqual(
        classify_upstream_lifecycle("Dormant (Model-Superseded)"),
        ("dormant", None),
    )
    self.assertEqual(
        classify_upstream_lifecycle("dormant"),
        ("dormant", None),
    )
    self.assertEqual(
        classify_upstream_lifecycle(
            "Graduated (Enforced)", enforced_by="lib/guards/turn_boundary.py"
        ),
        ("automated", "lib/guards/turn_boundary.py"),
    )
    self.assertEqual(
        classify_upstream_lifecycle("Graduated (Deterministic)"),
        ("automated", "upstream:Graduated (Deterministic)"),
    )
    self.assertEqual(
        classify_upstream_lifecycle("code-graduated"),
        ("automated", "upstream:code-graduated"),
    )
    self.assertEqual(
        classify_upstream_lifecycle("automated"),
        ("automated", "upstream:automated"),
    )
    self.assertEqual(
        classify_upstream_lifecycle("", lifecycle="unknown_future_state"),
        ("active", None),
    )
    self.assertEqual(
        classify_upstream_lifecycle("graduated", source="makeflow"),
        ("active", None),
    )
    self.assertEqual(
        classify_upstream_lifecycle("graduated", source="upstream"),
        ("active", None),
    )
    self.assertEqual(
        classify_upstream_lifecycle(
            "", lifecycle="graduated", enforced_by="lib/guards/ast_scrub.py"
        ),
        ("automated", "lib/guards/ast_scrub.py"),
    )
    self.assertEqual(
        classify_upstream_lifecycle(
            "", lifecycle="hybrid", enforced_by="lib/guards/output_limit_guard.py"
        ),
        ("hybrid", "lib/guards/output_limit_guard.py"),
    )

  def test_evaluate_automation_crossover_and_prompt(self) -> None:
    """D < N * C evaluation returns a frozen AutomationAssessment and structured prompt (GH-541)."""
    from lib.scars.schema import (
        AUTOMATION_CROSSOVER_FORMULA,
        AUTOMATION_CROSSOVER_QUESTION,
        AutomationAssessment,
        build_automation_prompt,
        evaluate_automation_crossover,
    )

    self.assertEqual(AUTOMATION_CROSSOVER_FORMULA, "D < N * C")
    self.assertIn("D < N * C", AUTOMATION_CROSSOVER_QUESTION)

    yes = evaluate_automation_crossover(d_cost=10.0, n_runs=50, c_cost=0.5)
    self.assertIsInstance(yes, AutomationAssessment)
    self.assertTrue(yes.should_automate)
    self.assertTrue(yes.to_dict()["shouldAutomate"])
    self.assertNotIn("shouldGraduate", yes.to_dict())
    self.assertEqual(yes.projected_prose_cost, 25.0)
    self.assertIn("automated", yes.recommendation.lower())
    self.assertIn("hybrid", yes.recommendation.lower())
    with self.assertRaises(FrozenInstanceError):
      yes.should_automate = False  # type: ignore[misc]

    no = evaluate_automation_crossover(d_cost=30.0, n_runs=50, c_cost=0.5)
    self.assertFalse(no.should_automate)
    self.assertFalse(no.to_dict()["shouldAutomate"])
    self.assertEqual(no.projected_prose_cost, 25.0)

    tie = evaluate_automation_crossover(d_cost=25.0, n_runs=50, c_cost=0.5)
    self.assertFalse(tie.should_automate)

    with self.assertRaises(ValueError):
      evaluate_automation_crossover(d_cost=-1, n_runs=10, c_cost=1)
    with self.assertRaises(ValueError):
      evaluate_automation_crossover(d_cost=True, n_runs=10, c_cost=1)  # type: ignore[arg-type]

    prompt = build_automation_prompt("SCAR-TEST-0001")
    self.assertIn("D < N * C", prompt["formula"])
    self.assertIn("lint", prompt["question"].lower())
    self.assertIn("hook", prompt["question"].lower())
    self.assertEqual(prompt["scarId"], "SCAR-TEST-0001")


class TestLifecycleSchemaAndQueryFiltering(unittest.TestCase):
  """Tests SQLite lifecycle migration, active-only default queries, and opt-in filters."""

  def test_init_schema_migrates_legacy_table_and_backfills_upstream_dormant(
      self,
  ) -> None:
    """Legacy DB migration adds lifecycle and enforced_by and backfills Dormant* upstream rows."""
    conn = sqlite3.connect(":memory:")
    try:
      cur = conn.cursor()
      cur.execute(
          """
          CREATE TABLE scars (
              id TEXT NOT NULL PRIMARY KEY,
              ss_id TEXT,
              title TEXT,
              category TEXT,
              category_slug TEXT,
              visibility TEXT,
              workflow_phases TEXT,
              ss_targets TEXT,
              mf_targets TEXT,
              applies_when TEXT,
              graduation_status TEXT,
              raw_wound TEXT,
              raw_trap TEXT,
              raw_circuit_breaker TEXT,
              raw_reflex TEXT,
              raw_hash TEXT,
              wound TEXT,
              trap TEXT,
              circuit_breaker TEXT,
              reflex TEXT,
              socratic_probe TEXT,
              source TEXT DEFAULT 'upstream',
              original_id TEXT,
              keywords TEXT,
              languages TEXT,
              frameworks TEXT,
              diagnostic_codes TEXT,
              active INTEGER NOT NULL DEFAULT 1,
              vetted INTEGER NOT NULL DEFAULT 0,
              override INTEGER NOT NULL DEFAULT 0,
              override_notes TEXT
          )
          """
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0016",
          title="Dormant Upstream Scar",
          source="upstream",
          graduation_status="Dormant (Model-Superseded)",
          include_lifecycle_cols=False,
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-CRAFT-0005",
          title="Active Makeflow Prose Scar",
          source="makeflow",
          graduation_status="graduated",
          include_lifecycle_cols=False,
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0099",
          title="Active Upstream Scar",
          source="upstream",
          graduation_status="",
          include_lifecycle_cols=False,
      )
      conn.commit()

      init_scars_db_schema(conn)
      cur.execute("PRAGMA table_info(scars)")
      cols = {r[1] for r in cur.fetchall()}
      self.assertIn("lifecycle", cols)
      self.assertIn("enforced_by", cols)

      cur.execute(
          "SELECT id, lifecycle, enforced_by, graduation_status FROM scars ORDER BY id"
      )
      rows = {r[0]: (r[1], r[2], r[3]) for r in cur.fetchall()}
      self.assertEqual(
          rows["SCAR-TEST-0016"],
          ("dormant", None, "Dormant (Model-Superseded)"),
      )
      self.assertEqual(
          rows["SCAR-CRAFT-0005"],
          ("active", None, "graduated"),
      )
      self.assertEqual(
          rows["SCAR-TEST-0099"],
          ("active", None, ""),
      )
    finally:
      conn.close()

  def test_init_schema_migrates_legacy_graduated_lifecycle_to_automated(
      self,
  ) -> None:
    """GH-531: init_scars_db_schema idempotently migrates legacy lifecycle='graduated' rows to 'automated'."""
    conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(conn)
      cur = conn.cursor()
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0151",
          title="Legacy Graduated Row",
          lifecycle="graduated",
          enforced_by="lib/guards/ast_scrub.py",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0152",
          title="Hybrid Row Preserved",
          lifecycle="hybrid",
          enforced_by="lib/guards/output_limit_guard.py",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0153",
          title="Active Row Preserved",
          lifecycle="active",
      )
      conn.commit()

      init_scars_db_schema(conn)
      cur.execute(
          "SELECT id, lifecycle, enforced_by FROM scars ORDER BY id"
      )
      self.assertEqual(
          cur.fetchall(),
          [
              ("SCAR-TEST-0151", "automated", "lib/guards/ast_scrub.py"),
              ("SCAR-TEST-0152", "hybrid", "lib/guards/output_limit_guard.py"),
              ("SCAR-TEST-0153", "active", None),
          ],
      )
    finally:
      conn.close()

  def test_query_defaults_to_active_and_supports_include_dormant_and_lifecycle_filters(
      self,
  ) -> None:
    """Default queries include active, hybrid, and dormant (when includeDormant=True) while excluding automated and active=0."""
    conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(conn)
      cur = conn.cursor()
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0101",
          title="Active Lifecycle Guard",
          lifecycle="active",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0102",
          title="Dormant Lifecycle Guard",
          graduation_status="Dormant (Model-Superseded)",
          lifecycle="dormant",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0103",
          title="Automated Lifecycle Guard",
          graduation_status="Graduated (Enforced)",
          lifecycle="automated",
          enforced_by="lib/guards/ast_scrub.py",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0104",
          title="Ignored Inactive Guard",
          active=0,
          lifecycle="active",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0105",
          title="Hybrid Lifecycle Guard",
          lifecycle="hybrid",
          enforced_by="lib/guards/output_limit_guard.py",
      )
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      conn.commit()

      default_rows = _query_scars_connection(conn, query="lifecycle", limit=10)
      self.assertEqual(
          sorted(r["id"] for r in default_rows),
          ["SCAR-TEST-0101", "SCAR-TEST-0102", "SCAR-TEST-0105"],
      )

      without_dormant = _query_scars_connection(
          conn, query="lifecycle", include_dormant=False, limit=10
      )
      self.assertEqual(
          sorted(r["id"] for r in without_dormant),
          ["SCAR-TEST-0101", "SCAR-TEST-0105"],
      )
      by_id = {r["id"]: r for r in without_dormant}
      self.assertEqual(by_id["SCAR-TEST-0101"]["lifecycle"], "active")
      self.assertIsNone(by_id["SCAR-TEST-0101"]["enforcedBy"])
      self.assertEqual(by_id["SCAR-TEST-0105"]["lifecycle"], "hybrid")
      self.assertEqual(
          by_id["SCAR-TEST-0105"]["enforced_by"],
          "lib/guards/output_limit_guard.py",
      )

      cfg_without_dormant = _query_scars_connection(
          conn,
          query="lifecycle",
          config={"scars": {"includeDormant": False}},
          limit=10,
      )
      self.assertEqual(
          sorted(r["id"] for r in cfg_without_dormant),
          ["SCAR-TEST-0101", "SCAR-TEST-0105"],
      )

      active_only_lifecycle = _query_scars_connection(
          conn,
          query="lifecycle",
          include_dormant=True,
          lifecycle="active",
          limit=10,
      )
      self.assertEqual(
          [r["id"] for r in active_only_lifecycle], ["SCAR-TEST-0101"]
      )

      hybrid_only = _query_scars_connection(
          conn, lifecycle="hybrid", limit=10
      )
      self.assertEqual([r["id"] for r in hybrid_only], ["SCAR-TEST-0105"])
      self.assertEqual(hybrid_only[0]["lifecycle"], "hybrid")
      self.assertEqual(
          hybrid_only[0]["enforced_by"], "lib/guards/output_limit_guard.py"
      )

      with_dormant = _query_scars_connection(
          conn, query="lifecycle", include_dormant=True, limit=10
      )
      self.assertEqual(
          sorted(r["id"] for r in with_dormant),
          ["SCAR-TEST-0101", "SCAR-TEST-0102", "SCAR-TEST-0105"],
      )

      dormant_only = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(lifecycle="dormant", limit=10)
      )
      self.assertEqual([r["id"] for r in dormant_only], ["SCAR-TEST-0102"])
      self.assertEqual(dormant_only[0]["lifecycle"], "dormant")

      automated_only = _query_scars_connection(
          conn, lifecycle="automated", limit=10
      )
      self.assertEqual([r["id"] for r in automated_only], ["SCAR-TEST-0103"])
      self.assertEqual(automated_only[0]["lifecycle"], "automated")
      self.assertEqual(
          automated_only[0]["enforcedBy"], "lib/guards/ast_scrub.py"
      )
      self.assertEqual(
          automated_only[0]["enforced_by"], "lib/guards/ast_scrub.py"
      )

      # Legacy lifecycle='graduated' query alias maps cleanly to 'automated'
      legacy_alias = _query_scars_connection(
          conn, lifecycle="graduated", limit=10
      )
      self.assertEqual([r["id"] for r in legacy_alias], ["SCAR-TEST-0103"])
      self.assertEqual(legacy_alias[0]["lifecycle"], "automated")

      all_lifecycles = _query_scars_connection(
          conn, lifecycle="all", limit=10
      )
      self.assertEqual(
          sorted(r["id"] for r in all_lifecycles),
          [
              "SCAR-TEST-0101",
              "SCAR-TEST-0102",
              "SCAR-TEST-0103",
              "SCAR-TEST-0105",
          ],
      )

      with self.assertRaises(ValueError):
        _query_scars_connection(conn, lifecycle="bogus")

      counts = count_scar_pipeline_status(cur)
      self.assertEqual(counts["lifecycle_active"], 2)
      self.assertEqual(counts["hybrid"], 1)
      self.assertEqual(counts["automated"], 1)
      self.assertEqual(counts["dormant"], 1)
    finally:
      conn.close()

  def test_readonly_unmigrated_graduated_rows_normalize_to_automated_without_mutating(
      self,
  ) -> None:
    """GH-531: Read-only queries normalize unmigrated lifecycle='graduated' rows to 'automated' without writes."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy_graduated.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0251",
            title="Legacy Unmigrated Graduated Row",
            lifecycle="graduated",
            enforced_by="lib/guards/ast_scrub.py",
        )
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0252",
            title="Hybrid Active Row",
            lifecycle="hybrid",
            enforced_by="lib/guards/output_limit_guard.py",
        )
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      ro_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        default_rows = _query_scars_connection(
            ro_conn, query="lifecycle", include_dormant=False, limit=10
        )
        self.assertEqual([r["id"] for r in default_rows], ["SCAR-TEST-0252"])

        auto_rows = _query_scars_connection(
            ro_conn, lifecycle="automated", limit=10
        )
        self.assertEqual([r["id"] for r in auto_rows], ["SCAR-TEST-0251"])
        self.assertEqual(auto_rows[0]["lifecycle"], "automated")

        counts = count_scar_pipeline_status(ro_conn.cursor())
        self.assertEqual(counts["automated"], 1)
        self.assertEqual(counts["hybrid"], 1)
      finally:
        ro_conn.close()

  def test_readonly_legacy_db_excludes_dormant_rows_without_mutating(
      self,
  ) -> None:
    """Read-only legacy SQLite DB lacking lifecycle column includes Dormant* by default and excludes it with include_dormant=False or lifecycle='active' without mutating."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy.db")
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          """
          CREATE TABLE scars (
              id TEXT NOT NULL PRIMARY KEY,
              ss_id TEXT,
              title TEXT,
              category TEXT,
              category_slug TEXT,
              visibility TEXT,
              workflow_phases TEXT,
              ss_targets TEXT,
              mf_targets TEXT,
              applies_when TEXT,
              graduation_status TEXT,
              raw_wound TEXT,
              raw_trap TEXT,
              raw_circuit_breaker TEXT,
              raw_reflex TEXT,
              raw_hash TEXT,
              wound TEXT,
              trap TEXT,
              circuit_breaker TEXT,
              reflex TEXT,
              socratic_probe TEXT,
              source TEXT DEFAULT 'upstream',
              original_id TEXT,
              keywords TEXT,
              languages TEXT,
              frameworks TEXT,
              diagnostic_codes TEXT,
              active INTEGER NOT NULL DEFAULT 1,
              vetted INTEGER NOT NULL DEFAULT 0,
              override INTEGER NOT NULL DEFAULT 0,
              override_notes TEXT
          )
          """
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0201",
          title="Legacy Active Row",
          graduation_status="",
          include_lifecycle_cols=False,
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0202",
          title="Legacy Dormant Row",
          graduation_status="Dormant (Model-Superseded)",
          include_lifecycle_cols=False,
      )
      conn.commit()
      conn.close()

      ro_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        default_rows = _query_scars_connection(
            ro_conn, query="lifecycle", limit=10
        )
        self.assertEqual(
            sorted(r["id"] for r in default_rows),
            ["SCAR-TEST-0201", "SCAR-TEST-0202"],
        )

        active_rows = _query_scars_connection(
            ro_conn, query="lifecycle", include_dormant=False, limit=10
        )
        self.assertEqual([r["id"] for r in active_rows], ["SCAR-TEST-0201"])

        lifecycle_active_rows = _query_scars_connection(
            ro_conn, query="lifecycle", lifecycle="active", limit=10
        )
        self.assertEqual(
            [r["id"] for r in lifecycle_active_rows], ["SCAR-TEST-0201"]
        )

        dormant_rows = _query_scars_connection(
            ro_conn, lifecycle="dormant", limit=10
        )
        self.assertEqual([r["id"] for r in dormant_rows], ["SCAR-TEST-0202"])
      finally:
        ro_conn.close()

  def test_upsert_scar_persists_lifecycle_and_enforces_graduated_reference(
      self,
  ) -> None:
    """upsert_scar validates automated/hybrid enforced_by, normalizes legacy graduated, and filters queries."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars.db")
      for bad_lc in ("automated", "hybrid", "graduated"):
        with self.subTest(bad_lifecycle=bad_lc):
          with self.assertRaises(ValueError):
            upsert_scar(
                db_path,
                {
                    "id": "SCAR-LOCAL-TEST-0001",
                    "title": "Enforced Without Enforcer",
                    "category": "TEST",
                    "wound": "Wound.",
                    "trap": "Trap.",
                    "reflex": "Reflex.",
                    "socratic_probe": "Did you check it?",
                    "lifecycle": bad_lc,
                },
            )

      # Legacy 'graduated' input normalizes cleanly to 'automated'
      receipt = upsert_scar(
          db_path,
          {
              "id": "SCAR-LOCAL-TEST-0001",
              "title": "Automated With Enforcer",
              "category": "TEST",
              "wound": "Wound.",
              "trap": "Trap.",
              "reflex": "Reflex.",
              "socratic_probe": "Did you check it?",
              "lifecycle": "graduated",
              "enforced_by": "lib/guards/ast_scrub.py",
          },
      )
      self.assertEqual(receipt["lifecycle"], "automated")
      self.assertEqual(receipt["enforced_by"], "lib/guards/ast_scrub.py")

      self.assertEqual(
          query_scars(db_path, query="SCAR-LOCAL-TEST-0001", limit=5),
          [],
      )
      auto_rows = query_scars(
          db_path,
          query="SCAR-LOCAL-TEST-0001",
          lifecycle="automated",
          limit=5,
      )
      self.assertEqual([r["id"] for r in auto_rows], ["SCAR-LOCAL-TEST-0001"])
      self.assertEqual(auto_rows[0]["lifecycle"], "automated")
      self.assertEqual(auto_rows[0]["enforcedBy"], "lib/guards/ast_scrub.py")

      # Hybrid scar stays visible in default queries and carries enforced_by
      hybrid_receipt = upsert_scar(
          db_path,
          {
              "id": "SCAR-LOCAL-TEST-0002",
              "title": "Hybrid With Enforcer",
              "category": "TEST",
              "wound": "Wound.",
              "trap": "Trap.",
              "reflex": "Reflex.",
              "socratic_probe": "Did you check hybrid?",
              "lifecycle": "hybrid",
              "enforced_by": "lib/guards/output_limit_guard.py",
          },
      )
      self.assertEqual(hybrid_receipt["lifecycle"], "hybrid")
      self.assertEqual(
          hybrid_receipt["enforced_by"], "lib/guards/output_limit_guard.py"
      )
      hybrid_hot = query_scars(
          db_path,
          query="SCAR-LOCAL-TEST-0002",
          include_dormant=False,
          limit=5,
      )
      self.assertEqual([r["id"] for r in hybrid_hot], ["SCAR-LOCAL-TEST-0002"])
      self.assertEqual(hybrid_hot[0]["lifecycle"], "hybrid")
      self.assertEqual(
          hybrid_hot[0]["enforced_by"], "lib/guards/output_limit_guard.py"
      )


class TestMcpLifecycleQueriesAndBundledRegistry(unittest.TestCase):
  """Tests MCP workflow_query_scars lifecycle parameters and bundled DB migration."""

  BUNDLED_DB = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
  )
  LOCAL_DB = os.path.join(
      _REPO_ROOT, ".workflow", "scars", "scars_registry.db"
  )

  def _call_mcp_query(self, arguments):
    """Invoke MCP workflow_query_scars directly and parse JSON result or error."""
    resp = mcp_server.handle_tools_call(1, "workflow_query_scars", arguments)
    result = resp["result"]
    text = result["content"][0]["text"]
    if result.get("isError"):
      return True, text
    return False, json.loads(text)

  def test_mcp_schema_and_handler_enforce_lifecycle_and_include_dormant(
      self,
  ) -> None:
    """MCP workflow_query_scars exposes includeDormant/lifecycle and filters accurately."""
    tools = mcp_server.handle_tools_list(1)["result"]["tools"]
    query_tool = next(t for t in tools if t["name"] == "workflow_query_scars")
    props = query_tool["inputSchema"]["properties"]
    self.assertIn("includeDormant", props)
    self.assertIn("lifecycle", props)
    self.assertEqual(
        props["lifecycle"]["enum"],
        ["active", "hybrid", "automated", "dormant", "all"],
    )
    self.assertIn("scars.includeDormant", props["includeDormant"]["description"])
    self.assertIn("automated", props["includeDormant"]["description"])
    self.assertIn("hybrid", props["lifecycle"]["description"])
    self.assertIn("automated", props["lifecycle"]["description"])
    self.assertNotIn(";", props["includeDormant"]["description"])
    self.assertNotIn(";", props["lifecycle"]["description"])

    with (
        tempfile.TemporaryDirectory() as tmpdir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      ws_dir = os.path.join(tmpdir, "workspace")
      os.makedirs(ws_dir, exist_ok=True)
      db_path = os.path.join(tmpdir, "mcp_scars.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0301",
            title="MCP Active Guard",
            lifecycle="active",
        )
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0302",
            title="MCP Dormant Guard",
            graduation_status="Dormant (Model-Superseded)",
            lifecycle="dormant",
        )
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0303",
            title="MCP Automated Guard",
            graduation_status="Graduated (Enforced)",
            lifecycle="automated",
            enforced_by="lib/guards/turn_boundary.py",
        )
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0304",
            title="MCP Hybrid Guard",
            lifecycle="hybrid",
            enforced_by="lib/guards/output_limit_guard.py",
        )
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      isolated_env = {
          k: v
          for k, v in os.environ.items()
          if not k.startswith("MAKEFILE_WORKFLOW_") and k != "MAKEFLOW_SCARS_DB"
      }
      isolated_env["HOME"] = fake_home
      isolated_env["USERPROFILE"] = fake_home
      isolated_env["MAKEFLOW_AGENT"] = "gemini"

      with mock.patch.dict(os.environ, isolated_env, clear=True):
        # Default omits includeDormant and lifecycle -> includes active + hybrid + dormant, excludes automated
        is_err, payload = self._call_mcp_query({
            "workspaceDir": ws_dir,
            "dbPath": db_path,
            "query": "lifecycle",
            "limit": 10,
            "refreshLoaded": True,
        })
        self.assertFalse(is_err, payload)
        self.assertEqual(
            sorted(s["id"] for s in payload["scars"]),
            ["SCAR-TEST-0301", "SCAR-TEST-0302", "SCAR-TEST-0304"],
        )

        # Explicit includeDormant: False returns active + hybrid, excludes dormant and automated
        is_err, payload = self._call_mcp_query({
            "workspaceDir": ws_dir,
            "dbPath": db_path,
            "query": "lifecycle",
            "includeDormant": False,
            "limit": 10,
            "refreshLoaded": True,
        })
        self.assertFalse(is_err, payload)
        self.assertEqual(
            sorted(s["id"] for s in payload["scars"]),
            ["SCAR-TEST-0301", "SCAR-TEST-0304"],
        )

        # Explicit lifecycle: "active" takes precedence over includeDormant: True
        is_err, payload = self._call_mcp_query({
            "workspaceDir": ws_dir,
            "dbPath": db_path,
            "query": "lifecycle",
            "includeDormant": True,
            "lifecycle": "active",
            "limit": 10,
            "refreshLoaded": True,
        })
        self.assertFalse(is_err, payload)
        self.assertEqual([s["id"] for s in payload["scars"]], ["SCAR-TEST-0301"])

        is_err, payload = self._call_mcp_query({
            "workspaceDir": ws_dir,
            "dbPath": db_path,
            "query": "lifecycle",
            "lifecycle": "hybrid",
            "includeMetadata": True,
            "limit": 10,
            "refreshLoaded": True,
        })
        self.assertFalse(is_err, payload)
        self.assertEqual([s["id"] for s in payload["scars"]], ["SCAR-TEST-0304"])
        self.assertEqual(
            payload["scars"][0]["enforced_by"],
            "lib/guards/output_limit_guard.py",
        )

        is_err, payload = self._call_mcp_query({
            "workspaceDir": ws_dir,
            "dbPath": db_path,
            "query": "lifecycle",
            "includeDormant": True,
            "limit": 10,
            "refreshLoaded": True,
        })
        self.assertFalse(is_err, payload)
        self.assertEqual(
            sorted(s["id"] for s in payload["scars"]),
            ["SCAR-TEST-0301", "SCAR-TEST-0302", "SCAR-TEST-0304"],
        )

        is_err, payload = self._call_mcp_query({
            "workspaceDir": ws_dir,
            "dbPath": db_path,
            "lifecycle": "dormant",
            "limit": 10,
            "refreshLoaded": True,
        })
        self.assertFalse(is_err, payload)
        self.assertEqual([s["id"] for s in payload["scars"]], ["SCAR-TEST-0302"])

        for req_lc in ("automated", "graduated"):
          with self.subTest(requested_lifecycle=req_lc):
            is_err, payload = self._call_mcp_query({
                "workspaceDir": ws_dir,
                "dbPath": db_path,
                "lifecycle": req_lc,
                "limit": 10,
                "refreshLoaded": True,
            })
            self.assertFalse(is_err, payload)
            self.assertEqual([s["id"] for s in payload["scars"]], ["SCAR-TEST-0303"])
            self.assertNotIn("enforcedBy", payload["scars"][0])
            self.assertNotIn("enforced_by", payload["scars"][0])

            is_err, meta_payload = self._call_mcp_query({
                "workspaceDir": ws_dir,
                "dbPath": db_path,
                "lifecycle": req_lc,
                "limit": 10,
                "refreshLoaded": True,
                "includeMetadata": True,
            })
            self.assertFalse(is_err, meta_payload)
            self.assertEqual(meta_payload["scars"][0]["lifecycle"], "automated")
            self.assertEqual(
                meta_payload["scars"][0]["enforced_by"],
                "lib/guards/turn_boundary.py",
            )
            self.assertNotIn("enforcedBy", meta_payload["scars"][0])

        is_err, msg = self._call_mcp_query({
            "workspaceDir": ws_dir,
            "dbPath": db_path,
            "query": "lifecycle",
            "includeDormant": "yes",
        })
        self.assertTrue(is_err)
        self.assertIn("includeDormant", msg)

        is_err, msg = self._call_mcp_query({
            "workspaceDir": ws_dir,
            "dbPath": db_path,
            "lifecycle": "retired",
        })
        self.assertTrue(is_err)
        self.assertIn("lifecycle", msg)

  def test_bundled_and_local_registries_have_migrated_lifecycle_columns(
      self,
  ) -> None:
    """Bundled DB isolates the 3 upstream dormant rows, matches Makeflow JSON scars 1-to-1, and retires local DB."""
    from lib.scars.builder import check_scars_db_parity, load_scar_json_files

    scars_dir = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars")
    loaded_json, load_errors = load_scar_json_files(scars_dir)
    self.assertEqual(load_errors, [], f"Invalid bundled scar JSON files: {load_errors}")
    self.assertGreaterEqual(len(loaded_json), 1)
    expected_makeflow_ids = sorted(rec["id"] for _, rec in loaded_json)
    expected_active_ids = sorted(
        rec["id"]
        for _, rec in loaded_json
        if rec.get("lifecycle", "active") == "active"
    )

    conn = sqlite3.connect(f"file:{self.BUNDLED_DB}?mode=ro", uri=True)
    try:
      cur = conn.cursor()
      cur.execute("PRAGMA table_info(scars)")
      cols = {r[1] for r in cur.fetchall()}
      self.assertIn("lifecycle", cols)
      self.assertIn("enforced_by", cols)

      cur.execute(
          "SELECT id FROM scars WHERE lifecycle = 'dormant' ORDER BY id"
      )
      dormant_ids = [r[0] for r in cur.fetchall()]
      self.assertEqual(
          dormant_ids,
          [
              "SCAR-LANG-DART-ASYNC-0018",
              "SCAR-TEST-0001",
              "SCAR-TEST-0016",
          ],
      )

      cur.execute(
          "SELECT id FROM scars WHERE source = 'makeflow' ORDER BY id"
      )
      actual_makeflow_ids = [r[0] for r in cur.fetchall()]
      self.assertEqual(actual_makeflow_ids, expected_makeflow_ids)

      cur.execute(
          "SELECT id FROM scars WHERE source = 'makeflow' "
          "AND lifecycle = 'active' AND graduation_status = 'graduated' "
          "ORDER BY id"
      )
      actual_active_ids = [r[0] for r in cur.fetchall()]
      self.assertEqual(actual_active_ids, expected_active_ids)

      cur.execute("SELECT COUNT(*) FROM scars WHERE lifecycle = 'graduated'")
      self.assertEqual(cur.fetchone()[0], 0)

      cur.execute(
          "SELECT lifecycle, enforced_by FROM scars WHERE id = 'SCAR-TOOL-0016'"
      )
      self.assertEqual(
          cur.fetchone(), ("hybrid", "lib/guards/output_limit_guard.py")
      )

      cur.execute(
          "SELECT id, lifecycle FROM scars WHERE id IN "
          "('SCAR-LANG-BASH-SEC-0001', 'SCAR-LANG-PYTHON-SEC-0001') ORDER BY id"
      )
      self.assertEqual(
          cur.fetchall(),
          [
              ("SCAR-LANG-BASH-SEC-0001", "automated"),
              ("SCAR-LANG-PYTHON-SEC-0001", "automated"),
          ],
      )
    finally:
      conn.close()

    upstream_dir = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_upstream"
    )
    parity = check_scars_db_parity(
        self.BUNDLED_DB, scars_dir, upstream_dir=upstream_dir
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

    for dormant_id in (
        "SCAR-LANG-DART-ASYNC-0018",
        "SCAR-TEST-0001",
        "SCAR-TEST-0016",
    ):
      with self.subTest(dormant_id=dormant_id):
        found_default = query_scars(self.BUNDLED_DB, query=dormant_id, limit=5)
        self.assertEqual([r["id"] for r in found_default], [dormant_id])
        self.assertEqual(found_default[0]["lifecycle"], "dormant")

        self.assertEqual(
            query_scars(
                self.BUNDLED_DB,
                query=dormant_id,
                include_dormant=False,
                limit=5,
            ),
            [],
        )
        self.assertEqual(
            query_scars(
                self.BUNDLED_DB,
                query=dormant_id,
                config={"scars": {"includeDormant": False}},
                limit=5,
            ),
            [],
        )
        self.assertEqual(
            query_scars(
                self.BUNDLED_DB,
                query=dormant_id,
                lifecycle="active",
                limit=5,
            ),
            [],
        )

    self.assertFalse(
        os.path.exists(self.LOCAL_DB),
        "Project-local .workflow/scars/scars_registry.db must be retired from makeflow-skill.",
    )


class TestSyncLifecycleClassification(unittest.TestCase):
  """Tests SyncSyntheticScarsScript lifecycle mapping and status-only updates."""

  def test_sync_maps_dormant_and_graduated_on_insert_and_status_only_update(
      self,
  ) -> None:
    """Sync maps Dormant* and code-graduated upstream statuses even when raw_hash is unchanged."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "sync_lifecycle.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      cur = conn.cursor()
      raw_hash_existing = compute_raw_fields_hash(
          "Raw wound.", "Raw trap.", "", "Raw reflex."
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0401",
          title="Previously Active Upstream Scar",
          source="upstream",
          graduation_status="",
          lifecycle="active",
      )
      cur.execute(
          "UPDATE scars SET raw_hash = ? WHERE id = ?",
          (raw_hash_existing, "SCAR-TEST-0401"),
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-CRAFT-0999",
          title="Makeflow Authored Active Scar",
          source="makeflow",
          graduation_status="graduated",
          lifecycle="active",
      )
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      conn.commit()
      conn.close()

      upstream_payload = {
          "scars": [
              {
                  "id": "SCAR-TEST-0401",
                  "title": "Previously Active Upstream Scar",
                  "category": "TEST",
                  "categorySlug": "test",
                  "visibility": "public",
                  "workflowPhases": ["Target 30: tdd"],
                  "appliesWhen": "Testing",
                  "graduationStatus": "Dormant (Model-Superseded)",
                  "wound": "Raw wound.",
                  "trap": "Raw trap.",
                  "circuitBreaker": "",
                  "reflex": "Raw reflex.",
              },
              {
                  "id": "SCAR-TEST-0402",
                  "title": "New Dormant Upstream Scar",
                  "category": "TEST",
                  "categorySlug": "test",
                  "visibility": "public",
                  "workflowPhases": ["Target 30: tdd"],
                  "appliesWhen": "Testing",
                  "graduationStatus": "Dormant (Model-Superseded)",
                  "wound": "New dormant wound.",
                  "trap": "New dormant trap.",
                  "circuitBreaker": "",
                  "reflex": "New dormant reflex.",
              },
              {
                  "id": "SCAR-TEST-0403",
                  "title": "New Code Graduated Upstream Scar",
                  "category": "TEST",
                  "categorySlug": "test",
                  "visibility": "public",
                  "workflowPhases": ["Target 30: tdd"],
                  "appliesWhen": "Testing",
                  "graduationStatus": "Graduated (Enforced)",
                  "enforcedBy": "lib/guards/ast_scrub.py",
                  "wound": "Enforced wound.",
                  "trap": "Enforced trap.",
                  "circuitBreaker": "",
                  "reflex": "Enforced reflex.",
              },
          ]
      }

      stdout_buf = io.StringIO()
      stderr_buf = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse(upstream_payload, etag='"etag-lifecycle"'),
      ):
        rc = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_path],
            stdout=stdout_buf,
            stderr=stderr_buf,
        )
      self.assertEqual(rc, 0, stderr_buf.getvalue())
      out_text = stdout_buf.getvalue()
      self.assertIn("Dormant scars: 2", out_text)
      self.assertIn("Hybrid scars: 0", out_text)
      self.assertIn("Automated scars: 1", out_text)

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT id, lifecycle, enforced_by, graduation_status, wound, vetted "
          "FROM scars ORDER BY id"
      )
      rows = {r[0]: r[1:] for r in cur.fetchall()}
      conn.close()

      # Matched scar transitioned to dormant without wiping Simple English prose or vetted flag
      self.assertEqual(
          rows["SCAR-TEST-0401"],
          ("dormant", None, "Dormant (Model-Superseded)", "Simple wound.", 1),
      )
      # Unmatched dormant and automated inserts classified cleanly
      self.assertEqual(rows["SCAR-TEST-0402"][0], "dormant")
      self.assertEqual(rows["SCAR-TEST-0403"][0], "automated")
      self.assertEqual(rows["SCAR-TEST-0403"][1], "lib/guards/ast_scrub.py")
      # Makeflow row preserved untouched
      self.assertEqual(rows["SCAR-CRAFT-0999"][0], "active")
      self.assertEqual(rows["SCAR-CRAFT-0999"][2], "graduated")

      # Transitioned dormant scar stays included by default (scars.includeDormant=true)
      # and is excluded when include_dormant=False or lifecycle='active'
      dormant_default = query_scars(db_path, query="SCAR-TEST-0401", limit=5)
      self.assertEqual([r["id"] for r in dormant_default], ["SCAR-TEST-0401"])
      self.assertEqual(dormant_default[0]["lifecycle"], "dormant")
      self.assertEqual(
          query_scars(
              db_path, query="SCAR-TEST-0401", include_dormant=False, limit=5
          ),
          [],
      )
      self.assertEqual(
          query_scars(
              db_path, query="SCAR-TEST-0401", lifecycle="active", limit=5
          ),
          [],
      )


class TestMinerAndMaintenanceAutomationAndCli(unittest.TestCase):
  """Tests D < N * C automation workflows and --scars=dormant CLI queries."""

  def test_scar_miner_save_prompts_d_less_than_nc_and_automate_flips_out_of_hot_queries(
      self,
  ) -> None:
    """scar_miner save emits D < N * C prompt and automate flips scars out of hot queries."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "miner.db")
      out = io.StringIO()
      err = io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "save",
              "--tier",
              "custom",
              "--custom-db",
              db_path,
              "--title",
              "Validate Input Paths Early",
              "--category",
              "SYS",
              "--wound",
              "Invalid paths broke execution at runtime.",
              "--trap",
              "Callers assumed paths always existed.",
              "--reflex",
              "Validate every input path before running commands.",
              "--socratic-probe",
              "Did you validate the input path before running commands?",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      receipt = json.loads(out.getvalue())
      scar_id = receipt["scarId"]
      self.assertEqual(receipt["lifecycle"], "active")
      self.assertIsNone(receipt["enforcedBy"])
      self.assertEqual(receipt["automationPrompt"]["formula"], "D < N * C")
      self.assertIn("lint", receipt["automationPrompt"]["question"].lower())
      self.assertNotIn("graduationPrompt", receipt)

      # Active scar appears in default hot query
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, query=scar_id, limit=5)],
          [scar_id],
      )

      # Saving automated or hybrid without --enforced-by must fail
      for bad_lc in ("automated", "hybrid", "graduated"):
        with self.subTest(bad_lifecycle=bad_lc):
          bad_out = io.StringIO()
          bad_err = io.StringIO()
          bad_rc = ScarMinerScript().execute(
              args=[
                  "save",
                  "--tier",
                  "custom",
                  "--custom-db",
                  db_path,
                  "--title",
                  "Invalid Enforced Save",
                  "--category",
                  "SYS",
                  "--wound",
                  "Bad wound.",
                  "--trap",
                  "Bad trap.",
                  "--reflex",
                  "Good reflex.",
                  "--socratic-probe",
                  "Did you verify the reflex?",
                  "--lifecycle",
                  bad_lc,
              ],
              stdout=bad_out,
              stderr=bad_err,
          )
          self.assertNotEqual(bad_rc, 0)

      # Saving hybrid with --enforced-by succeeds and remains in default hot queries
      hyb_out = io.StringIO()
      hyb_err = io.StringIO()
      hyb_rc = ScarMinerScript().execute(
          args=[
              "save",
              "--tier",
              "custom",
              "--custom-db",
              db_path,
              "--title",
              "Hybrid Output Guard",
              "--category",
              "TOOL",
              "--wound",
              "Arbitrary cap skipped rows.",
              "--trap",
              "Script added a slice cap.",
              "--reflex",
              "Count rows before capping output.",
              "--socratic-probe",
              "Did you count rows before capping output?",
              "--lifecycle",
              "hybrid",
              "--enforced-by",
              "lib/guards/output_limit_guard.py",
          ],
          stdout=hyb_out,
          stderr=hyb_err,
      )
      self.assertEqual(hyb_rc, 0, hyb_err.getvalue())
      hyb_receipt = json.loads(hyb_out.getvalue())
      self.assertEqual(hyb_receipt["lifecycle"], "hybrid")
      self.assertEqual(
          hyb_receipt["enforcedBy"], "lib/guards/output_limit_guard.py"
      )
      self.assertEqual(
          [
              r["id"]
              for r in query_scars(db_path, query=hyb_receipt["scarId"], limit=5)
          ],
          [hyb_receipt["scarId"]],
      )

      # Automate the active scar with D < N * C metrics (defaults to automated)
      auto_out = io.StringIO()
      auto_err = io.StringIO()
      auto_rc = ScarMinerScript().execute(
          args=[
              "automate",
              "--tier",
              "custom",
              "--custom-db",
              db_path,
              "--id",
              scar_id,
              "--enforced-by",
              "lib/guards/turn_boundary.py",
              "--d-cost",
              "8",
              "--n-runs",
              "40",
              "--c-cost",
              "0.5",
          ],
          stdout=auto_out,
          stderr=auto_err,
      )
      self.assertEqual(auto_rc, 0, auto_err.getvalue())
      auto_receipt = json.loads(auto_out.getvalue())
      self.assertEqual(auto_receipt["scarId"], scar_id)
      self.assertEqual(auto_receipt["lifecycle"], "automated")
      self.assertEqual(
          auto_receipt["enforcedBy"], "lib/guards/turn_boundary.py"
      )
      self.assertTrue(auto_receipt["assessment"]["shouldAutomate"])
      self.assertNotIn("shouldGraduate", auto_receipt["assessment"])
      self.assertEqual(auto_receipt["assessment"]["projectedProseCost"], 20.0)
      self.assertEqual(auto_receipt["automationPrompt"]["formula"], "D < N * C")
      self.assertNotIn("graduationPrompt", auto_receipt)

      # Legacy graduate subcommand is rejected explicitly (SCAR-TEST-0050)
      legacy_err = io.StringIO()
      legacy_rc = ScarMinerScript().execute(
          args=[
              "graduate",
              "--tier",
              "custom",
              "--custom-db",
              db_path,
              "--id",
              scar_id,
              "--enforced-by",
              "lib/guards/turn_boundary.py",
          ],
          stdout=io.StringIO(),
          stderr=legacy_err,
      )
      self.assertNotEqual(legacy_rc, 0)
      self.assertIn("invalid choice: 'graduate'", legacy_err.getvalue())

      # Automated scar is excluded from default hot queries
      self.assertEqual(query_scars(db_path, query=scar_id, limit=5), [])
      auto_hits = query_scars(
          db_path, query=scar_id, lifecycle="automated", limit=5
      )
      self.assertEqual([r["id"] for r in auto_hits], [scar_id])
      self.assertEqual(
          auto_hits[0]["enforcedBy"], "lib/guards/turn_boundary.py"
      )

      # Transition scar to hybrid via automate --lifecycle hybrid
      gh_out = io.StringIO()
      gh_err = io.StringIO()
      gh_rc = ScarMinerScript().execute(
          args=[
              "automate",
              "--tier",
              "custom",
              "--custom-db",
              db_path,
              "--id",
              scar_id,
              "--lifecycle",
              "hybrid",
              "--enforced-by",
              "lib/guards/output_limit_guard.py",
          ],
          stdout=gh_out,
          stderr=gh_err,
      )
      self.assertEqual(gh_rc, 0, gh_err.getvalue())
      gh_receipt = json.loads(gh_out.getvalue())
      self.assertEqual(gh_receipt["lifecycle"], "hybrid")
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, query=scar_id, limit=5)],
          [scar_id],
      )

  def test_maintain_scars_pending_validate_save_automate_and_query_dormant(
      self,
  ) -> None:
    """maintain_scars supports automation_prompt, lifecycle saves, automate, and --scars=dormant."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "maint.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      cur = conn.cursor()
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0501",
          title="Active Maint Scar",
          lifecycle="active",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0502",
          title="Dormant Maint Scar",
          graduation_status="Dormant (Model-Superseded)",
          lifecycle="dormant",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0503",
          title="Automated Maint Scar",
          graduation_status="Graduated (Enforced)",
          lifecycle="automated",
          enforced_by="lib/guards/ast_scrub.py",
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0504",
          title="Hybrid Maint Scar",
          lifecycle="hybrid",
          enforced_by="lib/guards/output_limit_guard.py",
      )
      cur.execute(
          "UPDATE scars SET vetted = 0 WHERE id = 'SCAR-TEST-0501'"
      )
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      conn.commit()
      conn.close()

      # 1. pending emits automation_prompt with D < N * C
      pend_out = io.StringIO()
      pend_err = io.StringIO()
      rc = MaintainScarsScript().execute(
          args=["pending", "--db-path", db_path],
          stdout=pend_out,
          stderr=pend_err,
      )
      self.assertEqual(rc, 0, pend_err.getvalue())
      pend_data = json.loads(pend_out.getvalue())
      self.assertEqual(pend_data["automation_prompt"]["formula"], "D < N * C")
      self.assertNotIn("graduation_prompt", pend_data)
      self.assertEqual(
          pend_data["unvetted_complete"][0]["lifecycle"], "active"
      )

      # 2. query --scars=dormant returns dormant rows only
      q_out = io.StringIO()
      q_err = io.StringIO()
      rc = MaintainScarsScript().execute(
          args=["query", "--db-path", db_path, "--scars=dormant"],
          stdout=q_out,
          stderr=q_err,
      )
      self.assertEqual(rc, 0, q_err.getvalue())
      q_data = json.loads(q_out.getvalue())
      self.assertEqual(q_data["lifecycle"], "dormant")
      self.assertEqual(
          [s["id"] for s in q_data["scars"]], ["SCAR-TEST-0502"]
      )

      # query --scars=all returns active, hybrid, dormant, and automated
      q_all_out = io.StringIO()
      rc = MaintainScarsScript().execute(
          args=["query", "--db-path", db_path, "--scars=all"],
          stdout=q_all_out,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      self.assertEqual(
          sorted(s["id"] for s in json.loads(q_all_out.getvalue())["scars"]),
          [
              "SCAR-TEST-0501",
              "SCAR-TEST-0502",
              "SCAR-TEST-0503",
              "SCAR-TEST-0504",
          ],
      )

      # query --scars=hybrid returns hybrid rows only
      q_hyb_out = io.StringIO()
      rc = MaintainScarsScript().execute(
          args=["query", "--db-path", db_path, "--scars=hybrid"],
          stdout=q_hyb_out,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      self.assertEqual(
          [s["id"] for s in json.loads(q_hyb_out.getvalue())["scars"]],
          ["SCAR-TEST-0504"],
      )

      # 3. validate rejects lifecycle='graduated' without enforced_by
      bad_json = os.path.join(tmpdir, "bad_grad.json")
      with open(bad_json, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "id": "SCAR-TEST-0501",
                "wound": "Simple wound.",
                "trap": "Simple trap.",
                "circuit_breaker": "",
                "reflex": "Simple reflex.",
                "socratic_probe": "Did you verify the lifecycle guard?",
                "keywords": ["lifecycle", "guard", "testing", "sqlite", "check"],
                "active": 1,
                "vetted": 1,
                "override": 0,
                "override_notes": None,
                "lifecycle": "graduated",
                "enforced_by": "",
            },
            fh,
        )
      val_out = io.StringIO()
      rc = MaintainScarsScript().execute(
          args=["validate", "--db-path", db_path, "--input", bad_json],
          stdout=val_out,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 1)
      self.assertFalse(json.loads(val_out.getvalue())["valid"])

      # 4. automate subcommand evaluates D < N * C and flips scar out of hot queries
      g_out = io.StringIO()
      g_err = io.StringIO()
      rc = MaintainScarsScript().execute(
          args=[
              "automate",
              "--db-path",
              db_path,
              "--id",
              "SCAR-TEST-0501",
              "--enforced-by",
              "lib/guards/turn_boundary.py",
              "--d-cost",
              "5",
              "--n-runs",
              "30",
              "--c-cost",
              "0.5",
          ],
          stdout=g_out,
          stderr=g_err,
      )
      self.assertEqual(rc, 0, g_err.getvalue())
      g_data = json.loads(g_out.getvalue())
      self.assertEqual(g_data["id"], "SCAR-TEST-0501")
      self.assertEqual(g_data["lifecycle"], "automated")
      self.assertEqual(g_data["enforced_by"], "lib/guards/turn_boundary.py")
      self.assertTrue(g_data["assessment"]["shouldAutomate"])
      self.assertNotIn("shouldGraduate", g_data["assessment"])
      self.assertEqual(g_data["automation_prompt"]["formula"], "D < N * C")
      self.assertNotIn("graduation_prompt", g_data)

      # Legacy graduate subcommand is rejected explicitly (SCAR-TEST-0050)
      legacy_m_err = io.StringIO()
      legacy_m_rc = MaintainScarsScript().execute(
          args=[
              "graduate",
              "--db-path",
              db_path,
              "--id",
              "SCAR-TEST-0501",
              "--enforced-by",
              "lib/guards/turn_boundary.py",
          ],
          stdout=io.StringIO(),
          stderr=legacy_m_err,
      )
      self.assertNotEqual(legacy_m_rc, 0)
      self.assertIn("invalid choice: 'graduate'", legacy_m_err.getvalue())

      # Active query now returns empty; automated and legacy graduated queries return both automated scars
      self.assertEqual(
          query_scars(db_path, query="SCAR-TEST-0501", limit=5), []
      )
      for flag_val in ("automated", "graduated"):
        q_auto_out = io.StringIO()
        rc = MaintainScarsScript().execute(
            args=["query", "--db-path", db_path, f"--scars={flag_val}"],
            stdout=q_auto_out,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        q_auto_payload = json.loads(q_auto_out.getvalue())
        self.assertEqual(q_auto_payload["lifecycle"], "automated")
        self.assertEqual(
            sorted(s["id"] for s in q_auto_payload["scars"]),
            ["SCAR-TEST-0501", "SCAR-TEST-0503"],
        )

      # 5. automate --lifecycle hybrid transitions to hybrid and keeps scar in default queries
      h_out = io.StringIO()
      h_err = io.StringIO()
      rc_h = MaintainScarsScript().execute(
          args=[
              "automate",
              "--db-path",
              db_path,
              "--id",
              "SCAR-TEST-0501",
              "--lifecycle",
              "hybrid",
              "--enforced-by",
              "lib/guards/output_limit_guard.py",
          ],
          stdout=h_out,
          stderr=h_err,
      )
      self.assertEqual(rc_h, 0, h_err.getvalue())
      h_data = json.loads(h_out.getvalue())
      self.assertEqual(h_data["lifecycle"], "hybrid")
      self.assertEqual(
          h_data["enforced_by"], "lib/guards/output_limit_guard.py"
      )
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, query="SCAR-TEST-0501", limit=5)],
          ["SCAR-TEST-0501"],
      )


class TestBlockerAndBoundaryRegressions(unittest.TestCase):
  """Regression tests for Round 1 BLOCKER-1..3 and NBO-2..5 (GH-391)."""

  def test_blocker1_local_automation_survives_upstream_sync(self) -> None:
    """Automating an upstream scar via maintain_scars survives routine and changed syncs."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "grad_sync.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      cur = conn.cursor()
      raw_hash_v1 = compute_raw_fields_hash(
          "Raw wound.", "Raw trap.", "", "Raw reflex."
      )
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0601",
          title="Locally Graduated Upstream Scar",
          source="upstream",
          graduation_status="",
          lifecycle="active",
      )
      cur.execute(
          "UPDATE scars SET raw_hash = ? WHERE id = ?",
          (raw_hash_v1, "SCAR-TEST-0601"),
      )
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      conn.commit()
      conn.close()

      # Automate via MaintainScarsScript (leaves override=0)
      rc = MaintainScarsScript().execute(
          args=[
              "automate",
              "--db-path",
              db_path,
              "--id",
              "SCAR-TEST-0601",
              "--enforced-by",
              "lib/guards/ast_scrub.py",
          ],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)

      # Routine sync with identical upstream raw_hash and graduationStatus=''
      payload_same = {
          "scars": [{
              "id": "SCAR-TEST-0601",
              "title": "Locally Graduated Upstream Scar",
              "category": "TEST",
              "categorySlug": "test",
              "visibility": "public",
              "workflowPhases": ["Target 30: tdd"],
              "appliesWhen": "Testing",
              "graduationStatus": "",
              "wound": "Raw wound.",
              "trap": "Raw trap.",
              "circuitBreaker": "",
              "reflex": "Raw reflex.",
          }]
      }
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse(payload_same, etag='"etag-same"'),
      ):
        rc_sync = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_path],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
      self.assertEqual(rc_sync, 0)

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT lifecycle, enforced_by FROM scars WHERE id = 'SCAR-TEST-0601'"
      )
      self.assertEqual(cur.fetchone(), ("automated", "lib/guards/ast_scrub.py"))
      conn.close()
      self.assertEqual(
          query_scars(db_path, query="SCAR-TEST-0601", limit=5), []
      )

      # Upstream prose change also preserves local automation and emits a notice
      payload_changed = {
          "scars": [{
              "id": "SCAR-TEST-0601",
              "title": "Locally Graduated Upstream Scar",
              "category": "TEST",
              "categorySlug": "test",
              "visibility": "public",
              "workflowPhases": ["Target 30: tdd"],
              "appliesWhen": "Testing",
              "graduationStatus": "",
              "wound": "Updated raw wound.",
              "trap": "Raw trap.",
              "circuitBreaker": "",
              "reflex": "Raw reflex.",
          }]
      }
      sync_out = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse(payload_changed, etag='"etag-changed"'),
      ):
        rc_sync2 = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_path],
            stdout=sync_out,
            stderr=io.StringIO(),
        )
      self.assertEqual(rc_sync2, 0)
      self.assertIn("automated", sync_out.getvalue().lower())
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT lifecycle, enforced_by FROM scars WHERE id = 'SCAR-TEST-0601'"
      )
      self.assertEqual(cur.fetchone(), ("automated", "lib/guards/ast_scrub.py"))
      conn.close()

      # Transition to hybrid and verify upstream status change also preserves hybrid + enforced_by
      rc_hyb = MaintainScarsScript().execute(
          args=[
              "automate",
              "--db-path",
              db_path,
              "--id",
              "SCAR-TEST-0601",
              "--lifecycle",
              "hybrid",
              "--enforced-by",
              "lib/guards/output_limit_guard.py",
          ],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_hyb, 0)
      payload_status = {
          "scars": [{
              "id": "SCAR-TEST-0601",
              "title": "Locally Graduated Upstream Scar",
              "category": "TEST",
              "categorySlug": "test",
              "visibility": "public",
              "workflowPhases": ["Target 30: tdd"],
              "appliesWhen": "Testing",
              "graduationStatus": "Dormant (Model-Superseded)",
              "wound": "Updated raw wound.",
              "trap": "Raw trap.",
              "circuitBreaker": "",
              "reflex": "Raw reflex.",
          }]
      }
      sync_hyb_out = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse(payload_status, etag='"etag-hyb"'),
      ):
        rc_sync3 = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_path],
            stdout=sync_hyb_out,
            stderr=io.StringIO(),
        )
      self.assertEqual(rc_sync3, 0)
      self.assertIn("hybrid", sync_hyb_out.getvalue().lower())
      conn = sqlite3.connect(db_path)
      try:
        cur = conn.cursor()
        cur.execute(
            "SELECT lifecycle, enforced_by FROM scars WHERE id = 'SCAR-TEST-0601'"
        )
        self.assertEqual(
            cur.fetchone(), ("hybrid", "lib/guards/output_limit_guard.py")
        )
      finally:
        conn.close()

  def test_blocker2_reactivated_dormant_scar_persists_across_init_schema(
      self,
  ) -> None:
    """Reactivating an upstream dormant scar to active survives subsequent init_scars_db_schema calls."""
    conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(conn)
      cur = conn.cursor()
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0602",
          title="Reactivated Dormant Scar",
          source="upstream",
          graduation_status="Dormant (Model-Superseded)",
          lifecycle="active",
      )
      conn.commit()

      # Subsequent schema initialization on an already-migrated DB must NOT revert lifecycle
      init_scars_db_schema(conn)
      cur.execute("SELECT lifecycle FROM scars WHERE id = 'SCAR-TEST-0602'")
      self.assertEqual(cur.fetchone()[0], "active")
    finally:
      conn.close()

  def test_blocker3_reference_docs_include_tier_flag_on_automate_snippets(
      self,
  ) -> None:
    """Every scripts/scar_miner.py automate snippet in reference manuals includes --tier and uses automate terminology."""
    for rel_path in (
        "skills/makeflow/references/09_synthetic_scars_catalog.md",
        "skills/makeflow/references/12_request_history_ledger.md",
    ):
      full_path = os.path.join(_REPO_ROOT, rel_path)
      with open(full_path, "r", encoding="utf-8") as fh:
        content = fh.read()
      self.assertIn("scripts/scar_miner.py automate", content, rel_path)
      self.assertNotIn("scar_miner.py graduate", content, rel_path)
      self.assertNotIn("maintain_scars.py graduate", content, rel_path)
      self.assertNotIn("--graduated", content, rel_path)
      for line in content.splitlines():
        if "scripts/scar_miner.py automate" in line:
          self.assertIn("--tier", line, f"{rel_path} missing --tier: {line}")

    maint_doc = os.path.join(_REPO_ROOT, "docs", "scar-maintenance.md")
    with open(maint_doc, "r", encoding="utf-8") as fh:
      maint_text = fh.read()
    self.assertIn("automation_prompt", maint_text)
    self.assertIn("`automate --id <ID>", maint_text)
    self.assertIn("scar_miner.py automate", maint_text)
    self.assertIn("maintain_scars.py automate", maint_text)
    self.assertNotIn("graduation_prompt", maint_text)
    self.assertNotIn("scar_miner.py graduate", maint_text)
    self.assertNotIn("maintain_scars.py graduate", maint_text)
    self.assertIn("graduation_status", maint_text)

  def test_nbo2_miner_cli_lifecycle_active_overrides_json_file_dormant(
      self,
  ) -> None:
    """Explicit --lifecycle active overrides lifecycle='dormant' from --json-file."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "miner_override.db")
      json_path = os.path.join(tmpdir, "dormant_scar.json")
      with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "title": "Override Lifecycle Flag Test",
                "category": "SYS",
                "wound": "Old wound.",
                "trap": "Old trap.",
                "reflex": "Keep checks active.",
                "socratic_probe": "Did you keep checks active?",
                "lifecycle": "dormant",
            },
            fh,
        )
      out = io.StringIO()
      err = io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "save",
              "--tier",
              "custom",
              "--custom-db",
              db_path,
              "--json-file",
              json_path,
              "--lifecycle",
              "active",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertEqual(json.loads(out.getvalue())["lifecycle"], "active")

  def test_nbo3_mcp_whitespace_lifecycle_does_not_override_include_dormant(
      self,
  ) -> None:
    """Whitespace-only lifecycle in MCP workflow_query_scars behaves as None."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "mcp_ws.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      cur = conn.cursor()
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0603",
          title="Whitespace Lifecycle Dormant Guard",
          graduation_status="Dormant (Model-Superseded)",
          lifecycle="dormant",
      )
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      conn.commit()
      conn.close()

      resp = mcp_server.handle_tools_call(
          1,
          "workflow_query_scars",
          {
              "dbPath": db_path,
              "query": "lifecycle",
              "includeDormant": True,
              "lifecycle": "   ",
              "limit": 5,
              "refreshLoaded": True,
          },
      )
      self.assertFalse(resp["result"].get("isError"), resp)
      payload = json.loads(resp["result"]["content"][0]["text"])
      self.assertEqual([s["id"] for s in payload["scars"]], ["SCAR-TEST-0603"])

  def test_nbo5_boundary_crossover_partial_flags_save_lifecycle_and_tier_shadowing(
      self,
  ) -> None:
    """Boundary checks cover NaN/inf/zero, partial flags, maintain save, and multi-tier shadowing."""
    from lib.scars.schema import evaluate_automation_crossover

    for bad_val in (float("nan"), float("inf"), float("-inf")):
      with self.subTest(bad_val=bad_val):
        with self.assertRaises(ValueError):
          evaluate_automation_crossover(bad_val, 10, 1)
    self.assertTrue(evaluate_automation_crossover(0, 1, 1).should_automate)
    self.assertFalse(evaluate_automation_crossover(0, 0, 1).should_automate)

    with tempfile.TemporaryDirectory() as tmpdir:
      bundled_db = os.path.join(tmpdir, "bundled.db")
      local_db = os.path.join(tmpdir, "local.db")

      conn = sqlite3.connect(bundled_db)
      init_scars_db_schema(conn)
      cur = conn.cursor()
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0604",
          title="Active Bundled Scar",
          source="upstream",
          lifecycle="active",
      )
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      conn.commit()
      conn.close()

      # Partial D < N * C flags rejected on both CLIs
      self.assertNotEqual(
          MaintainScarsScript().execute(
              args=[
                  "automate",
                  "--db-path",
                  bundled_db,
                  "--id",
                  "SCAR-TEST-0604",
                  "--enforced-by",
                  "lib/guards/ast_scrub.py",
                  "--d-cost",
                  "5",
              ],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          0,
      )
      self.assertNotEqual(
          ScarMinerScript().execute(
              args=[
                  "automate",
                  "--tier",
                  "custom",
                  "--custom-db",
                  bundled_db,
                  "--id",
                  "SCAR-TEST-0604",
                  "--enforced-by",
                  "lib/guards/ast_scrub.py",
                  "--d-cost",
                  "5",
              ],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          0,
      )

      # Higher-precedence local graduated scar shadows lower-precedence active bundled scar
      upsert_scar(
          local_db,
          {
              "id": "SCAR-TEST-0604",
              "title": "Graduated Local Override",
              "category": "TEST",
              "wound": "Simple wound.",
              "trap": "Simple trap.",
              "reflex": "Simple reflex.",
              "socratic_probe": "Did you verify the lifecycle guard?",
              "lifecycle": "graduated",
              "enforced_by": "lib/guards/ast_scrub.py",
          },
      )
      self.assertEqual(
          query_scars([local_db, bundled_db], query="SCAR-TEST-0604", limit=5),
          [],
      )

      # MaintainScarsScript save persists lifecycle='graduated' + enforced_by atomically
      save_json = os.path.join(tmpdir, "save_grad.json")
      with open(save_json, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "id": "SCAR-TEST-0604",
                "wound": "Simple wound.",
                "trap": "Simple trap.",
                "circuit_breaker": "",
                "reflex": "Simple reflex.",
                "socratic_probe": "Did you verify the lifecycle guard?",
                "keywords": ["lifecycle", "guard", "testing", "sqlite", "check"],
                "active": 1,
                "vetted": 1,
                "override": 0,
                "override_notes": None,
                "lifecycle": "graduated",
                "enforced_by": "lib/guards/turn_boundary.py",
            },
            fh,
        )
      rc_save = MaintainScarsScript().execute(
          args=["save", "--db-path", bundled_db, "--input", save_json],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_save, 0)
      self.assertEqual(
          query_scars(bundled_db, query="SCAR-TEST-0604", limit=5), []
      )
      grad_hits = query_scars(
          bundled_db, query="SCAR-TEST-0604", lifecycle="graduated", limit=5
      )
      self.assertEqual(
          grad_hits[0]["enforcedBy"], "lib/guards/turn_boundary.py"
      )

  def test_nbo1_legacy_graduated_candidate_preserves_existing_enforced_by(
      self,
  ) -> None:
    """GH-531 NBO-1: Validating legacy lifecycle='graduated' on an automated scar preserves existing enforced_by."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy_validate.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0605",
            title="Existing Automated Scar",
            lifecycle="automated",
            enforced_by="lib/guards/ast_scrub.py",
        )
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      cand_json = os.path.join(tmpdir, "legacy_cand.json")
      with open(cand_json, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "id": "SCAR-TEST-0605",
                "wound": "Simple wound.",
                "trap": "Simple trap.",
                "circuit_breaker": "",
                "reflex": "Simple reflex.",
                "socratic_probe": "Did you verify the lifecycle guard?",
                "keywords": ["lifecycle", "guard", "testing", "sqlite", "check"],
                "active": 1,
                "vetted": 1,
                "override": 0,
                "override_notes": None,
                "lifecycle": "graduated",
            },
            fh,
        )

      val_out = io.StringIO()
      val_err = io.StringIO()
      rc = MaintainScarsScript().execute(
          args=["validate", "--db-path", db_path, "--input", cand_json],
          stdout=val_out,
          stderr=val_err,
      )
      self.assertEqual(rc, 0, val_out.getvalue() + val_err.getvalue())
      payload = json.loads(val_out.getvalue())
      self.assertEqual(payload["errors"], [])
      self.assertTrue(payload["valid"])
      self.assertEqual(payload["checked"], 1)


class TestSharedLifecycleAndAutomationHelpers(unittest.TestCase):
  """Direct hermetic unit tests for shared SQLite automation CRUD helpers (GH-523, GH-541)."""

  def test_automate_scar_in_db_updates_row_fts_vetted_meta_and_supports_vacuum_and_caller_conn(
      self,
  ) -> None:
    """automate_scar_in_db atomically automates rows, rebuilds FTS5, updates meta, and supports conn/vacuum."""
    from lib.scars.db import automate_scar_in_db

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "shared_grad.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0701",
            title="Shared Helper Automation Target",
            source="upstream",
            graduation_status="upstream-marker",
            lifecycle="active",
        )
        cur.execute(
            "UPDATE scars SET vetted = 0 WHERE id = 'SCAR-TEST-0701'"
        )
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      result = automate_scar_in_db(
          db_path,
          "SCAR-TEST-0701",
          "  lib/guards/ast_scrub.py  ",
          vacuum=True,
      )
      self.assertEqual(
          set(result.keys()),
          {"id", "db_path", "lifecycle", "enforced_by", "db_size_bytes"},
      )
      self.assertEqual(result["id"], "SCAR-TEST-0701")
      self.assertEqual(result["db_path"], os.path.abspath(db_path))
      self.assertEqual(result["lifecycle"], "automated")
      self.assertEqual(result["enforced_by"], "lib/guards/ast_scrub.py")
      self.assertGreater(result["db_size_bytes"], 0)

      check_conn = sqlite3.connect(db_path)
      try:
        cur = check_conn.cursor()
        cur.execute(
            "SELECT lifecycle, enforced_by, vetted, graduation_status "
            "FROM scars WHERE id = 'SCAR-TEST-0701'"
        )
        self.assertEqual(
            cur.fetchone(),
            ("automated", "lib/guards/ast_scrub.py", 1, "upstream-marker"),
        )
        cur.execute("SELECT value FROM meta WHERE key = 'db_size_bytes'")
        self.assertEqual(cur.fetchone()[0], str(result["db_size_bytes"]))
      finally:
        check_conn.close()

      self.assertEqual(
          query_scars(db_path, query="SCAR-TEST-0701", limit=5), []
      )
      auto_hits = query_scars(
          db_path, query="SCAR-TEST-0701", lifecycle="automated", limit=5
      )
      self.assertEqual([r["id"] for r in auto_hits], ["SCAR-TEST-0701"])
      self.assertEqual(auto_hits[0]["enforcedBy"], "lib/guards/ast_scrub.py")

      # Transitioning to hybrid via automate_scar_in_db keeps scar in default queries and sets vetted=1
      hybrid_res = automate_scar_in_db(
          db_path,
          "SCAR-TEST-0701",
          "lib/guards/output_limit_guard.py",
          lifecycle="hybrid",
      )
      self.assertEqual(hybrid_res["lifecycle"], "hybrid")
      self.assertEqual(
          hybrid_res["enforced_by"], "lib/guards/output_limit_guard.py"
      )
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, query="SCAR-TEST-0701", limit=5)],
          ["SCAR-TEST-0701"],
      )
      with self.assertRaises(ValueError):
        automate_scar_in_db(
            db_path,
            "SCAR-TEST-0701",
            "lib/guards/output_limit_guard.py",
            lifecycle="active",
        )

    # Caller-owned in-memory connection remains open after helper returns
    mem_conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(mem_conn)
      cur = mem_conn.cursor()
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0702",
          title="Caller Owned Connection Target",
          lifecycle="active",
      )
      cur.execute("UPDATE scars SET vetted = 0 WHERE id = 'SCAR-TEST-0702'")
      enrich_scars_cursor(cur)
      populate_scars_fts(cur)
      mem_conn.commit()

      mem_res = automate_scar_in_db(
          ":memory:",
          "SCAR-TEST-0702",
          "lib/guards/turn_boundary.py",
          conn=mem_conn,
      )
      self.assertEqual(mem_res["id"], "SCAR-TEST-0702")
      self.assertEqual(mem_res["db_path"], ":memory:")
      self.assertEqual(mem_res["lifecycle"], "automated")
      self.assertEqual(mem_res["enforced_by"], "lib/guards/turn_boundary.py")
      self.assertEqual(mem_res["db_size_bytes"], 0)

      cur.execute(
          "SELECT lifecycle, enforced_by, vetted FROM scars WHERE id = 'SCAR-TEST-0702'"
      )
      self.assertEqual(
          cur.fetchone(), ("automated", "lib/guards/turn_boundary.py", 1)
      )
    finally:
      mem_conn.close()

  def test_automate_scar_in_db_rejects_missing_id_invalid_enforced_by_and_invalid_path(
      self,
  ) -> None:
    """automate_scar_in_db raises actionable ValueErrors without mutating the DB."""
    from lib.scars.db import automate_scar_in_db

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "grad_errors.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0703",
            title="Guard Unchanged On Errors",
            lifecycle="active",
        )
        cur.execute("UPDATE scars SET vetted = 0 WHERE id = 'SCAR-TEST-0703'")
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      with self.assertRaisesRegex(ValueError, "does not exist"):
        automate_scar_in_db(
            db_path, "SCAR-TEST-9999", "lib/guards/ast_scrub.py"
        )

      for bad_enforced in ("", "   ", None, "line1\nline2", 123):
        with self.subTest(bad_enforced=bad_enforced):
          with self.assertRaisesRegex(ValueError, "enforced_by"):
            automate_scar_in_db(db_path, "SCAR-TEST-0703", bad_enforced)  # type: ignore[arg-type]

      with self.assertRaisesRegex(ValueError, "not found"):
        automate_scar_in_db(
            os.path.join(tmpdir, "missing.db"),
            "SCAR-TEST-0703",
            "lib/guards/ast_scrub.py",
        )

      with self.assertRaisesRegex(ValueError, "db_path"):
        automate_scar_in_db("", "SCAR-TEST-0703", "lib/guards/ast_scrub.py")

      with self.assertRaisesRegex(ValueError, "Scar ID"):
        automate_scar_in_db(db_path, "   ", "lib/guards/ast_scrub.py")

      verify_conn = sqlite3.connect(db_path)
      try:
        cur = verify_conn.cursor()
        cur.execute(
            "SELECT lifecycle, enforced_by, vetted FROM scars WHERE id = 'SCAR-TEST-0703'"
        )
        self.assertEqual(cur.fetchone(), ("active", None, 0))
      finally:
        verify_conn.close()

  def test_automate_scar_in_db_rolls_back_atomically_when_fts_rebuild_fails(
      self,
  ) -> None:
    """If scars_fts rebuild fails, the SQLite UPDATE rolls back atomically on owned and caller conns."""
    from lib.scars.db import automate_scar_in_db

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "grad_rollback.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0704",
            title="Rollback Integrity Guard",
            lifecycle="active",
        )
        cur.execute("UPDATE scars SET vetted = 0 WHERE id = 'SCAR-TEST-0704'")
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      with mock.patch(
          "lib.scars.indexing.populate_scars_fts",
          side_effect=sqlite3.OperationalError("simulated fts rebuild error"),
      ):
        with self.assertRaisesRegex(
            sqlite3.OperationalError, "simulated fts rebuild error"
        ):
          automate_scar_in_db(
              db_path, "SCAR-TEST-0704", "lib/guards/ast_scrub.py"
          )

      check_conn = sqlite3.connect(db_path)
      try:
        cur = check_conn.cursor()
        cur.execute(
            "SELECT lifecycle, enforced_by, vetted FROM scars WHERE id = 'SCAR-TEST-0704'"
        )
        self.assertEqual(cur.fetchone(), ("active", None, 0))

        # Also verify atomic rollback when caller passes an open connection
        with mock.patch(
            "lib.scars.indexing.populate_scars_fts",
            side_effect=sqlite3.OperationalError("caller conn fts error"),
        ):
          with self.assertRaisesRegex(
              sqlite3.OperationalError, "caller conn fts error"
          ):
            automate_scar_in_db(
                db_path,
                "SCAR-TEST-0704",
                "lib/guards/ast_scrub.py",
                conn=check_conn,
            )
        self.assertFalse(check_conn.in_transaction)
        cur.execute(
            "SELECT lifecycle, enforced_by, vetted FROM scars WHERE id = 'SCAR-TEST-0704'"
        )
        self.assertEqual(cur.fetchone(), ("active", None, 0))
      finally:
        check_conn.close()

  def test_set_scar_lifecycle_in_db_transitions_non_automated_states_preserving_vetted(
      self,
  ) -> None:
    """set_scar_lifecycle_in_db supports dormant/active transitions without overwriting vetted."""
    from lib.scars.db import set_scar_lifecycle_in_db

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "lifecycle_transition.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0705",
            title="Dormant Transition Guard",
            lifecycle="active",
        )
        cur.execute("UPDATE scars SET vetted = 0 WHERE id = 'SCAR-TEST-0705'")
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      res = set_scar_lifecycle_in_db(db_path, "SCAR-TEST-0705", "dormant")
      self.assertEqual(res["lifecycle"], "dormant")
      self.assertIsNone(res["enforced_by"])

      check_conn = sqlite3.connect(db_path)
      try:
        cur = check_conn.cursor()
        cur.execute(
            "SELECT lifecycle, enforced_by, vetted FROM scars WHERE id = 'SCAR-TEST-0705'"
        )
        self.assertEqual(cur.fetchone(), ("dormant", None, 0))
      finally:
        check_conn.close()

      self.assertEqual(
          query_scars(
              db_path, query="SCAR-TEST-0705", include_dormant=False, limit=5
          ),
          [],
      )
      self.assertEqual(
          [
              r["id"]
              for r in query_scars(
                  db_path, query="SCAR-TEST-0705", include_dormant=True, limit=5
              )
          ],
          ["SCAR-TEST-0705"],
      )
      self.assertEqual(
          [
              r["id"]
              for r in query_scars(
                  db_path, query="SCAR-TEST-0705", lifecycle="dormant", limit=5
              )
          ],
          ["SCAR-TEST-0705"],
      )

      with self.assertRaisesRegex(ValueError, "enforced_by"):
        set_scar_lifecycle_in_db(
            db_path,
            "SCAR-TEST-0705",
            "active",
            enforced_by="lib/guards/ast_scrub.py",
        )

  def test_automate_scar_in_db_repopulates_stale_fts_and_handles_absent_fts_table(
      self,
  ) -> None:
    """automate_scar_in_db repopulates a stale scars_fts index and handles absent scars_fts cleanly (NBO-1)."""
    from lib.scars.db import automate_scar_in_db

    # 1. Non-mocked happy path starting from a stale scars_fts table (sibling row present so init_scars_db_schema skips backfill)
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "stale_fts.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0706",
            title="Stale FTS Repopulation Target",
            lifecycle="active",
        )
        _insert_complete_row(
            cur,
            scar_id="SCAR-TEST-0708",
            title="Unrelated Sibling Anchor",
            lifecycle="active",
        )
        cur.execute("UPDATE scars SET vetted = 0 WHERE id = 'SCAR-TEST-0706'")
        enrich_scars_cursor(cur)
        populate_scars_fts(cur)
        # Delete only the target scar from scars_fts so scars_fts is non-empty yet stale
        cur.execute("DELETE FROM scars_fts WHERE id = 'SCAR-TEST-0706'")
        conn.commit()
        cur.execute("SELECT COUNT(*) FROM scars_fts")
        self.assertEqual(cur.fetchone()[0], 1)
        cur.execute(
            "SELECT id FROM scars_fts WHERE scars_fts MATCH 'repopulation'"
        )
        self.assertEqual(cur.fetchall(), [])
      finally:
        conn.close()

      res = automate_scar_in_db(
          db_path, "SCAR-TEST-0706", "lib/guards/ast_scrub.py"
      )
      self.assertEqual(res["lifecycle"], "automated")
      self.assertEqual(res["enforced_by"], "lib/guards/ast_scrub.py")

      check_conn = sqlite3.connect(db_path)
      try:
        cur = check_conn.cursor()
        cur.execute("SELECT COUNT(*) FROM scars_fts")
        self.assertEqual(cur.fetchone()[0], 2)
        cur.execute(
            "SELECT id FROM scars_fts WHERE scars_fts MATCH 'repopulation'"
        )
        self.assertEqual(cur.fetchall(), [("SCAR-TEST-0706",)])
      finally:
        check_conn.close()

      # Default hot query excludes automated scar; automated FTS query finds repopulated entry
      self.assertEqual(
          query_scars(db_path, query="repopulation", limit=5), []
      )
      auto_hits = query_scars(
          db_path, query="repopulation", lifecycle="automated", limit=5
      )
      self.assertEqual([r["id"] for r in auto_hits], ["SCAR-TEST-0706"])
      self.assertEqual(auto_hits[0]["enforcedBy"], "lib/guards/ast_scrub.py")

    # 2. Caller-owned connection without scars_fts exercises the has_fts5=False branch
    mem_conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(mem_conn)
      cur = mem_conn.cursor()
      _insert_complete_row(
          cur,
          scar_id="SCAR-TEST-0707",
          title="No FTS5 Branch Target",
          lifecycle="active",
      )
      cur.execute("UPDATE scars SET vetted = 0 WHERE id = 'SCAR-TEST-0707'")
      cur.execute("DROP TABLE scars_fts")
      mem_conn.commit()

      no_fts_res = automate_scar_in_db(
          ":memory:",
          "SCAR-TEST-0707",
          "lib/guards/turn_boundary.py",
          conn=mem_conn,
      )
      self.assertEqual(no_fts_res["lifecycle"], "automated")
      self.assertEqual(no_fts_res["enforced_by"], "lib/guards/turn_boundary.py")

      cur.execute(
          "SELECT lifecycle, enforced_by, vetted FROM scars WHERE id = 'SCAR-TEST-0707'"
      )
      self.assertEqual(
          cur.fetchone(), ("automated", "lib/guards/turn_boundary.py", 1)
      )
      cur.execute(
          "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars_fts'"
      )
      self.assertIsNone(cur.fetchone())
    finally:
      mem_conn.close()

  def test_both_cli_automate_paths_delegate_to_shared_helper_with_atomic_rollback_and_vetted(
      self,
  ) -> None:
    """Both MaintainScarsScript and ScarMinerScript automate via lib.scars.indexing with atomic rollback."""
    with tempfile.TemporaryDirectory() as tmpdir:
      maint_db = os.path.join(tmpdir, "maint_delegate.db")
      miner_db = os.path.join(tmpdir, "miner_delegate.db")

      for db_path, sid in (
          (maint_db, "SCAR-TEST-0710"),
          (miner_db, "SCAR-TEST-0711"),
      ):
        conn = sqlite3.connect(db_path)
        try:
          init_scars_db_schema(conn)
          cur = conn.cursor()
          _insert_complete_row(
              cur,
              scar_id=sid,
              title=f"Delegate Target {sid}",
              lifecycle="active",
          )
          cur.execute("UPDATE scars SET vetted = 0 WHERE id = ?", (sid,))
          enrich_scars_cursor(cur)
          populate_scars_fts(cur)
          conn.commit()
        finally:
          conn.close()

      # 1. Both CLIs hit lib.scars.indexing.populate_scars_fts and roll back on failure
      with mock.patch(
          "lib.scars.indexing.populate_scars_fts",
          side_effect=sqlite3.OperationalError("shared fts failure"),
      ):
        m_err = io.StringIO()
        m_rc = MaintainScarsScript().execute(
            args=[
                "automate",
                "--db-path",
                maint_db,
                "--id",
                "SCAR-TEST-0710",
                "--enforced-by",
                "lib/guards/ast_scrub.py",
            ],
            stdout=io.StringIO(),
            stderr=m_err,
        )
        self.assertEqual(m_rc, 1)
        self.assertIn("shared fts failure", m_err.getvalue())

        r_err = io.StringIO()
        r_rc = ScarMinerScript().execute(
            args=[
                "automate",
                "--tier",
                "custom",
                "--custom-db",
                miner_db,
                "--id",
                "SCAR-TEST-0711",
                "--enforced-by",
                "lib/guards/ast_scrub.py",
            ],
            stdout=io.StringIO(),
            stderr=r_err,
        )
        self.assertNotEqual(r_rc, 0)
        self.assertIn("shared fts failure", r_err.getvalue())

      # Both rows must remain completely unchanged after rollback
      for db_path, sid in (
          (maint_db, "SCAR-TEST-0710"),
          (miner_db, "SCAR-TEST-0711"),
      ):
        conn = sqlite3.connect(db_path)
        try:
          cur = conn.cursor()
          cur.execute(
              "SELECT lifecycle, enforced_by, vetted FROM scars WHERE id = ?",
              (sid,),
          )
          self.assertEqual(cur.fetchone(), ("active", None, 0))
        finally:
          conn.close()

      # 2. Both CLIs succeed, set vetted=1, and preserve their distinct JSON contracts
      m_out = io.StringIO()
      m_err = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              args=[
                  "automate",
                  "--db-path",
                  maint_db,
                  "--id",
                  "SCAR-TEST-0710",
                  "--enforced-by",
                  "lib/guards/ast_scrub.py",
                  "--no-vacuum",
              ],
              stdout=m_out,
              stderr=m_err,
          ),
          0,
          m_err.getvalue(),
      )
      m_payload = json.loads(m_out.getvalue())
      self.assertEqual(m_payload["id"], "SCAR-TEST-0710")
      self.assertEqual(m_payload["lifecycle"], "automated")
      self.assertEqual(m_payload["enforced_by"], "lib/guards/ast_scrub.py")
      self.assertEqual(m_payload["automation_prompt"]["formula"], "D < N * C")
      self.assertGreater(m_payload["db_size_bytes"], 0)

      r_out = io.StringIO()
      r_err = io.StringIO()
      self.assertEqual(
          ScarMinerScript().execute(
              args=[
                  "automate",
                  "--tier",
                  "custom",
                  "--custom-db",
                  miner_db,
                  "--id",
                  "SCAR-TEST-0711",
                  "--enforced-by",
                  "lib/guards/turn_boundary.py",
              ],
              stdout=r_out,
              stderr=r_err,
          ),
          0,
          r_err.getvalue(),
      )
      r_payload = json.loads(r_out.getvalue())
      self.assertEqual(r_payload["scarId"], "SCAR-TEST-0711")
      self.assertEqual(r_payload["lifecycle"], "automated")
      self.assertEqual(r_payload["enforcedBy"], "lib/guards/turn_boundary.py")
      self.assertEqual(r_payload["tier"], "custom")
      self.assertEqual(r_payload["automationPrompt"]["formula"], "D < N * C")

      for db_path, sid, expected_enforcer in (
          (maint_db, "SCAR-TEST-0710", "lib/guards/ast_scrub.py"),
          (miner_db, "SCAR-TEST-0711", "lib/guards/turn_boundary.py"),
      ):
        conn = sqlite3.connect(db_path)
        try:
          cur = conn.cursor()
          cur.execute(
              "SELECT lifecycle, enforced_by, vetted FROM scars WHERE id = ?",
              (sid,),
          )
          self.assertEqual(cur.fetchone(), ("automated", expected_enforcer, 1))
        finally:
          conn.close()

  def test_scar_arch_0001_override_requires_factoring_data_source_crud_paths(
      self,
  ) -> None:
    """Bundled SCAR-ARCH-0001 override mandates factoring duplicate data source CRUD paths regardless of count (GH-523)."""
    from lib.scars.upstream_json import validate_upstream_scar_json_record

    scar_json_path = os.path.join(
        _REPO_ROOT,
        "skills",
        "makeflow",
        "data",
        "scars_upstream",
        "universal",
        "SCAR-ARCH-0001.json",
    )
    upstream_dir = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_upstream"
    )
    with open(scar_json_path, "r", encoding="utf-8") as fh:
      record = json.load(fh)

    self.assertEqual(record["override"], 1)
    self.assertEqual(record["vetted"], 1)
    self.assertTrue(str(record.get("override_notes") or "").strip())
    self.assertEqual(
        validate_upstream_scar_json_record(
            record, file_path=scar_json_path, upstream_dir=upstream_dir
        ),
        [],
    )

    bundled_db = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    hits = query_scars(bundled_db, query="SCAR-ARCH-0001", limit=5)
    self.assertEqual([r["id"] for r in hits], ["SCAR-ARCH-0001"])
    self.assertIn("data source CRUD", hits[0]["reflex"])
    self.assertIn("regardless of caller count", hits[0]["reflex"])
    self.assertIn("CRUD", hits[0]["socratic_probe"])


class TestAutomationExposureThresholdConfig(unittest.TestCase):
  """Tests scars.automationExposureThreshold defaults, cascade, and env validation."""

  def test_threshold_defaults_facade_parity_and_config_manifests(self) -> None:
    """Default threshold is 3 across defaults.py, lib.config facade, default_config.json, and example."""
    import lib.config as cfg
    from lib.config import defaults

    self.assertEqual(defaults.DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD, 3)
    self.assertEqual(
        defaults.SCARS_AUTOMATION_EXPOSURE_THRESHOLD_ENV_VAR,
        "MAKEFILE_WORKFLOW_SCARS_AUTOMATION_EXPOSURE_THRESHOLD",
    )
    self.assertIs(
        cfg.DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD,
        defaults.DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD,
    )
    self.assertIs(
        cfg.SCARS_AUTOMATION_EXPOSURE_THRESHOLD_ENV_VAR,
        defaults.SCARS_AUTOMATION_EXPOSURE_THRESHOLD_ENV_VAR,
    )
    self.assertEqual(
        defaults.DEFAULT_WORKFLOW_CONFIG["scars"]["automationExposureThreshold"],
        3,
    )
    for rel_path in ("default_config.json", os.path.join(".workflow", "config.json.example")):
      with open(os.path.join(_REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertEqual(data["scars"]["automationExposureThreshold"], 3)

  def test_threshold_cascades_across_files_and_env_with_strict_validation(
      self,
  ) -> None:
    """Config cascade honors positive integers and falls back to 3 on bool, zero, negative, or garbage."""
    from lib.config.agent_paths import AgentPathRegistry, PathContext
    from lib.config.loader import WorkflowConfigLoader

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "ws")
      os.makedirs(fake_home)
      os.makedirs(os.path.join(ws_dir, ".workflow"))

      ctx = PathContext(workspace_dir=ws_dir, agent="gemini", home_dir=fake_home)
      default_cfg = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
      self.assertEqual(default_cfg["scars"]["automationExposureThreshold"], 3)

      # User-global override
      profile = AgentPathRegistry(home_dir=fake_home).get_profile("gemini")
      os.makedirs(os.path.dirname(profile.global_config_path), exist_ok=True)
      with open(profile.global_config_path, "w", encoding="utf-8") as fh:
        json.dump({"scars": {"automationExposureThreshold": 5}}, fh)
      global_cfg = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
      self.assertEqual(global_cfg["scars"]["automationExposureThreshold"], 5)

      # Project-local override beats user-global
      local_cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"scars": {"automationExposureThreshold": 7}}, fh)
      local_cfg = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
      self.assertEqual(local_cfg["scars"]["automationExposureThreshold"], 7)

      # Env override beats project-local
      env_cfg = WorkflowConfigLoader(
          context=ctx,
          env={"MAKEFILE_WORKFLOW_SCARS_AUTOMATION_EXPOSURE_THRESHOLD": "2"},
      ).resolve_workflow_config()
      self.assertEqual(env_cfg["scars"]["automationExposureThreshold"], 2)
      self.assertIn(
          "MAKEFILE_WORKFLOW_SCARS_AUTOMATION_EXPOSURE_THRESHOLD=2",
          env_cfg["envOverrides"],
      )

      # Invalid env values leave project-local value intact
      for bad_env in ("0", "-1", "true", "abc", "\u0663"):
        with self.subTest(bad_env=bad_env):
          kept = WorkflowConfigLoader(
              context=ctx,
              env={"MAKEFILE_WORKFLOW_SCARS_AUTOMATION_EXPOSURE_THRESHOLD": bad_env},
          ).resolve_workflow_config()
          self.assertEqual(kept["scars"]["automationExposureThreshold"], 7)

      # Invalid file values (bool, 0, negative, string) fall back to 3
      for bad_file in (True, False, 0, -2, "invalid", None):
        with self.subTest(bad_file=bad_file):
          with open(local_cfg_path, "w", encoding="utf-8") as fh:
            json.dump({"scars": {"automationExposureThreshold": bad_file}}, fh)
          fb = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
          self.assertEqual(fb["scars"]["automationExposureThreshold"], 3)


class TestSessionAutomationEvaluatorAndClassifier(unittest.TestCase):
  """Tests lib/scars/automation.py threshold filtering, fail-closed lookup, lifecycle exclusion, and classification."""

  def test_lib_automation_module_has_no_shebang_and_resolves_threshold(self) -> None:
    """lib/scars/automation.py obeys SCAR-ARCH-0005 and validates threshold overrides strictly."""
    from lib.scars.automation import resolve_automation_exposure_threshold

    mod_path = os.path.join(_REPO_ROOT, "lib", "scars", "automation.py")
    with open(mod_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))

    self.assertEqual(resolve_automation_exposure_threshold(), 3)
    self.assertEqual(
        resolve_automation_exposure_threshold(
            {"scars": {"automationExposureThreshold": 5}}
        ),
        5,
    )
    self.assertEqual(
        resolve_automation_exposure_threshold(
            {"scars": {"automationExposureThreshold": 5}}, override=2
        ),
        2,
    )
    for bad_override in (0, -3, True, False, "2"):
      with self.subTest(bad_override=bad_override):
        with self.assertRaises(ValueError):
          resolve_automation_exposure_threshold(override=bad_override)  # type: ignore[arg-type]

  def test_classify_enforcement_mechanisms_covers_semgrep_ast_linter_and_hook(
      self,
  ) -> None:
    """Enforcement classifier maps Python/Bash/workflow scars to deterministic checks with tier-aware hints."""
    from lib.scars.automation import classify_enforcement_mechanisms

    py_sec = classify_enforcement_mechanisms(
        scar_id="SCAR-LANG-PYTHON-SEC-0099",
        category="SEC",
        languages=("python",),
        title="Avoid insecure yaml.load calls",
        reflex="Use yaml.safe_load instead of yaml.load.",
        source_tier="bundled",
    )
    py_mechs = [opt.mechanism for opt in py_sec]
    self.assertIn("semgrep", py_mechs)
    self.assertIn("ast_check", py_mechs)
    self.assertIn("linter", py_mechs)
    semgrep_opt = [opt for opt in py_sec if opt.mechanism == "semgrep"][0]
    self.assertIn(
        "skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0099.yaml",
        semgrep_opt.target_hint,
    )

    local_py = classify_enforcement_mechanisms(
        scar_id="SCAR-LOCAL-DB-0001",
        category="DB",
        languages=("python",),
        title="Validate DB URL",
        reflex="Check URL before connect.",
        source_tier="project",
    )
    local_semgrep = [opt for opt in local_py if opt.mechanism == "semgrep"][0]
    self.assertIn(
        ".workflow/rules/python/SCAR-LOCAL-DB-0001.yaml",
        local_semgrep.target_hint,
    )

    wf_git = classify_enforcement_mechanisms(
        scar_id="SCAR-LOCAL-GIT-0001",
        category="GIT",
        languages=("universal",),
        title="Block force push to protected branches",
        reflex="Halt any PreToolUse git push --force command before execution.",
        source_tier="project",
    )
    wf_mechs = [opt.mechanism for opt in wf_git]
    self.assertEqual(wf_mechs[0], "hook_script")

    sh_lint = classify_enforcement_mechanisms(
        scar_id="SCAR-LANG-BASH-SH-0009",
        category="SH",
        languages=("bash",),
        title="Quote shell variables in subshells",
        reflex="Quote every shell expansion.",
        source_tier="bundled",
    )
    sh_mechs = [opt.mechanism for opt in sh_lint]
    self.assertIn("linter", sh_mechs)
    self.assertIn("semgrep", sh_mechs)
    self.assertIn("hook_script", sh_mechs)

  def test_evaluator_excludes_enforced_legacy_inactive_and_fails_closed_on_missing_or_corrupt_db(
      self,
  ) -> None:
    """Evaluator handles active/dormant/user/custom tiers, excludes automated/hybrid/legacy/enforced_by/inactive, and fails closed on missing or corrupt DB rows."""
    from lib.scars.automation import (
        SessionAutomationEvaluator,
        render_automation_candidates_markdown,
    )
    from lib.scars.closeout import ExposedScarEntry

    with tempfile.TemporaryDirectory() as tmp_root:
      proj_db = os.path.join(tmp_root, "project_scars.db")
      user_db = os.path.join(tmp_root, "user_scars.db")
      custom_db = os.path.join(tmp_root, "custom_scars.db")
      bundled_db = os.path.join(tmp_root, "bundled_scars.db")
      corrupt_db = os.path.join(tmp_root, "corrupt_scars.db")

      with open(corrupt_db, "wb") as fh:
        fh.write(b"not a valid sqlite database file")

      conn_b = sqlite3.connect(bundled_db)
      try:
        init_scars_db_schema(conn_b)
        cur_b = conn_b.cursor()
        _insert_complete_row(
            cur_b,
            scar_id="SCAR-LANG-PYTHON-DB-0001",
            title="Close sqlite3 connections explicitly",
            lifecycle="active",
            languages='["python"]',
        )
        _insert_complete_row(
            cur_b,
            scar_id="SCAR-LANG-PYTHON-SEC-0001",
            title="Already automated scar",
            lifecycle="automated",
            enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
            languages='["python"]',
        )
        _insert_complete_row(
            cur_b,
            scar_id="SCAR-TOOL-0016",
            title="Already hybrid scar",
            lifecycle="hybrid",
            enforced_by="lib/guards/output_limit_guard.py",
        )
        _insert_complete_row(
            cur_b,
            scar_id="SCAR-WIRE-0001",
            title="Bundled active but locally automated",
            lifecycle="active",
        )
        _insert_complete_row(
            cur_b,
            scar_id="SCAR-ARCH-0099",
            title="Ignored inactive scar",
            active=0,
            lifecycle="active",
        )
        _insert_complete_row(
            cur_b,
            scar_id="SCAR-LEGACY-0001",
            title="Unmigrated legacy graduated scar",
            lifecycle="graduated",
            enforced_by="lib/guards/legacy_guard.py",
        )
        _insert_complete_row(
            cur_b,
            scar_id="SCAR-DORMANT-0001",
            title="Dormant non-enforced scar still exposed",
            lifecycle="dormant",
            languages='["python"]',
        )
        _insert_complete_row(
            cur_b,
            scar_id="SCAR-ENFORCED-0001",
            title="Active row carrying enforced_by reference",
            lifecycle="active",
            enforced_by="lib/guards/custom_guard.py",
        )
        conn_b.commit()
      finally:
        conn_b.close()

      conn_p = sqlite3.connect(proj_db)
      try:
        init_scars_db_schema(conn_p)
        cur_p = conn_p.cursor()
        _insert_complete_row(
            cur_p,
            scar_id="SCAR-LOCAL-DB-0001",
            title="Validate DB URL before connect",
            source="local",
            lifecycle="active",
            languages='["python"]',
        )
        _insert_complete_row(
            cur_p,
            scar_id="SCAR-WIRE-0001",
            title="Locally enforced override",
            source="local",
            lifecycle="automated",
            enforced_by="lib/guards/wire_guard.py",
        )
        _insert_complete_row(
            cur_p,
            scar_id="SCAR-LOCAL-API-0002",
            title="Below threshold local scar",
            source="local",
            lifecycle="active",
        )
        conn_p.commit()
      finally:
        conn_p.close()

      conn_u = sqlite3.connect(user_db)
      try:
        init_scars_db_schema(conn_u)
        cur_u = conn_u.cursor()
        _insert_complete_row(
            cur_u,
            scar_id="SCAR-USER-API-0001",
            title="Avoid bare HTTP requests",
            source="user",
            lifecycle="active",
            languages='["python"]',
        )
        conn_u.commit()
      finally:
        conn_u.close()

      conn_c = sqlite3.connect(custom_db)
      try:
        init_scars_db_schema(conn_c)
        cur_c = conn_c.cursor()
        _insert_complete_row(
            cur_c,
            scar_id="SCAR-CUSTOM-SEC-0001",
            title="Check custom tenant header",
            source="custom",
            lifecycle="active",
            languages='["python"]',
        )
        conn_c.commit()
      finally:
        conn_c.close()

      def _m(runs, cited=(), healthy=0, hotfix=0, a1=0):
        return {
            "runIds": frozenset(runs),
            "citedRunIds": frozenset(cited),
            "triggeredRunIds": frozenset(),
            "soakHealthy": healthy,
            "soakHotfix": hotfix,
            "soakRollback": 0,
            "soakPending": 0,
            "axis1Regressions": a1,
        }

      metrics = {
          ("SCAR-LOCAL-DB-0001", "project"): _m(("r1", "r2"), ("r1",), healthy=2),
          ("SCAR-USER-API-0001", "user"): _m(("r1", "r2"), healthy=2),
          ("SCAR-CUSTOM-SEC-0001", "custom"): _m(("r1", "r2"), healthy=2),
          ("SCAR-LANG-PYTHON-DB-0001", "bundled"): _m(
              ("r1", "r2", "r3"), ("r2", "r3"), healthy=2, hotfix=1, a1=1
          ),
          ("SCAR-DORMANT-0001", "bundled"): _m(("r1", "r2"), healthy=2),
          ("SCAR-LANG-PYTHON-SEC-0001", "bundled"): _m(("r1", "r2", "r3", "r4"), healthy=4),
          ("SCAR-TOOL-0016", "bundled"): _m(("r1", "r2", "r3"), healthy=3),
          ("SCAR-WIRE-0001", "bundled"): _m(("r1", "r2", "r3"), healthy=3),
          ("SCAR-ARCH-0099", "bundled"): _m(("r1", "r2", "r3"), healthy=3),
          ("SCAR-LEGACY-0001", "bundled"): _m(("r1", "r2", "r3"), healthy=3),
          ("SCAR-ENFORCED-0001", "bundled"): _m(("r1", "r2", "r3"), healthy=3),
          ("SCAR-PHANTOM-9999", "bundled"): _m(("r1", "r2", "r3"), healthy=3),
          ("SCAR-LOCAL-API-0002", "project"): _m(("r1",), healthy=1),
      }

      exposed = (
          ExposedScarEntry("SCAR-LOCAL-DB-0001", "project", "queried"),
          ExposedScarEntry("SCAR-USER-API-0001", "user", "queried"),
          ExposedScarEntry("SCAR-CUSTOM-SEC-0001", "custom", "queried"),
          ExposedScarEntry("SCAR-LANG-PYTHON-DB-0001", "bundled", "queried"),
          ExposedScarEntry("SCAR-DORMANT-0001", "bundled", "queried"),
          ExposedScarEntry("SCAR-LANG-PYTHON-SEC-0001", "bundled", "queried"),
          ExposedScarEntry("SCAR-TOOL-0016", "bundled", "queried"),
          ExposedScarEntry("SCAR-WIRE-0001", "bundled", "queried"),
          ExposedScarEntry("SCAR-ARCH-0099", "bundled", "queried"),
          ExposedScarEntry("SCAR-LEGACY-0001", "bundled", "queried"),
          ExposedScarEntry("SCAR-ENFORCED-0001", "bundled", "queried"),
          ExposedScarEntry("SCAR-PHANTOM-9999", "bundled", "queried"),
          ExposedScarEntry("SCAR-LOCAL-API-0002", "project", "queried"),
          ExposedScarEntry("SCAR-PROC-0102", "core-md", "cited"),
      )

      evaluator = SessionAutomationEvaluator(
          threshold=3,
          db_paths=(proj_db, user_db, custom_db, bundled_db),
          project_db=proj_db,
          user_db=user_db,
          bundled_db=bundled_db,
          telemetry_metrics=metrics,
      )
      report = evaluator.evaluate(
          exposed,
          cited_scar_ids=("SCAR-LOCAL-DB-0001", "SCAR-LANG-PYTHON-DB-0001"),
          current_run_id="r_current",
      )
      self.assertEqual(report.threshold, 3)
      self.assertEqual(report.excluded_enforced_count, 6)
      self.assertEqual(report.excluded_unresolved_count, 1)
      self.assertEqual(report.below_threshold_count, 1)
      self.assertEqual(
          [c.scar_id for c in report.candidates],
          [
              "SCAR-LANG-PYTHON-DB-0001",
              "SCAR-LOCAL-DB-0001",
              "SCAR-CUSTOM-SEC-0001",
              "SCAR-DORMANT-0001",
              "SCAR-USER-API-0001",
          ],
      )

      by_id = {c.scar_id: c for c in report.candidates}
      # Verify every crossoverContext sentence stays <= 25 words (NBO-4)
      for cand in report.candidates:
        for sentence in [s.strip() for s in cand.crossover_context.split(".") if s.strip()]:
          self.assertLessEqual(len(sentence.split()), 25, msg=sentence)

      self.assertEqual(by_id["SCAR-LANG-PYTHON-DB-0001"].n_exposed, 4)
      self.assertEqual(by_id["SCAR-LANG-PYTHON-DB-0001"].n_cited, 3)
      self.assertEqual(
          by_id["SCAR-LANG-PYTHON-DB-0001"].recommended_action_kind,
          "upstream_automation_proposal",
      )
      self.assertIn("SCAR-PROC-0108", by_id["SCAR-LANG-PYTHON-DB-0001"].recommended_action)
      self.assertEqual(by_id["SCAR-DORMANT-0001"].lifecycle, "dormant")

      self.assertEqual(by_id["SCAR-LOCAL-DB-0001"].recommended_action_kind, "local_automate")
      self.assertIn("scripts/scar_miner.py automate", by_id["SCAR-LOCAL-DB-0001"].recommended_action)
      self.assertNotIn("scar_miner.py graduate", by_id["SCAR-LOCAL-DB-0001"].recommended_action)
      self.assertIn("--tier project", by_id["SCAR-LOCAL-DB-0001"].recommended_action)
      self.assertEqual(by_id["SCAR-USER-API-0001"].recommended_action_kind, "local_automate")
      self.assertIn("scripts/scar_miner.py automate", by_id["SCAR-USER-API-0001"].recommended_action)
      self.assertIn("--tier user", by_id["SCAR-USER-API-0001"].recommended_action)
      self.assertEqual(by_id["SCAR-CUSTOM-SEC-0001"].recommended_action_kind, "local_automate")
      self.assertIn("scripts/scar_miner.py automate", by_id["SCAR-CUSTOM-SEC-0001"].recommended_action)
      self.assertIn("--tier custom", by_id["SCAR-CUSTOM-SEC-0001"].recommended_action)
      self.assertIn(custom_db, by_id["SCAR-CUSTOM-SEC-0001"].recommended_action)

      # BLOCKER-2: Corrupt/unreadable SQLite registry fails closed with zero candidates
      corrupt_eval = SessionAutomationEvaluator(
          threshold=1,
          db_paths=(corrupt_db,),
          bundled_db=corrupt_db,
          telemetry_metrics=metrics,
      )
      corrupt_report = corrupt_eval.evaluate(
          (ExposedScarEntry("SCAR-LANG-PYTHON-SEC-0001", "bundled", "queried"),),
          current_run_id="r_current",
      )
      self.assertEqual(corrupt_report.candidates, ())
      self.assertEqual(corrupt_report.excluded_unresolved_count, 1)
      self.assertEqual(corrupt_report.summary, "")
      self.assertEqual(render_automation_candidates_markdown(corrupt_report), "")

      # Re-evaluating with an already-recorded run_id does NOT double count
      report_idempotent = evaluator.evaluate(
          (ExposedScarEntry("SCAR-LOCAL-DB-0001", "project", "queried"),),
          cited_scar_ids=("SCAR-LOCAL-DB-0001",),
          current_run_id="r1",
      )
      self.assertEqual(report_idempotent.candidates, ())
      self.assertEqual(report_idempotent.below_threshold_count, 1)
      self.assertEqual(report_idempotent.summary, "")
      self.assertEqual(render_automation_candidates_markdown(report_idempotent), "")

  def test_pack_tier_inference_and_safe_pack_recommended_actions(self) -> None:
    """GH-884: Bundled and local packs infer pack-bundled/pack-local and never suggest --tier custom --custom-db."""
    from lib.scars.automation import (
        VALID_GLOBAL_AUTOMATION_TIERS,
        SessionAutomationEvaluator,
        _build_recommended_action,
        _infer_tier_from_db_path,
    )
    from lib.scars.closeout import ExposedScarEntry

    self.assertIn("pack-bundled", VALID_GLOBAL_AUTOMATION_TIERS)
    self.assertIn("pack-local", VALID_GLOBAL_AUTOMATION_TIERS)

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_plugin = os.path.join(tmp_root, "plugin_root")
      bundled_core_db = os.path.join(
          fake_plugin, "skills", "makeflow", "data", "scars_registry.db"
      )
      bundled_pack_dir = os.path.join(fake_plugin, "packs", "demo-bundled")
      bundled_pack_db = os.path.join(bundled_pack_dir, "scars_registry.db")
      private_pack_dir = os.path.join(tmp_root, "enterprise_packs", "acme")
      private_pack_db = os.path.join(private_pack_dir, "scars_registry.db")
      custom_db = os.path.join(tmp_root, "team_custom.db")
      for p in (bundled_core_db, bundled_pack_db, private_pack_db, custom_db):
        os.makedirs(os.path.dirname(p), exist_ok=True)
      with open(os.path.join(private_pack_dir, "pack.json"), "w", encoding="utf-8") as fh:
        fh.write('{"schemaVersion": 1, "id": "acme"}\n')

      def _seed_one(path: str, sid: str, title: str) -> None:
        conn = sqlite3.connect(path)
        try:
          init_scars_db_schema(conn)
          _insert_complete_row(
              conn.cursor(),
              scar_id=sid,
              title=title,
              lifecycle="active",
              languages='["python"]',
          )
          conn.commit()
        finally:
          conn.close()

      _seed_one(bundled_core_db, "SCAR-FW-REACT-STATE-0001", "Framework scar")
      _seed_one(bundled_pack_db, "SCAR-PACK-DEMO-0001", "Bundled pack scar")
      _seed_one(private_pack_db, "SCAR-PACK-ACME-0001", "Private pack scar")
      _seed_one(custom_db, "SCAR-CUSTOM-SEC-0001", "Custom DB scar")

      self.assertEqual(
          _infer_tier_from_db_path(
              bundled_pack_db,
              project_db=None,
              user_db=None,
              bundled_db=bundled_core_db,
              fallback="bundled",
              pack_databases=(bundled_pack_db, private_pack_db),
              plugin_root=fake_plugin,
          ),
          "pack-bundled",
      )
      self.assertEqual(
          _infer_tier_from_db_path(
              private_pack_db,
              project_db=None,
              user_db=None,
              bundled_db=bundled_core_db,
              fallback="bundled",
              pack_databases=(bundled_pack_db, private_pack_db),
              plugin_root=fake_plugin,
          ),
          "pack-local",
      )
      self.assertEqual(
          _infer_tier_from_db_path(
              custom_db,
              project_db=None,
              user_db=None,
              bundled_db=bundled_core_db,
              fallback="custom",
              pack_databases=(bundled_pack_db, private_pack_db),
              plugin_root=fake_plugin,
          ),
          "custom",
      )

      # Direct action checks
      b_kind, b_text = _build_recommended_action(
          "SCAR-PACK-DEMO-0001", "pack-bundled", bundled_pack_db
      )
      self.assertEqual(b_kind, "upstream_automation_proposal")
      self.assertIn("SCAR-PROC-0108", b_text)
      self.assertNotIn("--tier custom", b_text)
      self.assertNotIn("--custom-db", b_text)

      p_kind, p_text = _build_recommended_action(
          "SCAR-PACK-ACME-0001", "pack-local", private_pack_db
      )
      self.assertEqual(p_kind, "pack_source_rebuild")
      self.assertIn("scars/", p_text)
      self.assertIn("python3 scripts/scar_pack.py build", p_text)
      self.assertNotIn("--tier custom", p_text)
      self.assertNotIn("--custom-db", p_text)

      # Defense-in-depth: even if called with source_tier='custom' on a pack DB, never suggest --tier custom --custom-db
      _, safe_text = _build_recommended_action(
          "SCAR-PACK-ACME-0001", "custom", private_pack_db
      )
      self.assertIn("python3 scripts/scar_pack.py build", safe_text)
      self.assertNotIn("--tier custom", safe_text)
      self.assertNotIn("--custom-db", safe_text)

      # End-to-end evaluator including legacy ('bundled') telemetry merge for pack scar
      metrics = {
          ("SCAR-FW-REACT-STATE-0001", "bundled"): {
              "runIds": frozenset({"r1", "r2"}),
              "citedRunIds": frozenset({"r1"}),
              "triggeredRunIds": frozenset(),
              "soakHealthy": 2,
              "soakHotfix": 0,
              "soakRollback": 0,
              "soakPending": 0,
              "axis1Regressions": 0,
          },
          ("SCAR-PACK-DEMO-0001", "bundled"): {
              "runIds": frozenset({"r1", "r2"}),
              "citedRunIds": frozenset({"r1"}),
              "triggeredRunIds": frozenset(),
              "soakHealthy": 2,
              "soakHotfix": 0,
              "soakRollback": 0,
              "soakPending": 0,
              "axis1Regressions": 0,
          },
          ("SCAR-PACK-ACME-0001", "pack-local"): {
              "runIds": frozenset({"r1", "r2"}),
              "citedRunIds": frozenset(),
              "triggeredRunIds": frozenset(),
              "soakHealthy": 2,
              "soakHotfix": 0,
              "soakRollback": 0,
              "soakPending": 0,
              "axis1Regressions": 0,
          },
      }
      evaluator = SessionAutomationEvaluator(
          threshold=3,
          db_paths=(bundled_pack_db, private_pack_db, bundled_core_db, custom_db),
          bundled_db=bundled_core_db,
          pack_databases=(bundled_pack_db, private_pack_db),
          plugin_root=fake_plugin,
          telemetry_metrics=metrics,
      )
      report = evaluator.evaluate(
          (
              ExposedScarEntry("SCAR-FW-REACT-STATE-0001", "bundled", "queried"),
              ExposedScarEntry("SCAR-PACK-DEMO-0001", "pack-bundled", "queried"),
              ExposedScarEntry("SCAR-PACK-ACME-0001", "pack-local", "queried"),
          ),
          current_run_id="r3",
      )
      by_id = {c.scar_id: c for c in report.candidates}
      self.assertEqual(
          set(by_id.keys()),
          {
              "SCAR-FW-REACT-STATE-0001",
              "SCAR-PACK-DEMO-0001",
              "SCAR-PACK-ACME-0001",
          },
      )
      self.assertEqual(by_id["SCAR-FW-REACT-STATE-0001"].source_tier, "bundled")
      self.assertEqual(by_id["SCAR-PACK-DEMO-0001"].source_tier, "pack-bundled")
      self.assertEqual(by_id["SCAR-PACK-DEMO-0001"].n_exposed, 3)
      self.assertEqual(by_id["SCAR-PACK-ACME-0001"].source_tier, "pack-local")
      self.assertNotIn("--tier custom", by_id["SCAR-PACK-DEMO-0001"].recommended_action)
      self.assertNotIn("--tier custom", by_id["SCAR-PACK-ACME-0001"].recommended_action)
      self.assertIn("python3 scripts/scar_pack.py build", by_id["SCAR-PACK-ACME-0001"].recommended_action)


if __name__ == "__main__":
  unittest.main()

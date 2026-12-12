#!/usr/bin/env python3
"""Hermetic contract tests for four SQL domain scars (GH-439).

Verifies SCAR-DATA-0011, SCAR-DATA-0012, SCAR-DATA-0013, and SCAR-SEC-0014
in skills/makeflow/data/scars_registry.db using read-only SQLite URI opens
and isolated TemporaryDirectory copies (SCAR-TEST-08, SCAR-TEST-45,
SCAR-LANG-PYTHON-SYS-0005), plus MCP workflow_query_scars recall, upstream
sync preservation, and maintainer pending cleanliness.
"""

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import compute_raw_fields_hash, query_scars
from lib.scars.maintenance import MaintainScarsScript
from lib.scars.sync import SyncSyntheticScarsScript
import mcp.server as mcp_server

BUNDLED_DB = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
)
SQL_MIGRATIONS_MANUAL = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "sql_migrations.md"
)
SIX_PILLARS_MANUAL = os.path.join(
    REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "04_six_pillars_adversarial_review.md",
)

EXPECTED_MF_TARGETS = [15, 20, 30, 40]
FORBIDDEN_KEYWORD_FAILURE_WORDS = (
    "error",
    "bug",
    "leak",
    "deadlock",
    "crash",
    "fail",
)

SQL_SCAR_SPECS = (
    {
        "id": "SCAR-DATA-0011",
        "title": "Numeric Type Coercion on Database Aggregates and Decimals",
        "category": "DATA",
        "category_slug": "data",
        "fts_phrases": (
            "SQL SUM AVG aggregate query",
            "DECIMAL NUMERIC database column",
            "exact fixed-point Decimal financial math",
            "empty aggregate set NULL handling",
        ),
        "mcp_query": "SQL SUM AVG DECIMAL aggregate numeric coercion",
    },
    {
        "id": "SCAR-DATA-0012",
        "title": (
            "Nullability over Sentinel Dummy Values in Persistence Schemas "
            "and Analytics"
        ),
        "category": "DATA",
        "category_slug": "data",
        "fts_phrases": (
            "relational schema nullable column design",
            "magic numeric sentinel placeholder",
            "analytics AVG MIN NULL handling",
            "explicit SQL NULL measurement state",
        ),
        "mcp_query": "magic numeric sentinel placeholder explicit NULL schema",
    },
    {
        "id": "SCAR-DATA-0013",
        "title": "Application High-Watermarks vs Database Filter Thrashing",
        "category": "DATA",
        "category_slug": "data",
        "fts_phrases": (
            "incremental batch pipeline cursor",
            "persisted high-watermark progress tracking",
            "INSERT IGNORE ON CONFLICT DO NOTHING",
            "application dirty queue change log",
        ),
        "mcp_query": "high-watermark cursor batch pipeline ON CONFLICT DO NOTHING",
    },
    {
        "id": "SCAR-SEC-0014",
        "title": (
            "SQL Injection Prevention (Parameterized Queries and Identifier "
            "Allowlisting)"
        ),
        "category": "SEC",
        "category_slug": "sec",
        "fts_phrases": (
            "parameterized SQL query bind parameters",
            "dynamic SQL identifier static allowlist",
            "ORDER BY sort direction allowlisting",
            "SQL injection prevention",
        ),
        "mcp_query": "SQL injection parameterized query bind parameters allowlist",
    },
)


def _fetch_scar_row_readonly(db_path: str, scar_id: str):
  """Read one scar row from a SQLite registry using read-only URI mode.

  Args:
    db_path: Absolute path to the SQLite scars database file.
    scar_id: Canonical scar identifier to look up.

  Returns:
    Dictionary mapping column names to stored values, or None when absent.
  """
  conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
  try:
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM scars WHERE id = ?", (scar_id,))
    row = cur.fetchone()
    return dict(row) if row is not None else None
  finally:
    conn.close()


class _FakeHttpJsonResponse:
  """Minimal context-manager HTTP response double for mocked registry sync."""

  def __init__(self, payload, status: int = 200, etag: str = '"mock-sql4-etag"'):
    """Initialize fake HTTP response with JSON payload, status, and ETag.

    Args:
      payload: JSON-serializable object returned by read().
      status: HTTP status code integer.
      etag: Optional ETag header value.
    """
    self._body = json.dumps(payload).encode("utf-8")
    self.status = status
    self.headers = {"ETag": etag} if etag else {}

  def read(self) -> bytes:
    """Return encoded JSON response bytes."""
    return self._body

  def __enter__(self) -> "_FakeHttpJsonResponse":
    """Enter context manager returning this response double."""
    return self

  def __exit__(self, exc_type, exc, tb) -> bool:
    """Exit context manager without suppressing exceptions."""
    return False


class TestSqlDomainScarsSchemaAndManuals(unittest.TestCase):
  """Verify SQL scar schema rows, validators, and negative falsification (GH-439)."""

  def test_all_four_sql_scars_exist_with_valid_schema_and_curation_flags(
      self,
  ) -> None:
    """All four SQL scars exist as active vetted universal Makeflow rows."""
    self.assertTrue(os.path.isfile(BUNDLED_DB))
    validator = ScarCandidateValidator()

    for spec in SQL_SCAR_SPECS:
      scar_id = spec["id"]
      with self.subTest(scar_id=scar_id):
        row = _fetch_scar_row_readonly(BUNDLED_DB, scar_id)
        self.assertIsNotNone(
            row,
            f"{scar_id} must exist in skills/makeflow/data/scars_registry.db",
        )
        self.assertEqual(row["title"], spec["title"])
        self.assertEqual(row["source"], "makeflow")
        self.assertEqual(row["visibility"], "public")
        self.assertEqual(row["graduation_status"], "graduated")
        self.assertEqual(row["category"], spec["category"])
        self.assertEqual(row["category_slug"], spec["category_slug"])
        self.assertIsNone(row["ss_id"])
        self.assertIsNone(row["original_id"])
        self.assertEqual(row["active"], 1)
        self.assertEqual(row["vetted"], 1)
        self.assertEqual(row["override"], 0)
        self.assertIsNone(row["override_notes"])
        self.assertEqual(row["lifecycle"], "active")
        self.assertIsNone(row["enforced_by"])
        self.assertEqual(json.loads(row["languages"]), ["universal"])
        self.assertEqual(json.loads(row["mf_targets"]), EXPECTED_MF_TARGETS)
        self.assertTrue((row["applies_when"] or "").strip())
        self.assertTrue((row["circuit_breaker"] or "").strip())
        self.assertEqual(
            row["raw_hash"],
            compute_raw_fields_hash(
                row["raw_wound"],
                row["raw_trap"],
                row["raw_circuit_breaker"],
                row["raw_reflex"],
            ),
        )

        self.assertEqual(validator.validate(row), [])
        self.assertEqual(
            validate_socratic_probe(row["socratic_probe"], scar_id), []
        )

        keywords = json.loads(row["keywords"])
        self.assertEqual(validate_keywords(keywords, scar_id), [])
        self.assertGreaterEqual(len(keywords), 5)
        self.assertLessEqual(len(keywords), 10)
        for kw in keywords:
          kw_lower = kw.lower()
          for bad_word in FORBIDDEN_KEYWORD_FAILURE_WORDS:
            self.assertNotIn(
                bad_word,
                kw_lower,
                f"{scar_id} keyword '{kw}' must stay happy-path without '{bad_word}'",
            )

  def test_validators_reject_malformed_sql_scar_mutations(self) -> None:
    """Negative falsification confirms validators reject malformed mutations."""
    validator = ScarCandidateValidator()
    for spec in SQL_SCAR_SPECS:
      scar_id = spec["id"]
      with self.subTest(scar_id=scar_id):
        row = _fetch_scar_row_readonly(BUNDLED_DB, scar_id)
        self.assertIsNotNone(row)

        mutated_semicolon = dict(row)
        mutated_semicolon["wound"] = f"{row['wound']}; forbidden semicolon."
        self.assertNotEqual(validator.validate(mutated_semicolon), [])

        mutated_emdash = dict(row)
        mutated_emdash["reflex"] = f"{row['reflex']} \u2014 forbidden em-dash."
        self.assertNotEqual(validator.validate(mutated_emdash), [])

        self.assertNotEqual(
            validate_socratic_probe("Not a question.", scar_id), []
        )
        self.assertNotEqual(validate_keywords([], scar_id), [])

  def test_reference_manuals_cross_reference_sql_domain_scars(self) -> None:
    """SQL migrations and Six Pillars manuals cross-reference the four SQL scars."""
    with open(SQL_MIGRATIONS_MANUAL, "r", encoding="utf-8") as handle:
      sql_manual = handle.read()
    for token in (
        "SCAR-DATA-0011",
        "SCAR-DATA-0012",
        "SCAR-DATA-0013",
        "SCAR-SEC-0014",
        "DECIMAL",
        "allowlist",
    ):
      with self.subTest(manual="sql_migrations.md", token=token):
        self.assertIn(token, sql_manual)

    with open(SIX_PILLARS_MANUAL, "r", encoding="utf-8") as handle:
      review_manual = handle.read()
    for token in ("SCAR-SEC-0014", "SCAR-DATA-0012"):
      with self.subTest(manual="04_six_pillars_adversarial_review.md", token=token):
        self.assertIn(token, review_manual)


class TestSqlDomainScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, and sync survival (GH-439)."""

  def test_query_scars_and_mcp_discover_all_four_sql_scars(self) -> None:
    """query_scars and MCP workflow_query_scars return all four SQL scars."""
    for spec in SQL_SCAR_SPECS:
      scar_id = spec["id"]
      with self.subTest(scar_id=scar_id, check="by_id"):
        by_id = query_scars(BUNDLED_DB, query=scar_id, limit=5)
        self.assertEqual([r["id"] for r in by_id], [scar_id])
        self.assertEqual(by_id[0]["source"], "makeflow")
        self.assertEqual(by_id[0]["languages"], ["universal"])
        self.assertEqual(by_id[0]["mf_targets"], EXPECTED_MF_TARGETS)

      for phrase in spec["fts_phrases"]:
        with self.subTest(scar_id=scar_id, phrase=phrase):
          hits = query_scars(
              BUNDLED_DB,
              query=phrase,
              language="universal",
              exclude_categories=["WORKFLOW"],
              limit=10,
          )
          self.assertIn(
              scar_id,
              [r["id"] for r in hits],
              f"{scar_id} must match universal FTS5 query '{phrase}'",
          )

      for target in EXPECTED_MF_TARGETS:
        with self.subTest(scar_id=scar_id, mf_target=target):
          hits = query_scars(
              BUNDLED_DB,
              category=spec["category"],
              language="universal",
              exclude_categories=["WORKFLOW"],
              mf_target=target,
              limit=25,
          )
          self.assertIn(
              scar_id,
              [r["id"] for r in hits],
              f"{scar_id} must match {spec['category']} universal query for mf_target={target}",
          )

      with self.subTest(scar_id=scar_id, check="mcp"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_DB,
                "query": spec["mcp_query"],
                "language": "universal",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(scar_id, [s["id"] for s in payload["scars"]])

  def test_upstream_sync_preserves_all_four_sql_scars_on_isolated_copy(
      self,
  ) -> None:
    """SyncSyntheticScarsScript preserves all four Makeflow scars on an isolated copy."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      db_copy = os.path.join(tmp_dir, "scars_registry_copy.db")
      shutil.copyfile(BUNDLED_DB, db_copy)

      before_rows = {}
      for spec in SQL_SCAR_SPECS:
        scar_id = spec["id"]
        row = _fetch_scar_row_readonly(db_copy, scar_id)
        self.assertIsNotNone(row, f"{scar_id} missing before sync check")
        before_rows[scar_id] = row

      stdout_buf = io.StringIO()
      stderr_buf = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=_FakeHttpJsonResponse({"scars": []}),
      ):
        exit_code = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_copy],
            stdout=stdout_buf,
            stderr=stderr_buf,
        )

      self.assertEqual(exit_code, 0, stderr_buf.getvalue())
      for spec in SQL_SCAR_SPECS:
        scar_id = spec["id"]
        with self.subTest(scar_id=scar_id):
          after = _fetch_scar_row_readonly(db_copy, scar_id)
          self.assertIsNotNone(after)
          self.assertEqual(after["source"], "makeflow")
          self.assertEqual(after["title"], before_rows[scar_id]["title"])
          self.assertEqual(after["raw_hash"], before_rows[scar_id]["raw_hash"])
          self.assertEqual(
              after["socratic_probe"], before_rows[scar_id]["socratic_probe"]
          )
          self.assertEqual(after["vetted"], 1)

          synced_query = query_scars(db_copy, query=scar_id, limit=5)
          self.assertEqual([r["id"] for r in synced_query], [scar_id])

  def test_maintain_scars_pending_reports_zero_unvetted_rows(self) -> None:
    """MaintainScarsScript pending reports zero unprocessed or unvetted rows."""
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    exit_code = MaintainScarsScript().execute(
        args=["pending", "--db-path", BUNDLED_DB],
        stdout=stdout_buf,
        stderr=stderr_buf,
    )
    self.assertEqual(exit_code, 0, stderr_buf.getvalue())
    payload = json.loads(stdout_buf.getvalue())
    self.assertEqual(payload["needs_processing"], [])
    self.assertEqual(payload["needs_reconciliation"], [])
    self.assertEqual(payload["unvetted_complete"], [])
    self.assertEqual(payload["counts"]["unvetted"], 0)


if __name__ == "__main__":
  unittest.main()

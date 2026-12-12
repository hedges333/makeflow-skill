#!/usr/bin/env python3
"""Hermetic contract tests for SCAR-DATA-0010 audit ledger preservation (GH-26).

Verifies SCAR-DATA-0010 in skills/makeflow/data/scars_registry.db using
read-only SQLite URI opens and isolated TemporaryDirectory copies
(SCAR-TEST-08, SCAR-TEST-45, SCAR-LANG-PYTHON-SYS-0005), plus MCP
workflow_query_scars recall and reference manual cross-references.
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
DATA_ISOLATION_MANUAL = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "10_security_and_data_isolation.md"
)

SCAR_ID = "SCAR-DATA-0010"
EXPECTED_TITLE = (
    "Immutable Audit Ledger Preservation (ON DELETE SET NULL over CASCADE)"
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

  def __init__(self, payload, status: int = 200, etag: str = '"mock-data10-etag"'):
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


class TestAuditLedgerPreservationScarSchema(unittest.TestCase):
  """Verify SCAR-DATA-0010 schema, validators, and manual cross-references (GH-26)."""

  def test_scar_data_0010_exists_with_valid_schema_and_curation_flags(
      self,
  ) -> None:
    """SCAR-DATA-0010 exists as an active vetted universal Makeflow row."""
    self.assertTrue(os.path.isfile(BUNDLED_DB))
    row = _fetch_scar_row_readonly(BUNDLED_DB, SCAR_ID)
    self.assertIsNotNone(
        row, f"{SCAR_ID} must exist in skills/makeflow/data/scars_registry.db"
    )
    self.assertEqual(row["title"], EXPECTED_TITLE)
    self.assertEqual(row["source"], "makeflow")
    self.assertEqual(row["visibility"], "public")
    self.assertEqual(row["graduation_status"], "graduated")
    self.assertEqual(row["category"], "DATA")
    self.assertEqual(row["category_slug"], "data")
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

    validator = ScarCandidateValidator()
    self.assertEqual(validator.validate(row), [])
    self.assertEqual(validate_socratic_probe(row["socratic_probe"], SCAR_ID), [])

    keywords = json.loads(row["keywords"])
    self.assertEqual(validate_keywords(keywords, SCAR_ID), [])
    self.assertGreaterEqual(len(keywords), 5)
    self.assertLessEqual(len(keywords), 10)
    for kw in keywords:
      kw_lower = kw.lower()
      for bad_word in FORBIDDEN_KEYWORD_FAILURE_WORDS:
        self.assertNotIn(
            bad_word,
            kw_lower,
            f"{SCAR_ID} keyword '{kw}' must stay happy-path without '{bad_word}'",
        )

  def test_validators_reject_malformed_scar_data_0010_mutations(self) -> None:
    """Negative falsification confirms validators reject punctuation and probe violations."""
    row = _fetch_scar_row_readonly(BUNDLED_DB, SCAR_ID)
    self.assertIsNotNone(row)
    validator = ScarCandidateValidator()

    mutated_semicolon = dict(row)
    mutated_semicolon["wound"] = f"{row['wound']}; forbidden semicolon."
    self.assertNotEqual(validator.validate(mutated_semicolon), [])

    mutated_emdash = dict(row)
    mutated_emdash["reflex"] = f"{row['reflex']} \u2014 forbidden em-dash."
    self.assertNotEqual(validator.validate(mutated_emdash), [])

    self.assertNotEqual(
        validate_socratic_probe("Not a question.", SCAR_ID), []
    )
    self.assertNotEqual(validate_keywords([], SCAR_ID), [])

  def test_reference_manuals_cross_reference_scar_data_0010(self) -> None:
    """SQL migrations and data isolation manuals cross-reference SCAR-DATA-0010."""
    for manual_path in (SQL_MIGRATIONS_MANUAL, DATA_ISOLATION_MANUAL):
      with self.subTest(manual_path=manual_path):
        with open(manual_path, "r", encoding="utf-8") as handle:
          content = handle.read()
        self.assertIn(SCAR_ID, content)
        self.assertIn("ON DELETE SET NULL", content)
        self.assertIn("ON DELETE RESTRICT", content)


class TestAuditLedgerPreservationScarDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, and sync survival (GH-26)."""

  def test_query_scars_and_mcp_discover_scar_data_0010(self) -> None:
    """query_scars and MCP workflow_query_scars return SCAR-DATA-0010 for SQL ledger queries."""
    by_id = query_scars(BUNDLED_DB, query=SCAR_ID, limit=5)
    self.assertEqual([r["id"] for r in by_id], [SCAR_ID])
    self.assertEqual(by_id[0]["source"], "makeflow")
    self.assertEqual(by_id[0]["languages"], ["universal"])
    self.assertEqual(by_id[0]["mf_targets"], EXPECTED_MF_TARGETS)

    for phrase in (
        "immutable audit ledger",
        "ON DELETE SET NULL",
        "foreign key constraint",
        "financial transaction history table",
    ):
      with self.subTest(phrase=phrase):
        hits = query_scars(
            BUNDLED_DB,
            query=phrase,
            language="universal",
            exclude_categories=["WORKFLOW"],
            limit=10,
        )
        self.assertIn(
            SCAR_ID,
            [r["id"] for r in hits],
            f"{SCAR_ID} must match universal FTS5 query '{phrase}'",
        )

    for target in EXPECTED_MF_TARGETS:
      with self.subTest(mf_target=target):
        hits = query_scars(
            BUNDLED_DB,
            category="DATA",
            language="universal",
            exclude_categories=["WORKFLOW"],
            mf_target=target,
            limit=20,
        )
        self.assertIn(
            SCAR_ID,
            [r["id"] for r in hits],
            f"{SCAR_ID} must match DATA universal query for mf_target={target}",
        )

    mcp_resp = mcp_server.handle_tools_call(
        1,
        "workflow_query_scars",
        {
            "dbPath": BUNDLED_DB,
            "query": "immutable audit ledger ON DELETE SET NULL",
            "language": "universal",
            "excludeCategories": ["WORKFLOW"],
            "limit": 10,
            "refreshLoaded": True,
        },
    )
    result = mcp_resp["result"]
    self.assertFalse(result.get("isError"), result)
    payload = json.loads(result["content"][0]["text"])
    self.assertIn(SCAR_ID, [s["id"] for s in payload["scars"]])

  def test_upstream_sync_preserves_scar_data_0010_on_isolated_copy(self) -> None:
    """SyncSyntheticScarsScript preserves SCAR-DATA-0010 on an isolated DB copy."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      db_copy = os.path.join(tmp_dir, "scars_registry_copy.db")
      shutil.copyfile(BUNDLED_DB, db_copy)

      before = _fetch_scar_row_readonly(db_copy, SCAR_ID)
      self.assertIsNotNone(before, f"{SCAR_ID} missing before sync check")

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
      after = _fetch_scar_row_readonly(db_copy, SCAR_ID)
      self.assertIsNotNone(after)
      self.assertEqual(after["source"], "makeflow")
      self.assertEqual(after["title"], before["title"])
      self.assertEqual(after["raw_hash"], before["raw_hash"])
      self.assertEqual(after["socratic_probe"], before["socratic_probe"])
      self.assertEqual(after["vetted"], 1)

      synced_query = query_scars(db_copy, query=SCAR_ID, limit=5)
      self.assertEqual([r["id"] for r in synced_query], [SCAR_ID])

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

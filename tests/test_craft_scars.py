#!/usr/bin/env python3
"""Hermetic contract tests for distilled Tier 1B Makeflow craft scars (GH-382).

Verifies SCAR-CRAFT-0005 through SCAR-CRAFT-0012 in
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens
and isolated temporary copies (SCAR-TEST-08, SCAR-TEST-45,
SCAR-LANG-PYTHON-SYS-0005).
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

from lib.scar_candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scar_maintenance import MaintainScarsScript
from lib.scars_db import compute_raw_fields_hash, query_scars
from lib.sync_synthetic_scars import SyncSyntheticScarsScript

BUNDLED_DB = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
)

EXPECTED_CRAFT_SPECS = {
    "SCAR-CRAFT-0005": {
        "title": "Question XY-Problem Premises Before Implementation",
        "mf_targets": [15, 20],
        "has_circuit_breaker": True,
        "trigger_query": "evaluate proposed mechanism",
    },
    "SCAR-CRAFT-0006": {
        "title": "Evaluate Surrounding Legacy Code Before Copying Patterns",
        "mf_targets": [15, 20, 30, 40],
        "has_circuit_breaker": False,
        "trigger_query": "match sibling code style",
    },
    "SCAR-CRAFT-0007": {
        "title": "Slice Preparatory Structural Refactors from Behavioral Feature Changes",
        "mf_targets": [15, 20, 40],
        "has_circuit_breaker": True,
        "trigger_query": "plan preparatory refactoring",
    },
    "SCAR-CRAFT-0008": {
        "title": "Keep Every Commit in a Green Testable State (git bisect Hygiene)",
        "mf_targets": [30, 50],
        "has_circuit_breaker": True,
        "trigger_query": "run git bisect",
    },
    "SCAR-CRAFT-0009": {
        "title": "Prefer Composable Dataflow Pipelines Over Long Mutable Accumulator Loops",
        "mf_targets": [20, 30, 40],
        "has_circuit_breaker": False,
        "trigger_query": "build data processing pipeline",
    },
    "SCAR-CRAFT-0010": {
        "title": "Action-Honest Function Naming (No Hidden Mutations in Read-Named Methods)",
        "mf_targets": [20, 30, 40],
        "has_circuit_breaker": True,
        "trigger_query": "separate query and command",
    },
    "SCAR-CRAFT-0011": {
        "title": "Upgrade Action-Heavy or Stateful Regular Expressions to Structured Parsers",
        "mf_targets": [20, 30, 40],
        "has_circuit_breaker": True,
        "trigger_query": "implement grammar parser",
    },
    "SCAR-CRAFT-0012": {
        "title": "Write Code Comments for Why, Never What",
        "mf_targets": [30, 40],
        "has_circuit_breaker": False,
        "trigger_query": "write inline code comments",
    },
}

FORBIDDEN_UPSTREAM_TOKENS = (
    "theorem 348",
    "target 35",
    "pubspec.yaml",
    "be -> do -> have",
    "meta-cortical",
)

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


class TestDistilledCraftScarsSchemaAndQuality(unittest.TestCase):
  """Verify schema, validation, and upstream hygiene for SCAR-CRAFT-0005..0012 (GH-382)."""

  def test_all_eight_craft_scars_exist_with_valid_schema_and_curation_flags(
      self,
  ) -> None:
    """Every distilled craft scar exists as an active vetted universal Makeflow row."""
    self.assertTrue(os.path.isfile(BUNDLED_DB))
    validator = ScarCandidateValidator()

    for scar_id, spec in EXPECTED_CRAFT_SPECS.items():
      with self.subTest(scar_id=scar_id):
        row = _fetch_scar_row_readonly(BUNDLED_DB, scar_id)
        self.assertIsNotNone(
            row, f"{scar_id} must exist in skills/makeflow/data/scars_registry.db"
        )
        self.assertEqual(row["title"], spec["title"])
        self.assertEqual(row["source"], "makeflow")
        self.assertEqual(row["visibility"], "public")
        self.assertEqual(row["graduation_status"], "graduated")
        self.assertEqual(row["category"], "CRAFT")
        self.assertEqual(row["category_slug"], "craft")
        self.assertIsNone(row["ss_id"])
        self.assertIsNone(row["original_id"])
        self.assertEqual(row["active"], 1)
        self.assertEqual(row["vetted"], 1)
        self.assertEqual(row["override"], 0)
        self.assertIsNone(row["override_notes"])
        self.assertEqual(json.loads(row["languages"]), ["universal"])
        self.assertEqual(json.loads(row["mf_targets"]), spec["mf_targets"])
        self.assertEqual(
            row["raw_hash"],
            compute_raw_fields_hash(
                row["raw_wound"],
                row["raw_trap"],
                row["raw_circuit_breaker"],
                row["raw_reflex"],
            ),
        )
        if spec["has_circuit_breaker"]:
          self.assertTrue((row["circuit_breaker"] or "").strip())
        else:
          self.assertEqual(row["circuit_breaker"], "")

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

        inspected = " ".join(
            str(row.get(col) or "")
            for col in (
                "title",
                "applies_when",
                "wound",
                "trap",
                "circuit_breaker",
                "reflex",
                "socratic_probe",
                "keywords",
            )
        ).lower()
        for forbidden in FORBIDDEN_UPSTREAM_TOKENS:
          self.assertNotIn(
              forbidden,
              inspected,
              f"{scar_id} must not leak upstream token '{forbidden}'",
          )

  def test_existing_upstream_craft_scars_and_inactive_source_remain_intact(
      self,
  ) -> None:
    """Upstream SCAR-CRAFT-0001..0004 remain active and SCAR-LANG-DART-PROC-0160 remains inactive."""
    for upstream_id in (
        "SCAR-CRAFT-0001",
        "SCAR-CRAFT-0002",
        "SCAR-CRAFT-0003",
        "SCAR-CRAFT-0004",
    ):
      row = _fetch_scar_row_readonly(BUNDLED_DB, upstream_id)
      self.assertIsNotNone(row, f"Existing {upstream_id} must remain intact")
      self.assertEqual(row["source"], "upstream")
      self.assertEqual(row["active"], 1)

    inactive_src = _fetch_scar_row_readonly(
        BUNDLED_DB, "SCAR-LANG-DART-PROC-0160"
    )
    self.assertIsNotNone(inactive_src)
    self.assertEqual(inactive_src["ss_id"], "SCAR-PROC-160")
    self.assertEqual(inactive_src["active"], 0)
    self.assertEqual(inactive_src["vetted"], 1)

  def test_validators_reject_malformed_craft_scar_mutations(self) -> None:
    """Negative falsification confirms validators reject semicolons, em-dashes, and non-question probes."""
    row = _fetch_scar_row_readonly(BUNDLED_DB, "SCAR-CRAFT-0005")
    self.assertIsNotNone(row)
    validator = ScarCandidateValidator()

    mutated_semicolon = dict(row)
    mutated_semicolon["wound"] = f"{row['wound']}; forbidden semicolon."
    self.assertNotEqual(validator.validate(mutated_semicolon), [])

    mutated_emdash = dict(row)
    mutated_emdash["reflex"] = f"{row['reflex']} \u2014 forbidden em-dash."
    self.assertNotEqual(validator.validate(mutated_emdash), [])

    self.assertNotEqual(
        validate_socratic_probe("Not a question.", "SCAR-CRAFT-0005"), []
    )
    self.assertNotEqual(validate_keywords([], "SCAR-CRAFT-0005"), [])


class _FakeHttpJsonResponse:
  """Minimal context-manager HTTP response double for mocked registry sync."""

  def __init__(self, payload, status: int = 200, etag: str = '"mock-craft-etag"'):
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


class TestDistilledCraftScarsDiscoveryAndSync(unittest.TestCase):
  """Verify universal FTS5 discovery, pending cleanliness, and sync survival (GH-382)."""

  def test_universal_fts5_queries_discover_all_eight_craft_scars_by_id_trigger_and_target(
      self,
  ) -> None:
    """Each SCAR-CRAFT-0005..0012 is discoverable under universal non-workflow queries."""
    for scar_id, spec in EXPECTED_CRAFT_SPECS.items():
      with self.subTest(scar_id=scar_id):
        by_id = query_scars(BUNDLED_DB, query=scar_id, limit=5)
        self.assertEqual([r["id"] for r in by_id], [scar_id])
        self.assertEqual(by_id[0]["source"], "makeflow")
        self.assertEqual(by_id[0]["languages"], ["universal"])
        self.assertEqual(by_id[0]["mf_targets"], spec["mf_targets"])

        by_trigger = query_scars(
            BUNDLED_DB,
            query=spec["trigger_query"],
            language="universal",
            exclude_categories=["WORKFLOW"],
            limit=10,
        )
        self.assertIn(
            scar_id,
            [r["id"] for r in by_trigger],
            f"{scar_id} must match universal FTS5 query '{spec['trigger_query']}'",
        )

        for target in spec["mf_targets"]:
          by_target = query_scars(
              BUNDLED_DB,
              category="CRAFT",
              language="universal",
              exclude_categories=["WORKFLOW"],
              mf_target=target,
              limit=20,
          )
          self.assertIn(
              scar_id,
              [r["id"] for r in by_target],
              f"{scar_id} must match CRAFT universal query for mf_target={target}",
          )

  def test_upstream_sync_preserves_all_eight_craft_scars_on_isolated_copy(
      self,
  ) -> None:
    """SyncSyntheticScarsScript preserves SCAR-CRAFT-0005..0012 on an isolated DB copy."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      db_copy = os.path.join(tmp_dir, "scars_registry_copy.db")
      shutil.copyfile(BUNDLED_DB, db_copy)

      before_rows = {
          scar_id: _fetch_scar_row_readonly(db_copy, scar_id)
          for scar_id in EXPECTED_CRAFT_SPECS
      }
      for scar_id, row in before_rows.items():
        self.assertIsNotNone(row, f"{scar_id} missing before sync check")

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
      for scar_id, before in before_rows.items():
        with self.subTest(scar_id=scar_id):
          after = _fetch_scar_row_readonly(db_copy, scar_id)
          self.assertIsNotNone(after)
          self.assertEqual(after["source"], "makeflow")
          self.assertEqual(after["title"], before["title"])
          self.assertEqual(after["raw_hash"], before["raw_hash"])
          self.assertEqual(after["socratic_probe"], before["socratic_probe"])
          self.assertEqual(after["vetted"], 1)

          synced_query = query_scars(db_copy, query=scar_id, limit=5)
          self.assertEqual([r["id"] for r in synced_query], [scar_id])

  def test_maintain_scars_pending_reports_zero_pending_or_unvetted_rows(
      self,
  ) -> None:
    """MaintainScarsScript pending reports zero unprocessed or unvetted rows on bundled DB."""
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

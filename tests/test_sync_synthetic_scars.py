#!/usr/bin/env python3
"""Hermetic unit tests for scar sync, SQLite FTS5 query, and ontology (GH-118, GH-209).

Verifies SyncSyntheticScarsScript (lib/scars/sync.py), slimmed
lib/scars/db.py helpers, query_scars() conditional circuit_breaker filtering,
lossless 4-field raw_hash backfill, in-place ss_id updates, deterministic
unmatched imports, Makeflow scar preservation, and ontology mapping.
Zero live network calls and zero mutations to bundled scars_registry.db
(SCAR-TEST-08, SCAR-TEST-45).
"""

import ast
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.base_script import BaseScript
from lib.scars.automation import SessionAutomationEvaluator
from lib.scars.candidate import ScarCandidateValidator, validate_socratic_probe
from lib.scars.ontology import (
    DOMAIN_CATEGORY_ONTOLOGY,
    NON_SHELL_DOMAINS,
    UPSTREAM_CATEGORY_MAP,
    VALID_SCAR_LANGUAGES,
    compute_canonical_scar_id,
    compute_makeflow_targets,
    extract_id_namespace_prefix,
    normalize_domain_category,
    parse_canonical_namespace,
    parse_upstream_targets,
    resolve_excluded_category_tokens,
    select_primary_language,
)
import lib.scars.db as scars_db_mod
from lib.scars.db import (
    RAW_HASH_VERSION,
    backfill_raw_hashes_if_needed,
    compute_raw_fields_hash,
    count_scar_pipeline_status,
    enrich_scars_database,
    extract_protected_spans,
    init_scars_db_schema,
    load_session_scars,
    partition_session_scars,
    query_scars,
    resolve_scars_db_path,
    resolve_scars_db_paths,
    save_session_scars,
    select_scars_needing_importer,
    select_scars_needing_probe_writer,
    verify_scar_transformation,
)
from lib.scars.sync import SyncSyntheticScarsScript


class MockHTTPResponse:
  """Minimal context-manager mock for urllib.request.urlopen responses."""

  def __init__(
      self,
      body: str,
      status: int = 200,
      etag: str = '"etag-v1"',
  ) -> None:
    self._body = body.encode("utf-8")
    self.status = status
    self.headers = {"ETag": etag} if etag else {}

  def read(self) -> bytes:
    return self._body

  def getcode(self) -> int:
    return self.status

  def __enter__(self) -> "MockHTTPResponse":
    return self

  def __exit__(self, exc_type, exc_val, exc_tb) -> None:
    return None


def _make_upstream_scar(
    ss_id: str,
    title: str = "Sample Scar",
    category: str = "ARCH",
    wound: str = "Raw wound text.",
    trap: str = "Raw trap text.",
    circuit_breaker: str = "",
    reflex: str = "Raw reflex text.",
    workflow_phases=None,
    applies_when: str = "Always",
) -> dict:
  """Build an upstream syntheticscars.org JSON scar record."""
  return {
      "id": ss_id,
      "title": title,
      "category": category,
      "categorySlug": category.lower(),
      "visibility": "public",
      "workflowPhases": workflow_phases or ["Target 20: plan", "Target 30: tdd"],
      "appliesWhen": applies_when,
      "graduationStatus": "graduated",
      "wound": wound,
      "trap": trap,
      "circuitBreaker": circuit_breaker,
      "reflex": reflex,
  }


def _insert_scar_row(
    conn: sqlite3.Connection,
    scar_id: str,
    ss_id: str = None,
    title: str = "Test Scar",
    category: str = "ARCH",
    raw_wound: str = "Raw wound.",
    raw_trap: str = "Raw trap.",
    raw_circuit_breaker: str = "",
    raw_reflex: str = "Raw reflex.",
    raw_hash: str = "legacy-md5-hash",
    wound: str = "Simple wound.",
    trap: str = "Simple trap.",
    circuit_breaker: str = "",
    reflex: str = "Simple reflex.",
    socratic_probe: str = "Did you verify the invariant?",
    source: str = "upstream",
    original_id: str = None,
    workflow_phases: str = '["Target 20: plan", "Target 30: tdd"]',
    ss_targets: str = '["Target 20: plan", "Target 30: tdd"]',
    mf_targets: str = "[20, 30]",
    applies_when: str = "Writing Python code",
) -> None:
  """Insert a scar row into an initialized temporary SQLite DB."""
  cur = conn.cursor()
  cur.execute(
      """
      INSERT INTO scars (
          id, ss_id, title, category, category_slug, visibility,
          workflow_phases, ss_targets, mf_targets, applies_when,
          graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
          raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
          socratic_probe, source, original_id
      ) VALUES (?, ?, ?, ?, ?, 'public', ?, ?, ?, ?, 'graduated', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      """,
      (
          scar_id,
          ss_id,
          title,
          category,
          category.lower(),
          workflow_phases,
          ss_targets,
          mf_targets,
          applies_when,
          raw_wound,
          raw_trap,
          raw_circuit_breaker,
          raw_reflex,
          raw_hash,
          wound,
          trap,
          circuit_breaker,
          reflex,
          socratic_probe,
          source,
          original_id,
      ),
  )
  conn.commit()


class TestScarsDbModuleSlimming(unittest.TestCase):
  """Verify GH-209 / GH-202 module split invariants on lib/scars/db.py."""

  def test_scars_db_drops_cli_and_obsolete_symbols(self) -> None:
    """Verify lib/scars/db.py removed CLI classes, argparse, BaseScript, and migrate_scars_ontology."""
    for removed_sym in (
        "SyncSyntheticScarsScript",
        "EnrichScarsIndexScript",
        "migrate_scars_ontology",
        "ScriptArgumentError",
        "ScriptArgumentParser",
    ):
      self.assertFalse(
          hasattr(scars_db_mod, removed_sym),
          f"lib/scars/db.py must not define removed symbol '{removed_sym}'",
      )

    for submod in ("db.py", "schema.py", "paths.py", "indexing.py", "query.py", "session.py", "spans.py"):
      scars_db_path = os.path.join(_REPO_ROOT, "lib", "scars", submod)
      with open(scars_db_path, "r", encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=scars_db_path)
      imported_modules = set()
      for node in ast.walk(tree):
        if isinstance(node, ast.Import):
          for alias in node.names:
            imported_modules.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
          imported_modules.add(node.module)
      self.assertNotIn("argparse", imported_modules)
      self.assertNotIn("lib.base_script", imported_modules)
      self.assertNotIn("urllib.request", imported_modules)


class TestSyncSyntheticScarsCliContract(unittest.TestCase):
  """Verify SyncSyntheticScarsScript CLI flags, backfill, delta sync, and status output."""

  def test_inherits_base_script_and_rejects_obsolete_flags(self) -> None:
    """Verify SyncSyntheticScarsScript accepts only --db-path and rejects all obsolete flags with exit 2."""
    self.assertTrue(issubclass(SyncSyntheticScarsScript, BaseScript))

    obsolete_flag_cases = [
        ["--no-fetch"],
        ["--export-pending"],
        ["--apply-transformed", "file.json"],
        ["--import-simple-english", "file.json"],
        ["--migrate-ontology"],
        ["--enrich"],
        ["--status"],
        ["--verify-transformed"],
        ["--query", "BaseScript"],
        ["--batch-size", "5"],
        ["--force"],
        ["--url", "https://example.com/registry.json"],
        ["--model", "gemini-2.5-pro"],
        ["--max-retries", "2"],
        ["--agent", "gemini"],
        ["--limit", "3"],
    ]
    for argv in obsolete_flag_cases:
      with self.subTest(argv=argv):
        out = io.StringIO()
        err = io.StringIO()
        code = SyncSyntheticScarsScript().execute(argv, stdout=out, stderr=err)
        self.assertEqual(code, 2, f"Expected exit 2 for {argv}, got {code}")
        self.assertEqual(out.getvalue(), "")
        self.assertIn("Error:", err.getvalue())

  def test_lossless_one_time_raw_hash_backfill_preserves_transformed_scars(
      self,
  ) -> None:
    """Verify one-time 4-field raw_hash backfill preserves transformed rows on first sync."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-ARCH-0001",
          ss_id="SCAR-ARCH-01",
          title="Old Title",
          raw_wound="Unchanged raw wound.",
          raw_trap="Unchanged raw trap.",
          raw_circuit_breaker="Unchanged raw breaker.",
          raw_reflex="Unchanged raw reflex.",
          raw_hash="legacy-md5-digest-from-old-sync",
          wound="Existing Simple English wound.",
          trap="Existing Simple English trap.",
          circuit_breaker="Existing Simple English breaker.",
          reflex="Existing Simple English reflex.",
          socratic_probe="Did you keep existing probe?",
      )
      conn.close()

      # Upstream keeps identical 4 raw prose fields even though title changed
      upstream_payload = json.dumps({
          "scars": [
              _make_upstream_scar(
                  ss_id="SCAR-ARCH-01",
                  title="Renamed Upstream Title",
                  wound="Unchanged raw wound.",
                  trap="Unchanged raw trap.",
                  circuit_breaker="Unchanged raw breaker.",
                  reflex="Unchanged raw reflex.",
              )
          ]
      })

      out = io.StringIO()
      err = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          return_value=MockHTTPResponse(upstream_payload),
      ):
        code = SyncSyntheticScarsScript().execute(
            ["--db-path", db_path], stdout=out, stderr=err
        )

      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT value FROM meta WHERE key = 'raw_hash_version'"
      )
      self.assertEqual(cur.fetchone()[0], RAW_HASH_VERSION)

      expected_hash = compute_raw_fields_hash(
          "Unchanged raw wound.",
          "Unchanged raw trap.",
          "Unchanged raw breaker.",
          "Unchanged raw reflex.",
      )
      cur.execute(
          """
          SELECT id, raw_hash, wound, trap, circuit_breaker, reflex, socratic_probe
          FROM scars WHERE ss_id = 'SCAR-ARCH-01'
          """
      )
      row = cur.fetchone()
      conn.close()

      self.assertEqual(row[0], "SCAR-ARCH-0001")
      self.assertEqual(row[1], expected_hash)
      self.assertEqual(row[2], "Existing Simple English wound.")
      self.assertEqual(row[3], "Existing Simple English trap.")
      self.assertEqual(row[4], "Existing Simple English breaker.")
      self.assertEqual(row[5], "Existing Simple English reflex.")
      self.assertEqual(row[6], "Did you keep existing probe?")

      # Second backfill call is a no-op (one-time)
      conn = sqlite3.connect(db_path)
      self.assertEqual(backfill_raw_hashes_if_needed(conn), 0)
      conn.close()

  def test_matched_ss_id_changed_raw_updates_in_place_and_nulls_transformed_fields(
      self,
  ) -> None:
    """Verify changed 4-field checksum updates matched ss_id in place without changing id and NULLs prose."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-CUSTOM-ID-0042",
          ss_id="SCAR-ARCH-05",
          title="Old Title",
          raw_wound="Original wound.",
          raw_trap="Original trap.",
          raw_circuit_breaker="Original breaker.",
          raw_reflex="Original reflex.",
          wound="Old Simple wound.",
          trap="Old Simple trap.",
          circuit_breaker="Old Simple breaker.",
          reflex="Old Simple reflex.",
          socratic_probe="Old probe?",
      )
      backfill_raw_hashes_if_needed(conn)
      conn.close()

      upstream_payload = json.dumps({
          "scars": [
              _make_upstream_scar(
                  ss_id="SCAR-ARCH-05",
                  title="Updated Upstream Title",
                  wound="Revised upstream wound.",
                  trap="Original trap.",
                  circuit_breaker="Original breaker.",
                  reflex="Original reflex.",
              )
          ]
      })

      out = io.StringIO()
      err = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          return_value=MockHTTPResponse(upstream_payload),
      ):
        code = SyncSyntheticScarsScript().execute(
            ["--db-path", db_path], stdout=out, stderr=err
        )

      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          """
          SELECT id, ss_id, title, raw_wound, raw_hash,
                 wound, trap, circuit_breaker, reflex, socratic_probe
          FROM scars
          """
      )
      rows = cur.fetchall()
      conn.close()

      self.assertEqual(len(rows), 1)
      row = rows[0]
      # Makeflow primary key id MUST remain unchanged in place
      self.assertEqual(row[0], "SCAR-CUSTOM-ID-0042")
      self.assertEqual(row[1], "SCAR-ARCH-05")
      self.assertEqual(row[2], "Updated Upstream Title")
      self.assertEqual(row[3], "Revised upstream wound.")
      self.assertEqual(
          row[4],
          compute_raw_fields_hash(
              "Revised upstream wound.",
              "Original trap.",
              "Original breaker.",
              "Original reflex.",
          ),
      )
      # All five transformed fields MUST be SQL NULL (None)
      self.assertIsNone(row[5])
      self.assertIsNone(row[6])
      self.assertIsNone(row[7])
      self.assertIsNone(row[8])
      self.assertIsNone(row[9])

  def test_unmatched_ss_id_sorted_ascending_deterministic_ids_makeflow_untouched_and_counts(
      self,
  ) -> None:
    """Verify unmatched ss_id sorting, deterministic IDs, makeflow preservation, FTS/meta, and exit counts."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      # 1. Existing Makeflow-owned row (complete)
      _insert_scar_row(
          conn,
          scar_id="SCAR-ARCH-0009",
          ss_id=None,
          title="Makeflow Local Scar",
          category="ARCH",
          raw_wound="Makeflow wound.",
          raw_trap="Makeflow trap.",
          raw_circuit_breaker="",
          raw_reflex="Makeflow reflex.",
          wound="Makeflow simple wound.",
          trap="Makeflow simple trap.",
          circuit_breaker=None,
          reflex="Makeflow simple reflex.",
          socratic_probe="Did you keep Makeflow scar?",
          source="makeflow",
      )
      # 2. Existing upstream row needing only socratic_probe
      _insert_scar_row(
          conn,
          scar_id="SCAR-TEST-0001",
          ss_id="SCAR-TEST-01",
          title="Existing Ready For Probe",
          category="TEST",
          raw_wound="Ready wound.",
          raw_trap="Ready trap.",
          raw_circuit_breaker="",
          raw_reflex="Ready reflex.",
          wound="Simple ready wound.",
          trap="Simple ready trap.",
          circuit_breaker=None,
          reflex="Simple ready reflex.",
          socratic_probe=None,
          source="upstream",
      )
      backfill_raw_hashes_if_needed(conn)
      conn.close()

      # Provide two unmatched upstream scars in REVERSE order to verify ascending sort
      upstream_payload = json.dumps({
          "scars": [
              _make_upstream_scar(
                  ss_id="SCAR-TEST-01",
                  title="Existing Ready For Probe",
                  category="TEST",
                  wound="Ready wound.",
                  trap="Ready trap.",
                  reflex="Ready reflex.",
              ),
              _make_upstream_scar(
                  ss_id="SCAR-NEW-02",
                  title="Second Unseen Scar",
                  category="API",
                  wound="Second raw wound.",
                  trap="Second raw trap.",
                  reflex="Second raw reflex.",
              ),
              _make_upstream_scar(
                  ss_id="SCAR-NEW-01",
                  title="First Unseen Scar",
                  category="API",
                  wound="First raw wound.",
                  trap="First raw trap.",
                  circuit_breaker="Stop if broken.",
                  reflex="First raw reflex.",
              ),
          ]
      })

      out = io.StringIO()
      err = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          return_value=MockHTTPResponse(upstream_payload),
      ):
        code = SyncSyntheticScarsScript().execute(
            ["--db-path", db_path], stdout=out, stderr=err
        )

      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()

      # Makeflow row is untouched
      cur.execute(
          "SELECT title, source, socratic_probe FROM scars WHERE id = 'SCAR-ARCH-0009'"
      )
      mf_row = cur.fetchone()
      self.assertEqual(mf_row, ("Makeflow Local Scar", "makeflow", "Did you keep Makeflow scar?"))

      # Deterministic IDs derived in ss_id ascending order
      cur.execute(
          """
          SELECT ss_id, id, wound, trap, circuit_breaker, reflex, socratic_probe, keywords
          FROM scars
          WHERE ss_id IN ('SCAR-NEW-01', 'SCAR-NEW-02')
          ORDER BY ss_id ASC
          """
      )
      new_rows = cur.fetchall()
      self.assertEqual(len(new_rows), 2)
      self.assertEqual(new_rows[0][0], "SCAR-NEW-01")
      self.assertEqual(new_rows[0][1], "SCAR-API-0001")
      self.assertEqual(new_rows[1][0], "SCAR-NEW-02")
      self.assertEqual(new_rows[1][1], "SCAR-API-0002")
      for row in new_rows:
        for col_idx in (2, 3, 4, 5, 6):
          self.assertIsNone(row[col_idx])
        self.assertTrue(json.loads(row[7]))

      # Verify scars_fts rebuilt and meta.db_size_bytes populated
      cur.execute("SELECT COUNT(*) FROM scars_fts")
      self.assertEqual(cur.fetchone()[0], 4)
      cur.execute("SELECT value FROM meta WHERE key = 'db_size_bytes'")
      self.assertGreater(int(cur.fetchone()[0]), 0)
      conn.close()

      # Verify explicit counts printed at exit:
      # total=4, complete=1 (Makeflow), needs_processing=3 (NEW-01, NEW-02, TEST-01), needs_reconciliation=0
      output = out.getvalue()
      self.assertIn("Total scars: 4", output)
      self.assertIn("Complete scars: 1", output)
      self.assertIn("Scars needing processing: 3", output)
      self.assertIn("Scars needing override reconciliation: 0", output)
      self.assertNotIn("synthetic-scar-importer", output)
      self.assertNotIn("socratic-probe-writer", output)

  def test_http_304_and_error_handling(self) -> None:
    """Verify HTTP 304 prints explicit counts and exits 0; HTTP 500 and bad JSON exit 1."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-ARCH-0001",
          ss_id="SCAR-ARCH-01",
      )
      backfill_raw_hashes_if_needed(conn)
      conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('etag', '\"v1\"')")
      conn.commit()
      conn.close()

      out_304 = io.StringIO()
      err_304 = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          side_effect=urllib.error.HTTPError(
              "https://syntheticscars.org/registry.json", 304, "Not Modified", {}, None
          ),
      ):
        code_304 = SyncSyntheticScarsScript().execute(
            ["--db-path", db_path], stdout=out_304, stderr=err_304
        )
      self.assertEqual(code_304, 0)
      self.assertIn("Total scars: 1", out_304.getvalue())
      self.assertIn("Complete scars: 1", out_304.getvalue())

      out_500 = io.StringIO()
      err_500 = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          side_effect=urllib.error.HTTPError(
              "https://syntheticscars.org/registry.json", 500, "Server Error", {}, None
          ),
      ):
        code_500 = SyncSyntheticScarsScript().execute(
            ["--db-path", db_path], stdout=out_500, stderr=err_500
        )
      self.assertEqual(code_500, 1)
      self.assertIn("Error:", err_500.getvalue())

      out_bad = io.StringIO()
      err_bad = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          return_value=MockHTTPResponse("{not-valid-json"),
      ):
        code_bad = SyncSyntheticScarsScript().execute(
            ["--db-path", db_path], stdout=out_bad, stderr=err_bad
        )
      self.assertEqual(code_bad, 1)
      self.assertIn("Error:", err_bad.getvalue())

  def test_sync_reconciles_curation_flags_resets_on_raw_change_and_deduplicates_makeflow_ssid(
      self,
  ) -> None:
    """Verify makeflow ss_id deduplication, unchanged-hash preservation, changed-hash reset+notice, and curation counts (GH-343)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "sync_curation.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)

      # 1. Makeflow-owned row claiming an upstream ss_id -> never duplicated or overwritten
      _insert_scar_row(
          conn,
          scar_id="SCAR-GIT-0099",
          ss_id="SCAR-GIT-99",
          title="Makeflow Owned Git Rule",
          category="GIT",
          raw_wound="MF wound.",
          raw_trap="MF trap.",
          raw_reflex="MF reflex.",
          wound="MF simple wound.",
          trap="MF simple trap.",
          reflex="MF simple reflex.",
          socratic_probe="Did you keep makeflow rule?",
          source="makeflow",
      )
      conn.execute(
          "UPDATE scars SET active = 1, vetted = 1, override = 1 WHERE id = 'SCAR-GIT-0099'"
      )

      # 2. Upstream row with override=1, vetted=1, unchanged raw_hash -> preserved
      _insert_scar_row(
          conn,
          scar_id="SCAR-GIT-0018",
          ss_id="SCAR-GIT-18",
          title="Overridden Unchanged Scar",
          category="GIT",
          raw_wound="Stable raw wound.",
          raw_trap="Stable raw trap.",
          raw_reflex="Stable raw reflex.",
          wound="Vetted custom wound.",
          trap="Vetted custom trap.",
          reflex="Vetted custom reflex.",
          socratic_probe="Did you keep vetted override?",
          source="upstream",
      )
      conn.execute(
          "UPDATE scars SET active = 1, vetted = 1, override = 1, "
          "override_notes = 'Keep trial-merge override.' WHERE id = 'SCAR-GIT-0018'"
      )

      # 3. Upstream row with active=0, vetted=1, changed raw_hash -> reset + stdout notice
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0010",
          ss_id="SCAR-API-10",
          title="Inactive Changed Scar",
          category="API",
          raw_wound="Old inactive wound.",
          raw_trap="Old inactive trap.",
          raw_reflex="Old inactive reflex.",
          wound="Old simple wound.",
          trap="Old simple trap.",
          reflex="Old simple reflex.",
          socratic_probe="Old probe?",
          source="upstream",
      )
      conn.execute(
          "UPDATE scars SET active = 0, vetted = 1, override = 0 WHERE id = 'SCAR-API-0010'"
      )

      # 4. Upstream row with override=1, vetted=1, changed raw_hash -> reset + stdout notice
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0011",
          ss_id="SCAR-API-11",
          title="Overridden Changed Scar",
          category="API",
          raw_wound="Old override wound.",
          raw_trap="Old override trap.",
          raw_reflex="Old override reflex.",
          wound="Custom override wound.",
          trap="Custom override trap.",
          reflex="Custom override reflex.",
          socratic_probe="Custom override probe?",
          source="upstream",
      )
      conn.execute(
          "UPDATE scars SET active = 1, vetted = 1, override = 1, "
          "override_notes = 'Custom workflow gate rationale for API-11.' "
          "WHERE id = 'SCAR-API-0011'"
      )

      backfill_raw_hashes_if_needed(conn)
      conn.close()

      upstream_payload = json.dumps({
          "scars": [
              _make_upstream_scar(
                  ss_id="SCAR-GIT-99",
                  title="Upstream Attempt To Duplicate Makeflow",
                  category="GIT",
                  wound="Upstream changed wound.",
                  trap="Upstream changed trap.",
                  reflex="Upstream changed reflex.",
              ),
              _make_upstream_scar(
                  ss_id="SCAR-GIT-18",
                  title="Overridden Unchanged Scar",
                  category="GIT",
                  wound="Stable raw wound.",
                  trap="Stable raw trap.",
                  reflex="Stable raw reflex.",
              ),
              _make_upstream_scar(
                  ss_id="SCAR-API-10",
                  title="Inactive Changed Scar Updated",
                  category="API",
                  wound="New upstream wound for inactive.",
                  trap="Old inactive trap.",
                  reflex="Old inactive reflex.",
              ),
              _make_upstream_scar(
                  ss_id="SCAR-API-11",
                  title="Overridden Changed Scar Updated",
                  category="API",
                  wound="New upstream wound for override.",
                  trap="Old override trap.",
                  reflex="Old override reflex.",
              ),
              _make_upstream_scar(
                  ss_id="SCAR-API-12",
                  title="Brand New Upstream Scar",
                  category="API",
                  wound="New raw wound.",
                  trap="New raw trap.",
                  reflex="New raw reflex.",
              ),
          ]
      })

      out = io.StringIO()
      err = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          return_value=MockHTTPResponse(upstream_payload),
      ):
        code = SyncSyntheticScarsScript().execute(
            ["--db-path", db_path], stdout=out, stderr=err
        )

      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
      output = out.getvalue()

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()

      # No duplicate inserted for makeflow ss_id='SCAR-GIT-99'
      cur.execute(
          "SELECT id, source, title, wound, active, vetted, override "
          "FROM scars WHERE ss_id = 'SCAR-GIT-99'"
      )
      mf_rows = cur.fetchall()
      self.assertEqual(
          mf_rows,
          [("SCAR-GIT-0099", "makeflow", "Makeflow Owned Git Rule", "MF simple wound.", 1, 1, 1)],
      )

      # Unchanged upstream override preserved verbatim including override_notes
      cur.execute(
          "SELECT wound, trap, reflex, socratic_probe, active, vetted, override, "
          "override_notes FROM scars WHERE id = 'SCAR-GIT-0018'"
      )
      self.assertEqual(
          cur.fetchone(),
          (
              "Vetted custom wound.",
              "Vetted custom trap.",
              "Vetted custom reflex.",
              "Did you keep vetted override?",
              1,
              1,
              1,
              "Keep trial-merge override.",
          ),
      )

      # Changed previously inactive row reset to active=1, vetted=0, override=0 + NULL prose
      cur.execute(
          "SELECT raw_wound, wound, trap, circuit_breaker, reflex, socratic_probe, "
          "active, vetted, override, override_notes FROM scars WHERE id = 'SCAR-API-0010'"
      )
      self.assertEqual(
          cur.fetchone(),
          ("New upstream wound for inactive.", None, None, None, None, None, 1, 0, 0, None),
      )

      # Changed previously overridden row preserves override=1, override_notes, and custom prose
      # while updating raw_* and raw_hash and setting vetted=0 for reconciliation (GH-357)
      cur.execute(
          "SELECT raw_wound, wound, trap, circuit_breaker, reflex, socratic_probe, "
          "active, vetted, override, override_notes FROM scars WHERE id = 'SCAR-API-0011'"
      )
      self.assertEqual(
          cur.fetchone(),
          (
              "New upstream wound for override.",
              "Custom override wound.",
              "Custom override trap.",
              "",
              "Custom override reflex.",
              "Custom override probe?",
              1,
              0,
              1,
              "Custom workflow gate rationale for API-11.",
          ),
      )

      # New upstream row inserted with defaults active=1, vetted=0, override=0, override_notes=NULL
      cur.execute(
          "SELECT active, vetted, override, override_notes FROM scars WHERE ss_id = 'SCAR-API-12'"
      )
      self.assertEqual(cur.fetchone(), (1, 0, 0, None))
      conn.close()

      # Explicit stdout notices for both previously inactive and overridden rows
      self.assertIn("SCAR-API-0010", output)
      self.assertIn("SCAR-API-10", output)
      self.assertIn("SCAR-API-0011", output)
      self.assertIn("SCAR-API-11", output)
      self.assertIn("reconciliation", output.lower())
      self.assertIn("Custom workflow gate rationale for API-11.", output)

      # Updated pipeline and curation count lines without removed subagent names
      self.assertIn("Total scars: 5", output)
      self.assertIn("Complete scars: 3", output)
      self.assertIn("Scars needing processing: 2", output)
      self.assertIn("Scars needing override reconciliation: 1", output)
      self.assertIn("Active scars: 5", output)
      self.assertIn("Inactive scars: 0", output)
      self.assertIn("Vetted scars: 2", output)
      self.assertIn("Unvetted scars: 3", output)
      self.assertIn("Overridden scars: 3", output)


class TestQueryScarsCircuitBreakerAndFilters(unittest.TestCase):
  """Verify query_scars() conditional circuit_breaker filter, FTS5/LIKE, stacking, and session ledger."""

  def test_query_scars_conditional_circuit_breaker_completeness(self) -> None:
    """Verify query_scars() excludes rows missing required circuit_breaker while allowing empty when raw is empty."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "cb_filter.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      # 1. Has raw_circuit_breaker, missing circuit_breaker (NULL) -> MUST BE EXCLUDED
      _insert_scar_row(
          conn,
          scar_id="SCAR-CB-0001",
          ss_id="SCAR-CB-01",
          title="Missing Required Breaker Null",
          raw_circuit_breaker="Stop immediately on failure.",
          circuit_breaker=None,
      )
      # 2. Has raw_circuit_breaker, empty circuit_breaker ('') -> MUST BE EXCLUDED
      _insert_scar_row(
          conn,
          scar_id="SCAR-CB-0002",
          ss_id="SCAR-CB-02",
          title="Missing Required Breaker Empty",
          raw_circuit_breaker="Stop immediately on failure.",
          circuit_breaker="   ",
      )
      # 3. Has raw_circuit_breaker AND non-empty circuit_breaker -> INCLUDED
      _insert_scar_row(
          conn,
          scar_id="SCAR-CB-0003",
          ss_id="SCAR-CB-03",
          title="Complete With Breaker",
          raw_circuit_breaker="Stop immediately on failure.",
          circuit_breaker="If failure occurs, stop immediately.",
      )
      # 4. Empty raw_circuit_breaker AND NULL circuit_breaker -> INCLUDED
      _insert_scar_row(
          conn,
          scar_id="SCAR-CB-0004",
          ss_id="SCAR-CB-04",
          title="Complete Without Breaker Null",
          raw_circuit_breaker="",
          circuit_breaker=None,
      )
      # 5. NULL raw_circuit_breaker AND empty circuit_breaker -> INCLUDED
      _insert_scar_row(
          conn,
          scar_id="SCAR-CB-0005",
          ss_id="SCAR-CB-05",
          title="Complete Without Breaker Empty",
          raw_circuit_breaker=None,
          circuit_breaker="",
      )
      conn.close()
      enrich_scars_database(db_path)

      # FTS5 query path
      fts_matches = query_scars(db_path, query="Breaker", limit=10)
      fts_ids = [m["id"] for m in fts_matches]
      self.assertNotIn("SCAR-CB-0001", fts_ids)
      self.assertNotIn("SCAR-CB-0002", fts_ids)
      self.assertIn("SCAR-CB-0003", fts_ids)
      self.assertIn("SCAR-CB-0004", fts_ids)
      self.assertIn("SCAR-CB-0005", fts_ids)

      # Filter-only LIKE/fallback path
      filter_matches = query_scars(db_path, category="ARCH", limit=10)
      filter_ids = [m["id"] for m in filter_matches]
      self.assertEqual(
          sorted(filter_ids),
          ["SCAR-CB-0003", "SCAR-CB-0004", "SCAR-CB-0005"],
      )

  def test_query_scars_legacy_db_without_raw_circuit_breaker_column(self) -> None:
    """Verify query_scars() remains compatible with legacy test DBs lacking raw_circuit_breaker."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy.db")
      conn = sqlite3.connect(db_path)
      conn.execute(
          """
          CREATE TABLE scars (
              id TEXT PRIMARY KEY,
              title TEXT,
              category TEXT,
              category_slug TEXT,
              visibility TEXT,
              workflow_phases TEXT,
              applies_when TEXT,
              graduation_status TEXT,
              wound TEXT,
              trap TEXT,
              circuit_breaker TEXT,
              reflex TEXT,
              socratic_probe TEXT
          )
          """
      )
      conn.execute(
          """
          INSERT INTO scars VALUES (
              'SCAR-LEG-01', 'Legacy Scar', 'ARCH', 'arch', 'public',
              '["Target 30: tdd"]', 'Python', 'graduated',
              'Legacy wound.', 'Legacy trap.', '', 'Legacy reflex.', 'Did you check legacy?'
          )
          """
      )
      conn.commit()
      conn.close()

      matches = query_scars(db_path, query="Legacy", limit=5)
      self.assertEqual(len(matches), 1)
      self.assertEqual(matches[0]["id"], "SCAR-LEG-01")

  def test_path_resolution_stacking_and_session_ledger(self) -> None:
    """Verify resolve_scars_db_path(s), stacked deduplication, exclude_categories, and session ledger."""
    with tempfile.TemporaryDirectory() as tmpdir:
      explicit = os.path.join(tmpdir, "explicit.db")
      self.assertEqual(resolve_scars_db_path(db_path=explicit), os.path.abspath(explicit))

      db_high = os.path.join(tmpdir, "high.db")
      db_low = os.path.join(tmpdir, "low.db")
      for path, title, category in (
          (db_high, "High Priority Scar", "ARCH"),
          (db_low, "Low Priority Duplicate", "ARCH"),
      ):
        conn = sqlite3.connect(path)
        init_scars_db_schema(conn)
        _insert_scar_row(
            conn,
            scar_id="SCAR-ARCH-0001",
            ss_id="SCAR-ARCH-01",
            title=title,
            category=category,
        )
        conn.close()
        enrich_scars_database(path)

      # Add a workflow scar to db_low to verify exclude_categories=["WORKFLOW"]
      conn = sqlite3.connect(db_low)
      _insert_scar_row(
          conn,
          scar_id="SCAR-PROC-0001",
          ss_id="SCAR-PROC-01",
          title="Workflow Process Scar",
          category="PROC",
      )
      conn.close()
      enrich_scars_database(db_low)

      paths = resolve_scars_db_paths(db_path=db_high)
      self.assertEqual(paths[0], os.path.abspath(db_high))

      stacked = query_scars(
          [db_high, db_low],
          category="ARCH",
          exclude_categories=["WORKFLOW"],
          limit=5,
      )
      self.assertEqual(len(stacked), 1)
      self.assertEqual(stacked[0]["title"], "High Priority Scar")

      # Session ledger load/save/partition
      state_dir = os.path.join(tmpdir, "state")
      os.makedirs(state_dir, exist_ok=True)
      save_session_scars(["SCAR-ARCH-0001"], state_dir=state_dir)
      loaded = load_session_scars(state_dir=state_dir)
      self.assertEqual(loaded, {"SCAR-ARCH-0001"})
      selected, reminders, updated = partition_session_scars(
          stacked, loaded, limit=3, refresh_loaded=False
      )
      self.assertEqual(len(reminders), 1)
      self.assertTrue(selected[0]["alreadyLoaded"])
      self.assertIn("SCAR-ARCH-0001", updated)

  def test_extract_protected_spans_and_verify_scar_transformation(self) -> None:
    """Verify span extraction and transformation verification helpers in lib/scars/db.py."""
    spans = extract_protected_spans(
        "Check `inline $x$` and $a + b$ and $$E = mc^2$$ and ```py\nx=1\n```."
    )
    self.assertEqual(spans["inline_math"], ["$a + b$"])
    self.assertEqual(spans["display_math"], ["$$E = mc^2$$"])
    self.assertEqual(spans["fenced_code"], ["```py\nx=1\n```"])

    raw_row = {
        "raw_wound": "Wound $x$.",
        "raw_trap": "Trap.",
        "raw_circuit_breaker": "",
        "raw_reflex": "Reflex.",
    }
    good = {
        "wound": "Simple wound $x$.",
        "trap": "Simple trap.",
        "circuit_breaker": "",
        "reflex": "Simple reflex.",
        "socratic_probe": "Did you check $x$?",
    }
    self.assertEqual(verify_scar_transformation(raw_row, good), [])
    bad = dict(good, wound="Missing formula.")
    self.assertTrue(verify_scar_transformation(raw_row, bad))


class TestScarCurationFlagsSchemaAndQueries(unittest.TestCase):
  """Verify active, vetted, and override curation columns, selectors, counts, and query filtering (GH-343)."""

  def test_init_scars_db_schema_migrates_curation_columns_idempotently(self) -> None:
    """Verify init_scars_db_schema adds active, vetted, override, and override_notes with defaults without altering rows."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy_schema.db")
      conn = sqlite3.connect(db_path)
      conn.execute(
          """
          CREATE TABLE scars (
              id TEXT NOT NULL PRIMARY KEY,
              ss_id TEXT,
              title TEXT,
              category TEXT,
              category_slug TEXT,
              visibility TEXT,
              workflow_phases TEXT,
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
              original_id TEXT
          )
          """
      )
      conn.execute(
          """
          INSERT INTO scars (
              id, ss_id, title, category, category_slug, visibility,
              workflow_phases, applies_when, graduation_status,
              raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash,
              wound, trap, circuit_breaker, reflex, socratic_probe, source
          ) VALUES (
              'SCAR-ARCH-0001', 'SCAR-ARCH-01', 'Existing Scar', 'ARCH', 'arch',
              'public', '["Target 30: tdd"]', 'Python', 'graduated',
              'Raw wound.', 'Raw trap.', '', 'Raw reflex.', 'hash-1',
              'Simple wound.', 'Simple trap.', '', 'Simple reflex.',
              'Did you check?', 'upstream'
          )
          """
      )
      conn.commit()

      init_scars_db_schema(conn)
      # Second call must be strictly idempotent.
      init_scars_db_schema(conn)

      cur = conn.cursor()
      cur.execute("PRAGMA table_info(scars)")
      col_info = {row[1]: row for row in cur.fetchall()}
      self.assertIn("active", col_info)
      self.assertIn("vetted", col_info)
      self.assertIn("override", col_info)
      self.assertIn("override_notes", col_info)
      self.assertEqual(col_info["active"][4], "1")
      self.assertEqual(col_info["vetted"][4], "0")
      self.assertEqual(col_info["override"][4], "0")
      self.assertIsNone(col_info["override_notes"][4])

      cur.execute(
          "SELECT title, wound, active, vetted, override, override_notes "
          "FROM scars WHERE id = 'SCAR-ARCH-0001'"
      )
      self.assertEqual(
          cur.fetchone(), ("Existing Scar", "Simple wound.", 1, 0, 0, None)
      )
      conn.close()

  def test_query_scars_filters_inactive_rows_and_auto_migrates_legacy_db(
      self,
  ) -> None:
    """Verify query_scars omits active=0 on FTS5/LIKE paths and auto-migrates legacy DBs lacking active."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "curation_query.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-ARCH-0001",
          ss_id="SCAR-ARCH-01",
          title="Active Nebula Guard",
          category="ARCH",
          wound="Active nebula failure.",
          trap="Active nebula trap.",
          reflex="Apply active nebula guard.",
          socratic_probe="Did you apply active nebula guard?",
      )
      _insert_scar_row(
          conn,
          scar_id="SCAR-ARCH-0002",
          ss_id="SCAR-ARCH-02",
          title="Ignored Nebula Guard",
          category="ARCH",
          wound="Ignored nebula failure.",
          trap="Ignored nebula trap.",
          reflex="Apply ignored nebula guard.",
          socratic_probe="Did you apply ignored nebula guard?",
      )
      conn.execute(
          "UPDATE scars SET active = 0, vetted = 1 WHERE id = 'SCAR-ARCH-0002'"
      )
      conn.commit()
      conn.close()
      enrich_scars_database(db_path)

      # FTS5 path excludes active = 0.
      fts_res = query_scars(db_path, query="Nebula", limit=10)
      self.assertEqual([r["id"] for r in fts_res], ["SCAR-ARCH-0001"])

      # LIKE / filter-only path excludes active = 0.
      filter_res = query_scars(db_path, category="ARCH", limit=10)
      self.assertEqual([r["id"] for r in filter_res], ["SCAR-ARCH-0001"])

      # Legacy DB without active/vetted/override columns auto-migrates on query.
      legacy_path = os.path.join(tmpdir, "legacy_missing_curation.db")
      lconn = sqlite3.connect(legacy_path)
      lconn.execute(
          """
          CREATE TABLE scars (
              id TEXT PRIMARY KEY,
              title TEXT,
              category TEXT,
              category_slug TEXT,
              visibility TEXT,
              workflow_phases TEXT,
              applies_when TEXT,
              graduation_status TEXT,
              wound TEXT,
              trap TEXT,
              circuit_breaker TEXT,
              reflex TEXT,
              socratic_probe TEXT
          )
          """
      )
      lconn.execute(
          """
          INSERT INTO scars VALUES (
              'SCAR-LEG-99', 'Legacy Auto Migrate Scar', 'ARCH', 'arch', 'public',
              '["Target 30: tdd"]', 'Python', 'graduated',
              'Legacy wound.', 'Legacy trap.', '', 'Legacy reflex.', 'Did you migrate?'
          )
          """
      )
      lconn.commit()
      lconn.close()

      legacy_res = query_scars(legacy_path, query="Migrate", limit=5)
      self.assertEqual([r["id"] for r in legacy_res], ["SCAR-LEG-99"])

      verify_conn = sqlite3.connect(legacy_path)
      verify_cur = verify_conn.cursor()
      verify_cur.execute("PRAGMA table_info(scars)")
      migrated_cols = {row[1] for row in verify_cur.fetchall()}
      self.assertTrue({"active", "vetted", "override"}.issubset(migrated_cols))
      verify_cur.execute(
          "SELECT active, vetted, override FROM scars WHERE id = 'SCAR-LEG-99'"
      )
      self.assertEqual(verify_cur.fetchone(), (1, 0, 0))
      verify_conn.close()

  def test_query_scars_falls_back_without_active_filter_on_read_only_legacy_db(
      self,
  ) -> None:
    """Verify an unmigratable read-only legacy DB still returns rows and stays unmodified (SCAR-TEST-24)."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
      self.skipTest("root bypasses read-only file permissions")
    with tempfile.TemporaryDirectory() as tmpdir:
      legacy_path = os.path.join(tmpdir, "legacy_read_only.db")
      lconn = sqlite3.connect(legacy_path)
      lconn.execute(
          """
          CREATE TABLE scars (
              id TEXT PRIMARY KEY,
              title TEXT,
              category TEXT,
              category_slug TEXT,
              visibility TEXT,
              workflow_phases TEXT,
              applies_when TEXT,
              graduation_status TEXT,
              wound TEXT,
              trap TEXT,
              circuit_breaker TEXT,
              reflex TEXT,
              socratic_probe TEXT
          )
          """
      )
      lconn.execute(
          """
          INSERT INTO scars VALUES (
              'SCAR-LEG-98', 'Read Only Legacy Scar', 'ARCH', 'arch', 'public',
              '[\"Target 30: tdd\"]', 'Python', 'graduated',
              'Legacy wound.', 'Legacy trap.', '', 'Legacy reflex.', 'Did you read?'
          )
          """
      )
      lconn.commit()
      lconn.close()
      with open(legacy_path, "rb") as fh:
        before_bytes = fh.read()
      os.chmod(legacy_path, 0o444)

      try:
        res = query_scars(legacy_path, category="ARCH", limit=5)
      finally:
        os.chmod(legacy_path, 0o644)

      self.assertEqual([r["id"] for r in res], ["SCAR-LEG-98"])
      with open(legacy_path, "rb") as fh:
        self.assertEqual(fh.read(), before_bytes)
      verify_conn = sqlite3.connect(legacy_path)
      cols = {r[1] for r in verify_conn.execute("PRAGMA table_info(scars)")}
      verify_conn.close()
      self.assertFalse({"active", "vetted", "override"} & cols)

  def test_selectors_skip_overridden_and_inactive_and_counts_report_curation(
      self,
  ) -> None:
    """Verify importer/probe selectors skip override=1 or active=0 rows and status counts include curation keys."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "selectors.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      # 1. Pending importer (active=1, vetted=0, override=0) -> INCLUDED by importer
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0001",
          ss_id="SCAR-API-01",
          wound=None,
          trap=None,
          reflex=None,
          socratic_probe=None,
      )
      # 2. Missing prose but override=1 (vetted=1) -> SKIPPED by importer
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0002",
          ss_id="SCAR-API-02",
          wound=None,
          trap="Trap.",
          reflex="Reflex.",
          socratic_probe=None,
      )
      conn.execute(
          "UPDATE scars SET override = 1, vetted = 1 WHERE id = 'SCAR-API-0002'"
      )
      # 3. Missing prose and active=0 (vetted=1) -> SKIPPED by importer
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0003",
          ss_id="SCAR-API-03",
          wound=None,
          trap=None,
          reflex=None,
          socratic_probe=None,
      )
      conn.execute(
          "UPDATE scars SET active = 0, vetted = 1 WHERE id = 'SCAR-API-0003'"
      )
      # 4. Pending probe writer (active=1, override=0) -> INCLUDED by probe writer
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0004",
          ss_id="SCAR-API-04",
          socratic_probe=None,
      )
      # 5. Missing probe but override=1 -> SKIPPED by probe writer
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0005",
          ss_id="SCAR-API-05",
          socratic_probe=None,
      )
      conn.execute(
          "UPDATE scars SET override = 1, vetted = 1 WHERE id = 'SCAR-API-0005'"
      )
      # 6. Missing probe and active=0 -> SKIPPED by probe writer
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0006",
          ss_id="SCAR-API-06",
          socratic_probe=None,
      )
      conn.execute(
          "UPDATE scars SET active = 0, vetted = 0 WHERE id = 'SCAR-API-0006'"
      )
      # 7. Complete active vetted row
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0007",
          ss_id="SCAR-API-07",
      )
      conn.execute(
          "UPDATE scars SET active = 1, vetted = 1, override = 0 WHERE id = 'SCAR-API-0007'"
      )
      # 8. Active unvetted override row needing reconciliation (GH-357)
      _insert_scar_row(
          conn,
          scar_id="SCAR-API-0008",
          ss_id="SCAR-API-08",
          raw_circuit_breaker="Upstream halt rule.",
          circuit_breaker=None,
      )
      conn.execute(
          "UPDATE scars SET active = 1, vetted = 0, override = 1, "
          "override_notes = 'Reconcile upstream change.' WHERE id = 'SCAR-API-0008'"
      )
      conn.commit()

      from lib.scars.db import (
          select_scars_needing_processing,
          select_scars_needing_reconciliation,
      )

      cur = conn.cursor()
      importer_ids = [r["id"] for r in select_scars_needing_importer(cur)]
      probe_ids = [r["id"] for r in select_scars_needing_probe_writer(cur)]
      processing_ids = [r["id"] for r in select_scars_needing_processing(cur)]
      reconcile_ids = [r["id"] for r in select_scars_needing_reconciliation(cur)]
      counts = count_scar_pipeline_status(cur)
      conn.close()

      # Overridden scar with cleared circuit_breaker despite non-empty raw_circuit_breaker
      # remains queryable and counted as complete (GH-357 BLOCKER-1)
      override_hits = query_scars(db_path, query="SCAR-API-0008", limit=5)
      self.assertEqual([h["id"] for h in override_hits], ["SCAR-API-0008"])

      self.assertEqual(importer_ids, ["SCAR-API-0001"])
      self.assertEqual(probe_ids, ["SCAR-API-0004"])
      self.assertEqual(processing_ids, ["SCAR-API-0001", "SCAR-API-0004"])
      self.assertEqual(reconcile_ids, ["SCAR-API-0008"])
      self.assertEqual(
          counts,
          {
              "total": 8,
              "complete": 2,
              "needs_importer": 1,
              "needs_probe_writer": 1,
              "needs_processing": 2,
              "needs_reconciliation": 1,
              "active": 6,
              "inactive": 2,
              "vetted": 4,
              "unvetted": 4,
              "overridden": 3,
              "lifecycle_active": 8,
              "hybrid": 0,
              "automated": 0,
              "dormant": 0,
          },
      )


class TestScarOntologyAndBundledDb(unittest.TestCase):
  """Verify ontology invariants and read-only bundled DB preservation."""

  def test_ontology_and_shift_left_targets(self) -> None:
    """Verify 68 domain codes, canonical IDs, and shift-left targets never shift right."""
    self.assertGreaterEqual(len(DOMAIN_CATEGORY_ONTOLOGY), 68)
    self.assertIn("FLUTTER", UPSTREAM_CATEGORY_MAP)
    self.assertEqual(normalize_domain_category("Architecture"), "ARCH")

    reserved = set()
    cid = compute_canonical_scar_id(
        raw_id="SCAR-ARCH-05",
        domain="ARCH",
        languages=["python"],
        reserved_ids=reserved,
    )
    self.assertEqual(cid, "SCAR-LANG-PYTHON-ARCH-0005")
    self.assertEqual(parse_upstream_targets(["Target 30: tdd"]), [30])
    mf_targets, _ = compute_makeflow_targets(["Target 30: tdd"], domain="ARCH")
    self.assertIn(15, mf_targets)
    self.assertIn(20, mf_targets)
    self.assertNotIn(40, mf_targets)
    excluded = resolve_excluded_category_tokens(["WORKFLOW"])
    self.assertIn("PROC", excluded)

  def test_select_primary_language_respects_non_shell_domains_and_parses_namespaces(
      self,
  ) -> None:
    """Verify domain-aware primary language selection and canonical namespace parsing (GH-378)."""
    for dom in ("PROC", "GIT", "REVIEW", "HCI", "GOV", "TOOL", "CI", "DOC"):
      self.assertIn(dom, NON_SHELL_DOMAINS)
      self.assertIsNone(select_primary_language(["bash"], domain=dom))
      self.assertEqual(
          compute_canonical_scar_id(f"SCAR-{dom}-16", dom, ["bash"], set()),
          f"SCAR-{dom}-0016",
      )

    for shell_dom in ("SH", "SCRIPT"):
      self.assertNotIn(shell_dom, NON_SHELL_DOMAINS)
      self.assertEqual(select_primary_language(["bash"], domain=shell_dom), "bash")
      self.assertEqual(
          compute_canonical_scar_id(f"SCAR-{shell_dom}-01", shell_dom, ["bash"], set()),
          f"SCAR-LANG-BASH-{shell_dom}-0001",
      )

    self.assertIn("universal", VALID_SCAR_LANGUAGES)
    self.assertIn("python", VALID_SCAR_LANGUAGES)
    self.assertIn("dart", VALID_SCAR_LANGUAGES)
    self.assertEqual(select_primary_language(["dart"], domain="CI"), "dart")
    self.assertEqual(parse_canonical_namespace("SCAR-PROC"), (None, "PROC"))
    self.assertEqual(
        parse_canonical_namespace("scar-lang-python-arch"), ("python", "ARCH")
    )
    self.assertEqual(
        extract_id_namespace_prefix("SCAR-LANG-BASH-PROC-0016"),
        "SCAR-LANG-BASH-PROC",
    )
    self.assertEqual(extract_id_namespace_prefix("SCAR-PROC-0016"), "SCAR-PROC")

    for bad_ns in (
        "",
        "SCAR-UNKNOWN",
        "SCAR-LANG-UNIVERSAL-PROC",
        "SCAR-LANG-NOTALANG-ARCH",
        "SCAR-PROC-0016",
        "INVALID",
    ):
      with self.subTest(bad_ns=bad_ns):
        with self.assertRaises(ValueError):
          parse_canonical_namespace(bad_ns)

  def test_bundled_db_copy_preserves_makeflow_scars_on_sync(self) -> None:
    """Verify syncing against a temporary copy of bundled scars_registry.db preserves makeflow scars."""
    bundled = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    self.assertTrue(os.path.isfile(bundled))
    with tempfile.TemporaryDirectory() as tmpdir:
      temp_db = os.path.join(tmpdir, "bundled_copy.db")
      shutil.copyfile(bundled, temp_db)

      out = io.StringIO()
      err = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          return_value=MockHTTPResponse(json.dumps({"scars": []})),
      ):
        code = SyncSyntheticScarsScript().execute(
            ["--db-path", temp_db], stdout=out, stderr=err
        )
      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
      conn = sqlite3.connect(temp_db)
      cur = conn.cursor()
      cur.execute(
          "SELECT id FROM scars WHERE source = 'makeflow' ORDER BY id ASC"
      )
      mf_ids = [r[0] for r in cur.fetchall()]
      conn.close()
      self.assertGreaterEqual(len(mf_ids), 1)
      self.assertIn("Total scars:", out.getvalue())

  def test_bundled_scar_git_0018_vetted_override_and_vetting_notes(self) -> None:
    """Verify bundled SCAR-GIT-0018 hybrid lifecycle, enforced_by, override prose, FTS5, and Target 90 exclusion (GH-343, GH-362, GH-602)."""
    bundled = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    self.assertTrue(os.path.isfile(bundled))
    conn = sqlite3.connect(f"file:{bundled}?mode=ro", uri=True)
    try:
      conn.row_factory = sqlite3.Row
      cur = conn.cursor()
      cur.execute("SELECT * FROM scars WHERE id = 'SCAR-GIT-0018'")
      row_obj = cur.fetchone()
      self.assertIsNotNone(row_obj)
      row = dict(row_obj)

      cur.execute("SELECT value FROM meta WHERE key = 'db_size_bytes'")
      size_row = cur.fetchone()
      self.assertIsNotNone(size_row)
      self.assertGreater(int(size_row[0]), 0)
    finally:
      conn.close()

    self.assertEqual(row["source"], "upstream")
    self.assertEqual(row["ss_id"], "SCAR-GIT-18")
    expected_hash = compute_raw_fields_hash(
        row["raw_wound"],
        row["raw_trap"],
        row["raw_circuit_breaker"],
        row["raw_reflex"],
    )
    self.assertEqual(row["raw_hash"], expected_hash)
    self.assertEqual(row["active"], 1)
    self.assertEqual(row["vetted"], 1)
    self.assertEqual(row["override"], 1)
    expected_enforced_by = (
        "lib/guards/pre_tool_guard.py, lib/gates/main_sync.py,"
        " lib/gates/trial_merge.py"
    )
    self.assertEqual(row["lifecycle"], "hybrid")
    self.assertEqual(row["enforced_by"], expected_enforced_by)
    self.assertIn("override_notes", row)
    self.assertTrue((row["override_notes"] or "").strip())
    self.assertIn("trial-merge", (row["override_notes"] or "").lower())
    self.assertTrue((row["circuit_breaker"] or "").strip())
    self.assertNotIn("zero technical risk", (row["trap"] or "").lower())
    self.assertNotIn("trivial-staleness", (row["reflex"] or "").lower())
    self.assertIn("trial-merge", (row["reflex"] or "").lower())
    self.assertIn("ephemeral", (row["reflex"] or "").lower())
    self.assertIn("approved_tree.txt", row["reflex"] or "")
    self.assertIn(r"\operatorname{IsOpenPR}(P)", row["reflex"] or "")
    self.assertIn(r"\operatorname{Land}(P)", row["reflex"] or "")
    self.assertIn("worktree", (row["socratic_probe"] or "").lower())
    self.assertEqual(ScarCandidateValidator().validate(row), [])
    self.assertEqual(
        validate_socratic_probe(row["socratic_probe"], "SCAR-GIT-0018"), []
    )

    # FTS5 query discovers updated SCAR-GIT-0018 by combined-tree terms and canonical id, not ss_id (GH-418)
    by_trial = query_scars(bundled, query="trial-merge", limit=10)
    self.assertIn("SCAR-GIT-0018", [r["id"] for r in by_trial])
    by_canon = query_scars(bundled, query="SCAR-GIT-0018", limit=5)
    self.assertIn("SCAR-GIT-0018", [r["id"] for r in by_canon])
    self.assertNotIn("ssId", by_canon[0])
    self.assertNotIn("ss_id", by_canon[0])
    canon_match = next(
        (r for r in by_canon if r["id"] == "SCAR-GIT-0018"), None
    )
    self.assertIsNotNone(canon_match)
    self.assertEqual(canon_match["lifecycle"], "hybrid")
    self.assertEqual(canon_match["enforced_by"], expected_enforced_by)
    by_hybrid = query_scars(
        bundled, query="SCAR-GIT-0018", lifecycle="hybrid", limit=5
    )
    self.assertIn("SCAR-GIT-0018", [r["id"] for r in by_hybrid])
    by_ssid = query_scars(bundled, query="SCAR-GIT-18", limit=5)
    self.assertNotIn("SCAR-GIT-0018", [r["id"] for r in by_ssid])

    # Target 90 automation evaluation excludes hybrid SCAR-GIT-0018 as already enforced (GH-602)
    auto_report = SessionAutomationEvaluator(
        threshold=3,
        db_paths=[bundled],
        bundled_db=bundled,
        telemetry_metrics={
            ("SCAR-GIT-0018", "bundled"): {
                "runIds": ["r1", "r2", "r3"],
                "citedRunIds": ["r1"],
                "triggeredRunIds": ["r1", "r2", "r3"],
            }
        },
    ).evaluate(
        [
            {
                "scarId": "SCAR-GIT-0018",
                "sourceTier": "bundled",
                "exposureKind": "triggered",
            }
        ],
        current_run_id="r4",
    )
    self.assertEqual(auto_report.candidates, ())
    self.assertEqual(auto_report.excluded_enforced_count, 1)

    # Retired project-local scar registry does not exist inside makeflow-skill (GH-303)
    local_db = os.path.join(_REPO_ROOT, ".workflow", "scars", "scars_registry.db")
    self.assertFalse(os.path.exists(local_db))

    # docs/scar-maintenance.md documents interactive agy prompt and maintain_scars.py workflow
    notes_path = os.path.join(_REPO_ROOT, "docs", "scar-maintenance.md")
    with open(notes_path, "r", encoding="utf-8") as fh:
      notes_text = fh.read()
    self.assertIn("vetted = 1", notes_text)
    self.assertIn("override = 1", notes_text)
    self.assertIn("override_notes", notes_text)
    self.assertIn("active = 0", notes_text)
    self.assertIn("agy", notes_text)
    self.assertIn("scripts/maintain_scars.py", notes_text)
    self.assertIn("needs_reconciliation", notes_text)
    self.assertNotIn("make import-scars", notes_text)
    self.assertNotIn("make probe-scars", notes_text)


class TestFts5StemmingAndFallback(unittest.TestCase):
  """Verify Porter stemming, FTS5 migration, and AND-then-OR recall fallback (GH-364)."""

  def test_init_schema_uses_porter_unicode61_and_migrates_legacy_fts(self) -> None:
    """Verify init_scars_db_schema enables porter unicode61 and migrates legacy unicode61 FTS tables."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "porter_migrate.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-SYS-0008",
          ss_id="SCAR-SYS-08",
          title="Atomic Directory Lock",
          category="SYS",
          wound="Concurrent workers corrupt shared lock files.",
          trap="Checking file existence before creating a lock.",
          reflex="Use atomic mkdir for directory lock ownership.",
          socratic_probe="Did you acquire the directory lock atomically?",
      )
      # Simulate a legacy FTS5 table built without tokenize='porter unicode61'
      conn.execute("DROP TABLE scars_fts")
      conn.execute(
          """
          CREATE VIRTUAL TABLE scars_fts USING fts5(
              id, ss_id, title, category, applies_when,
              wound, trap, reflex, socratic_probe,
              keywords, languages, frameworks, diagnostic_codes,
              workflow_phases, source UNINDEXED, original_id
          )
          """
      )
      conn.commit()

      has_fts5 = init_scars_db_schema(conn)
      self.assertTrue(has_fts5)
      cur = conn.cursor()
      cur.execute(
          "SELECT sql FROM sqlite_master WHERE type='table' AND name='scars_fts'"
      )
      fts_sql = str(cur.fetchone()[0] or "").lower()
      self.assertIn("porter unicode61", fts_sql)
      cur.execute("SELECT COUNT(*) FROM scars_fts")
      self.assertEqual(cur.fetchone()[0], 1)
      conn.close()

  def test_init_schema_omits_ss_id_from_fts_and_migrates_legacy_ss_id_fts(
      self,
  ) -> None:
    """Verify scars_fts excludes ss_id on fresh and migrated DBs while keeping scars.ss_id and index (GH-418)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "fts_no_ss_id.db")
      conn = sqlite3.connect(db_path)
      try:
        has_fts5 = init_scars_db_schema(conn)
        self.assertTrue(has_fts5)
        cur = conn.cursor()

        # scars table retains ss_id column and idx_scars_ss_id partial unique index
        scars_cols = {
            r[1] for r in cur.execute("PRAGMA table_info(scars)").fetchall()
        }
        self.assertIn("ss_id", scars_cols)
        idx_names = {
            r[1] for r in cur.execute("PRAGMA index_list(scars)").fetchall()
        }
        self.assertIn("idx_scars_ss_id", idx_names)

        # Fresh scars_fts table omits ss_id
        fts_cols = {
            r[1] for r in cur.execute("PRAGMA table_info(scars_fts)").fetchall()
        }
        self.assertNotIn("ss_id", fts_cols)
        self.assertIn("id", fts_cols)
        self.assertIn("original_id", fts_cols)

        _insert_scar_row(
            conn,
            scar_id="SCAR-SYS-0008",
            ss_id="SCAR-UPSTREAM-UNIQUE-88",
            title="Atomic Directory Lock",
            category="SYS",
            wound="Concurrent workers corrupt shared lock files.",
            trap="Checking file existence before creating a lock.",
            reflex="Use atomic mkdir for directory lock ownership.",
            socratic_probe="Did you acquire the directory lock atomically?",
        )

        # Simulate a legacy DB whose scars_fts still has ss_id WITH porter unicode61
        conn.execute("DROP TABLE scars_fts")
        conn.execute(
            """
            CREATE VIRTUAL TABLE scars_fts USING fts5(
                id, ss_id, title, category, applies_when,
                wound, trap, reflex, socratic_probe,
                keywords, languages, frameworks, diagnostic_codes,
                workflow_phases, source UNINDEXED, original_id,
                tokenize='porter unicode61'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO scars_fts (
                id, ss_id, title, category, applies_when,
                wound, trap, reflex, socratic_probe,
                keywords, languages, frameworks, diagnostic_codes,
                workflow_phases, source, original_id
            ) VALUES (
                'SCAR-SYS-0008', 'SCAR-UPSTREAM-UNIQUE-88', 'Atomic Directory Lock',
                'SYS', '', 'wound', 'trap', 'reflex', 'probe?',
                '[]', '[]', '[]', '[]', '[]', 'upstream', ''
            )
            """
        )
        conn.commit()

        # Re-running init_scars_db_schema must migrate scars_fts to drop ss_id
        self.assertTrue(init_scars_db_schema(conn))
        migrated_fts_cols = {
            r[1] for r in cur.execute("PRAGMA table_info(scars_fts)").fetchall()
        }
        self.assertNotIn("ss_id", migrated_fts_cols)
        cur.execute("SELECT COUNT(*) FROM scars_fts")
        self.assertEqual(cur.fetchone()[0], 1)

        # Direct FTS5 search must not match ss_id, but must match canonical id
        cur.execute(
            'SELECT id FROM scars_fts WHERE scars_fts MATCH \'"SCAR-UPSTREAM-UNIQUE-88"\''
        )
        self.assertEqual(cur.fetchall(), [])
        cur.execute(
            'SELECT id FROM scars_fts WHERE scars_fts MATCH \'"SCAR-SYS-0008"\''
        )
        self.assertEqual(cur.fetchall(), [("SCAR-SYS-0008",)])
      finally:
        conn.close()

  def test_query_scars_porter_stemming_matches_inflections(self) -> None:
    """Verify Porter stemming matches inflected query terms like locking against lock."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "porter_query.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-SYS-0008",
          ss_id="SCAR-SYS-08",
          title="Atomic Directory Lock",
          category="SYS",
          wound="Concurrent workers corrupt a shared lock file.",
          trap="Checking existence before creating a lock.",
          reflex="Use atomic mkdir for directory lock ownership.",
          socratic_probe="Did you acquire the directory lock atomically?",
      )
      conn.close()
      enrich_scars_database(db_path)

      matches = query_scars(db_path, query="locking", limit=5)
      self.assertEqual([m["id"] for m in matches], ["SCAR-SYS-0008"])
      # Negative falsification check
      self.assertEqual(query_scars(db_path, query="unmatched_xyz_term", limit=5), [])

  def test_query_scars_strict_and_precedence_over_or_fallback(self) -> None:
    """Verify strict AND returns exact multi-token matches without widening to OR."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "and_precedence.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-DB-0001",
          ss_id="SCAR-DB-01",
          title="SQLite Write Lock Contention",
          category="DB",
          wound="SQLite write lock fails under concurrent writers.",
          trap="Opening SQLite without busy timeout.",
          reflex="Set busy timeout before SQLite write lock.",
          socratic_probe="Did you set a SQLite lock timeout?",
      )
      _insert_scar_row(
          conn,
          scar_id="SCAR-DB-0002",
          ss_id="SCAR-DB-02",
          title="SQLite Path Check",
          category="DB",
          wound="SQLite fails on missing parent directories.",
          trap="Opening SQLite before creating directories.",
          reflex="Create parent directories before opening SQLite.",
          socratic_probe="Did you create the parent directory?",
      )
      conn.close()
      enrich_scars_database(db_path)

      matches = query_scars(db_path, query="sqlite locking", limit=5)
      self.assertEqual([m["id"] for m in matches], ["SCAR-DB-0001"])

  def test_query_scars_bm25_or_fallback_ranks_higher_overlap_first(self) -> None:
    """Verify zero-hit strict AND falls back to BM25-ranked OR ordering higher overlap first."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "bm25_or_fallback.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-DB-0001",
          ss_id="SCAR-DB-01",
          title="SQLite Path Naming",
          category="DB",
          wound="SQLite database path uses relative directory.",
          trap="Assuming current working directory stays fixed.",
          reflex="Resolve absolute SQLite database path.",
          socratic_probe="Did you resolve the absolute path?",
      )
      _insert_scar_row(
          conn,
          scar_id="SCAR-DB-0002",
          ss_id="SCAR-DB-02",
          title="SQLite Concurrent Write Transaction",
          category="DB",
          wound="Concurrent SQLite write transaction fails with busy error.",
          trap="Running concurrent write transaction without serialization.",
          reflex="Serialize concurrent SQLite write transaction commits.",
          socratic_probe="Did you serialize concurrent write transactions?",
      )
      conn.close()
      enrich_scars_database(db_path)

      # Neither scar contains "unmatched"; SCAR-DB-0002 matches 4 of 5 tokens, SCAR-DB-0001 matches 1 of 5
      matches = query_scars(
          db_path,
          query="sqlite concurrent write transaction unmatched",
          limit=5,
      )
      self.assertEqual(
          [m["id"] for m in matches],
          ["SCAR-DB-0002", "SCAR-DB-0001"],
      )

  def test_query_scars_legacy_like_falls_back_to_or_for_partial_matches(self) -> None:
    """Verify legacy DB without scars_fts falls back from LIKE AND to LIKE OR."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy_like_or.db")
      conn = sqlite3.connect(db_path)
      conn.execute(
          """
          CREATE TABLE scars (
              id TEXT PRIMARY KEY,
              title TEXT,
              category TEXT,
              category_slug TEXT,
              visibility TEXT,
              workflow_phases TEXT,
              applies_when TEXT,
              graduation_status TEXT,
              wound TEXT,
              trap TEXT,
              circuit_breaker TEXT,
              reflex TEXT,
              socratic_probe TEXT
          )
          """
      )
      conn.execute(
          """
          INSERT INTO scars VALUES (
              'SCAR-LEG-01', 'Legacy SQLite Guard', 'DB', 'db', 'public',
              '["Target 30: tdd"]', 'Python', 'graduated',
              'SQLite write fails.', 'Legacy trap.', '', 'Use transaction.', 'Did you wrap writes?'
          )
          """
      )
      conn.commit()
      conn.close()

      matches = query_scars(db_path, query="sqlite unmatched", limit=5)
      self.assertEqual([m["id"] for m in matches], ["SCAR-LEG-01"])
      self.assertEqual(
          query_scars(db_path, query="unmatched_alpha unmatched_beta", limit=5),
          [],
      )

  def test_bundled_registry_uses_porter_unicode61_and_local_db_is_retired(self) -> None:
    """Verify bundled SQLite registry uses porter unicode61 and project-local DB is retired (GH-364, GH-303)."""
    bundled_path = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    local_path = os.path.join(
        _REPO_ROOT, ".workflow", "scars", "scars_registry.db"
    )
    self.assertTrue(os.path.isfile(bundled_path))
    self.assertFalse(os.path.exists(local_path))

    conn = sqlite3.connect(f"file:{bundled_path}?mode=ro", uri=True)
    try:
      row = conn.execute(
          "SELECT sql FROM sqlite_master WHERE type='table' AND name='scars_fts'"
      ).fetchone()
    finally:
      conn.close()
    self.assertIsNotNone(row, f"Missing scars_fts in {bundled_path}")
    self.assertIn(
        "porter unicode61",
        str(row[0] or "").lower(),
        f"Expected porter unicode61 tokenizer in {bundled_path}",
    )

  def test_sync_preserves_renamed_id_category_and_curated_languages_on_resync(
      self,
  ) -> None:
    """Verify upstream re-sync preserves renamed id, domain category, and curated languages on raw_hash change (GH-378)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "resync_curated.db")
      conn = sqlite3.connect(db_path)
      init_scars_db_schema(conn)
      _insert_scar_row(
          conn,
          scar_id="SCAR-PROC-0001",
          ss_id="SCAR-PROC-16",
          title="Pause Gate Discipline",
          category="PROC",
          raw_wound="Old pause wound.",
          raw_trap="Old pause trap.",
          raw_reflex="Old pause reflex.",
          wound="Simple pause wound.",
          trap="Simple pause trap.",
          reflex="Simple pause reflex.",
          socratic_probe="Did you pause at the gate?",
          source="upstream",
      )
      conn.execute(
          "UPDATE scars SET languages = ?, vetted = 1 WHERE id = 'SCAR-PROC-0001'",
          (json.dumps(["universal"]),),
      )

      _insert_scar_row(
          conn,
          scar_id="SCAR-LANG-PYTHON-DB-0005",
          ss_id="SCAR-ARCH-05",
          title="SQLite Atomic Commit",
          category="DB",
          raw_wound="Old db wound.",
          raw_trap="Old db trap.",
          raw_reflex="Old db reflex.",
          wound="Custom db wound.",
          trap="Custom db trap.",
          reflex="Custom db reflex.",
          socratic_probe="Did you wrap SQLite writes?",
          source="upstream",
      )
      conn.execute(
          "UPDATE scars SET languages = ?, vetted = 1, override = 1, "
          "override_notes = 'Moved to DB domain.' WHERE id = 'SCAR-LANG-PYTHON-DB-0005'",
          (json.dumps(["python"]),),
      )
      backfill_raw_hashes_if_needed(conn)
      conn.close()

      upstream_payload = json.dumps({
          "scars": [
              _make_upstream_scar(
                  ss_id="SCAR-PROC-16",
                  title="Pause Gate Discipline",
                  category="PROC",
                  wound="Updated upstream wound mentioning dart and flutter.",
                  trap="Updated trap.",
                  reflex="Run check.\n```bash\ngit status\n```",
              ),
              _make_upstream_scar(
                  ss_id="SCAR-ARCH-05",
                  title="SQLite Atomic Commit",
                  category="ARCH",
                  wound="Updated upstream arch wound without language tags.",
                  trap="Updated trap.",
                  reflex="Updated reflex.",
              ),
              _make_upstream_scar(
                  ss_id="SCAR-PROC-99",
                  title="New Universal Workflow Rule",
                  category="PROC",
                  wound="Operators skip workflow verification.",
                  trap="Assuming terminal check succeeded.",
                  reflex="Verify state.\n```bash\ngit status && gh pr view 1\n```",
              ),
          ]
      })

      out = io.StringIO()
      err = io.StringIO()
      with patch(
          "urllib.request.urlopen",
          return_value=MockHTTPResponse(upstream_payload),
      ):
        code = SyncSyntheticScarsScript().execute(
            ["--db-path", db_path], stdout=out, stderr=err
        )
      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT id, ss_id, category, category_slug, languages FROM scars WHERE ss_id = 'SCAR-PROC-16'"
      )
      self.assertEqual(
          cur.fetchone(),
          ("SCAR-PROC-0001", "SCAR-PROC-16", "PROC", "proc", '["universal"]'),
      )
      cur.execute(
          "SELECT id, ss_id, category, category_slug, languages FROM scars WHERE ss_id = 'SCAR-ARCH-05'"
      )
      self.assertEqual(
          cur.fetchone(),
          ("SCAR-LANG-PYTHON-DB-0005", "SCAR-ARCH-05", "DB", "db", '["python"]'),
      )
      cur.execute(
          "SELECT id, category, languages FROM scars WHERE ss_id = 'SCAR-PROC-99'"
      )
      self.assertEqual(
          cur.fetchone(),
          ("SCAR-PROC-0099", "PROC", '["universal"]'),
      )
      conn.close()

  def test_scar_maintenance_docs_cover_namespace_renaming_and_languages(
      self,
  ) -> None:
    """Verify docs/scar-maintenance.md documents languages, target_namespace, target_domain, and renamed output (GH-378)."""
    doc_path = os.path.join(_REPO_ROOT, "docs", "scar-maintenance.md")
    with open(doc_path, "r", encoding="utf-8") as fh:
      doc_text = fh.read()
    for token in ("languages", "target_namespace", "target_domain", "renamed"):
      self.assertIn(token, doc_text)


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit and contract tests for upstream per-scar JSON and full DB compilation (GH-507).

Covers upstream JSON schema/validation/export (lib/scars/upstream_json.py),
lossless upsert_scar() upstream column preservation (lib/scars/indexing.py),
full scratch SQLite compilation and dual-tree read-only parity checks
(lib/scars/builder.py), upstream sync JSON round-trips (lib/scars/sync.py),
and interactive maintenance CLI JSON read/write/rename/automate/finalize flows
(lib/scars/maintenance.py) using TemporaryDirectory fixtures and read-only
SQLite URI opens (SCAR-TEST-0008, SCAR-TEST-0045, SCAR-SYS-0005, SCAR-ARCH-0005).
"""

import ast
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from typing import Any, Dict, Tuple
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (
    BuildScarsDbScript,
    ScarBuildResult,
    ScarParityReport,
    build_scars_db,
    check_scars_db_parity,
    export_makeflow_scars_to_json,
)
from lib.scars.candidate import count_words_in_sentence, split_into_sentences
from lib.scars.db import (
    compute_raw_fields_hash,
    query_scars,
    select_scar_row_by_id,
    upsert_scar,
)
from lib.scars.maintenance import MaintainScarsScript
from lib.scars.sync import SyncSyntheticScarsScript
from tests.scar_contract_helpers import FakeHttpJsonResponse
from lib.scars.upstream_json import (
    CANONICAL_UPSTREAM_SCAR_JSON_FIELDS,
    SYNC_META_FILENAME,
    compile_upstream_scar_record,
    delete_upstream_scar_json,
    export_upstream_scars_to_json,
    format_canonical_upstream_scar_json,
    load_sync_meta,
    load_upstream_scar_json_files,
    upstream_scar_json_relpath,
    validate_upstream_scar_json_record,
    write_sync_meta,
    write_upstream_scar_json,
)


def _make_valid_upstream_json(**overrides: Any) -> Dict[str, Any]:
  """Build a valid canonical upstream per-scar JSON record."""
  raw_wound = "Raw `foo()` call drops buffered bytes on close."
  raw_trap = "Developers assume `foo()` flushes before closing."
  raw_cb = ""
  raw_reflex = "Call `flush()` before `foo()` closes the stream."
  record: Dict[str, Any] = {
      "id": "SCAR-LANG-PYTHON-STORAGE-0099",
      "ss_id": "SCAR-STORAGE-99",
      "original_id": None,
      "title": "Flush Stream Before Closing Buffer",
      "category": "STORAGE",
      "visibility": "Public (Universal Systems Reflex)",
      "languages": ["python"],
      "frameworks": [],
      "diagnostic_codes": [],
      "mf_targets": [15, 20, 30],
      "workflow_phases": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
      ],
      "ss_targets": [
          "Target 20: plan",
          "Target 30: tdd",
      ],
      "applies_when": "Closing buffered Python output streams",
      "graduation_status": "",
      "raw_wound": raw_wound,
      "raw_trap": raw_trap,
      "raw_circuit_breaker": raw_cb,
      "raw_reflex": raw_reflex,
      "raw_hash": compute_raw_fields_hash(raw_wound, raw_trap, raw_cb, raw_reflex),
      "wound": "Calling `foo()` drops buffered bytes when streams close.",
      "trap": "Developers assume `foo()` flushes buffers automatically.",
      "circuit_breaker": None,
      "reflex": "Call `flush()` before `foo()` closes the stream.",
      "socratic_probe": "Does this stream call `flush()` before `foo()` closes the handle?",
      "keywords": [
          "python buffered stream close",
          "flush output file handle",
          "io buffer stream cleanup",
          "file stream flush order",
          "buffered writer close",
      ],
      "active": 1,
      "vetted": 1,
      "override": 0,
      "override_notes": None,
      "lifecycle": "active",
      "enforced_by": None,
      "license": None,
      "reference_source": None,
      "reference_url": None,
  }
  record.update(overrides)
  if "raw_hash" not in overrides:
    record["raw_hash"] = compute_raw_fields_hash(
        record.get("raw_wound"),
        record.get("raw_trap"),
        record.get("raw_circuit_breaker"),
        record.get("raw_reflex"),
    )
  return record


def _write_json_file(root_dir: str, rel_path: str, payload: Any) -> str:
  """Write a JSON payload under root_dir and return the absolute path."""
  abs_path = os.path.join(root_dir, rel_path)
  os.makedirs(os.path.dirname(abs_path), exist_ok=True)
  with open(abs_path, "w", encoding="utf-8") as handle:
    if isinstance(payload, str):
      handle.write(payload)
    else:
      json.dump(payload, handle, indent=2, ensure_ascii=False)
      handle.write("\n")
  return abs_path


class TestUpstreamScarJsonContractAndUpsert(unittest.TestCase):
  """Slice 1: Upstream JSON validation, compilation, atomic I/O, export, and lossless upsert."""

  BUNDLED_DB = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
  )

  def test_validates_complete_overridden_inactive_dormant_and_unprocessed_upstream_scars(
      self,
  ) -> None:
    """Validator accepts all five valid upstream lifecycle/curation states cleanly."""
    complete = _make_valid_upstream_json()
    self.assertEqual(validate_upstream_scar_json_record(complete), [])

    overridden = _make_valid_upstream_json(
        id="SCAR-ARCH-0091",
        ss_id="SCAR-ARCH-91",
        category="ARCH",
        languages=["universal"],
        override=1,
        override_notes="Makeflow uses explicit flush helper instead of raw foo().",
        wound="Closing streams without flushing loses pending records.",
        trap="Developers expect implicit buffer flush on handle close.",
        circuit_breaker="If a writer buffers bytes, stop and flush first.",
        reflex="Flush buffered writers explicitly before closing handles.",
        socratic_probe="Did you flush every buffered writer before closing? Did you halt if buffering is active?",
    )
    self.assertEqual(validate_upstream_scar_json_record(overridden), [])

    inactive = _make_valid_upstream_json(
        id="SCAR-PROC-0092",
        ss_id="SCAR-PROC-92",
        category="PROC",
        languages=["universal"],
        mf_targets=[20, 30],
        workflow_phases=["Target 20: plan", "Target 30: tdd"],
        ss_targets=[""],
        wound=None,
        trap=None,
        circuit_breaker=None,
        reflex=None,
        socratic_probe=None,
        active=0,
        vetted=1,
        override=0,
        override_notes=None,
    )
    self.assertEqual(validate_upstream_scar_json_record(inactive), [])

    dormant = _make_valid_upstream_json(
        id="SCAR-TEST-0093",
        ss_id="SCAR-TEST-93",
        category="TEST",
        languages=["universal"],
        mf_targets=[20, 30],
        workflow_phases=["Target 20: plan", "Target 30: tdd"],
        graduation_status="Dormant (Model-Superseded)",
        lifecycle="dormant",
        enforced_by=None,
    )
    self.assertEqual(validate_upstream_scar_json_record(dormant), [])

    unprocessed = _make_valid_upstream_json(
        id="SCAR-ARCH-0094",
        ss_id="SCAR-ARCH-94",
        category="ARCH",
        languages=["universal"],
        wound=None,
        trap=None,
        circuit_breaker=None,
        reflex=None,
        socratic_probe=None,
        active=1,
        vetted=0,
        override=0,
        override_notes=None,
    )
    self.assertEqual(validate_upstream_scar_json_record(unprocessed), [])

  def test_rejects_invalid_upstream_fields_duplicates_and_empty_dir(self) -> None:
    """Validator and loader fail closed with specific diagnostics on invalid upstream JSON."""
    bad_cases = (
        ("missing_ss_id", _make_valid_upstream_json(ss_id=None), "ss_id"),
        ("blank_ss_id", _make_valid_upstream_json(ss_id="   "), "ss_id"),
        ("padded_id", _make_valid_upstream_json(id=" SCAR-LANG-PYTHON-STORAGE-0099"), "whitespace"),
        ("unknown_key", _make_valid_upstream_json(extra_junk=1), "unknown key"),
        ("bad_raw_hash", _make_valid_upstream_json(raw_hash="deadbeef"), "raw_hash"),
        ("override_no_notes", _make_valid_upstream_json(override=1, override_notes=None), "override_notes"),
        ("non_override_with_notes", _make_valid_upstream_json(override=0, override_notes="stale"), "override_notes"),
        ("inactive_unvetted", _make_valid_upstream_json(active=0, vetted=0), "vetted"),
        ("unprocessed_vetted", _make_valid_upstream_json(wound=None, trap=None, reflex=None, socratic_probe=None, vetted=1), "vetted"),
        (
            "raw_span_drift",
            _make_valid_upstream_json(
                raw_wound="Drops bytes.\n```python\nfoo()\n```",
                wound="Missing fenced block completely.",
            ),
            "fenced_code",
        ),
        ("semicolon_prose", _make_valid_upstream_json(wound="Calling `foo()` fails; drops buffered bytes."), "semicolon"),
        ("bad_probe", _make_valid_upstream_json(socratic_probe="Not a question."), "?"),
        ("bool_override", _make_valid_upstream_json(override=True), "override"),
        ("graduated_no_ref", _make_valid_upstream_json(lifecycle="graduated", enforced_by=None), "enforced_by"),
    )
    for label, candidate, expected_token in bad_cases:
      with self.subTest(case=label):
        errs = validate_upstream_scar_json_record(candidate)
        self.assertTrue(
            any(expected_token.lower() in err.lower() for err in errs),
            f"Case '{label}' expected '{expected_token}' in {errs}",
        )

    with tempfile.TemporaryDirectory() as tmpdir:
      up_dir = os.path.join(tmpdir, "scars_upstream")
      scar = _make_valid_upstream_json()
      bad_name = _write_json_file(up_dir, "python/SCAR-LANG-PYTHON-STORAGE-8888.json", scar)
      name_errs = validate_upstream_scar_json_record(
          scar, file_path=bad_name, upstream_dir=up_dir
      )
      self.assertTrue(any("filename" in e.lower() for e in name_errs), name_errs)

      wrong_dir = _write_json_file(up_dir, "universal/SCAR-LANG-PYTHON-STORAGE-0099.json", scar)
      dir_errs = validate_upstream_scar_json_record(
          scar, file_path=wrong_dir, upstream_dir=up_dir
      )
      self.assertTrue(any("directory" in e.lower() for e in dir_errs), dir_errs)

      dup_dir = os.path.join(tmpdir, "dup_upstream")
      _write_json_file(dup_dir, "python/SCAR-LANG-PYTHON-STORAGE-0099.json", scar)
      dup_ss = _make_valid_upstream_json(
          id="SCAR-LANG-PYTHON-STORAGE-0098",
          ss_id="SCAR-STORAGE-99",
      )
      _write_json_file(dup_dir, "python/SCAR-LANG-PYTHON-STORAGE-0098.json", dup_ss)
      _, dup_errs = load_upstream_scar_json_files(dup_dir)
      self.assertTrue(any("duplicate ss_id" in e.lower() for e in dup_errs), dup_errs)

      empty_dir = os.path.join(tmpdir, "empty_upstream")
      os.makedirs(empty_dir, exist_ok=True)
      _, empty_errs = load_upstream_scar_json_files(empty_dir)
      self.assertTrue(any("no *.json" in e.lower() for e in empty_errs), empty_errs)
      ok_empty, ok_errs = load_upstream_scar_json_files(empty_dir, allow_empty=True)
      self.assertEqual(ok_empty, [])
      self.assertEqual(ok_errs, [])

  def test_upsert_scar_preserves_upstream_empty_status_override_notes_and_null_prose(
      self,
  ) -> None:
    """upsert_scar preserves empty graduation_status, override_notes, and NULL prose for upstream rows."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "upstream_upsert.db")
      overridden = _make_valid_upstream_json(
          id="SCAR-ARCH-0091",
          ss_id="SCAR-ARCH-91",
          category="ARCH",
          languages=["universal"],
          graduation_status="",
          visibility="Public (Universal Systems Reflex)",
          override=1,
          override_notes="Custom Makeflow architecture reflex.",
          wound="Closing streams loses bytes.",
          trap="Assuming flush is automatic.",
          circuit_breaker="",
          reflex="Flush writers before closing.",
          socratic_probe="Did you flush writers before closing?",
      )
      unprocessed = _make_valid_upstream_json(
          id="SCAR-ARCH-0094",
          ss_id="SCAR-ARCH-94",
          category="ARCH",
          languages=["universal"],
          graduation_status="",
          wound=None,
          trap=None,
          circuit_breaker=None,
          reflex=None,
          socratic_probe=None,
          active=1,
          vetted=0,
          override=0,
          override_notes=None,
      )
      upsert_scar(db_path, compile_upstream_scar_record(overridden))
      upsert_scar(db_path, compile_upstream_scar_record(unprocessed))

      conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        cur = conn.cursor()
        ov_row = select_scar_row_by_id(cur, "SCAR-ARCH-0091")
        self.assertIsNotNone(ov_row)
        assert ov_row is not None
        self.assertEqual(ov_row["source"], "upstream")
        self.assertEqual(ov_row["ss_id"], "SCAR-ARCH-91")
        self.assertEqual(ov_row["graduation_status"], "")
        self.assertEqual(ov_row["visibility"], "Public (Universal Systems Reflex)")
        self.assertEqual(ov_row["override"], 1)
        self.assertEqual(
            ov_row["override_notes"], "Custom Makeflow architecture reflex."
        )
        self.assertEqual(ov_row["circuit_breaker"], "")

        un_row = select_scar_row_by_id(cur, "SCAR-ARCH-0094")
        self.assertIsNotNone(un_row)
        assert un_row is not None
        self.assertIsNone(un_row["wound"])
        self.assertIsNone(un_row["trap"])
        self.assertIsNone(un_row["circuit_breaker"])
        self.assertIsNone(un_row["reflex"])
        self.assertIsNone(un_row["socratic_probe"])
        self.assertEqual(un_row["vetted"], 0)
        self.assertEqual(un_row["graduation_status"], "")
      finally:
        conn.close()

  def test_write_delete_sync_meta_and_export_all_683_bundled_upstream_rows_losslessly(
      self,
  ) -> None:
    """Atomic write/delete, _sync_meta.json, and bundled DB export round-trip with zero data loss."""
    with tempfile.TemporaryDirectory() as tmpdir:
      work_dir = os.path.join(tmpdir, "work_upstream")
      scar = _make_valid_upstream_json()
      rel = write_upstream_scar_json(work_dir, scar)
      self.assertEqual(rel, upstream_scar_json_relpath(scar))
      self.assertEqual(rel, "python/SCAR-LANG-PYTHON-STORAGE-0099.json")
      self.assertTrue(os.path.isfile(os.path.join(work_dir, rel)))

      write_sync_meta(work_dir, etag='"etag-1"', last_synced_at="2026-12-13T00:00:00+00:00")
      self.assertTrue(os.path.isfile(os.path.join(work_dir, SYNC_META_FILENAME)))
      meta = load_sync_meta(work_dir)
      self.assertEqual(meta["etag"], '"etag-1"')
      self.assertEqual(meta["last_synced_at"], "2026-12-13T00:00:00+00:00")

      loaded_one, errs_one = load_upstream_scar_json_files(work_dir)
      self.assertEqual(errs_one, [])
      self.assertEqual(len(loaded_one), 1)

      removed = delete_upstream_scar_json(
          work_dir, scar["id"], languages=scar["languages"], category=scar["category"]
      )
      self.assertTrue(removed)
      self.assertFalse(os.path.exists(os.path.join(work_dir, rel)))

      # Export all 683 upstream scars from a temporary copy of bundled DB.
      db_copy = os.path.join(tmpdir, "bundled_copy.db")
      export_dir = os.path.join(tmpdir, "exported_upstream")
      shutil.copyfile(self.BUNDLED_DB, db_copy)

      written = export_upstream_scars_to_json(db_copy, export_dir)
      self.assertEqual(len(written), 683)

      loaded_all, load_errs = load_upstream_scar_json_files(export_dir)
      self.assertEqual(load_errs, [])
      self.assertEqual(len(loaded_all), 683)

      # Verify canonical key order and trailing newline on sample exported file.
      first_abs = os.path.join(export_dir, loaded_all[0][0])
      with open(first_abs, "r", encoding="utf-8") as handle:
        raw_text = handle.read()
      self.assertTrue(raw_text.endswith("\n"))
      self.assertEqual(
          tuple(json.loads(raw_text).keys()),
          CANONICAL_UPSTREAM_SCAR_JSON_FIELDS,
      )

      exported_meta = load_sync_meta(export_dir)
      self.assertTrue(exported_meta.get("etag"))
      self.assertTrue(exported_meta.get("last_synced_at"))


def _make_valid_makeflow_json(**overrides: Any) -> Dict[str, Any]:
  """Build a valid Makeflow-owned per-scar JSON record."""
  record: Dict[str, Any] = {
      "id": "SCAR-LANG-PYTHON-DATA-0099",
      "original_id": None,
      "title": "Use Decimal for Exact Totals",
      "category": "DATA",
      "languages": ["python"],
      "frameworks": [],
      "diagnostic_codes": [],
      "mf_targets": [15, 20, 30],
      "workflow_phases": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
      ],
      "applies_when": "Computing monetary totals in Python",
      "wound": "Binary float totals lose precision during financial reconciliation.",
      "trap": "Developers store currency totals in Python float fields.",
      "circuit_breaker": "If monetary code uses float arithmetic, halt and switch to Decimal.",
      "reflex": "Store monetary totals in decimal.Decimal with explicit quantization.",
      "socratic_probe": "Does this financial calculation use decimal.Decimal with explicit rounding?",
      "keywords": [
          "python currency decimal math",
          "fixed point financial total",
          "decimal quantize rounding",
          "exact monetary arithmetic",
          "python decimal module",
      ],
      "license": "MIT",
      "reference_source": "Python Standard Library Documentation",
      "reference_url": "https://docs.python.org/3/library/decimal.html",
      "lifecycle": "active",
      "enforced_by": None,
      "active": 1,
      "vetted": 1,
  }
  record.update(overrides)
  return record


class TestFullScratchBuildAndDualTreeParity(unittest.TestCase):
  """Slice 2: Full scratch SQLite compilation and dual-tree read-only parity."""

  BUNDLED_DB = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
  )

  def test_build_scars_db_compiles_from_scratch_with_no_existing_db_and_is_idempotent(
      self,
  ) -> None:
    """build_scars_db builds a missing DB completely from Makeflow and upstream JSON trees."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scratch.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      write_upstream_scar_json(up_dir, _make_valid_upstream_json())
      write_upstream_scar_json(
          up_dir,
          _make_valid_upstream_json(
              id="SCAR-ARCH-0091",
              ss_id="SCAR-ARCH-91",
              category="ARCH",
              languages=["universal"],
              override=1,
              override_notes="Keep Makeflow custom override.",
              wound="Closing streams loses bytes.",
              trap="Assuming flush is automatic.",
              circuit_breaker="",
              reflex="Flush writers before closing.",
              socratic_probe="Did you flush writers before closing?",
          ),
      )
      write_upstream_scar_json(
          up_dir,
          _make_valid_upstream_json(
              id="SCAR-PROC-0092",
              ss_id="SCAR-PROC-92",
              category="PROC",
              languages=["universal"],
              mf_targets=[20, 30],
              workflow_phases=["Target 20: plan", "Target 30: tdd"],
              ss_targets=[""],
              wound=None,
              trap=None,
              circuit_breaker=None,
              reflex=None,
              socratic_probe=None,
              active=0,
              vetted=1,
          ),
      )
      write_upstream_scar_json(
          up_dir,
          _make_valid_upstream_json(
              id="SCAR-TEST-0093",
              ss_id="SCAR-TEST-93",
              category="TEST",
              languages=["universal"],
              mf_targets=[20, 30],
              workflow_phases=["Target 20: plan", "Target 30: tdd"],
              graduation_status="Dormant (Model-Superseded)",
              lifecycle="dormant",
          ),
      )
      write_upstream_scar_json(
          up_dir,
          _make_valid_upstream_json(
              id="SCAR-ARCH-0094",
              ss_id="SCAR-ARCH-94",
              category="ARCH",
              languages=["universal"],
              wound=None,
              trap=None,
              circuit_breaker=None,
              reflex=None,
              socratic_probe=None,
              active=1,
              vetted=0,
          ),
      )
      write_sync_meta(
          up_dir, etag='"scratch-etag"', last_synced_at="2026-12-13T10:00:00+00:00"
      )

      self.assertFalse(os.path.exists(db_path))
      result = build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      self.assertIsInstance(result, ScarBuildResult)
      self.assertTrue(os.path.isfile(db_path))
      self.assertEqual(result.upserted_count, 1)
      self.assertEqual(result.upstream_upserted_count, 5)
      self.assertEqual(result.total_scars, 6)
      self.assertEqual(result.pruned_ids, ())
      self.assertEqual(result.upstream_pruned_ids, ())
      self.assertEqual(result.db_size_bytes, os.path.getsize(db_path))

      conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        cur = conn.cursor()
        meta_rows = dict(cur.execute("SELECT key, value FROM meta").fetchall())
        self.assertEqual(meta_rows["etag"], '"scratch-etag"')
        self.assertEqual(meta_rows["last_synced_at"], "2026-12-13T10:00:00+00:00")
        self.assertEqual(meta_rows["total_scars"], "6")

        ov = select_scar_row_by_id(cur, "SCAR-ARCH-0091")
        self.assertIsNotNone(ov)
        assert ov is not None
        self.assertEqual(ov["override"], 1)
        self.assertEqual(ov["override_notes"], "Keep Makeflow custom override.")

        unproc = select_scar_row_by_id(cur, "SCAR-ARCH-0094")
        self.assertIsNotNone(unproc)
        assert unproc is not None
        self.assertIsNone(unproc["wound"])
        self.assertEqual(unproc["vetted"], 0)
      finally:
        conn.close()

      # FTS5 queries discover both Makeflow and active upstream scars.
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, query="SCAR-LANG-PYTHON-DATA-0099", limit=5)],
          ["SCAR-LANG-PYTHON-DATA-0099"],
      )
      self.assertEqual(
          [r["id"] for r in query_scars(db_path, query="SCAR-LANG-PYTHON-STORAGE-0099", limit=5)],
          ["SCAR-LANG-PYTHON-STORAGE-0099"],
      )

      # Second rebuild is idempotent with zero pruned rows.
      second = build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      self.assertEqual(second.total_scars, 6)
      self.assertEqual(second.pruned_ids, ())
      self.assertEqual(second.upstream_pruned_ids, ())

  def test_build_rejects_cross_tree_id_collision_and_rolls_back_atomically(
      self,
  ) -> None:
    """Cross-tree ID collisions and mid-batch failures never mutate or corrupt existing DB."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "atomic.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      write_upstream_scar_json(up_dir, _make_valid_upstream_json())
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      with open(db_path, "rb") as handle:
        clean_bytes = handle.read()

      # Add colliding Makeflow scar with same ID as upstream scar.
      colliding_mf = _make_valid_makeflow_json(
          id="SCAR-LANG-PYTHON-STORAGE-0099",
          category="STORAGE",
          languages=["python"],
      )
      colliding_path = _write_json_file(
          mf_dir, "python/SCAR-LANG-PYTHON-STORAGE-0099.json", colliding_mf
      )
      with self.assertRaises(ValueError) as ctx:
        build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      self.assertIn("collision", str(ctx.exception).lower())
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), clean_bytes)
      os.unlink(colliding_path)

      # Mid-batch error leaves original DB untouched and cleans up temp file.
      with mock.patch(
          "lib.scars.builder.upsert_scar",
          side_effect=sqlite3.OperationalError("simulated disk error"),
      ):
        with self.assertRaises(sqlite3.OperationalError):
          build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), clean_bytes)
      leftover_tmps = [
          name for name in os.listdir(tmpdir) if ".tmp" in name
      ]
      self.assertEqual(leftover_tmps, [])

  def test_check_scars_db_parity_verifies_both_trees_and_detects_upstream_and_fts_drift_readonly(
      self,
  ) -> None:
    """--check verifies Makeflow and upstream parity strictly read-only."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "dual_parity.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      up_scar = _make_valid_upstream_json()
      up_rel = write_upstream_scar_json(up_dir, up_scar)
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)

      with open(db_path, "rb") as handle:
        clean_bytes = handle.read()

      report = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertIsInstance(report, ScarParityReport)
      self.assertTrue(report.in_sync, report.to_dict())
      self.assertEqual(report.json_count, 1)
      self.assertEqual(report.db_makeflow_count, 1)
      self.assertEqual(report.upstream_json_count, 1)
      self.assertEqual(report.db_upstream_count, 1)

      out = io.StringIO()
      err = io.StringIO()
      rc = BuildScarsDbScript().execute(
          args=[
              "--check",
              "--db-path",
              db_path,
              "--scars-dir",
              mf_dir,
              "--upstream-dir",
              up_dir,
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertTrue(json.loads(out.getvalue())["in_sync"])
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), clean_bytes)

      # 1. Upstream field drift detected read-only.
      edited = dict(up_scar, title="Changed Upstream Title")
      write_upstream_scar_json(up_dir, edited)
      drift_report = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertFalse(drift_report.in_sync)
      self.assertIn(
          "SCAR-LANG-PYTHON-STORAGE-0099",
          dict(drift_report.upstream_mismatched),
      )
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), clean_bytes)
      write_upstream_scar_json(up_dir, up_scar)

      # 2. Missing upstream row in DB detected read-only.
      extra_up = _make_valid_upstream_json(
          id="SCAR-ARCH-0095",
          ss_id="SCAR-ARCH-95",
          category="ARCH",
          languages=["universal"],
      )
      extra_rel = write_upstream_scar_json(up_dir, extra_up)
      miss_report = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertFalse(miss_report.in_sync)
      self.assertEqual(miss_report.upstream_missing_in_db, ("SCAR-ARCH-0095",))
      os.unlink(os.path.join(up_dir, extra_rel))

      # 3. Stale upstream row in DB detected read-only (when another upstream file exists).
      write_upstream_scar_json(up_dir, extra_up)
      os.unlink(os.path.join(up_dir, up_rel))
      stale_report = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertFalse(stale_report.in_sync)
      self.assertEqual(
          stale_report.upstream_stale_in_db, ("SCAR-LANG-PYTHON-STORAGE-0099",)
      )
      os.unlink(os.path.join(up_dir, extra_rel))
      write_upstream_scar_json(up_dir, up_scar)

      # 4. Upstream FTS5 drift detected read-only.
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "DELETE FROM scars_fts WHERE id = 'SCAR-LANG-PYTHON-STORAGE-0099'"
        )
        conn.commit()
      finally:
        conn.close()
      with open(db_path, "rb") as handle:
        fts_bytes = handle.read()
      fts_report = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertFalse(fts_report.in_sync)
      self.assertIn("SCAR-LANG-PYTHON-STORAGE-0099", fts_report.fts_drift)
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), fts_bytes)

  def test_build_from_scratch_roundtrips_all_bundled_makeflow_and_upstream_scars(
      self,
  ) -> None:
    """Exporting bundled Makeflow + upstream scars and compiling from scratch achieves 0-diff parity."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_copy = os.path.join(tmpdir, "bundled_copy.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")
      fresh_db = os.path.join(tmpdir, "fresh_rebuilt.db")
      shutil.copyfile(self.BUNDLED_DB, db_copy)

      mf_written = export_makeflow_scars_to_json(db_copy, mf_dir)
      up_written = export_upstream_scars_to_json(db_copy, up_dir)
      self.assertEqual(len(up_written), 683)

      res = build_scars_db(fresh_db, mf_dir, upstream_dir=up_dir)
      self.assertEqual(res.upserted_count, len(mf_written))
      self.assertEqual(res.upstream_upserted_count, 683)
      self.assertEqual(res.total_scars, len(mf_written) + 683)

      parity = check_scars_db_parity(fresh_db, mf_dir, upstream_dir=up_dir)
      self.assertTrue(parity.in_sync, parity.to_dict())


class TestSyncSyntheticScarsJsonRoundTrip(unittest.TestCase):
  """Slice 3: SyncSyntheticScarsScript writes upstream JSON files and rebuilds SQLite."""

  def test_sync_writes_new_changed_overridden_dormant_upstream_json_and_rebuilds_db(
      self,
  ) -> None:
    """Sync with --upstream-dir and --scars-dir updates JSON files, _sync_meta, and SQLite."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "synced.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      # 1. Existing normal scar whose raw prose will change upstream.
      write_upstream_scar_json(
          up_dir,
          _make_valid_upstream_json(
              id="SCAR-ARCH-0001",
              ss_id="SCAR-ARCH-1",
              category="ARCH",
              languages=["universal"],
          ),
      )
      # 2. Existing overridden scar whose raw prose will change upstream.
      write_upstream_scar_json(
          up_dir,
          _make_valid_upstream_json(
              id="SCAR-ARCH-0002",
              ss_id="SCAR-ARCH-2",
              category="ARCH",
              languages=["universal"],
              override=1,
              override_notes="Keep Makeflow architecture wording.",
              wound="Custom wound preserved on upstream edit.",
              trap="Custom trap preserved on upstream edit.",
              circuit_breaker="",
              reflex="Custom reflex preserved on upstream edit.",
              socratic_probe="Did you keep the custom override?",
          ),
      )
      # 3. Existing locally automated scar whose status changes upstream.
      write_upstream_scar_json(
          up_dir,
          _make_valid_upstream_json(
              id="SCAR-TEST-0003",
              ss_id="SCAR-TEST-3",
              category="TEST",
              languages=["universal"],
              mf_targets=[20, 30],
              workflow_phases=["Target 20: plan", "Target 30: tdd"],
              lifecycle="automated",
              enforced_by="lib/guards/ast_scrub.py",
          ),
      )

      payload = {
          "scars": [
              {
                  "id": "SCAR-ARCH-1",
                  "title": "Updated Upstream Arch Scar",
                  "category": "ARCH",
                  "categorySlug": "arch",
                  "visibility": "Public (Universal Systems Reflex)",
                  "workflowPhases": ["Target 20: plan", "Target 30: tdd"],
                  "appliesWhen": "Architecture review",
                  "graduationStatus": "",
                  "wound": "Changed upstream raw wound.",
                  "trap": "Changed upstream raw trap.",
                  "circuitBreaker": "",
                  "reflex": "Changed upstream raw reflex.",
              },
              {
                  "id": "SCAR-ARCH-2",
                  "title": "Changed Overridden Arch Scar",
                  "category": "ARCH",
                  "categorySlug": "arch",
                  "visibility": "Public (Universal Systems Reflex)",
                  "workflowPhases": ["Target 20: plan", "Target 30: tdd"],
                  "appliesWhen": "Architecture review",
                  "graduationStatus": "",
                  "wound": "New upstream text on overridden scar.",
                  "trap": "New upstream trap on overridden scar.",
                  "circuitBreaker": "",
                  "reflex": "New upstream reflex on overridden scar.",
              },
              {
                  "id": "SCAR-TEST-3",
                  "title": "Flush Stream Before Closing Buffer",
                  "category": "TEST",
                  "categorySlug": "test",
                  "visibility": "Public (Universal Systems Reflex)",
                  "workflowPhases": ["Target 20: plan", "Target 30: tdd"],
                  "appliesWhen": "Closing buffered Python output streams",
                  "graduationStatus": "Dormant (Model-Superseded)",
                  "wound": "Raw `foo()` call drops buffered bytes on close.",
                  "trap": "Developers assume `foo()` flushes before closing.",
                  "circuitBreaker": "",
                  "reflex": "Call `flush()` before `foo()` closes the stream.",
              },
              {
                  "id": "SCAR-NET-77",
                  "title": "Set Timeouts on HTTP Requests",
                  "category": "NET",
                  "categorySlug": "net",
                  "visibility": "Public (Open Source)",
                  "workflowPhases": ["Target 30: tdd"],
                  "appliesWhen": "Network requests",
                  "graduationStatus": "Dormant (Model-Superseded)",
                  "wound": "Requests without timeouts hang forever.",
                  "trap": "Developers omit timeout arguments.",
                  "circuitBreaker": "",
                  "reflex": "Pass an explicit timeout to every request.",
              },
          ]
      }

      out = io.StringIO()
      err = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse(payload, etag='"sync-507"'),
      ):
        # Note: db_path does not even exist yet before sync!
        rc = SyncSyntheticScarsScript().execute(
            args=[
                "--db-path",
                db_path,
                "--upstream-dir",
                up_dir,
                "--scars-dir",
                mf_dir,
            ],
            stdout=out,
            stderr=err,
        )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertTrue(os.path.isfile(db_path))

      # 1-to-1 parity across both Makeflow and upstream JSON trees!
      parity = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertTrue(parity.in_sync, parity.to_dict())
      self.assertEqual(parity.json_count, 1)
      self.assertEqual(parity.upstream_json_count, 4)

      # Sync metadata persisted to _sync_meta.json.
      sync_meta = load_sync_meta(up_dir)
      self.assertEqual(sync_meta["etag"], '"sync-507"')
      self.assertTrue(sync_meta["last_synced_at"])

      # Verify JSON files directly on disk.
      loaded, errs = load_upstream_scar_json_files(up_dir)
      self.assertEqual(errs, [])
      by_id = {rec["id"]: rec for _, rec in loaded}

      # Changed normal scar cleared prose and reset vetted=0.
      self.assertIsNone(by_id["SCAR-ARCH-0001"]["wound"])
      self.assertEqual(by_id["SCAR-ARCH-0001"]["vetted"], 0)
      self.assertEqual(by_id["SCAR-ARCH-0001"]["raw_wound"], "Changed upstream raw wound.")

      # Changed overridden scar preserved custom prose and override_notes with vetted=0.
      self.assertEqual(
          by_id["SCAR-ARCH-0002"]["wound"],
          "Custom wound preserved on upstream edit.",
      )
      self.assertEqual(by_id["SCAR-ARCH-0002"]["override"], 1)
      self.assertEqual(
          by_id["SCAR-ARCH-0002"]["override_notes"],
          "Keep Makeflow architecture wording.",
      )
      self.assertEqual(by_id["SCAR-ARCH-0002"]["vetted"], 0)
      self.assertEqual(
          by_id["SCAR-ARCH-0002"]["raw_wound"],
          "New upstream text on overridden scar.",
      )

      # Locally automated scar preserved lifecycle='automated' and enforced_by.
      self.assertEqual(by_id["SCAR-TEST-0003"]["lifecycle"], "automated")
      self.assertEqual(
          by_id["SCAR-TEST-0003"]["enforced_by"], "lib/guards/ast_scrub.py"
      )
      self.assertEqual(
          by_id["SCAR-TEST-0003"]["graduation_status"],
          "Dormant (Model-Superseded)",
      )

      # Unmatched scar imported deterministically as unprocessed dormant JSON.
      imported = next(r for r in by_id.values() if r["ss_id"] == "SCAR-NET-77")
      self.assertEqual(imported["lifecycle"], "dormant")
      self.assertIsNone(imported["wound"])
      self.assertEqual(imported["vetted"], 0)
      self.assertEqual(imported["active"], 1)

      # Second sync with HTTP 304 Not Modified succeeds cleanly even if DB deleted.
      os.unlink(db_path)
      out_304 = io.StringIO()
      err_304 = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse({}, status=304, etag='"sync-507"'),
      ):
        rc_304 = SyncSyntheticScarsScript().execute(
            args=[
                "--db-path",
                db_path,
                "--upstream-dir",
                up_dir,
                "--scars-dir",
                mf_dir,
            ],
            stdout=out_304,
            stderr=err_304,
        )
      self.assertEqual(rc_304, 0, err_304.getvalue())
      self.assertIn("304", out_304.getvalue())
      self.assertTrue(os.path.isfile(db_path))
      self.assertTrue(
          check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir).in_sync
      )


class TestMaintainScarsJsonSourceOfTruth(unittest.TestCase):
  """Slice 4: MaintainScarsScript reads and writes upstream JSON and rebuilds SQLite."""

  def test_pending_validate_save_rename_ignore_automate_and_finalize_roundtrip_json_and_db(
      self,
  ) -> None:
    """MaintainScarsScript mutates upstream JSON files atomically and keeps SQLite in 1-to-1 parity."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "maint.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      # 1. Unprocessed upstream scar currently misclassified under python/PROC.
      unproc = _make_valid_upstream_json(
          id="SCAR-LANG-PYTHON-PROC-0010",
          ss_id="SCAR-PROC-10",
          category="PROC",
          languages=["python"],
          mf_targets=[20, 30],
          workflow_phases=["Target 20: plan", "Target 30: tdd"],
          raw_wound="Skipping pause gates breaks human approval.",
          raw_trap="Agents assume local checks prove approval.",
          raw_circuit_breaker="",
          raw_reflex="Stop at pause gates and wait for approval.",
          wound=None,
          trap=None,
          circuit_breaker=None,
          reflex=None,
          socratic_probe=None,
          active=1,
          vetted=0,
          override=0,
      )
      old_proc_rel = write_upstream_scar_json(up_dir, unproc)

      # 2. Overridden scar needing reconciliation (vetted=0).
      reconcile_scar = _make_valid_upstream_json(
          id="SCAR-ARCH-0020",
          ss_id="SCAR-ARCH-20",
          category="ARCH",
          languages=["universal"],
          override=1,
          override_notes="Old override rationale.",
          vetted=0,
          wound="Custom architecture wound.",
          trap="Custom architecture trap.",
          circuit_breaker="",
          reflex="Custom architecture reflex.",
          socratic_probe="Did you keep the architecture boundary clean?",
      )
      write_upstream_scar_json(up_dir, reconcile_scar)

      # 3. Unprocessed scar that will be ignored (active=0).
      ignore_scar = _make_valid_upstream_json(
          id="SCAR-TEST-0030",
          ss_id="SCAR-TEST-30",
          category="TEST",
          languages=["universal"],
          mf_targets=[20, 30],
          workflow_phases=["Target 20: plan", "Target 30: tdd"],
          wound=None,
          trap=None,
          circuit_breaker=None,
          reflex=None,
          socratic_probe=None,
          active=1,
          vetted=0,
      )
      write_upstream_scar_json(up_dir, ignore_scar)

      # pending works directly from JSON even before db_path exists!
      self.assertFalse(os.path.exists(db_path))
      out_p = io.StringIO()
      err_p = io.StringIO()
      rc_p = MaintainScarsScript().execute(
          args=[
              "pending",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--scars-dir",
              mf_dir,
          ],
          stdout=out_p,
          stderr=err_p,
      )
      self.assertEqual(rc_p, 0, err_p.getvalue())
      pending_data = json.loads(out_p.getvalue())
      self.assertEqual(
          [r["id"] for r in pending_data["needs_reconciliation"]],
          ["SCAR-ARCH-0020"],
      )
      self.assertEqual(
          sorted(r["id"] for r in pending_data["needs_processing"]),
          ["SCAR-LANG-PYTHON-PROC-0010", "SCAR-TEST-0030"],
      )

      # Candidate JSON: rename SCAR-LANG-PYTHON-PROC-0010 -> universal SCAR-PROC-*,
      # reconcile SCAR-ARCH-0020 override, and ignore SCAR-TEST-0030.
      cand_path = _write_json_file(
          tmpdir,
          "candidates.json",
          [
              {
                  "id": "SCAR-LANG-PYTHON-PROC-0010",
                  "wound": "Skipping pause gates breaks human approval.",
                  "trap": "Agents assume local checks prove approval.",
                  "circuit_breaker": "",
                  "reflex": "Stop at pause gates and wait for approval.",
                  "socratic_probe": "Did you pause at the gate before advancing?",
                  "keywords": [
                      "pause gate approval",
                      "human workflow gate",
                      "target transition stop",
                      "approval checkpoint",
                      "workflow gate check",
                  ],
                  "languages": ["universal"],
                  "target_namespace": "SCAR-PROC",
                  "active": 1,
                  "vetted": 1,
                  "override": 0,
                  "override_notes": None,
              },
              {
                  "id": "SCAR-ARCH-0020",
                  "wound": "Updated custom architecture wound.",
                  "trap": "Updated custom architecture trap.",
                  "circuit_breaker": "",
                  "reflex": "Keep architecture modules decoupled.",
                  "socratic_probe": "Are architecture modules cleanly decoupled?",
                  "keywords": [
                      "module boundary decoupling",
                      "architecture layer separation",
                      "dependency boundary check",
                      "cohesive module design",
                      "service interface contract",
                  ],
                  "active": 1,
                  "vetted": 1,
                  "override": 1,
                  "override_notes": "Confirmed override after upstream diff review.",
              },
              {
                  "id": "SCAR-TEST-0030",
                  "active": 0,
                  "vetted": 1,
                  "override": 0,
                  "override_notes": None,
              },
          ],
      )

      # validate passes against JSON source of truth.
      out_v = io.StringIO()
      err_v = io.StringIO()
      rc_v = MaintainScarsScript().execute(
          args=[
              "validate",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--scars-dir",
              mf_dir,
              "--input",
              cand_path,
          ],
          stdout=out_v,
          stderr=err_v,
      )
      self.assertEqual(rc_v, 0, out_v.getvalue() + err_v.getvalue())
      self.assertTrue(json.loads(out_v.getvalue())["valid"])

      # save writes updated JSON files (deleting old renamed path) and compiles SQLite.
      out_s = io.StringIO()
      err_s = io.StringIO()
      rc_s = MaintainScarsScript().execute(
          args=[
              "save",
              "--no-vacuum",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--scars-dir",
              mf_dir,
              "--input",
              cand_path,
          ],
          stdout=out_s,
          stderr=err_s,
      )
      self.assertEqual(rc_s, 0, out_s.getvalue() + err_s.getvalue())
      save_payload = json.loads(out_s.getvalue())
      self.assertTrue(save_payload["valid"])
      self.assertIn("SCAR-LANG-PYTHON-PROC-0010", save_payload["renamed"])
      new_proc_id = save_payload["renamed"]["SCAR-LANG-PYTHON-PROC-0010"]
      self.assertTrue(new_proc_id.startswith("SCAR-PROC-"))

      # Old JSON file deleted; new JSON file written under universal/.
      self.assertFalse(os.path.exists(os.path.join(up_dir, old_proc_rel)))
      self.assertTrue(
          os.path.isfile(os.path.join(up_dir, "universal", f"{new_proc_id}.json"))
      )

      # Parity holds immediately after save.
      parity_after_save = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertTrue(parity_after_save.in_sync, parity_after_save.to_dict())

      # automate updates upstream JSON lifecycle='automated' + enforced_by and rebuilds DB.
      out_g = io.StringIO()
      err_g = io.StringIO()
      rc_g = MaintainScarsScript().execute(
          args=[
              "automate",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--scars-dir",
              mf_dir,
              "--id",
              new_proc_id,
              "--enforced-by",
              "lib/guards/turn_boundary.py",
          ],
          stdout=out_g,
          stderr=err_g,
      )
      self.assertEqual(rc_g, 0, err_g.getvalue())
      g_payload = json.loads(out_g.getvalue())
      self.assertEqual(g_payload["automation_prompt"]["formula"], "D < N * C")
      self.assertNotIn("graduation_prompt", g_payload)
      with open(
          os.path.join(up_dir, "universal", f"{new_proc_id}.json"),
          "r",
          encoding="utf-8",
      ) as handle:
        grad_json = json.load(handle)
      self.assertEqual(grad_json["lifecycle"], "automated")
      self.assertEqual(grad_json["enforced_by"], "lib/guards/turn_boundary.py")

      # automate --lifecycle hybrid updates Makeflow JSON to lifecycle='hybrid' and rebuilds DB.
      out_gh = io.StringIO()
      err_gh = io.StringIO()
      rc_gh = MaintainScarsScript().execute(
          args=[
              "automate",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--scars-dir",
              mf_dir,
              "--id",
              "SCAR-LANG-PYTHON-DATA-0099",
              "--lifecycle",
              "hybrid",
              "--enforced-by",
              "lib/guards/output_limit_guard.py",
          ],
          stdout=out_gh,
          stderr=err_gh,
      )
      self.assertEqual(rc_gh, 0, err_gh.getvalue())
      with open(
          os.path.join(mf_dir, "python", "SCAR-LANG-PYTHON-DATA-0099.json"),
          "r",
          encoding="utf-8",
      ) as handle:
        hyb_json = json.load(handle)
      self.assertEqual(hyb_json["lifecycle"], "hybrid")
      self.assertEqual(
          hyb_json["enforced_by"], "lib/guards/output_limit_guard.py"
      )

      # finalize rebuilds SQLite cleanly with VACUUM and reports zero pending scars.
      out_f = io.StringIO()
      err_f = io.StringIO()
      rc_f = MaintainScarsScript().execute(
          args=[
              "finalize",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--scars-dir",
              mf_dir,
          ],
          stdout=out_f,
          stderr=err_f,
      )
      self.assertEqual(rc_f, 0, err_f.getvalue())
      fin_payload = json.loads(out_f.getvalue())
      self.assertEqual(fin_payload["counts"]["needs_processing"], 0)
      self.assertEqual(fin_payload["counts"]["needs_reconciliation"], 0)
      self.assertEqual(fin_payload["counts"]["unvetted"], 0)
      self.assertEqual(fin_payload["counts"]["automated"], 1)
      self.assertEqual(fin_payload["counts"]["hybrid"], 1)
      self.assertEqual(fin_payload["counts"]["inactive"], 1)

      parity_final = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertTrue(parity_final.in_sync, parity_final.to_dict())


class TestBundledUpstreamExportConfigAndDocs(unittest.TestCase):
  """Slice 5: Committed upstream JSON tree, full parity, config, Makefile, and docs."""

  BUNDLED_DB = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
  )
  BUNDLED_SCARS_DIR = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars"
  )
  BUNDLED_UPSTREAM_DIR = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars_upstream"
  )

  def test_committed_upstream_json_tree_and_default_check_mode_have_zero_drift(
      self,
  ) -> None:
    """Committed scars_upstream/ holds all 683 upstream scars and default --check passes 1-to-1."""
    self.assertTrue(
        os.path.isdir(self.BUNDLED_UPSTREAM_DIR),
        f"Missing {self.BUNDLED_UPSTREAM_DIR}",
    )
    loaded, errs = load_upstream_scar_json_files(self.BUNDLED_UPSTREAM_DIR)
    self.assertEqual(errs, [], f"Invalid bundled upstream JSON scars: {errs}")
    self.assertEqual(len(loaded), 683)

    sync_meta = load_sync_meta(self.BUNDLED_UPSTREAM_DIR)
    self.assertTrue(sync_meta.get("etag"))
    self.assertTrue(sync_meta.get("last_synced_at"))

    parity = check_scars_db_parity(
        self.BUNDLED_DB,
        self.BUNDLED_SCARS_DIR,
        upstream_dir=self.BUNDLED_UPSTREAM_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())
    self.assertEqual(parity.upstream_json_count, 683)
    self.assertEqual(parity.db_upstream_count, 683)

    out = io.StringIO()
    err = io.StringIO()
    rc = BuildScarsDbScript().execute(args=["--check"], stdout=out, stderr=err)
    self.assertEqual(rc, 0, err.getvalue())
    payload = json.loads(out.getvalue())
    self.assertTrue(payload["in_sync"])
    self.assertEqual(payload["upstream_json_count"], 683)
    self.assertEqual(payload["db_upstream_count"], 683)

  def test_workflow_config_makefile_and_docs_reflect_full_json_rebuild(
      self,
  ) -> None:
    """.workflow/config.json, Makefile, and docs reflect full JSON-source-of-truth rebuilds."""
    with open(
        os.path.join(_REPO_ROOT, ".workflow", "config.json"),
        "r",
        encoding="utf-8",
    ) as handle:
      cfg = json.load(handle)
    artifacts = cfg["sync"]["deterministicArtifacts"]
    scars_spec = next(
        item
        for item in artifacts
        if item["path"] == "skills/makeflow/data/scars_registry.db"
    )
    self.assertEqual(scars_spec["rebuildCmd"], "make build-scars")
    self.assertEqual(
        scars_spec["verifyCmd"], "python3 scripts/build_scars_db.py --check"
    )

    with open(os.path.join(_REPO_ROOT, "Makefile"), "r", encoding="utf-8") as handle:
      makefile_text = handle.read()
    self.assertIn("--upstream-dir", makefile_text)
    self.assertIn("skills/makeflow/data/scars_upstream", makefile_text)

    for rel_path in (
        "docs/scar-maintenance.md",
        "skills/makeflow/references/09_synthetic_scars_catalog.md",
    ):
      with self.subTest(path=rel_path):
        with open(
            os.path.join(_REPO_ROOT, rel_path), "r", encoding="utf-8"
        ) as handle:
          content = handle.read()
        self.assertIn("skills/makeflow/data/scars_upstream/", content)
        self.assertNotIn(
            "git checkout origin/main -- skills/makeflow/data/scars_registry.db",
            content,
        )

    with open(
        os.path.join(_REPO_ROOT, "docs", "configuration.md"),
        "r",
        encoding="utf-8",
    ) as handle:
      cfg_doc = handle.read()
    self.assertIn('"rebuildCmd": "make build-scars"', cfg_doc)


class TestRound1BlockerAndNboRegressions(unittest.TestCase):
  """Regression tests for Round 1 blockers (BLOCKER-1..4) and NBO-1..3."""

  def test_blocker1_sync_rejects_invalid_upstream_record_before_writing_json_or_sync_meta(
      self,
  ) -> None:
    """BLOCKER-1: Failed sync validation leaves upstream JSON dir, _sync_meta.json, and DB untouched."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "sync_guard.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      write_upstream_scar_json(up_dir, _make_valid_upstream_json())
      write_sync_meta(
          up_dir, etag='"old-etag"', last_synced_at="2026-12-12T00:00:00+00:00"
      )
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      with open(db_path, "rb") as handle:
        before_db = handle.read()

      bad_payload = {
          "scars": [
              {
                  "id": "SCAR-NET-88",
                  "title": "Valid New Scar That Must Not Persist",
                  "category": "NET",
                  "categorySlug": "net",
                  "visibility": "Public (Open Source)",
                  "workflowPhases": ["Target 30: tdd"],
                  "appliesWhen": "Network requests",
                  "graduationStatus": "",
                  "wound": "Requests without timeouts hang.",
                  "trap": "Omitting timeouts.",
                  "circuitBreaker": "",
                  "reflex": "Set explicit timeouts.",
              },
              {
                  "id": "SCAR-NET-89",
                  "title": "Invalid\nMultiline Title",
                  "category": "NET",
                  "categorySlug": "net",
                  "visibility": "Public (Open Source)",
                  "workflowPhases": ["Target 30: tdd"],
                  "appliesWhen": "Network requests",
                  "graduationStatus": "",
                  "wound": "Bad title scar.",
                  "trap": "Bad title trap.",
                  "circuitBreaker": "",
                  "reflex": "Fix title.",
              },
          ]
      }
      out = io.StringIO()
      err = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse(bad_payload, etag='"new-bad-etag"'),
      ):
        rc = SyncSyntheticScarsScript().execute(
            args=[
                "--db-path",
                db_path,
                "--upstream-dir",
                up_dir,
                "--scars-dir",
                mf_dir,
            ],
            stdout=out,
            stderr=err,
        )
      self.assertEqual(rc, 1)
      self.assertIn("title", err.getvalue().lower())
      # Original JSON tree, _sync_meta.json, and DB remain completely untouched.
      loaded, errs = load_upstream_scar_json_files(up_dir)
      self.assertEqual(errs, [])
      self.assertEqual([r["id"] for _, r in loaded], ["SCAR-LANG-PYTHON-STORAGE-0099"])
      self.assertEqual(load_sync_meta(up_dir)["etag"], '"old-etag"')
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), before_db)

  def test_blocker2_automate_rejects_unprocessed_upstream_scar_without_mutating_json(
      self,
  ) -> None:
    """BLOCKER-2: Automating an unprocessed upstream scar fails closed with zero JSON/DB writes."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "grad_guard.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      unproc = _make_valid_upstream_json(
          id="SCAR-ARCH-0094",
          ss_id="SCAR-ARCH-94",
          category="ARCH",
          languages=["universal"],
          wound=None,
          trap=None,
          circuit_breaker=None,
          reflex=None,
          socratic_probe=None,
          active=1,
          vetted=0,
      )
      rel = write_upstream_scar_json(up_dir, unproc)
      abs_json = os.path.join(up_dir, rel)
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      with open(abs_json, "rb") as handle:
        before_json = handle.read()
      with open(db_path, "rb") as handle:
        before_db = handle.read()

      out = io.StringIO()
      err = io.StringIO()
      rc = MaintainScarsScript().execute(
          args=[
              "automate",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--scars-dir",
              mf_dir,
              "--id",
              "SCAR-ARCH-0094",
              "--enforced-by",
              "lib/guards/ast_scrub.py",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 1)
      self.assertIn("vetted=0", err.getvalue().lower())
      with open(abs_json, "rb") as handle:
        self.assertEqual(handle.read(), before_json)
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), before_db)
      self.assertTrue(
          check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir).in_sync
      )

  def test_blocker3_prose_whitespace_and_empty_visibility_compile_with_zero_parity_drift(
      self,
  ) -> None:
    """BLOCKER-3: Leading/trailing prose whitespace and empty visibility='' round-trip with 0 drift."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "norm_parity.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      padded = _make_valid_upstream_json(
          visibility="",
          wound="  Calling `foo()` drops buffered bytes when streams close.  ",
          trap="  Developers assume `foo()` flushes buffers automatically.  ",
          reflex="  Call `flush()` before `foo()` closes the stream.  ",
          socratic_probe="  Does this stream call `flush()` before `foo()` closes the handle?  ",
      )
      formatted = format_canonical_upstream_scar_json(padded)
      self.assertEqual(formatted["visibility"], "")
      self.assertEqual(
          formatted["wound"],
          "Calling `foo()` drops buffered bytes when streams close.",
      )
      compiled = compile_upstream_scar_record(padded)
      self.assertEqual(compiled["visibility"], "")
      self.assertEqual(
          compiled["wound"],
          "Calling `foo()` drops buffered bytes when streams close.",
      )

      # Write padded raw JSON directly (simulating hand-edited whitespace in JSON file).
      _write_json_file(up_dir, "python/SCAR-LANG-PYTHON-STORAGE-0099.json", padded)
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      parity = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertTrue(parity.in_sync, parity.to_dict())

      conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        row = select_scar_row_by_id(conn.cursor(), "SCAR-LANG-PYTHON-STORAGE-0099")
      finally:
        conn.close()
      self.assertIsNotNone(row)
      assert row is not None
      self.assertEqual(row["visibility"], "")

  def test_blocker4_json_save_preserves_db_makeflow_ids_without_scars_dir_and_renames_makeflow_scars(
      self,
  ) -> None:
    """BLOCKER-4: JSON save avoids colliding with DB Makeflow IDs and supports Makeflow renames."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "mf_safe.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      mf_proc = _make_valid_makeflow_json(
          id="SCAR-PROC-0001",
          category="PROC",
          languages=["universal"],
          mf_targets=[20, 30],
          workflow_phases=["Target 20: plan", "Target 30: tdd"],
          circuit_breaker="",
      )
      _write_json_file(mf_dir, "universal/SCAR-PROC-0001.json", mf_proc)

      up_proc = _make_valid_upstream_json(
          id="SCAR-LANG-PYTHON-PROC-0001",
          ss_id="SCAR-PROC-01",
          category="PROC",
          languages=["python"],
          mf_targets=[20, 30],
          workflow_phases=["Target 20: plan", "Target 30: tdd"],
          raw_wound="Skipping pause gates breaks human approval.",
          raw_trap="Agents assume local checks prove approval.",
          raw_circuit_breaker="",
          raw_reflex="Stop at pause gates and wait for approval.",
          wound=None,
          trap=None,
          circuit_breaker=None,
          reflex=None,
          socratic_probe=None,
          active=1,
          vetted=0,
      )
      write_upstream_scar_json(up_dir, up_proc)
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)

      # Part A: Save with --upstream-dir ONLY (no --scars-dir) must not collide with DB SCAR-PROC-0001.
      cand_up = _write_json_file(
          tmpdir,
          "cand_up.json",
          {
              "id": "SCAR-LANG-PYTHON-PROC-0001",
              "wound": "Skipping pause gates breaks human approval.",
              "trap": "Agents assume local checks prove approval.",
              "circuit_breaker": "",
              "reflex": "Stop at pause gates and wait for approval.",
              "socratic_probe": "Did you pause at the gate before advancing?",
              "keywords": [
                  "pause gate approval",
                  "human workflow gate",
                  "target transition stop",
                  "approval checkpoint",
                  "workflow gate check",
              ],
              "languages": ["universal"],
              "target_namespace": "SCAR-PROC",
              "active": 1,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
          },
      )
      out_a = io.StringIO()
      err_a = io.StringIO()
      rc_a = MaintainScarsScript().execute(
          args=[
              "save",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--input",
              cand_up,
          ],
          stdout=out_a,
          stderr=err_a,
      )
      self.assertEqual(rc_a, 0, out_a.getvalue() + err_a.getvalue())
      renamed_up = json.loads(out_a.getvalue())["renamed"]["SCAR-LANG-PYTHON-PROC-0001"]
      self.assertEqual(renamed_up, "SCAR-PROC-0002")

      conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        mf_row = select_scar_row_by_id(conn.cursor(), "SCAR-PROC-0001")
      finally:
        conn.close()
      self.assertIsNotNone(mf_row)
      assert mf_row is not None
      self.assertEqual(mf_row["source"], "makeflow")

      # Part B: Rename a Makeflow scar via save --upstream-dir --scars-dir.
      mf_py_proc = _make_valid_makeflow_json(
          id="SCAR-LANG-PYTHON-PROC-0002",
          category="PROC",
          languages=["python"],
          mf_targets=[20, 30],
          workflow_phases=["Target 20: plan", "Target 30: tdd"],
          wound="Skipping pause gates breaks approval.",
          trap="Agents assume local checks suffice.",
          circuit_breaker="",
          reflex="Wait for approval at pause gates.",
          socratic_probe="Did you wait for approval at the pause gate?",
      )
      old_mf_path = _write_json_file(
          mf_dir, "python/SCAR-LANG-PYTHON-PROC-0002.json", mf_py_proc
      )
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)

      cand_mf = _write_json_file(
          tmpdir,
          "cand_mf.json",
          {
              "id": "SCAR-LANG-PYTHON-PROC-0002",
              "wound": "Skipping pause gates breaks approval.",
              "trap": "Agents assume local checks suffice.",
              "circuit_breaker": "",
              "reflex": "Wait for approval at pause gates.",
              "socratic_probe": "Did you wait for approval at the pause gate?",
              "keywords": [
                  "pause gate approval",
                  "human workflow gate",
                  "target transition stop",
                  "approval checkpoint",
                  "workflow gate check",
              ],
              "languages": ["universal"],
              "target_namespace": "SCAR-PROC",
              "active": 1,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
          },
      )
      out_b = io.StringIO()
      err_b = io.StringIO()
      rc_b = MaintainScarsScript().execute(
          args=[
              "save",
              "--db-path",
              db_path,
              "--upstream-dir",
              up_dir,
              "--scars-dir",
              mf_dir,
              "--input",
              cand_mf,
          ],
          stdout=out_b,
          stderr=err_b,
      )
      self.assertEqual(rc_b, 0, out_b.getvalue() + err_b.getvalue())
      renamed_mf = json.loads(out_b.getvalue())["renamed"]["SCAR-LANG-PYTHON-PROC-0002"]
      self.assertEqual(renamed_mf, "SCAR-PROC-0003")
      self.assertFalse(os.path.exists(old_mf_path))
      self.assertTrue(
          os.path.isfile(os.path.join(mf_dir, "universal", "SCAR-PROC-0003.json"))
      )
      self.assertTrue(
          check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir).in_sync
      )

  def test_nbo1_nbo2_nbo3_docs_public_helpers_and_strict_parity_stray_rows_and_sync_meta(
      self,
  ) -> None:
    """NBO-1..3: Docs accuracy, public peer imports, and stray-row / _sync_meta parity detection."""
    # NBO-1: docs/scar-maintenance.md reflects JSON-tree reads and <= 25 word sentences.
    with open(
        os.path.join(_REPO_ROOT, "docs", "scar-maintenance.md"),
        "r",
        encoding="utf-8",
    ) as handle:
      maint_doc = handle.read()
    self.assertIn("skills/makeflow/data/scars_upstream/", maint_doc)
    for line in maint_doc.splitlines():
      if line.startswith("- **`pending`**") or line.startswith("- **`validate"):
        self.assertIn("JSON", line)
      if line.startswith("2. **Interactive `agy` session"):
        for sentence in split_into_sentences(line):
          self.assertLessEqual(
              count_words_in_sentence(sentence),
              25,
              f"Sentence exceeds 25-word limit: {sentence}",
          )

    # NBO-2: lib/scars/maintenance.py must not import private helpers from builder/upstream_json.
    with open(
        os.path.join(_REPO_ROOT, "lib", "scars", "maintenance.py"),
        "r",
        encoding="utf-8",
    ) as handle:
      tree = ast.parse(handle.read())
    for node in ast.walk(tree):
      if isinstance(node, ast.ImportFrom) and node.module in (
          "lib.scars.builder",
          "lib.scars.upstream_json",
      ):
        for alias in node.names:
          self.assertFalse(
              alias.name.startswith("_"),
              f"maintenance.py imports private helper '{alias.name}' from {node.module}",
          )

    # NBO-3: check_scars_db_parity flags stray non-makeflow/non-upstream rows and _sync_meta drift.
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "strict_parity.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")

      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      write_upstream_scar_json(up_dir, _make_valid_upstream_json())
      write_sync_meta(
          up_dir, etag='"meta-v1"', last_synced_at="2026-12-13T00:00:00+00:00"
      )
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      self.assertTrue(
          check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir).in_sync
      )

      # Inject a stray source='local' row -> must fail parity read-only.
      upsert_scar(
          db_path,
          {
              "id": "SCAR-LOCAL-TEST-0001",
              "title": "Stray Local Scar",
              "category": "TEST",
              "wound": "Stray wound.",
              "trap": "Stray trap.",
              "reflex": "Stray reflex.",
              "socratic_probe": "Why is a stray local row in bundled DB?",
              "source": "local",
          },
      )
      stray_report = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertFalse(stray_report.in_sync)
      self.assertIn("SCAR-LOCAL-TEST-0001", stray_report.unexpected_in_db)

      # Rebuild clean, then drift meta.etag relative to _sync_meta.json -> must fail parity.
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)
      write_sync_meta(
          up_dir, etag='"meta-v2"', last_synced_at="2026-12-13T00:00:00+00:00"
      )
      meta_report = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
      self.assertFalse(meta_report.in_sync)
      self.assertIn("etag", meta_report.meta_drift)

  def test_round2_nbo1_nbo2_readonly_uri_and_clean_mf_writes_tuple(self) -> None:
    """Round 2 NBO-1 & NBO-2: shared readonly_sqlite_uri and 2-tuple mf_writes without dead vars."""
    sync_path = os.path.join(_REPO_ROOT, "lib", "scars", "sync.py")
    maint_path = os.path.join(_REPO_ROOT, "lib", "scars", "maintenance.py")

    with open(sync_path, "r", encoding="utf-8") as handle:
      sync_src = handle.read()
    sync_tree = ast.parse(sync_src)

    # NBO-1 (sync.py): every sqlite3.connect in _run_json_sync must use readonly_sqlite_uri(..., uri=True).
    sync_ro_calls = []
    for node in ast.walk(sync_tree):
      if isinstance(node, ast.FunctionDef) and node.name == "_run_json_sync":
        for child in ast.walk(node):
          if (
              isinstance(child, ast.Call)
              and isinstance(child.func, ast.Attribute)
              and child.func.attr == "connect"
          ):
            sync_ro_calls.append(child)
    self.assertGreaterEqual(len(sync_ro_calls), 1)
    for connect_call in sync_ro_calls:
      self.assertTrue(
          isinstance(connect_call.args[0], ast.Call)
          and isinstance(connect_call.args[0].func, ast.Name)
          and connect_call.args[0].func.id == "readonly_sqlite_uri",
          "sync.py _run_json_sync must call sqlite3.connect(readonly_sqlite_uri(...), uri=True)",
      )
      self.assertTrue(
          any(
              kw.arg == "uri"
              and isinstance(kw.value, ast.Constant)
              and kw.value.value is True
              for kw in connect_call.keywords
          ),
          "sync.py _run_json_sync must pass uri=True to sqlite3.connect",
      )

    # NBO-1 (maintenance.py): no inline '?mode=ro' formatting and no unused urllib.parse import.
    with open(maint_path, "r", encoding="utf-8") as handle:
      maint_src = handle.read()
    self.assertNotIn("?mode=ro", maint_src)
    self.assertNotIn("import urllib.parse", maint_src)

    # NBO-2 (maintenance.py): mf_writes stores 2-tuples (old_rel, formatted_mf) with no dead new_rel.
    maint_tree = ast.parse(maint_src)
    mf_append_arities = []
    mf_loop_arities = []
    for node in ast.walk(maint_tree):
      if isinstance(node, ast.FunctionDef) and node.name == "_handle_json_save":
        for child in ast.walk(node):
          if (
              isinstance(child, ast.Call)
              and isinstance(child.func, ast.Attribute)
              and isinstance(child.func.value, ast.Name)
              and child.func.value.id == "mf_writes"
              and child.func.attr == "append"
              and len(child.args) == 1
              and isinstance(child.args[0], ast.Tuple)
          ):
            mf_append_arities.append(len(child.args[0].elts))
          if (
              isinstance(child, ast.For)
              and isinstance(child.iter, ast.Name)
              and child.iter.id == "mf_writes"
              and isinstance(child.target, ast.Tuple)
          ):
            mf_loop_arities.append(len(child.target.elts))
    self.assertEqual(mf_append_arities, [2])
    self.assertEqual(mf_loop_arities, [2])

    # Behavioral check: special '#' in DB filename works cleanly with readonly_sqlite_uri in finalize/query/sync.
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars#ro.db")
      mf_dir = os.path.join(tmpdir, "scars")
      up_dir = os.path.join(tmpdir, "scars_upstream")
      _write_json_file(
          mf_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_makeflow_json(),
      )
      write_upstream_scar_json(up_dir, _make_valid_upstream_json())
      write_sync_meta(
          up_dir, etag='"etag-hash"', last_synced_at="2026-12-13T00:00:00+00:00"
      )
      build_scars_db(db_path, mf_dir, upstream_dir=up_dir)

      fin_out, fin_err = io.StringIO(), io.StringIO()
      fin_rc = MaintainScarsScript().execute(
          args=[
              "finalize",
              "--db-path",
              db_path,
              "--scars-dir",
              mf_dir,
              "--upstream-dir",
              up_dir,
          ],
          stdout=fin_out,
          stderr=fin_err,
      )
      self.assertEqual(fin_rc, 0, fin_err.getvalue())
      self.assertEqual(json.loads(fin_out.getvalue())["counts"]["total"], 2)

      qry_out, qry_err = io.StringIO(), io.StringIO()
      qry_rc = MaintainScarsScript().execute(
          args=["query", "--db-path", db_path, "--scars=all"],
          stdout=qry_out,
          stderr=qry_err,
      )
      self.assertEqual(qry_rc, 0, qry_err.getvalue())
      self.assertGreaterEqual(json.loads(qry_out.getvalue())["totalResults"], 1)

      sync_out, sync_err = io.StringIO(), io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          side_effect=urllib.error.HTTPError(
              "https://syntheticscars.org/registry.json", 304, "Not Modified", {}, None
          ),
      ):
        sync_rc = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_path, "--upstream-dir", up_dir],
            stdout=sync_out,
            stderr=sync_err,
        )
      self.assertEqual(sync_rc, 0, sync_err.getvalue())


class TestUpstreamDerivedProseFourDigitIds(unittest.TestCase):
  """Verifies 4-digit scar IDs in derived JSON prose, override_notes, and keywords (GH-540)."""

  _SUB4_SCAR_RE = re.compile(r"\bSCAR-(?:[A-Z0-9]+-)+(\d{1,3})\b")
  _DISPLAY_MATH_RE = re.compile(r"\$\$[\s\S]+?\$\$")
  _INLINE_MATH_RE = re.compile(r"(?<!\$)\$(?!\$)([^\$\n]+?)(?<!\$)\$(?!\$)")

  @classmethod
  def _strip_math_spans(cls, text: str) -> str:
    """Mask protected LaTeX math spans while preserving inline code and prose."""
    masked = cls._DISPLAY_MATH_RE.sub(" __DISPLAY_MATH__ ", text or "")
    return cls._INLINE_MATH_RE.sub(" __INLINE_MATH__ ", masked)

  def test_derived_prose_override_notes_and_keywords_use_four_digit_ids(self) -> None:
    """All Makeflow and upstream derived prose (outside override=0 math spans) use 4-digit IDs."""
    mf_dir = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars")
    up_dir = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars_upstream")
    db_path = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db")

    offenders = []
    for root_dir, is_upstream in ((mf_dir, False), (up_dir, True)):
      for dirpath, _, filenames in os.walk(root_dir):
        for fname in sorted(filenames):
          if not fname.endswith(".json") or fname == "_sync_meta.json":
            continue
          fpath = os.path.join(dirpath, fname)
          with open(fpath, "r", encoding="utf-8") as fh:
            rec = json.load(fh)
          override_flag = int(rec.get("override") or 0) if is_upstream else 1
          for field in ("wound", "trap", "circuit_breaker", "reflex", "socratic_probe"):
            val = rec.get(field)
            if not isinstance(val, str) or not val:
              continue
            check_text = self._strip_math_spans(val) if (is_upstream and override_flag == 0) else val
            hits = [m.group(0) for m in self._SUB4_SCAR_RE.finditer(check_text)]
            if hits:
              offenders.append((fname, field, hits))
          if is_upstream:
            notes = rec.get("override_notes")
            if isinstance(notes, str) and notes:
              hits = [m.group(0) for m in self._SUB4_SCAR_RE.finditer(notes)]
              if hits:
                offenders.append((fname, "override_notes", hits))
          for kw in rec.get("keywords") or ():
            if isinstance(kw, str):
              hits = [m.group(0) for m in self._SUB4_SCAR_RE.finditer(kw)]
              if hits:
                offenders.append((fname, "keywords", hits))

    self.assertEqual(offenders, [], f"Found <4-digit scar citations: {offenders[:15]}")

    parity = check_scars_db_parity(db_path, mf_dir, upstream_dir=up_dir)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_protected_override_zero_math_spans_are_byte_identical_to_raw_reflex(
      self,
  ) -> None:
    """The 5 override=0 records with <4-digit IDs inside LaTeX math spans stay byte-identical to raw_reflex."""
    up_dir = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars_upstream")
    protected_relpaths = (
        os.path.join("dart", "SCAR-LANG-DART-ERR-0003.json"),
        os.path.join("universal", "SCAR-PROC-0130.json"),
        os.path.join("universal", "SCAR-PROC-0131.json"),
        os.path.join("universal", "SCAR-PROC-0132.json"),
        os.path.join("universal", "SCAR-REVIEW-0027.json"),
    )

    def _extract_math_spans(text: str) -> Tuple[str, ...]:
      display = self._DISPLAY_MATH_RE.findall(text or "")
      stripped = self._DISPLAY_MATH_RE.sub("", text or "")
      inline = [m.group(0) for m in self._INLINE_MATH_RE.finditer(stripped)]
      return tuple(display + inline)

    for rel in protected_relpaths:
      fpath = os.path.join(up_dir, rel)
      with self.subTest(file=rel):
        with open(fpath, "r", encoding="utf-8") as fh:
          rec = json.load(fh)
        self.assertEqual(int(rec.get("override") or 0), 0)
        reflex_spans = _extract_math_spans(rec.get("reflex", ""))
        raw_spans = _extract_math_spans(rec.get("raw_reflex", ""))
        self.assertGreater(len(raw_spans), 0)
        self.assertEqual(reflex_spans, raw_spans)


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit and contract tests for per-scar JSON source files and build_scars_db (GH-477).

Covers deterministic JSON loading, schema/prose/probe/keyword/SPDX provenance
validation, filename and directory parity enforcement, duplicate ID rejection,
atomic upsert/pruning/finalization via lib/scars/indexing.py:upsert_scar(),
upstream row preservation, read-only --check drift detection, and sync-scars
survival using TemporaryDirectory copies and read-only SQLite URI opens
(SCAR-TEST-08, SCAR-TEST-45, SCAR-SYS-05, SCAR-ARCH-05).
"""

import ast
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    OPTIONAL_SCAR_JSON_FIELDS,
    BuildScarsDbScript,
    ScarBuildResult,
    ScarParityReport,
    _find_non_makeflow_collisions,
    build_scars_db,
    check_scars_db_parity,
    compile_scar_record,
    export_makeflow_scars_to_json,
    load_scar_json_files,
    validate_scar_json_record,
)
from lib.scars.candidate import count_words_in_sentence, split_into_sentences
from lib.scars.db import (
    compute_raw_fields_hash,
    init_scars_db_schema,
    populate_scars_fts,
    query_scars,
    select_scar_row_by_id,
    upsert_scar,
)
from lib.scars.sync import SyncSyntheticScarsScript
from tests.scar_contract_helpers import (
    FakeHttpJsonResponse,
    assert_maintain_scars_pending_clean,
)


_BUNDLED_DB_IDENTIFIERS = frozenset(("BUNDLED_DB", "BUNDLED_SCARS_DB"))
_BUNDLED_DB_PATH_PARTS = frozenset(("skills", "makeflow", "data"))


def _expr_references_bundled_db(node: ast.AST) -> bool:
  """Return True when an AST expression references the bundled scars SQLite DB."""
  str_literals: List[str] = []
  for child in ast.walk(node):
    if isinstance(child, ast.Name) and child.id in _BUNDLED_DB_IDENTIFIERS:
      return True
    if (
        isinstance(child, ast.Attribute)
        and child.attr in _BUNDLED_DB_IDENTIFIERS
    ):
      return True
    if isinstance(child, ast.Constant) and isinstance(child.value, str):
      normalized = child.value.replace("\\", "/")
      if "skills/makeflow/data/scars_registry.db" in normalized:
        return True
      str_literals.append(normalized)
  has_db_filename = any(
      lit == "scars_registry.db" or lit.endswith("/scars_registry.db")
      for lit in str_literals
  )
  return has_db_filename and _BUNDLED_DB_PATH_PARTS.issubset(set(str_literals))


def _expr_has_string_literal(node: ast.AST, expected: str) -> bool:
  """Return True when an AST expression contains the exact string literal."""
  return any(
      isinstance(child, ast.Constant) and child.value == expected
      for child in ast.walk(node)
  )


def _expr_has_db_path_flag(node: ast.AST) -> bool:
  """Return True when an AST expression passes an explicit --db-path flag."""
  return any(
      isinstance(child, ast.Constant)
      and isinstance(child.value, str)
      and (child.value == "--db-path" or child.value.startswith("--db-path="))
      for child in ast.walk(node)
  )


def _receiver_is_maintain_scars(node: ast.AST) -> bool:
  """Return True when a call receiver constructs MaintainScarsScript."""
  for child in ast.walk(node):
    if isinstance(child, ast.Name) and child.id == "MaintainScarsScript":
      return True
    if isinstance(child, ast.Attribute) and child.attr == "MaintainScarsScript":
      return True
  return False


def _module_imports_maintain_scars(tree: ast.AST) -> bool:
  """Return True when a module imports MaintainScarsScript."""
  for node in ast.walk(tree):
    if isinstance(node, ast.ImportFrom):
      if any(alias.name == "MaintainScarsScript" for alias in node.names):
        return True
  return False


def _extract_execute_cli_args_expr(node: ast.Call) -> Optional[ast.AST]:
  """Return the CLI args expression for BaseScript.execute(), or None for SQL execute()."""
  for kw in node.keywords:
    if kw.arg == "args":
      return kw.value
  if not node.args:
    return None
  first_arg = node.args[0]
  if isinstance(first_arg, ast.JoinedStr):
    return None
  if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
    return None
  return first_arg


def _find_bundled_pending_calls_in_source(source_text: str) -> List[int]:
  """Return line numbers of bundled-DB MaintainScarsScript pending calls in Python source."""
  tree = ast.parse(source_text)
  imports_maintain_scars = _module_imports_maintain_scars(tree)
  matches: List[int] = []
  for node in ast.walk(tree):
    if not isinstance(node, ast.Call):
      continue
    call_args = list(node.args) + [kw.value for kw in node.keywords]
    func = node.func
    callee_name = (
        func.id
        if isinstance(func, ast.Name)
        else func.attr if isinstance(func, ast.Attribute) else ""
    )
    if callee_name == "assert_maintain_scars_pending_clean" and any(
        _expr_references_bundled_db(arg) for arg in call_args
    ):
      matches.append(node.lineno)
      continue
    if isinstance(func, ast.Attribute) and func.attr == "execute":
      cli_args_expr = _extract_execute_cli_args_expr(node)
      if cli_args_expr is None or not _expr_has_string_literal(
          cli_args_expr, "pending"
      ):
        continue
      if _expr_references_bundled_db(cli_args_expr):
        matches.append(node.lineno)
        continue
      if not _expr_has_db_path_flag(cli_args_expr) and (
          _receiver_is_maintain_scars(func.value) or imports_maintain_scars
      ):
        matches.append(node.lineno)
  return sorted(matches)


def _make_valid_scar_json(**overrides: Any) -> Dict[str, Any]:
  """Build a valid Makeflow JSON scar record with optional field overrides."""
  record: Dict[str, Any] = {
      "id": "SCAR-LANG-PYTHON-DATA-0099",
      "original_id": None,
      "title": "Validate Decimal Precision in Python Totals",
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
      "applies_when": "Computing currency totals in Python services",
      "wound": "Binary float totals lose precision during financial reconciliation.",
      "trap": "Developers store currency totals in Python float fields.",
      "circuit_breaker": "If monetary code uses float arithmetic, halt and switch to Decimal.",
      "reflex": "Store monetary totals in decimal.Decimal with explicit quantization.",
      "socratic_probe": "Does this monetary calculation use decimal.Decimal with explicit rounding?",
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


def _write_scar_json(
    scars_dir: str,
    rel_path: str,
    payload: Any,
) -> str:
  """Write a JSON payload under scars_dir and return the absolute file path."""
  abs_path = os.path.join(scars_dir, rel_path)
  os.makedirs(os.path.dirname(abs_path), exist_ok=True)
  with open(abs_path, "w", encoding="utf-8") as handle:
    if isinstance(payload, str):
      handle.write(payload)
    else:
      json.dump(payload, handle, indent=2, ensure_ascii=False)
      handle.write("\n")
  return abs_path


class TestScarJsonLoadingAndValidation(unittest.TestCase):
  """Slice 1: Deterministic loading, strict validation, and compilation of scar JSON."""

  def test_load_valid_scars_in_deterministic_sorted_order_and_compile(self) -> None:
    """Valid universal and language scars load in sorted ID order and compile cleanly."""
    with tempfile.TemporaryDirectory() as tmpdir:
      scars_dir = os.path.join(tmpdir, "scars")
      py_scar = _make_valid_scar_json()
      univ_scar = _make_valid_scar_json(
          id="SCAR-ARCH-0098",
          original_id="SCAR-ARCH-98",
          title="Keep Boundaries Decoupled",
          category="ARCH",
          languages=["universal"],
          circuit_breaker="",
          reference_source=None,
          reference_url=None,
      )
      _write_scar_json(scars_dir, "python/SCAR-LANG-PYTHON-DATA-0099.json", py_scar)
      _write_scar_json(scars_dir, "universal/SCAR-ARCH-0098.json", univ_scar)

      loaded, errors = load_scar_json_files(scars_dir)
      self.assertEqual(errors, [])
      self.assertEqual(
          [rec["id"] for _, rec in loaded],
          ["SCAR-ARCH-0098", "SCAR-LANG-PYTHON-DATA-0099"],
      )
      self.assertIn("license", CANONICAL_SCAR_JSON_FIELDS)
      self.assertIn("original_id", CANONICAL_SCAR_JSON_FIELDS)

      compiled_univ = compile_scar_record(loaded[0][1])
      self.assertEqual(compiled_univ["id"], "SCAR-ARCH-0098")
      self.assertEqual(compiled_univ["original_id"], "SCAR-ARCH-98")
      self.assertIsNone(compiled_univ["ss_id"])
      self.assertEqual(compiled_univ["source"], "makeflow")
      self.assertEqual(compiled_univ["visibility"], "public")
      self.assertEqual(compiled_univ["graduation_status"], "graduated")
      self.assertEqual(compiled_univ["category"], "ARCH")
      self.assertEqual(compiled_univ["category_slug"], "arch")
      self.assertEqual(compiled_univ["circuit_breaker"], "")
      self.assertEqual(compiled_univ["active"], 1)
      self.assertEqual(compiled_univ["vetted"], 1)
      self.assertEqual(compiled_univ["override"], 0)
      self.assertIsNone(compiled_univ["override_notes"])
      self.assertEqual(
          compiled_univ["raw_hash"],
          compute_raw_fields_hash(
              univ_scar["wound"],
              univ_scar["trap"],
              "",
              univ_scar["reflex"],
          ),
      )

  def test_rejects_filename_mismatch_directory_mismatch_and_duplicate_ids(self) -> None:
    """Loader rejects filename/ID mismatch, wrong language directory, and duplicate IDs."""
    with tempfile.TemporaryDirectory() as tmpdir:
      scars_dir = os.path.join(tmpdir, "scars")
      scar = _make_valid_scar_json()
      bad_name = _write_scar_json(
          scars_dir, "python/SCAR-LANG-PYTHON-DATA-9999.json", scar
      )
      errs = validate_scar_json_record(scar, file_path=bad_name, scars_dir=scars_dir)
      self.assertTrue(
          any("filename" in err.lower() for err in errs),
          f"Expected filename mismatch diagnostic, got: {errs}",
      )

      wrong_dir = _write_scar_json(
          scars_dir, "universal/SCAR-LANG-PYTHON-DATA-0099.json", scar
      )
      dir_errs = validate_scar_json_record(
          scar, file_path=wrong_dir, scars_dir=scars_dir
      )
      self.assertTrue(
          any("directory" in err.lower() for err in dir_errs),
          f"Expected directory mismatch diagnostic, got: {dir_errs}",
      )

      dup_dir = os.path.join(tmpdir, "dup_scars")
      _write_scar_json(dup_dir, "python/SCAR-LANG-PYTHON-DATA-0099.json", scar)
      _write_scar_json(dup_dir, "extra/SCAR-LANG-PYTHON-DATA-0099.json", scar)
      _, dup_errors = load_scar_json_files(dup_dir)
      self.assertTrue(
          any("duplicate" in err.lower() for err in dup_errors),
          f"Expected duplicate ID error, got: {dup_errors}",
      )

  def test_rejects_invalid_prose_probe_keywords_ontology_and_spdx_license(self) -> None:
    """Validator rejects Simple English, probe, keyword, ontology, and license violations."""
    bad_cases = (
        ("semicolon", _make_valid_scar_json(wound="Bad prose; semicolon here."), "semicolon"),
        ("bad_probe", _make_valid_scar_json(socratic_probe="Not a question."), "?"),
        ("empty_keywords", _make_valid_scar_json(keywords=[]), "keywords"),
        ("copyleft_license", _make_valid_scar_json(license="GPL-3.0-only"), "license"),
        ("missing_license", _make_valid_scar_json(license=None), "license"),
        ("bad_url", _make_valid_scar_json(reference_url="ftp://example.org/x"), "reference_url"),
        ("unknown_key", _make_valid_scar_json(unexpected_extra="nope"), "unknown key"),
        ("category_mismatch", _make_valid_scar_json(category="ARCH"), "category"),
        ("lang_ns_mismatch", _make_valid_scar_json(languages=["rust"]), "namespace"),
        ("bad_lifecycle_automated", _make_valid_scar_json(lifecycle="automated", enforced_by=None), "enforced_by"),
        ("bad_lifecycle_hybrid", _make_valid_scar_json(lifecycle="hybrid", enforced_by=None), "enforced_by"),
        ("bad_lifecycle_legacy", _make_valid_scar_json(lifecycle="graduated", enforced_by=None), "enforced_by"),
        ("bad_targets", _make_valid_scar_json(mf_targets=[20], workflow_phases=["Target 30: tdd"]), "mf_targets"),
        ("bool_active", _make_valid_scar_json(active=True), "active"),
    )
    for label, candidate, expected_token in bad_cases:
      with self.subTest(case=label):
        errs = validate_scar_json_record(candidate)
        self.assertTrue(
            any(expected_token.lower() in err.lower() for err in errs),
            f"Case '{label}' expected token '{expected_token}' in {errs}",
        )


def _seed_temp_db(db_path: str) -> None:
  """Create an isolated SQLite DB containing one upstream and one stale makeflow row."""
  conn = sqlite3.connect(db_path)
  try:
    init_scars_db_schema(conn)
    cur = conn.cursor()
    up_hash = compute_raw_fields_hash(
        "Upstream wound.", "Upstream trap.", "", "Upstream reflex."
    )
    cur.execute(
        """
        INSERT INTO scars (
            id, ss_id, title, category, category_slug, visibility,
            workflow_phases, ss_targets, mf_targets, applies_when,
            graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
            raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
            socratic_probe, source, original_id, keywords, languages,
            frameworks, diagnostic_codes, active, vetted, override,
            override_notes, lifecycle, enforced_by, license,
            reference_source, reference_url
        ) VALUES (
            'SCAR-ARCH-0001', 'SCAR-ARCH-1', 'Preserved Upstream Scar',
            'ARCH', 'arch', 'public',
            '["Target 20: plan"]', '["Target 20: plan"]', '[20]',
            'Upstream architecture checks', 'graduated',
            'Upstream wound.', 'Upstream trap.', '', 'Upstream reflex.', ?,
            'Upstream wound.', 'Upstream trap.', '', 'Upstream reflex.',
            'Did you preserve the upstream row?', 'upstream', NULL,
            '["upstream architecture guard"]', '["universal"]',
            '[]', '[]', 1, 1, 0, NULL, 'active', NULL, NULL, NULL, NULL
        )
        """,
        (up_hash,),
    )
    stale_hash = compute_raw_fields_hash(
        "Stale wound.", "Stale trap.", "", "Stale reflex."
    )
    cur.execute(
        """
        INSERT INTO scars (
            id, ss_id, title, category, category_slug, visibility,
            workflow_phases, ss_targets, mf_targets, applies_when,
            graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
            raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
            socratic_probe, source, original_id, keywords, languages,
            frameworks, diagnostic_codes, active, vetted, override,
            override_notes, lifecycle, enforced_by, license,
            reference_source, reference_url
        ) VALUES (
            'SCAR-ARCH-0888', NULL, 'Stale Makeflow Scar',
            'ARCH', 'arch', 'public',
            '["Target 20: plan"]', '["Target 20: plan"]', '[20]',
            'Old scar to prune', 'graduated',
            'Stale wound.', 'Stale trap.', '', 'Stale reflex.', ?,
            'Stale wound.', 'Stale trap.', '', 'Stale reflex.',
            'Should stale scars be pruned?', 'makeflow', NULL,
            '["stale scar"]', '["universal"]',
            '[]', '[]', 1, 1, 0, NULL, 'active', NULL, 'MIT', NULL, NULL
        )
        """,
        (stale_hash,),
    )
    populate_scars_fts(cur)
    conn.commit()
  finally:
    conn.close()


class TestBuildScarsDbAndCli(unittest.TestCase):
  """Slice 2: Transactional upsert, stale pruning, upstream preservation, and CLI."""

  def test_build_scars_db_upserts_prunes_stale_preserves_upstream_and_finalizes(
      self,
  ) -> None:
    """build_scars_db upserts JSON scars, prunes stale makeflow rows, preserves upstream, and finalizes."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars_copy.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)

      py_scar = _make_valid_scar_json(
          frameworks=["django"],
          diagnostic_codes=["E0382"],
      )
      univ_scar = _make_valid_scar_json(
          id="SCAR-ARCH-0098",
          original_id="SCAR-ARCH-98",
          title="Keep Boundaries Decoupled",
          category="ARCH",
          languages=["universal"],
          circuit_breaker="",
          reference_source=None,
          reference_url=None,
      )
      _write_scar_json(scars_dir, "python/SCAR-LANG-PYTHON-DATA-0099.json", py_scar)
      _write_scar_json(scars_dir, "universal/SCAR-ARCH-0098.json", univ_scar)

      result = build_scars_db(db_path, scars_dir)
      self.assertIsInstance(result, ScarBuildResult)
      self.assertEqual(result.upserted_count, 2)
      self.assertEqual(result.pruned_ids, ("SCAR-ARCH-0888",))
      self.assertGreater(result.db_size_bytes, 0)
      self.assertEqual(result.db_size_bytes, os.path.getsize(db_path))

      conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        cur = conn.cursor()
        self.assertIsNone(select_scar_row_by_id(cur, "SCAR-ARCH-0888"))
        upstream = select_scar_row_by_id(cur, "SCAR-ARCH-0001")
        self.assertIsNotNone(upstream)
        assert upstream is not None
        self.assertEqual(upstream["source"], "upstream")
        self.assertEqual(upstream["ss_id"], "SCAR-ARCH-1")
        self.assertEqual(upstream["title"], "Preserved Upstream Scar")

        built_py = select_scar_row_by_id(cur, "SCAR-LANG-PYTHON-DATA-0099")
        self.assertIsNotNone(built_py)
        assert built_py is not None
        self.assertEqual(built_py["source"], "makeflow")
        self.assertEqual(built_py["visibility"], "public")
        self.assertEqual(built_py["graduation_status"], "graduated")
        self.assertIsNone(built_py["ss_id"])
        self.assertIsNone(built_py["original_id"])
        self.assertEqual(built_py["active"], 1)
        self.assertEqual(built_py["vetted"], 1)
        self.assertEqual(built_py["license"], "MIT")
        self.assertIn("django", json.loads(built_py["frameworks"]))
        self.assertIn("E0382", json.loads(built_py["diagnostic_codes"]))

        built_univ = select_scar_row_by_id(cur, "SCAR-ARCH-0098")
        self.assertIsNotNone(built_univ)
        assert built_univ is not None
        self.assertEqual(built_univ["original_id"], "SCAR-ARCH-98")

        fts_sql = cur.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='scars_fts'"
        ).fetchone()[0]
        self.assertIn("porter unicode61", str(fts_sql).lower())
        meta_size = cur.execute(
            "SELECT value FROM meta WHERE key = 'db_size_bytes'"
        ).fetchone()[0]
        self.assertEqual(int(meta_size), os.path.getsize(db_path))
      finally:
        conn.close()

      # FTS5 query finds both built Makeflow scars and untouched upstream scar.
      py_hits = query_scars(
          db_path, query="python currency decimal math", language="python", limit=5
      )
      self.assertEqual([r["id"] for r in py_hits], ["SCAR-LANG-PYTHON-DATA-0099"])
      orig_hits = query_scars(db_path, query="SCAR-ARCH-98", limit=5)
      self.assertEqual([r["id"] for r in orig_hits], ["SCAR-ARCH-0098"])
      up_hits = query_scars(db_path, query="SCAR-ARCH-0001", limit=5)
      self.assertEqual([r["id"] for r in up_hits], ["SCAR-ARCH-0001"])

      # Second rebuild is deterministic with zero pruned rows.
      second = build_scars_db(db_path, scars_dir)
      self.assertEqual(second.upserted_count, 2)
      self.assertEqual(second.pruned_ids, ())

  def test_build_preserves_explicit_pre_shift_ss_targets_and_checks_parity(
      self,
  ) -> None:
    """Optional ss_targets preserves pre-shift-left phases while mf_targets/workflow_phases shift left."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "ss_targets.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)

      scar = _make_valid_scar_json(
          id="SCAR-DATA-0096",
          category="DATA",
          languages=["universal"],
          mf_targets=[15, 20, 30, 40],
          workflow_phases=[
              "Target 15: archaeology",
              "Target 20: plan",
              "Target 30: tdd",
              "Target 40: review",
          ],
          ss_targets=[
              "Target 20: plan",
              "Target 30: tdd",
              "Target 40: review",
          ],
          circuit_breaker="",
      )
      _write_scar_json(scars_dir, "universal/SCAR-DATA-0096.json", scar)

      build_scars_db(db_path, scars_dir)
      conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        row = select_scar_row_by_id(conn.cursor(), "SCAR-DATA-0096")
      finally:
        conn.close()
      self.assertIsNotNone(row)
      assert row is not None
      self.assertEqual(
          json.loads(row["ss_targets"]),
          ["Target 20: plan", "Target 30: tdd", "Target 40: review"],
      )
      self.assertEqual(json.loads(row["mf_targets"]), [15, 20, 30, 40])
      self.assertTrue(check_scars_db_parity(db_path, scars_dir).in_sync)

  def test_build_rejects_upstream_id_collision_and_invalid_json_without_mutating_db(
      self,
  ) -> None:
    """BuildScarsDbScript rejects upstream ID collisions and invalid JSON with zero DB writes."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "collision.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)

      colliding = _make_valid_scar_json(
          id="SCAR-ARCH-0001",
          category="ARCH",
          languages=["universal"],
          circuit_breaker="",
      )
      _write_scar_json(scars_dir, "universal/SCAR-ARCH-0001.json", colliding)

      with open(db_path, "rb") as handle:
        before_bytes = handle.read()

      out = io.StringIO()
      err = io.StringIO()
      code = BuildScarsDbScript().execute(
          args=["--db-path", db_path, "--scars-dir", scars_dir],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(code, 1)
      self.assertIn("upstream", err.getvalue().lower())
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), before_bytes)

      # Malformed JSON also exits 1 with zero DB mutations.
      bad_dir = os.path.join(tmpdir, "bad_scars")
      _write_scar_json(
          bad_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_scar_json(license="GPL-3.0-only"),
      )
      out2 = io.StringIO()
      err2 = io.StringIO()
      code2 = BuildScarsDbScript().execute(
          args=["--db-path", db_path, "--scars-dir", bad_dir],
          stdout=out2,
          stderr=err2,
      )
      self.assertEqual(code2, 1)
      self.assertIn("license", err2.getvalue().lower())
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), before_bytes)

  def test_cli_wrapper_and_makefile_target_build_temp_db(self) -> None:
    """scripts/build_scars_db.py runs via python3 and Makefile defines build-scars."""
    script_path = os.path.join(_REPO_ROOT, "scripts", "build_scars_db.py")
    self.assertTrue(os.path.isfile(script_path), f"Missing {script_path}")

    with open(os.path.join(_REPO_ROOT, "Makefile"), "r", encoding="utf-8") as handle:
      makefile_text = handle.read()
    self.assertIn("build-scars:", makefile_text)
    self.assertIn("scripts/build_scars_db.py", makefile_text)

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "cli.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)
      _write_scar_json(
          scars_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_scar_json(),
      )
      proc = subprocess.run(
          [
              sys.executable,
              script_path,
              "--db-path",
              db_path,
              "--scars-dir",
              scars_dir,
          ],
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      payload = json.loads(proc.stdout)
      self.assertEqual(payload["upserted"], 1)
      self.assertEqual(payload["pruned"], ["SCAR-ARCH-0888"])


class TestCheckModeDriftAndSyncSurvival(unittest.TestCase):
  """Slice 3: Read-only --check drift detection and sync-scars survival."""

  def test_check_mode_passes_when_synced_and_detects_all_drift_kinds_readonly(
      self,
  ) -> None:
    """--check verifies sync read-only and detects field, missing, stale, and FTS5 drift."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "drift.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)

      py_scar = _make_valid_scar_json()
      univ_scar = _make_valid_scar_json(
          id="SCAR-ARCH-0098",
          title="Keep Boundaries Decoupled",
          category="ARCH",
          languages=["universal"],
          circuit_breaker="",
          reference_source=None,
          reference_url=None,
      )
      py_file = _write_scar_json(
          scars_dir, "python/SCAR-LANG-PYTHON-DATA-0099.json", py_scar
      )
      _write_scar_json(scars_dir, "universal/SCAR-ARCH-0098.json", univ_scar)

      build_scars_db(db_path, scars_dir)
      with open(db_path, "rb") as handle:
        clean_bytes = handle.read()

      report = check_scars_db_parity(db_path, scars_dir)
      self.assertIsInstance(report, ScarParityReport)
      self.assertTrue(report.in_sync, report.to_dict())

      out = io.StringIO()
      err = io.StringIO()
      code = BuildScarsDbScript().execute(
          args=["--check", "--db-path", db_path, "--scars-dir", scars_dir],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(code, 0, err.getvalue())
      self.assertTrue(json.loads(out.getvalue())["in_sync"])
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), clean_bytes)

      # 1. Field drift (JSON edited without rebuild) exits 1 with zero DB mutation.
      edited_py = dict(py_scar, title="Updated Python Decimal Title")
      _write_scar_json(
          scars_dir, "python/SCAR-LANG-PYTHON-DATA-0099.json", edited_py
      )
      out_f = io.StringIO()
      err_f = io.StringIO()
      code_f = BuildScarsDbScript().execute(
          args=["--check", "--db-path", db_path, "--scars-dir", scars_dir],
          stdout=out_f,
          stderr=err_f,
      )
      self.assertEqual(code_f, 1)
      drift_payload = json.loads(out_f.getvalue())
      self.assertFalse(drift_payload["in_sync"])
      self.assertIn("SCAR-LANG-PYTHON-DATA-0099", drift_payload["mismatched"])
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), clean_bytes)

      # Restore py_scar and test 2. Missing DB row (extra JSON file).
      _write_scar_json(
          scars_dir, "python/SCAR-LANG-PYTHON-DATA-0099.json", py_scar
      )
      extra_path = _write_scar_json(
          scars_dir,
          "universal/SCAR-DATA-0097.json",
          _make_valid_scar_json(
              id="SCAR-DATA-0097",
              title="New Uncompiled Scar",
              category="DATA",
              languages=["universal"],
              circuit_breaker="",
          ),
      )
      missing_report = check_scars_db_parity(db_path, scars_dir)
      self.assertFalse(missing_report.in_sync)
      self.assertEqual(missing_report.missing_in_db, ("SCAR-DATA-0097",))
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), clean_bytes)
      os.remove(extra_path)

      # 3. Stale DB row (JSON file deleted without rebuild).
      os.remove(py_file)
      stale_report = check_scars_db_parity(db_path, scars_dir)
      self.assertFalse(stale_report.in_sync)
      self.assertEqual(stale_report.stale_in_db, ("SCAR-LANG-PYTHON-DATA-0099",))
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), clean_bytes)
      _write_scar_json(
          scars_dir, "python/SCAR-LANG-PYTHON-DATA-0099.json", py_scar
      )

      # 4. FTS5 drift (row deleted from scars_fts only) is detected without mutation.
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "DELETE FROM scars_fts WHERE id = 'SCAR-LANG-PYTHON-DATA-0099'"
        )
        conn.commit()
      finally:
        conn.close()
      with open(db_path, "rb") as handle:
        fts_drifted_bytes = handle.read()
      fts_report = check_scars_db_parity(db_path, scars_dir)
      self.assertFalse(fts_report.in_sync)
      self.assertIn("SCAR-LANG-PYTHON-DATA-0099", fts_report.fts_drift)
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), fts_drifted_bytes)

      # 5. Missing DB file exits 1 and does not create an empty database file.
      absent_db = os.path.join(tmpdir, "does_not_exist.db")
      out_m = io.StringIO()
      err_m = io.StringIO()
      code_m = BuildScarsDbScript().execute(
          args=["--check", "--db-path", absent_db, "--scars-dir", scars_dir],
          stdout=out_m,
          stderr=err_m,
      )
      self.assertEqual(code_m, 1)
      self.assertFalse(os.path.exists(absent_db))

  def test_rebuilt_makeflow_scars_survive_sync_synthetic_scars(self) -> None:
    """Built source='makeflow' scars survive SyncSyntheticScarsScript with zero parity drift."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "base.db")
      db_copy = os.path.join(tmpdir, "synced.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)
      _write_scar_json(
          scars_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_scar_json(),
      )
      build_scars_db(db_path, scars_dir)
      shutil.copyfile(db_path, db_copy)

      upstream_payload = {
          "scars": [
              {
                  "id": "SCAR-ARCH-1",
                  "title": "Preserved Upstream Scar",
                  "category": "ARCH",
                  "categorySlug": "arch",
                  "visibility": "public",
                  "workflowPhases": ["Target 20: plan"],
                  "appliesWhen": "Upstream architecture checks",
                  "graduationStatus": "graduated",
                  "wound": "Upstream wound.",
                  "trap": "Upstream trap.",
                  "circuitBreaker": "",
                  "reflex": "Upstream reflex.",
              },
              {
                  "id": "SCAR-TEST-77",
                  "title": "New Upstream Synced Scar",
                  "category": "TEST",
                  "categorySlug": "test",
                  "visibility": "public",
                  "workflowPhases": ["Target 30: tdd"],
                  "appliesWhen": "Testing",
                  "graduationStatus": "graduated",
                  "wound": "New upstream wound.",
                  "trap": "New upstream trap.",
                  "circuitBreaker": "",
                  "reflex": "New upstream reflex.",
              },
          ]
      }
      out = io.StringIO()
      err = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse(upstream_payload, etag='"sync-477"'),
      ):
        code = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_copy], stdout=out, stderr=err
        )
      self.assertEqual(code, 0, err.getvalue())

      parity = check_scars_db_parity(db_copy, scars_dir)
      self.assertTrue(parity.in_sync, parity.to_dict())
      hits = query_scars(
          db_copy, query="SCAR-LANG-PYTHON-DATA-0099", limit=5
      )
      self.assertEqual([r["id"] for r in hits], ["SCAR-LANG-PYTHON-DATA-0099"])


class TestBundledExportParityAndDocs(unittest.TestCase):
  """Slice 4: Export round-trip, bundled JSON-to-SQLite parity, and docs sync."""

  BUNDLED_DB = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
  )
  BUNDLED_SCARS_DIR = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars"
  )
  BUNDLED_UPSTREAM_DIR = os.path.join(
      _REPO_ROOT, "skills", "makeflow", "data", "scars_upstream"
  )

  def test_export_makeflow_scars_roundtrips_cleanly_on_temp_copy(self) -> None:
    """export_makeflow_scars_to_json writes canonical JSON files that rebuild cleanly."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_copy = os.path.join(tmpdir, "bundled_copy.db")
      export_dir = os.path.join(tmpdir, "exported_scars")
      shutil.copyfile(self.BUNDLED_DB, db_copy)

      written = export_makeflow_scars_to_json(db_copy, export_dir)
      self.assertGreaterEqual(len(written), 26)

      loaded, errors = load_scar_json_files(export_dir)
      self.assertEqual(errors, [])
      self.assertEqual(len(loaded), len(written))

      result = build_scars_db(db_copy, export_dir)
      self.assertEqual(result.upserted_count, len(written))
      self.assertEqual(result.pruned_ids, ())
      parity = check_scars_db_parity(db_copy, export_dir)
      self.assertTrue(parity.in_sync, parity.to_dict())

  def test_bundled_scars_json_tree_has_canonical_order_and_zero_db_drift(
      self,
  ) -> None:
    """Committed skills/makeflow/data/scars/**/*.json matches bundled scars_registry.db 1-to-1."""
    loaded, errors = load_scar_json_files(self.BUNDLED_SCARS_DIR)
    self.assertEqual(errors, [], f"Validation errors in bundled JSON scars: {errors}")
    self.assertGreaterEqual(len(loaded), 26)

    for rel_path, _ in loaded:
      abs_path = os.path.join(self.BUNDLED_SCARS_DIR, rel_path)
      with open(abs_path, "r", encoding="utf-8") as handle:
        raw_text = handle.read()
      parsed = json.loads(raw_text)
      keys = tuple(parsed.keys())
      self.assertEqual(
          keys[: len(CANONICAL_SCAR_JSON_FIELDS)],
          CANONICAL_SCAR_JSON_FIELDS,
          f"{rel_path} keys must start with CANONICAL_SCAR_JSON_FIELDS order",
      )
      extra_keys = keys[len(CANONICAL_SCAR_JSON_FIELDS) :]
      expected_optional = tuple(
          key for key in OPTIONAL_SCAR_JSON_FIELDS if key in extra_keys
      )
      self.assertEqual(
          extra_keys,
          expected_optional,
          f"{rel_path} optional keys must follow OPTIONAL_SCAR_JSON_FIELDS order",
      )
      self.assertTrue(raw_text.endswith("\n"))

    parity = check_scars_db_parity(
        self.BUNDLED_DB,
        self.BUNDLED_SCARS_DIR,
        upstream_dir=self.BUNDLED_UPSTREAM_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_docs_and_makefile_help_document_json_authoring_and_build_scars(
      self,
  ) -> None:
    """docs/scar-maintenance.md, 09_synthetic_scars_catalog.md, and Makefile document build-scars."""
    for rel_path in (
        "docs/scar-maintenance.md",
        "skills/makeflow/references/09_synthetic_scars_catalog.md",
    ):
      with self.subTest(path=rel_path):
        with open(os.path.join(_REPO_ROOT, rel_path), "r", encoding="utf-8") as handle:
          content = handle.read()
        self.assertIn("skills/makeflow/data/scars/", content)
        self.assertIn("make build-scars", content)
        self.assertIn("scripts/build_scars_db.py", content)
        self.assertIn("--check", content)

    with open(os.path.join(_REPO_ROOT, "Makefile"), "r", encoding="utf-8") as handle:
      makefile_text = handle.read()
    self.assertIn("make build-scars", makefile_text)

  def test_bundled_scars_db_maintain_scars_pending_is_clean(self) -> None:
    """Single canonical global audit verifying zero pending or unvetted bundled scars."""
    assert_maintain_scars_pending_clean(self, self.BUNDLED_DB)

  def test_bundled_maintain_scars_pending_check_is_not_duplicated_across_suites(
      self,
  ) -> None:
    """Only tests/test_build_scars_db.py runs MaintainScarsScript pending on the bundled DB."""
    # Positive and negative self-checks on synthetic AST inputs (SCAR-TEST-50).
    self.assertEqual(
        _find_bundled_pending_calls_in_source(
            "assert_maintain_scars_pending_clean(self, BUNDLED_SCARS_DB)\n"
        ),
        [1],
    )
    self.assertEqual(
        _find_bundled_pending_calls_in_source(
            'MaintainScarsScript().execute(args=["pending", "--db-path", BUNDLED_DB])\n'
        ),
        [1],
    )
    self.assertEqual(
        _find_bundled_pending_calls_in_source(
            'MaintainScarsScript().execute(["pending"])\n'
        ),
        [1],
    )
    self.assertEqual(
        _find_bundled_pending_calls_in_source(
            'MaintainScarsScript().execute(args=["pending"])\n'
        ),
        [1],
    )
    self.assertEqual(
        _find_bundled_pending_calls_in_source(
            'MaintainScarsScript().execute(["pending", "--db-path=skills/makeflow/data/scars_registry.db"])\n'
        ),
        [1],
    )
    self.assertEqual(
        _find_bundled_pending_calls_in_source(
            'assert_maintain_scars_pending_clean(self, os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"))\n'
        ),
        [1],
    )
    self.assertEqual(
        _find_bundled_pending_calls_in_source(
            "from lib.scars.maintenance import MaintainScarsScript\n"
            "assert_maintain_scars_pending_clean(self, db_path)\n"
            'MaintainScarsScript().execute(["pending", "--db-path", tmp_db])\n'
            'assert_maintain_scars_pending_clean(self, os.path.join(tmpdir, "scars_registry.db"))\n'
            'MaintainScarsScript().execute(["pending", "--db-path", os.path.join(tmpdir, "scars_registry.db")])\n'
            'cur.execute("SELECT id FROM scars WHERE soak_status = ?", ("pending",))\n'
            'cur.execute(sql_query, ("pending",))\n'
        ),
        [],
    )

    tests_dir = os.path.join(_REPO_ROOT, "tests")
    callers: Dict[str, List[int]] = {}
    for entry in sorted(os.listdir(tests_dir)):
      if not (entry.startswith("test_") and entry.endswith(".py")):
        continue
      abs_path = os.path.join(tests_dir, entry)
      with open(abs_path, "r", encoding="utf-8") as handle:
        lines = _find_bundled_pending_calls_in_source(handle.read())
      if lines:
        callers[f"tests/{entry}"] = lines

    self.assertEqual(
        list(callers.keys()),
        ["tests/test_build_scars_db.py"],
        f"Bundled MaintainScarsScript pending checks must live only in "
        f"tests/test_build_scars_db.py, found: {callers}",
    )
    self.assertEqual(
        len(callers["tests/test_build_scars_db.py"]),
        1,
        f"Expected exactly one bundled pending call in tests/test_build_scars_db.py, "
        f"found lines: {callers['tests/test_build_scars_db.py']}",
    )


class TestRound1BlockerAndNboRegressions(unittest.TestCase):
  """Regression tests for Round 1 blockers (BLOCKER-1..3) and NBOs (NBO-1..5)."""

  def test_null_and_omitted_active_vetted_compile_and_build_cleanly(self) -> None:
    """BLOCKER-1: active=null, vetted=null, and omitted flags validate and compile without TypeError."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "null_flags.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)

      null_flags = _make_valid_scar_json(active=None, vetted=None)
      self.assertEqual(validate_scar_json_record(null_flags), [])
      compiled_null = compile_scar_record(null_flags)
      self.assertEqual(compiled_null["active"], 1)
      self.assertEqual(compiled_null["vetted"], 1)

      omitted_flags = _make_valid_scar_json(
          id="SCAR-ARCH-0095",
          category="ARCH",
          languages=["universal"],
          circuit_breaker="",
      )
      del omitted_flags["active"]
      del omitted_flags["vetted"]
      self.assertEqual(validate_scar_json_record(omitted_flags), [])
      compiled_omitted = compile_scar_record(omitted_flags)
      self.assertEqual(compiled_omitted["active"], 1)
      self.assertEqual(compiled_omitted["vetted"], 1)

      _write_scar_json(
          scars_dir, "python/SCAR-LANG-PYTHON-DATA-0099.json", null_flags
      )
      _write_scar_json(
          scars_dir, "universal/SCAR-ARCH-0095.json", omitted_flags
      )
      result = build_scars_db(db_path, scars_dir)
      self.assertEqual(result.upserted_count, 2)
      parity = check_scars_db_parity(db_path, scars_dir)
      self.assertTrue(parity.in_sync, parity.to_dict())

  def test_rejects_whitespace_padded_and_control_char_scar_ids(self) -> None:
    """BLOCKER-2: Validator rejects leading/trailing whitespace and control characters in id."""
    for bad_id in (
        " SCAR-LANG-PYTHON-DATA-0099",
        "SCAR-LANG-PYTHON-DATA-0099 ",
        "SCAR-LANG-PYTHON-DATA-0099\n",
    ):
      with self.subTest(bad_id=bad_id):
        scar = _make_valid_scar_json(id=bad_id)
        errs = validate_scar_json_record(scar)
        self.assertTrue(
            any("whitespace" in err.lower() or "control" in err.lower() for err in errs),
            f"Expected whitespace/control diagnostic for {bad_id!r}, got {errs}",
        )

  def test_docs_per_scar_schema_simple_english_and_makefile_glob(self) -> None:
    """BLOCKER-3 & NBO-5: docs/scar-maintenance.md has per-scar JSON schema, 09 catalog stays concise, Makefile uses **/*.json."""
    with open(
        os.path.join(_REPO_ROOT, "docs", "scar-maintenance.md"),
        "r",
        encoding="utf-8",
    ) as handle:
      maint_doc = handle.read()
    self.assertIn("Per-Scar Authoring JSON Schema", maint_doc)
    per_scar_section = maint_doc.split("Per-Scar Authoring JSON Schema", 1)[1].split(
        "## Two-Part Maintainer Workflow", 1
    )[0]
    for required_field in (
        '"id"',
        '"original_id"',
        '"category"',
        '"languages"',
        '"frameworks"',
        '"diagnostic_codes"',
        '"mf_targets"',
        '"workflow_phases"',
        '"ss_targets"',
        '"applies_when"',
        '"socratic_probe"',
        '"license"',
        '"lifecycle"',
        '"enforced_by"',
    ):
      self.assertIn(
          required_field,
          per_scar_section,
          f"Per-Scar Authoring JSON Schema missing {required_field}",
      )

    with open(
        os.path.join(
            _REPO_ROOT,
            "skills",
            "makeflow",
            "references",
            "09_synthetic_scars_catalog.md",
        ),
        "r",
        encoding="utf-8",
    ) as handle:
      catalog_doc = handle.read()
    build_line = next(
        line
        for line in catalog_doc.splitlines()
        if line.startswith("1. `scripts/build_scars_db.py`")
    )
    for sentence in split_into_sentences(build_line):
      self.assertLessEqual(
          count_words_in_sentence(sentence),
          25,
          f"Sentence exceeds 25-word Simple English limit: {sentence}",
      )

    with open(os.path.join(_REPO_ROOT, "Makefile"), "r", encoding="utf-8") as handle:
      makefile_text = handle.read()
    self.assertIn("skills/makeflow/data/scars/**/*.json", makefile_text)

  def test_malformed_json_non_object_missing_and_empty_scars_dir_fail_closed(
      self,
  ) -> None:
    """NBO-1 & NBO-2: Malformed JSON, non-object roots, missing dir, and empty dir fail closed."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "fail_closed.db")
      _seed_temp_db(db_path)
      with open(db_path, "rb") as handle:
        before_bytes = handle.read()

      # Malformed JSON syntax.
      bad_syntax_dir = os.path.join(tmpdir, "bad_syntax")
      _write_scar_json(bad_syntax_dir, "universal/SCAR-ARCH-0098.json", "{broken")
      _, syntax_errs = load_scar_json_files(bad_syntax_dir)
      self.assertTrue(any("parse" in err.lower() for err in syntax_errs), syntax_errs)

      # Non-object JSON root.
      non_obj_dir = os.path.join(tmpdir, "non_obj")
      _write_scar_json(non_obj_dir, "universal/SCAR-ARCH-0098.json", [1, 2, 3])
      _, non_obj_errs = load_scar_json_files(non_obj_dir)
      self.assertTrue(
          any("json object" in err.lower() for err in non_obj_errs), non_obj_errs
      )

      # Missing scars_dir.
      missing_dir = os.path.join(tmpdir, "missing_scars")
      _, missing_errs = load_scar_json_files(missing_dir)
      self.assertTrue(
          any("not found" in err.lower() for err in missing_errs), missing_errs
      )

      # Existing empty scars_dir must fail closed and never wipe source='makeflow' rows.
      empty_dir = os.path.join(tmpdir, "empty_scars")
      os.makedirs(empty_dir, exist_ok=True)
      _, empty_errs = load_scar_json_files(empty_dir)
      self.assertTrue(
          any("no *.json" in err.lower() or "zero" in err.lower() for err in empty_errs),
          empty_errs,
      )
      with self.assertRaises(ValueError):
        build_scars_db(db_path, empty_dir)
      with open(db_path, "rb") as handle:
        self.assertEqual(handle.read(), before_bytes)

  def test_upsert_scar_external_conn_ownership_non_iterable_meta_and_no_fts(
      self,
  ) -> None:
    """NBO-1 & NBO-3: upsert_scar handles non-iterable frameworks/diag, external conn, and absent scars_fts."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "ext_conn.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        conn.execute("BEGIN TRANSACTION")
        rec = compile_scar_record(_make_valid_scar_json())
        rec["frameworks"] = 12345  # Non-iterable truthy value must not raise TypeError.
        rec["diagnostic_codes"] = 67890
        upsert_scar(
            db_path, rec, conn=conn, rebuild_fts=False, commit=False
        )
        # Connection remains open and uncommitted; separate reader sees 0 rows.
        ro = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
          self.assertIsNone(
              select_scar_row_by_id(ro.cursor(), "SCAR-LANG-PYTHON-DATA-0099")
          )
        finally:
          ro.close()
        # FTS5 was not rebuilt while rebuild_fts=False.
        fts_count = conn.execute("SELECT COUNT(*) FROM scars_fts").fetchone()[0]
        self.assertEqual(fts_count, 0)
        conn.commit()

        # Drop scars_fts on caller-supplied conn and confirm rebuild_fts=True handles missing FTS5 safely.
        conn.execute("DROP TABLE scars_fts")
        conn.commit()
        upsert_scar(
            db_path,
            compile_scar_record(_make_valid_scar_json()),
            conn=conn,
            rebuild_fts=True,
            commit=True,
        )
        row = select_scar_row_by_id(conn.cursor(), "SCAR-LANG-PYTHON-DATA-0099")
        self.assertIsNotNone(row)
      finally:
        conn.close()

  def test_build_scars_db_rolls_back_atomically_on_mid_batch_error(self) -> None:
    """NBO-1: Mid-batch SQLite failure inside build_scars_db rolls back all partial writes."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "rollback.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)

      _write_scar_json(
          scars_dir,
          "universal/SCAR-ARCH-0098.json",
          _make_valid_scar_json(
              id="SCAR-ARCH-0098",
              category="ARCH",
              languages=["universal"],
              circuit_breaker="",
          ),
      )
      _write_scar_json(
          scars_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_scar_json(),
      )

      real_upsert = upsert_scar
      calls = {"n": 0}

      def _flaky_upsert(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 2:
          raise sqlite3.OperationalError("simulated mid-batch disk error")
        return real_upsert(*args, **kwargs)

      with mock.patch("lib.scars.builder.upsert_scar", side_effect=_flaky_upsert):
        with self.assertRaises(sqlite3.OperationalError):
          build_scars_db(db_path, scars_dir)

      conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        cur = conn.cursor()
        self.assertIsNone(select_scar_row_by_id(cur, "SCAR-ARCH-0098"))
        self.assertIsNone(select_scar_row_by_id(cur, "SCAR-LANG-PYTHON-DATA-0099"))
        self.assertIsNotNone(select_scar_row_by_id(cur, "SCAR-ARCH-0888"))
        self.assertIsNotNone(select_scar_row_by_id(cur, "SCAR-ARCH-0001"))
      finally:
        conn.close()

  def test_chunked_collision_and_stale_pruning_exceeds_sqlite_999_bind_limit(
      self,
  ) -> None:
    """NBO-4: Collision checks and stale-row pruning chunk IN (...) clauses beyond 999 IDs."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "chunked.db")
      scars_dir = os.path.join(tmpdir, "scars")
      _seed_temp_db(db_path)

      conn = sqlite3.connect(db_path)
      try:
        cur = conn.cursor()
        rows = [
            (
                f"SCAR-ARCH-{idx:04d}",
                f"Bulk Stale Scar {idx}",
                "ARCH",
                "arch",
                "public",
                '["Target 20: plan"]',
                '["Target 20: plan"]',
                "[20]",
                "Bulk test",
                "graduated",
                "Wound.",
                "Trap.",
                "",
                "Reflex.",
                "hash",
                "Wound.",
                "Trap.",
                "",
                "Reflex.",
                "Did bulk check pass?",
                "makeflow",
                '["bulk test"]',
                '["universal"]',
                "[]",
                "[]",
                1,
                1,
                0,
                "active",
                "MIT",
            )
            for idx in range(1000, 2050)
        ]
        cur.executemany(
            """
            INSERT INTO scars (
                id, title, category, category_slug, visibility,
                workflow_phases, ss_targets, mf_targets, applies_when,
                graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
                raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
                socratic_probe, source, keywords, languages, frameworks,
                diagnostic_codes, active, vetted, override, lifecycle, license
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            rows,
        )
        conn.commit()
      finally:
        conn.close()

      # Collision query across >1000 candidate IDs finds SCAR-ARCH-0001 without hitting bind limits.
      candidate_ids = [f"SCAR-ARCH-{idx:04d}" for idx in range(1, 1105)]
      collisions = _find_non_makeflow_collisions(db_path, candidate_ids)
      self.assertEqual(len(collisions), 1)
      self.assertIn("SCAR-ARCH-0001", collisions[0])

      # Stale pruning deletes all 1051 stale makeflow rows cleanly in chunks.
      _write_scar_json(
          scars_dir,
          "python/SCAR-LANG-PYTHON-DATA-0099.json",
          _make_valid_scar_json(),
      )
      result = build_scars_db(db_path, scars_dir)
      self.assertEqual(result.upserted_count, 1)
      self.assertEqual(len(result.pruned_ids), 1051)
      self.assertTrue(check_scars_db_parity(db_path, scars_dir).in_sync)


if __name__ == "__main__":
  unittest.main()

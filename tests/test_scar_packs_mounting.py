#!/usr/bin/env python3
"""Hermetic unit tests for GH-681 per-scar version scope, pack DB mounting, and pack Semgrep rules."""

import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


def _write_json(path: Path, data: object) -> None:
  """Writes JSON payload with UTF-8 encoding, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _sample_scar_json(
    scar_id: str = "SCAR-LANG-PYTHON-ARCH-9901",
    *,
    category: str = "ARCH",
    languages: list[str] | None = None,
    title: str = "Avoid Unbounded Cache Growth",
    license_id: str = "MIT",
    lifecycle: str = "active",
    enforced_by: str | None = None,
    applies_versions: str | None = None,
    superseded_in: str | None = None,
) -> dict:
  """Builds a valid canonical Makeflow scar JSON record for hermetic tests."""
  rec: dict = {
      "id": scar_id,
      "original_id": None,
      "title": title,
      "category": category,
      "languages": list(languages) if languages is not None else ["python"],
      "frameworks": [],
      "diagnostic_codes": [],
      "mf_targets": [15, 20, 30],
      "workflow_phases": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
      ],
      "ss_targets": ["Target 20: plan", "Target 30: tdd"],
      "applies_when": "Caching decoded assets in long-running workers",
      "wound": "Unbounded caches exhaust worker memory during batch runs.",
      "trap": "Storing every decoded artifact in a process global dict.",
      "circuit_breaker": "",
      "reflex": "Bound every cache with an explicit maximum entry count.",
      "socratic_probe": "Does this cache enforce an explicit entry limit?",
      "keywords": [
          "unbounded cache memory growth",
          "lru cache maxsize limit",
      ],
      "license": license_id,
      "reference_source": "Internal Test Fixture",
      "reference_url": None,
      "lifecycle": lifecycle,
      "enforced_by": enforced_by,
      "active": 1,
      "vetted": 1,
  }
  if applies_versions is not None:
    rec["applies_versions"] = applies_versions
  if superseded_in is not None:
    rec["superseded_in"] = superseded_in
  return rec


class TestScarVersionScopeSchema(unittest.TestCase):
  """Verifies applies_versions and superseded_in validation, migration, indexing, and querying (GH-681)."""

  def test_validate_and_normalize_version_scope_fields_and_candidate_validator(
      self,
  ) -> None:
    """Version scope validators accept optional single-line strings and reject invalid types or control chars."""
    from lib.scars.candidate import ScarCandidateValidator
    from lib.scars.db import (
        _VERSION_SCOPE_COLUMN_DEFS,
        normalize_version_scope_field,
        validate_version_scope_fields,
    )

    self.assertEqual(
        tuple(col for col, _ in _VERSION_SCOPE_COLUMN_DEFS),
        ("applies_versions", "superseded_in"),
    )
    self.assertEqual(
        normalize_version_scope_field(" >=4.2 <6.0 ", "applies_versions"),
        ">=4.2 <6.0",
    )
    self.assertIsNone(normalize_version_scope_field("   ", "applies_versions"))
    self.assertIsNone(normalize_version_scope_field(None, "superseded_in"))
    with self.assertRaises(ValueError):
      normalize_version_scope_field(42, "applies_versions")

    self.assertEqual(
        validate_version_scope_fields(">=4.2 <6.0", "6.0", scar_id="SCAR-TEST-0001"),
        [],
    )
    self.assertEqual(validate_version_scope_fields(None, None), [])

    bad_type_errs = validate_version_scope_fields(
        123, ["5.0"], scar_id="SCAR-TEST-0001"
    )
    self.assertEqual(len(bad_type_errs), 2)
    self.assertTrue(any("applies_versions" in err for err in bad_type_errs))
    self.assertTrue(any("superseded_in" in err for err in bad_type_errs))

    bad_ctrl_errs = validate_version_scope_fields(
        ">=4.2\n<6.0", "5.0\x00", scar_id="SCAR-TEST-0001"
    )
    self.assertEqual(len(bad_ctrl_errs), 2)
    self.assertTrue(any("control characters" in err for err in bad_ctrl_errs))

    validator = ScarCandidateValidator()
    base_candidate = {
        "id": "SCAR-TEST-0001",
        "wound": "Legacy parser crashes on null bytes.",
        "trap": "Assuming input strings are sanitized.",
        "circuit_breaker": "",
        "reflex": "Reject null bytes before parsing.",
        "socratic_probe": "Does the parser reject null bytes before decoding?",
        "raw_wound": "Legacy parser crashes on null bytes.",
        "raw_trap": "Assuming input strings are sanitized.",
        "raw_circuit_breaker": "",
        "raw_reflex": "Reject null bytes before parsing.",
        "applies_versions": ">=4.2 <5.0",
        "superseded_in": "5.0",
    }
    self.assertEqual(validator.validate(base_candidate), [])

    invalid_candidate = dict(base_candidate, applies_versions=">=4.2\n<5.0", superseded_in=5)
    cand_errs = validator.validate(invalid_candidate)
    self.assertTrue(any("applies_versions" in err for err in cand_errs), cand_errs)
    self.assertTrue(any("superseded_in" in err for err in cand_errs), cand_errs)

  def test_legacy_populated_db_migrates_in_place_and_preserves_dormant_history(
      self,
  ) -> None:
    """init_scars_db_schema migrates populated legacy DBs (ALTER TABLE and rebuild) without data loss."""
    from lib.scars.indexing import set_scar_lifecycle_in_db, upsert_scar
    from lib.scars.query import format_mcp_scar, query_scars, select_scar_row_by_id
    from lib.scars.schema import init_scars_db_schema

    with tempfile.TemporaryDirectory() as tmp:
      # 1. Populated legacy DB lacking applies_versions and superseded_in (ALTER TABLE path)
      legacy_db = os.path.join(tmp, "legacy_alter.db")
      conn = sqlite3.connect(legacy_db)
      conn.execute(
          """
          CREATE TABLE scars (
              id TEXT NOT NULL PRIMARY KEY,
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
              socratic_probe TEXT,
              source TEXT DEFAULT 'local',
              keywords TEXT,
              languages TEXT,
              active INTEGER NOT NULL DEFAULT 1,
              vetted INTEGER NOT NULL DEFAULT 1,
              lifecycle TEXT NOT NULL DEFAULT 'active'
          )
          """
      )
      conn.execute(
          """
          INSERT INTO scars (
              id, title, category, category_slug, visibility, workflow_phases,
              applies_when, graduation_status, wound, trap, circuit_breaker,
              reflex, socratic_probe, source, keywords, languages, active, vetted, lifecycle
          ) VALUES (
              'SCAR-LOCAL-ARCH-0001', 'Legacy Row', 'ARCH', 'arch', 'local',
              '["Target 30: tdd"]', 'Legacy API calls', 'local',
              'Legacy wound.', 'Legacy trap.', '', 'Legacy reflex.',
              'Does legacy code pass?', 'local', '["legacy keyword"]', '["python"]',
              1, 1, 'active'
          )
          """
      )
      conn.commit()

      # Unmigrated read-only query works safely on legacy DB
      pre_rows = query_scars(legacy_db, query="legacy", language="python")
      self.assertEqual(len(pre_rows), 1)
      self.assertIsNone(pre_rows[0]["applies_versions"])
      self.assertIsNone(pre_rows[0]["superseded_in"])
      cur = conn.cursor()
      pre_direct = select_scar_row_by_id(cur, "SCAR-LOCAL-ARCH-0001")
      self.assertIsNotNone(pre_direct)
      self.assertIsNone(pre_direct["applies_versions"])
      self.assertIsNone(pre_direct["superseded_in"])

      # Migrate in place
      has_fts5 = init_scars_db_schema(conn)
      self.assertTrue(has_fts5)
      cur.execute("PRAGMA table_info(scars)")
      cols = {r[1] for r in cur.fetchall()}
      self.assertIn("applies_versions", cols)
      self.assertIn("superseded_in", cols)
      conn.close()

      # Upsert version-scoped scar and verify query + MCP formatting + dormant transition
      receipt = upsert_scar(
          legacy_db,
          {
              "id": "SCAR-LOCAL-ARCH-0002",
              "title": "Blender Mesh Cache Trap",
              "category": "ARCH",
              "languages": ["python"],
              "workflow_phases": ["Target 30: tdd"],
              "wound": "Blender 4 mesh buffers leak without release.",
              "trap": "Holding mesh references across frames.",
              "circuit_breaker": "",
              "reflex": "Release temporary mesh buffers after export.",
              "socratic_probe": "Are temporary mesh buffers freed after export?",
              "keywords": ["blender mesh cache"],
              "applies_versions": ">=4.2 <5.0",
              "superseded_in": None,
              "active": 1,
              "vetted": 1,
          },
      )
      self.assertEqual(receipt["applies_versions"], ">=4.2 <5.0")
      self.assertIsNone(receipt["superseded_in"])

      # Transition to dormant with superseded_in while preserving full history
      lc_receipt = set_scar_lifecycle_in_db(
          legacy_db,
          "SCAR-LOCAL-ARCH-0002",
          "dormant",
          superseded_in="5.0",
      )
      self.assertEqual(lc_receipt["lifecycle"], "dormant")
      self.assertEqual(lc_receipt["superseded_in"], "5.0")

      rows = query_scars(
          legacy_db, query="blender mesh", language="python", include_dormant=True
      )
      self.assertEqual(len(rows), 1)
      row = rows[0]
      self.assertEqual(row["lifecycle"], "dormant")
      self.assertEqual(row["applies_versions"], ">=4.2 <5.0")
      self.assertEqual(row["appliesVersions"], ">=4.2 <5.0")
      self.assertEqual(row["superseded_in"], "5.0")
      self.assertEqual(row["supersededIn"], "5.0")

      slim_mcp = format_mcp_scar(row, include_metadata=False)
      self.assertEqual(slim_mcp["applies_versions"], ">=4.2 <5.0")
      self.assertEqual(slim_mcp["superseded_in"], "5.0")

      meta_mcp = format_mcp_scar(row, include_metadata=True)
      self.assertEqual(meta_mcp["applies_versions"], ">=4.2 <5.0")
      self.assertEqual(meta_mcp["superseded_in"], "5.0")

      # Legacy row remained intact with NULL version fields
      legacy_rows = query_scars(legacy_db, query="legacy", language="python")
      self.assertEqual(len(legacy_rows), 1)
      self.assertEqual(legacy_rows[0]["id"], "SCAR-LOCAL-ARCH-0001")
      self.assertIsNone(legacy_rows[0]["applies_versions"])
      self.assertIsNone(legacy_rows[0]["superseded_in"])
      legacy_slim = format_mcp_scar(legacy_rows[0], include_metadata=False)
      self.assertNotIn("applies_versions", legacy_slim)
      self.assertNotIn("superseded_in", legacy_slim)

      # 2. Legacy nullable-id DB (scars__rebuild_tmp path)
      rebuild_db = os.path.join(tmp, "legacy_rebuild.db")
      rconn = sqlite3.connect(rebuild_db)
      rconn.execute(
          "CREATE TABLE scars (id TEXT PRIMARY KEY, title TEXT, wound TEXT, trap TEXT, reflex TEXT)"
      )
      rconn.execute(
          "INSERT INTO scars (id, title, wound, trap, reflex) VALUES ('SCAR-LOCAL-DB-0001', 'Old', 'W.', 'T.', 'R.')"
      )
      rconn.commit()
      init_scars_db_schema(rconn)
      rcur = rconn.cursor()
      rcur.execute("PRAGMA table_info(scars)")
      rcols = {r[1]: r for r in rcur.fetchall()}
      self.assertEqual(int(rcols["id"][3]), 1)
      self.assertIn("applies_versions", rcols)
      self.assertIn("superseded_in", rcols)
      rcur.execute("SELECT id, applies_versions, superseded_in FROM scars")
      self.assertEqual(rcur.fetchall(), [("SCAR-LOCAL-DB-0001", None, None)])
      rconn.close()

  def test_json_builder_round_trip_and_parity_detects_version_scope_drift(
      self,
  ) -> None:
    """build_scars_db and check_scars_db_parity validate, compile, and detect drift on version fields."""
    from lib.scars.builder import (
        CANONICAL_SCAR_JSON_FIELDS,
        build_scars_db,
        check_scars_db_parity,
        format_canonical_scar_json,
        validate_scar_json_record,
    )

    with tempfile.TemporaryDirectory() as tmp:
      scars_dir = Path(tmp) / "scars"
      db_path = Path(tmp) / "scars_registry.db"
      rec = _sample_scar_json(
          "SCAR-LANG-PYTHON-ARCH-9901",
          applies_versions=">=3.10 <3.13",
          superseded_in="3.13",
          lifecycle="dormant",
      )
      _write_json(scars_dir / "python" / "SCAR-LANG-PYTHON-ARCH-9901.json", rec)

      self.assertEqual(validate_scar_json_record(rec), [])

      bad_rec = dict(rec, applies_versions="bad\nline")
      bad_errs = validate_scar_json_record(bad_rec)
      self.assertTrue(any("applies_versions" in e for e in bad_errs), bad_errs)

      build_res = build_scars_db(str(db_path), str(scars_dir))
      self.assertEqual(build_res.upserted_count, 1)

      parity_ok = check_scars_db_parity(str(db_path), str(scars_dir))
      self.assertTrue(parity_ok.in_sync, parity_ok.to_dict())

      # Formatting a scar without version fields preserves exact CANONICAL_SCAR_JSON_FIELDS order
      plain = _sample_scar_json("SCAR-LANG-PYTHON-ARCH-9902")
      formatted_plain = format_canonical_scar_json(plain)
      self.assertEqual(tuple(formatted_plain.keys()), CANONICAL_SCAR_JSON_FIELDS)

      # Formatting a scar with version fields emits applies_versions and superseded_in
      formatted_ver = format_canonical_scar_json(rec)
      self.assertEqual(formatted_ver["applies_versions"], ">=3.10 <3.13")
      self.assertEqual(formatted_ver["superseded_in"], "3.13")

      # Mutating superseded_in in SQLite triggers parity mismatch
      conn = sqlite3.connect(str(db_path))
      conn.execute(
          "UPDATE scars SET superseded_in = '3.14' WHERE id = 'SCAR-LANG-PYTHON-ARCH-9901'"
      )
      conn.commit()
      conn.close()

      parity_drift = check_scars_db_parity(str(db_path), str(scars_dir))
      self.assertFalse(parity_drift.in_sync)
      self.assertEqual(
          parity_drift.mismatched,
          (("SCAR-LANG-PYTHON-ARCH-9901", ("superseded_in",)),),
      )


def _create_pack_with_scars(
    pack_dir: Path,
    *,
    pack_id: str,
    languages: list[str],
    scar_records: list[dict],
    compile_db: bool = True,
    license_id: str = "MIT",
) -> Path:
  """Creates a hermetic Scar Pack with optional scars/*.json and compiled scars_registry.db."""
  from lib.scars.builder import build_scars_db

  pack_dir.mkdir(parents=True, exist_ok=True)
  _write_json(
      pack_dir / "pack.json",
      {
          "id": pack_id,
          "name": f"Pack {pack_id}",
          "kind": "domain",
          "version": "1.0.0",
          "languages": languages,
          "license": license_id,
      },
  )
  scars_dir = pack_dir / "scars"
  for rec in scar_records:
    _write_json(scars_dir / f"{rec['id']}.json", rec)
  if compile_db and scar_records:
    build_scars_db(
        str(pack_dir / "scars_registry.db"),
        str(scars_dir),
        pack_mode=True,
    )
  return pack_dir


class TestAutoMountedPackScarDatabases(unittest.TestCase):
  """Verifies active pack scar DB auto-mounting, SCAR-DATA-0007 shadowing, and drift fail-fast (GH-681)."""

  def test_active_pack_scar_dbs_prepend_in_precedence_order_with_shadowing_and_skip_inactive(
      self,
  ) -> None:
    """Active matching packs prepend in precedence order, shadow lower tiers, and skip inactive packs."""
    from lib.config.agent_paths import PathContext
    from lib.config.scar_locations import resolve_scar_locations
    from lib.scars.indexing import upsert_scar
    from lib.scars.paths import resolve_scars_db_paths
    from lib.scars.query import query_scars

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      home = tmp_path / "home"
      plugin_root = tmp_path / "plugin"
      packs_root = ws / ".workflow" / "packs"
      ws.mkdir(parents=True)
      home.mkdir(parents=True)
      plugin_root.mkdir(parents=True)

      high_pack = _create_pack_with_scars(
          packs_root / "pack-high",
          pack_id="pack-high",
          languages=["python"],
          scar_records=[
              _sample_scar_json(
                  "SCAR-ARCH-0001",
                  languages=["python"],
                  title="High Pack Cache Rule",
                  applies_versions=">=3.10",
              ),
              _sample_scar_json(
                  "SCAR-PACK-ARCH-0001",
                  languages=["python"],
                  title="High Pack Unique Cache Rule",
              ),
          ],
      )
      low_pack = _create_pack_with_scars(
          packs_root / "pack-low",
          pack_id="pack-low",
          languages=["python"],
          scar_records=[
              _sample_scar_json(
                  "SCAR-ARCH-0001",
                  languages=["python"],
                  title="Low Pack Cache Rule",
              ),
              _sample_scar_json(
                  "SCAR-PACK-ARCH-0002",
                  languages=["python"],
                  title="Low Pack Unique Cache Rule",
              ),
          ],
      )
      cpp_pack = _create_pack_with_scars(
          packs_root / "pack-cpp",
          pack_id="pack-cpp",
          languages=["cpp"],
          scar_records=[
              _sample_scar_json(
                  "SCAR-PACK-ARCH-0003",
                  languages=["cpp"],
                  title="Cpp Pack Cache Rule",
              ),
          ],
      )

      project_db = ws / ".workflow" / "scars" / "scars_registry.db"
      upsert_scar(
          str(project_db),
          _sample_scar_json(
              "SCAR-ARCH-0001",
              languages=["python"],
              title="Project Tier Cache Rule",
          ),
      )
      bundled_db = plugin_root / "skills" / "makeflow" / "data" / "scars_registry.db"
      upsert_scar(
          str(bundled_db),
          _sample_scar_json(
              "SCAR-ARCH-0001",
              languages=["python"],
              title="Bundled Tier Cache Rule",
          ),
      )

      _write_json(
          ws / ".workflow" / "state" / "ticket_packs.json",
          {"enabled": ["pack-high"]},
      )
      cfg = {
          "packs": {
              "enabled": ["pack-low", "pack-cpp"],
              "disabled": [],
              "paths": [],
              "enforcement": "advisory",
              "overrides": {},
          },
          "scars": {
              "databases": [
                  ".workflow/scars/scars_registry.db",
                  "{plugin_root}/skills/makeflow/data/scars_registry.db",
              ]
          },
      }
      ctx = PathContext(
          workspace_dir=str(ws),
          home_dir=str(home),
          plugin_root=str(plugin_root),
      )

      locations = resolve_scar_locations(
          config=cfg,
          context=ctx,
          ticket_files=("src/app.py",),
      )
      expected_high = str((high_pack / "scars_registry.db").resolve())
      expected_low = str((low_pack / "scars_registry.db").resolve())
      expected_cpp = str((cpp_pack / "scars_registry.db").resolve())

      self.assertEqual(
          [os.path.realpath(p) for p in locations.pack_databases],
          [expected_high, expected_low],
      )
      self.assertNotIn(expected_cpp, [os.path.realpath(p) for p in locations.databases])
      self.assertEqual(
          [os.path.realpath(p) for p in locations.existing_databases[:2]],
          [expected_high, expected_low],
      )

      db_paths = resolve_scars_db_paths(
          config=cfg,
          context=ctx,
          ticket_files=("src/app.py",),
      )
      self.assertEqual(
          [os.path.realpath(p) for p in db_paths[:2]],
          [expected_high, expected_low],
      )

      rows = query_scars(db_paths, query="cache", language="python")
      by_id = {row["id"]: row for row in rows}
      self.assertEqual(by_id["SCAR-ARCH-0001"]["title"], "High Pack Cache Rule")
      self.assertEqual(by_id["SCAR-ARCH-0001"]["applies_versions"], ">=3.10")
      self.assertIn("SCAR-PACK-ARCH-0001", by_id)
      self.assertIn("SCAR-PACK-ARCH-0002", by_id)
      self.assertNotIn("SCAR-PACK-ARCH-0003", by_id)

      # Target 15 language-only fallback mounts Python packs and skips C++ pack when no files exist
      t15_paths = resolve_scars_db_paths(
          config=cfg,
          context=ctx,
          scope_phase="plan",
          target_languages=("python",),
      )
      self.assertEqual(
          [os.path.realpath(p) for p in t15_paths[:2]],
          [expected_high, expected_low],
      )
      self.assertNotIn(expected_cpp, [os.path.realpath(p) for p in t15_paths])

      # Fast no-op when zero packs are configured
      noop_cfg = {
          "packs": {"enabled": [], "disabled": [], "paths": []},
          "scars": cfg["scars"],
      }
      (ws / ".workflow" / "state" / "ticket_packs.json").unlink()
      noop_locs = resolve_scar_locations(
          config=noop_cfg,
          context=ctx,
          ticket_files=("src/app.py",),
      )
      self.assertEqual(noop_locs.pack_databases, ())

  def test_target15_validation_fails_fast_on_uncompiled_pack_json_to_sqlite_drift(
      self,
  ) -> None:
    """Target 15 pack validation rejects missing or drifted scars_registry.db for active packs."""
    from lib.packs import (
        PackValidationError,
        validate_configured_packs_for_target15,
        validate_pack_scars_parity,
    )
    from lib.scars.builder import build_scars_db

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      pack_dir = ws / ".workflow" / "packs" / "drift-pack"
      scar = _sample_scar_json(
          "SCAR-PACK-ARCH-0010",
          languages=["python"],
          title="Strict Pack Rule",
          license_id="Proprietary",
          applies_versions=">=2.0",
      )
      _create_pack_with_scars(
          pack_dir,
          pack_id="drift-pack",
          languages=["python"],
          scar_records=[scar],
          compile_db=False,
          license_id="Proprietary",
      )
      _write_json(
          ws / ".workflow" / "config.json",
          {"packs": {"enabled": ["drift-pack"]}},
      )

      # Uncompiled: scars/*.json exists without scars_registry.db -> fails fast
      with self.assertRaises(PackValidationError) as ctx_missing:
        validate_configured_packs_for_target15(workspace_dir=str(ws))
      self.assertIn("scars_registry.db", str(ctx_missing.exception))

      # Compile pack DB -> passes
      build_scars_db(
          str(pack_dir / "scars_registry.db"),
          str(pack_dir / "scars"),
          pack_mode=True,
      )
      report = validate_pack_scars_parity(str(pack_dir), pack_id="drift-pack")
      self.assertIsNotNone(report)
      self.assertTrue(report.in_sync)
      validate_configured_packs_for_target15(workspace_dir=str(ws))

      # Edit JSON without recompiling -> fails fast on drift
      drifted = dict(scar, applies_versions=">=3.0")
      _write_json(pack_dir / "scars" / "SCAR-PACK-ARCH-0010.json", drifted)
      with self.assertRaises(PackValidationError) as ctx_drift:
        validate_configured_packs_for_target15(workspace_dir=str(ws))
      self.assertIn("drift", str(ctx_drift.exception).lower())

  def test_mcp_workflow_query_scars_mounts_active_pack_dbs_and_skips_inactive(
      self,
  ) -> None:
    """MCP workflow_query_scars prepends active matching pack DBs and excludes language-mismatched packs."""
    from mcp import server as mcp_server

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      packs_root = ws / ".workflow" / "packs"
      py_pack = _create_pack_with_scars(
          packs_root / "py-pack",
          pack_id="py-pack",
          languages=["python"],
          scar_records=[
              _sample_scar_json(
                  "SCAR-PACK-ARCH-0101",
                  languages=["python"],
                  title="Python Pack Quantum Cache Rule",
                  applies_versions=">=3.11",
              ),
          ],
      )
      cpp_pack = _create_pack_with_scars(
          packs_root / "cpp-pack",
          pack_id="cpp-pack",
          languages=["cpp"],
          scar_records=[
              _sample_scar_json(
                  "SCAR-PACK-ARCH-0102",
                  languages=["cpp"],
                  title="Cpp Pack Quantum Cache Rule",
              ),
          ],
      )
      _write_json(
          ws / ".workflow" / "config.json",
          {"packs": {"enabled": ["py-pack", "cpp-pack"]}},
      )

      response = mcp_server.handle_tools_call(
          77,
          "workflow_query_scars",
          {
              "workspaceDir": str(ws),
              "workflowPhase": "Target 15: archaeology",
              "language": "python",
              "query": "quantum cache",
              "includeMetadata": True,
              "refreshLoaded": True,
          },
      )
      payload = json.loads(response["result"]["content"][0]["text"])
      self.assertEqual(payload["status"], "OK")
      scar_ids = [item["id"] for item in payload["scars"]]
      self.assertIn("SCAR-PACK-ARCH-0101", scar_ids)
      self.assertNotIn("SCAR-PACK-ARCH-0102", scar_ids)
      searched = [os.path.realpath(p) for p in payload["searchedDatabases"]]
      self.assertEqual(searched[0], str((py_pack / "scars_registry.db").resolve()))
      self.assertNotIn(str((cpp_pack / "scars_registry.db").resolve()), searched)


def _write_executable(path: Path, content: str) -> str:
  """Writes an executable Python helper script inside a TemporaryDirectory."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(content, encoding="utf-8")
  os.chmod(path, 0o755)
  return str(path)


def _create_pack_with_rules(
    pack_dir: Path,
    *,
    pack_id: str,
    languages: list[str],
    rule_files: dict[str, str],
    license_id: str = "MIT",
) -> Path:
  """Creates a hermetic Scar Pack with a rules/ tree and pack.json manifest."""
  pack_dir.mkdir(parents=True, exist_ok=True)
  rules_root = pack_dir / "rules"
  rules_root.mkdir(parents=True, exist_ok=True)
  for rel_path, yaml_text in rule_files.items():
    target = rules_root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml_text, encoding="utf-8")
  _write_json(
      pack_dir / "pack.json",
      {
          "id": pack_id,
          "name": f"Pack {pack_id}",
          "kind": "compliance",
          "version": "1.0.0",
          "languages": languages,
          "license": license_id,
          "rulesDir": "rules",
      },
  )
  return pack_dir


class TestAutoMountedPackSemgrepRules(unittest.TestCase):
  """Verifies active pack Semgrep mounting, strict vs advisory enforcement, and offline validation (GH-681)."""

  def test_active_pack_semgrep_rules_strict_vs_advisory_and_excluded_packs(
      self,
  ) -> None:
    """Active packs mount rules/ with strict ERROR blocking, advisory non-blocking, and excluded packs skipped."""
    import io
    from unittest import mock
    from lib.guards.semgrep_guard import SemgrepCheckScript, run_semgrep_scan

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      home = tmp_path / "home"
      empty_bundled_rules = tmp_path / "empty_bundled_rules"
      empty_bundled_rules.mkdir(parents=True)
      home.mkdir(parents=True)
      packs_root = ws / ".workflow" / "packs"

      (ws / "firmware").mkdir(parents=True)
      (ws / "firmware" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
      (ws / "src").mkdir(parents=True)
      (ws / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")

      strict_c_pack = _create_pack_with_rules(
          packs_root / "strict-c-pack",
          pack_id="strict-c-pack",
          languages=["c"],
          license_id="Proprietary",
          rule_files={
              "c/no-malloc.yaml": (
                  "rules:\n"
                  "  - id: p10-no-malloc\n"
                  "    languages: [c]\n"
                  "    severity: ERROR\n"
                  "    message: 'No dynamic allocation after init.'\n"
                  "    pattern: malloc(...)\n"
              ),
          },
      )
      advisory_py_pack = _create_pack_with_rules(
          packs_root / "advisory-py-pack",
          pack_id="advisory-py-pack",
          languages=["python"],
          rule_files={
              "python/no-print.yaml": (
                  "rules:\n"
                  "  - id: py-no-print\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: 'Use structured logging instead of print.'\n"
                  "    pattern: print(...)\n"
              ),
          },
      )
      skipped_rust_pack = _create_pack_with_rules(
          packs_root / "skipped-rust-pack",
          pack_id="skipped-rust-pack",
          languages=["rust"],
          rule_files={
              "rust/no-unwrap.yaml": (
                  "rules:\n"
                  "  - id: rs-no-unwrap\n"
                  "    languages: [rust]\n"
                  "    severity: ERROR\n"
                  "    message: 'Avoid unwrap.'\n"
                  "    pattern: $X.unwrap()\n"
              ),
          },
      )
      skipped_glob_pack = _create_pack_with_rules(
          packs_root / "skipped-glob-pack",
          pack_id="skipped-glob-pack",
          languages=["c"],
          rule_files={
              "c/no-goto.yaml": (
                  "rules:\n"
                  "  - id: c-no-goto\n"
                  "    languages: [c]\n"
                  "    severity: ERROR\n"
                  "    message: 'Avoid goto.'\n"
                  "    pattern: goto $L;\n"
              ),
          },
      )

      cfg = {
          "packs": {
              "enabled": [
                  "strict-c-pack",
                  "advisory-py-pack",
                  "skipped-rust-pack",
                  "skipped-glob-pack",
              ],
              "disabled": [],
              "paths": [],
              "enforcement": "advisory",
              "overrides": {
                  "strict-c-pack": {
                      "enforcement": "strict",
                      "includePaths": ["firmware/**"],
                  },
                  "skipped-glob-pack": {
                      "enforcement": "strict",
                      "includePaths": ["bootloader/**"],
                  },
              },
          },
      }
      _write_json(ws / ".workflow" / "config.json", cfg)

      calls_log = tmp_path / "semgrep_calls.jsonl"
      stub_semgrep = _write_executable(
          tmp_path / "bin" / "semgrep",
          "#!/usr/bin/env python3\n"
          "import json, os, sys\n"
          "argv = sys.argv[1:]\n"
          "configs = []\n"
          "i = 0\n"
          "while i < len(argv):\n"
          "  if argv[i] == '--config' and i + 1 < len(argv):\n"
          "    configs.append(argv[i + 1])\n"
          "    i += 2\n"
          "  else:\n"
          "    i += 1\n"
          "targets = argv[argv.index('--') + 1:] if '--' in argv else []\n"
          f"with open({str(calls_log)!r}, 'a', encoding='utf-8') as fh:\n"
          "  fh.write(json.dumps({'configs': configs, 'targets': targets}) + '\\n')\n"
          "results = []\n"
          "joined_cfg = ' '.join(configs)\n"
          "mode = os.environ.get('TEST_STUB_MODE', 'mixed')\n"
          "if 'strict-c-pack' in joined_cfg:\n"
          "  if mode != 'warning_only':\n"
          "    results.append({\n"
          "      'check_id': 'p10-no-malloc',\n"
          "      'path': 'firmware/main.c',\n"
          "      'start': {'line': 1},\n"
          "      'extra': {'severity': 'ERROR', 'message': 'No dynamic allocation after init.'}\n"
          "    })\n"
          "  results.append({\n"
          "    'check_id': 'p10-warn-hint',\n"
          "    'path': 'firmware/main.c',\n"
          "    'start': {'line': 1},\n"
          "    'extra': {'severity': 'WARNING', 'message': 'Consider static bounds comment.'}\n"
          "  })\n"
          "if 'advisory-py-pack' in joined_cfg:\n"
          "  results.append({\n"
          "    'check_id': 'py-no-print',\n"
          "    'path': 'src/app.py',\n"
          "    'start': {'line': 1},\n"
          "    'extra': {'severity': 'ERROR', 'message': 'Use structured logging instead of print.'}\n"
          "  })\n"
          "print(json.dumps({'results': results, 'errors': []}))\n"
          "sys.exit(0)\n",
      )

      # Case A: strict ERROR fails closed; strict WARNING and advisory ERROR stay non-blocking
      res_mixed = run_semgrep_scan(
          [str(ws / "firmware" / "main.c"), str(ws / "src" / "app.py")],
          repo_root=str(ws),
          rules_dir=str(empty_bundled_rules),
          semgrep_path=stub_semgrep,
          home_dir=str(home),
          config=cfg,
          include_default_tiers=False,
          use_host_pool=False,
      )
      self.assertEqual(res_mixed.status, "VIOLATIONS")
      self.assertEqual(len(res_mixed.findings), 1)
      self.assertEqual(res_mixed.findings[0].rule_id, "p10-no-malloc")
      self.assertEqual(res_mixed.findings[0].pack_id, "strict-c-pack")
      self.assertEqual(res_mixed.findings[0].enforcement, "strict")
      self.assertEqual(len(res_mixed.advisory_findings), 2)
      adv_ids = {(f.pack_id, f.rule_id, f.severity) for f in res_mixed.advisory_findings}
      self.assertIn(("strict-c-pack", "p10-warn-hint", "WARNING"), adv_ids)
      self.assertIn(("advisory-py-pack", "py-no-print", "ERROR"), adv_ids)
      self.assertEqual(res_mixed.active_packs, ("strict-c-pack", "advisory-py-pack"))
      self.assertEqual(
          set(res_mixed.skipped_packs), {"skipped-rust-pack", "skipped-glob-pack"}
      )
      mounted_str = " ".join(res_mixed.rule_packs)
      self.assertIn("strict-c-pack", mounted_str)
      self.assertIn("advisory-py-pack", mounted_str)
      self.assertNotIn("skipped-rust-pack", mounted_str)
      self.assertNotIn("skipped-glob-pack", mounted_str)

      # Verify strict-c-pack scanned ONLY firmware/main.c (never src/app.py)
      logged_calls = [
          json.loads(line)
          for line in calls_log.read_text(encoding="utf-8").splitlines()
          if line.strip()
      ]
      strict_calls = [
          c for c in logged_calls if any("strict-c-pack" in p for p in c["configs"])
      ]
      self.assertEqual(len(strict_calls), 1)
      self.assertEqual(
          [os.path.realpath(t) for t in strict_calls[0]["targets"]],
          [str((ws / "firmware" / "main.c").resolve())],
      )

      # Case B: Advisory-only Python scan reports advisory finding and exits 0 even under --strict
      out_buf = io.StringIO()
      err_buf = io.StringIO()
      with mock.patch.dict(os.environ, {"HOME": str(home)}, clear=False):
        with mock.patch(
            "lib.guards.semgrep_guard.find_optional_tool", return_value=stub_semgrep
        ):
          exit_adv = SemgrepCheckScript().execute(
              args=[
                  "--repo-root",
                  str(ws),
                  "--rules-dir",
                  str(empty_bundled_rules),
                  "--strict",
                  str(ws / "src" / "app.py"),
              ],
              stdout=out_buf,
              stderr=err_buf,
          )
      self.assertEqual(exit_adv, 0, err_buf.getvalue())
      self.assertIn("advisory-py-pack", err_buf.getvalue() + out_buf.getvalue())

      # Case C: Strict pack ERROR finding exits 2 under SemgrepCheckScript --strict
      out_strict = io.StringIO()
      err_strict = io.StringIO()
      with mock.patch.dict(os.environ, {"HOME": str(home)}, clear=False):
        with mock.patch(
            "lib.guards.semgrep_guard.find_optional_tool", return_value=stub_semgrep
        ):
          exit_strict = SemgrepCheckScript().execute(
              args=[
                  "--repo-root",
                  str(ws),
                  "--rules-dir",
                  str(empty_bundled_rules),
                  "--strict",
                  str(ws / "firmware" / "main.c"),
              ],
              stdout=out_strict,
              stderr=err_strict,
          )
      self.assertEqual(exit_strict, 2, out_strict.getvalue() + err_strict.getvalue())
      self.assertIn("strict-c-pack", err_strict.getvalue())

      # Case D: Strict pack with ONLY WARNING finding does not fail closed
      stub_semgrep_warn = _write_executable(
          tmp_path / "bin" / "semgrep-warn",
          "#!/usr/bin/env python3\n"
          "import json, sys\n"
          "print(json.dumps({'results': [{\n"
          "  'check_id': 'p10-warn-hint',\n"
          "  'path': 'firmware/main.c',\n"
          "  'start': {'line': 1},\n"
          "  'extra': {'severity': 'WARNING', 'message': 'Consider static bounds comment.'}\n"
          "}], 'errors': []}))\n"
          "sys.exit(0)\n",
      )
      res_warn = run_semgrep_scan(
          [str(ws / "firmware" / "main.c")],
          repo_root=str(ws),
          rules_dir=str(empty_bundled_rules),
          semgrep_path=stub_semgrep_warn,
          home_dir=str(home),
          config=cfg,
          include_default_tiers=False,
          use_host_pool=False,
      )
      self.assertEqual(res_warn.status, "PASSED")
      self.assertEqual(res_warn.findings, ())
      self.assertEqual(len(res_warn.advisory_findings), 1)
      self.assertEqual(res_warn.advisory_findings[0].severity, "WARNING")
      self.assertEqual(strict_c_pack.name, "strict-c-pack")
      self.assertEqual(advisory_py_pack.name, "advisory-py-pack")
      self.assertEqual(skipped_rust_pack.name, "skipped-rust-pack")
      self.assertEqual(skipped_glob_pack.name, "skipped-glob-pack")

  def test_offline_pack_rule_validation_with_fixtures_and_target15_enforcement(
      self,
  ) -> None:
    """Offline pack rule validation skips fixture dirs, compiles via validate_rules_with_semgrep, and rejects bad YAML."""
    from lib.guards.semgrep_guard import validate_rules_with_semgrep
    from lib.guards.semgrep_rules import validate_pack_semgrep_rules
    from lib.packs import (
        PackValidationError,
        validate_configured_packs_for_target15,
    )

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      pack_dir = _create_pack_with_rules(
          ws / ".workflow" / "packs" / "c-pack",
          pack_id="c-pack",
          languages=["c"],
          license_id="Proprietary",
          rule_files={
              "c/no-malloc.yaml": (
                  "rules:\n"
                  "  - id: p10-no-malloc\n"
                  "    languages: [c]\n"
                  "    severity: ERROR\n"
                  "    message: 'Avoid malloc after initialization.'\n"
                  "    pattern: malloc(...)\n"
              ),
              "common/no-todo.yaml": (
                  "rules:\n"
                  "  - id: common-no-todo\n"
                  "    languages: [generic]\n"
                  "    severity: WARNING\n"
                  "    message: 'Track TODO items in issues.'\n"
                  "    pattern-regex: 'TODO:'\n"
              ),
              "tests/not_a_rule_fixture.yaml": "not_rules:\n  sample: true\n",
          },
      )
      _write_json(
          ws / ".workflow" / "config.json",
          {"packs": {"enabled": ["c-pack"]}},
      )

      rules_dir = str(pack_dir / "rules")
      yaml_res = validate_pack_semgrep_rules(rules_dir)
      if not yaml_res.skipped:
        self.assertTrue(yaml_res.ok, yaml_res.errors)
        self.assertEqual(len(yaml_res.rules), 2)

      args_log = tmp_path / "val_args.json"
      stub_ok = _write_executable(
          tmp_path / "bin" / "semgrep-ok",
          "#!/usr/bin/env python3\n"
          "import json, sys\n"
          f"with open({str(args_log)!r}, 'w', encoding='utf-8') as fh:\n"
          "  fh.write(json.dumps(sys.argv[1:]))\n"
          "print(json.dumps({'results': [], 'errors': []}))\n",
      )
      status, errors = validate_rules_with_semgrep(
          rules_dir,
          repo_root=str(ws),
          semgrep_path=stub_ok,
          exclude_non_rule_dirs=True,
          use_host_pool=False,
      )
      self.assertEqual(status, "PASSED", errors)
      self.assertEqual(errors, ())
      recorded_args = json.loads(args_log.read_text(encoding="utf-8"))
      self.assertIn("--metrics=off", recorded_args)
      self.assertIn("--disable-version-check", recorded_args)
      joined = " ".join(recorded_args)
      self.assertIn("no-malloc.yaml", joined)
      self.assertIn("no-todo.yaml", joined)
      self.assertNotIn("not_a_rule_fixture.yaml", joined)

      # Target 15 validation passes on valid pack (skipping semgrep binary via env if absent)
      validate_configured_packs_for_target15(
          workspace_dir=str(ws),
          env={"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
      )

      # Introduce invalid rule YAML -> fails fast in validate_pack_semgrep_rules and Target 15
      (pack_dir / "rules" / "c" / "broken.yaml").write_text(
          "rules:\n  - id: broken-rule\n    languages: [c]\n    severity: INVALID_SEV\n",
          encoding="utf-8",
      )
      bad_yaml = validate_pack_semgrep_rules(rules_dir)
      if bad_yaml.skipped:
        self.skipTest(bad_yaml.skipped_reason)
      self.assertFalse(bad_yaml.ok)
      with self.assertRaises(PackValidationError):
        validate_configured_packs_for_target15(
            workspace_dir=str(ws),
            env={"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
        )

      # NBO-1: Offline Semgrep compilation ERROR fails closed in validate_rules_with_semgrep and Target 15
      (pack_dir / "rules" / "c" / "broken.yaml").unlink()
      stub_err = _write_executable(
          tmp_path / "bin" / "semgrep-compile-err",
          "#!/usr/bin/env python3\n"
          "import json, sys\n"
          "print(json.dumps({'results': [], 'errors': [{'message': 'Semgrep rule compile failure'}]}))\n"
          "sys.exit(2)\n",
      )
      err_status, err_msgs = validate_rules_with_semgrep(
          rules_dir,
          repo_root=str(ws),
          semgrep_path=stub_err,
          exclude_non_rule_dirs=True,
          use_host_pool=False,
      )
      self.assertEqual(err_status, "ERROR")
      self.assertTrue(
          any("Semgrep rule compile failure" in msg for msg in err_msgs),
          err_msgs,
      )
      from unittest import mock
      from lib.packs.discovery import resolve_stacked_packs
      from lib.packs.mounting import validate_pack_semgrep_rules_for_target15

      disc = resolve_stacked_packs(workspace_dir=str(ws))
      with mock.patch(
          "lib.guards.semgrep_guard.find_optional_tool", return_value=stub_err
      ):
        with self.assertRaises(PackValidationError) as compile_ctx:
          validate_pack_semgrep_rules_for_target15(
              disc.stacked_packs[0], repo_root=str(ws)
          )
      self.assertIn("Semgrep rule compile failure", str(compile_ctx.exception))


class TestRound1BlockerAndNboRegressions(unittest.TestCase):
  """Regression tests covering Round 1 blockers (BLOCKER-1..5) and NBOs (GH-681)."""

  def test_blocker1_advisory_finding_with_engine_error_fails_closed(self) -> None:
    """BLOCKER-1 (GH-681) + NBO-2 (GH-682): Strict warning + engine error fails closed; advisory pack engine crash stays isolated."""
    import io
    from unittest import mock
    from lib.guards.semgrep_guard import SemgrepCheckScript, run_semgrep_scan

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      home = tmp_path / "home"
      empty_bundled = tmp_path / "empty_bundled"
      empty_bundled.mkdir(parents=True)
      home.mkdir(parents=True)
      (ws / "src").mkdir(parents=True)
      (ws / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")

      _create_pack_with_rules(
          ws / ".workflow" / "packs" / "strict-warn-pack",
          pack_id="strict-warn-pack",
          languages=["python"],
          rule_files={
              "python/no-print.yaml": (
                  "rules:\n"
                  "  - id: py-no-print\n"
                  "    languages: [python]\n"
                  "    severity: WARNING\n"
                  "    message: 'Avoid print.'\n"
                  "    pattern: print(...)\n"
              ),
          },
      )
      _create_pack_with_rules(
          ws / ".workflow" / "packs" / "adv-pack",
          pack_id="adv-pack",
          languages=["python"],
          rule_files={
              "python/no-print.yaml": (
                  "rules:\n"
                  "  - id: py-no-print\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: 'Avoid print.'\n"
                  "    pattern: print(...)\n"
              ),
          },
      )

      stub_eng_err = _write_executable(
          tmp_path / "bin" / "semgrep-pack-err",
          "#!/usr/bin/env python3\n"
          "import json, sys\n"
          "sev = 'WARNING' if any('strict-warn-pack' in a for a in sys.argv) else 'ERROR'\n"
          "print(json.dumps({\n"
          "  'results': [{\n"
          "    'check_id': 'py-no-print',\n"
          "    'path': 'src/app.py',\n"
          "    'start': {'line': 1},\n"
          "    'extra': {'severity': sev, 'message': 'Avoid print.'}\n"
          "  }],\n"
          "  'errors': [{'message': 'Engine crash during pack scan'}]\n"
          "}))\n"
          "sys.exit(2)\n",
      )

      # Strict pack with non-blocking WARNING finding + engine error MUST fail closed (GH-681 BLOCKER-1)
      strict_cfg = {"packs": {"enabled": ["strict-warn-pack"], "enforcement": "strict"}}
      _write_json(ws / ".workflow" / "config.json", strict_cfg)
      res_strict = run_semgrep_scan(
          [str(ws / "src" / "app.py")],
          repo_root=str(ws),
          rules_dir=str(empty_bundled),
          semgrep_path=stub_eng_err,
          home_dir=str(home),
          config=strict_cfg,
          include_default_tiers=False,
          use_host_pool=False,
      )
      self.assertEqual(res_strict.status, "ERROR")
      self.assertEqual(len(res_strict.advisory_findings), 1)
      self.assertTrue(
          any("Engine crash during pack scan" in err for err in res_strict.errors),
          res_strict.errors,
      )

      out_buf = io.StringIO()
      err_buf = io.StringIO()
      with mock.patch.dict(os.environ, {"HOME": str(home)}, clear=False):
        with mock.patch(
            "lib.guards.semgrep_guard.find_optional_tool",
            return_value=stub_eng_err,
        ):
          rc_strict = SemgrepCheckScript().execute(
              args=[
                  "--repo-root",
                  str(ws),
                  "--rules-dir",
                  str(empty_bundled),
                  "--strict",
                  str(ws / "src" / "app.py"),
              ],
              stdout=out_buf,
              stderr=err_buf,
          )
      self.assertEqual(rc_strict, 2)

      # Advisory pack engine crash stays isolated as non-blocking (GH-682 NBO-2)
      adv_cfg = {"packs": {"enabled": ["adv-pack"], "enforcement": "advisory"}}
      _write_json(ws / ".workflow" / "config.json", adv_cfg)
      res_adv = run_semgrep_scan(
          [str(ws / "src" / "app.py")],
          repo_root=str(ws),
          rules_dir=str(empty_bundled),
          semgrep_path=stub_eng_err,
          home_dir=str(home),
          config=adv_cfg,
          include_default_tiers=False,
          use_host_pool=False,
      )
      self.assertEqual(res_adv.status, "PASSED")
      self.assertEqual(len(res_adv.advisory_findings), 1)
      self.assertTrue(
          any("adv-pack" in err and "Engine crash during pack scan" in err for err in res_adv.errors),
          res_adv.errors,
      )

      adv_out = io.StringIO()
      adv_err = io.StringIO()
      with mock.patch.dict(os.environ, {"HOME": str(home)}, clear=False):
        with mock.patch(
            "lib.guards.semgrep_guard.find_optional_tool",
            return_value=stub_eng_err,
        ):
          rc_adv = SemgrepCheckScript().execute(
              args=[
                  "--repo-root",
                  str(ws),
                  "--rules-dir",
                  str(empty_bundled),
                  "--strict",
                  str(ws / "src" / "app.py"),
              ],
              stdout=adv_out,
              stderr=adv_err,
          )
      self.assertEqual(rc_adv, 0)
      self.assertIn("Engine crash during pack scan", adv_err.getvalue())

  def test_blocker2_universal_pack_mounts_matched_language_and_generic_rules(
      self,
  ) -> None:
    """BLOCKER-2: Universal packs mount language-specific rules for touched ticket files while skipping untouched languages."""
    from lib.packs.mounting import resolve_active_pack_semgrep_rules

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      home = tmp_path / "home"
      home.mkdir(parents=True)
      (ws / "src").mkdir(parents=True)
      (ws / "src" / "app.py").write_text("eval('1')\n", encoding="utf-8")

      _create_pack_with_rules(
          ws / ".workflow" / "packs" / "univ-sec",
          pack_id="univ-sec",
          languages=["universal"],
          rule_files={
              "python/no-eval.yaml": (
                  "rules:\n"
                  "  - id: univ-py-no-eval\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: 'Avoid eval.'\n"
                  "    pattern: eval(...)\n"
              ),
              "cpp/no-gets.yaml": (
                  "rules:\n"
                  "  - id: univ-cpp-no-gets\n"
                  "    languages: [cpp]\n"
                  "    severity: ERROR\n"
                  "    message: 'Avoid gets.'\n"
                  "    pattern: gets(...)\n"
              ),
              "common/no-todo.yaml": (
                  "rules:\n"
                  "  - id: univ-no-todo\n"
                  "    languages: [generic]\n"
                  "    severity: WARNING\n"
                  "    message: 'No TODO.'\n"
                  "    pattern-regex: 'TODO:'\n"
              ),
          },
      )
      cfg = {"packs": {"enabled": ["univ-sec"], "enforcement": "strict"}}
      mounted, skipped = resolve_active_pack_semgrep_rules(
          ticket_files=("src/app.py",),
          config=cfg,
          workspace_dir=str(ws),
          home_dir=str(home),
      )
      self.assertEqual(skipped, ())
      self.assertEqual(len(mounted), 1)
      mounted_names = {os.path.basename(p) for p in mounted[0].rule_paths}
      self.assertIn("no-eval.yaml", mounted_names)
      self.assertIn("no-todo.yaml", mounted_names)
      self.assertNotIn("no-gets.yaml", mounted_names)

  def test_blocker3_corrupt_pack_sqlite_db_raises_pack_validation_error(
      self,
  ) -> None:
    """BLOCKER-3: Corrupt pack scars_registry.db alongside scars/*.json raises PackValidationError, not sqlite3.DatabaseError."""
    from lib.packs import (
        PackValidationError,
        validate_configured_packs_for_target15,
        validate_pack_scars_parity,
    )

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      pack_dir = _create_pack_with_scars(
          ws / ".workflow" / "packs" / "corrupt-pack",
          pack_id="corrupt-pack",
          languages=["python"],
          scar_records=[
              _sample_scar_json("SCAR-PACK-ARCH-0501", languages=["python"]),
          ],
          compile_db=False,
      )
      (pack_dir / "scars_registry.db").write_bytes(b"not a valid sqlite database")
      _write_json(
          ws / ".workflow" / "config.json",
          {"packs": {"enabled": ["corrupt-pack"]}},
      )
      with self.assertRaises(PackValidationError):
        validate_pack_scars_parity(str(pack_dir), pack_id="corrupt-pack")
      with self.assertRaises(PackValidationError):
        validate_configured_packs_for_target15(workspace_dir=str(ws))

  def test_blocker4_set_scar_lifecycle_fails_closed_on_unmigrated_conn_with_superseded_in(
      self,
  ) -> None:
    """BLOCKER-4: Explicitly passing superseded_in on an unmigrated caller connection raises ValueError instead of silent data loss."""
    from lib.scars.indexing import set_scar_lifecycle_in_db

    conn = sqlite3.connect(":memory:")
    try:
      conn.execute(
          "CREATE TABLE scars (id TEXT NOT NULL PRIMARY KEY, lifecycle TEXT, enforced_by TEXT, vetted INTEGER)"
      )
      conn.execute(
          "INSERT INTO scars (id, lifecycle, enforced_by, vetted) VALUES ('SCAR-LOCAL-ARCH-0009', 'active', NULL, 1)"
      )
      conn.commit()
      with self.assertRaises(ValueError) as ctx:
        set_scar_lifecycle_in_db(
            ":memory:",
            "SCAR-LOCAL-ARCH-0009",
            "dormant",
            superseded_in="5.0",
            conn=conn,
        )
      self.assertIn("superseded_in", str(ctx.exception))
    finally:
      conn.close()

  def test_blocker5_and_nbo3_nbo5_single_tier_resolvers_and_mcp_error_handling(
      self,
  ) -> None:
    """BLOCKER-5/NBO-3/NBO-5: Single-tier DB resolvers ignore broken packs; MCP returns structured error."""
    from lib.scars.manager import UserScarDatabaseManager
    from lib.scars.paths import resolve_scars_db_path
    from mcp import server as mcp_server

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      ws = tmp_path / "workspace"
      home = tmp_path / "home"
      plugin_root = tmp_path / "plugin"
      ws.mkdir(parents=True)
      home.mkdir(parents=True)
      plugin_root.mkdir(parents=True)

      # Configure a nonexistent pack ID in workspace
      _write_json(
          ws / ".workflow" / "config.json",
          {"packs": {"enabled": ["nonexistent-broken-pack"]}},
      )

      # BLOCKER-5: resolve_scars_db_path() must not crash on broken workspace packs
      resolved = resolve_scars_db_path(
          workspace_dir=str(ws),
          home_dir=str(home),
          package_root=str(plugin_root),
      )
      self.assertTrue(resolved.endswith("scars_registry.db"))

      # NBO-5: UserScarDatabaseManager must not crash on broken workspace packs
      mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=str(ws),
          home_dir=str(home),
          plugin_root=str(plugin_root),
      )
      self.assertEqual(
          os.path.realpath(mgr.target_db),
          os.path.realpath(
              os.path.join(str(ws), ".workflow", "scars", "scars_registry.db")
          ),
      )

      # NBO-3: MCP workflow_query_scars returns structured error result on broken packs
      resp = mcp_server.handle_tools_call(
          99,
          "workflow_query_scars",
          {
              "workspaceDir": str(ws),
              "language": "python",
              "query": "cache",
          },
      )
      self.assertIn("result", resp)
      self.assertTrue(resp["result"].get("isError"))
      self.assertIn(
          "nonexistent-broken-pack",
          resp["result"]["content"][0]["text"],
      )


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit tests for Application and MCP Scar Packs, first-class applications schema, core MCP scars, and Blender pack (GH-620)."""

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
  """Writes pretty JSON with UTF-8 encoding, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _sample_app_scar(
    scar_id: str = "SCAR-PACK-BLENDER-9901",
    *,
    category: str = "API",
    languages: list[str] | None = None,
    frameworks: list[str] | None = None,
    applications: list[str] | None = None,
    title: str = "Direct bpy Data Mesh Edit",
    applies_versions: str | None = None,
) -> dict:
  """Builds a valid canonical scar JSON record with optional applications metadata."""
  rec: dict = {
      "id": scar_id,
      "original_id": None,
      "title": title,
      "category": category,
      "languages": list(languages) if languages is not None else ["python"],
      "frameworks": list(frameworks) if frameworks is not None else ["bpy"],
      "diagnostic_codes": [],
      "mf_targets": [15, 20, 30, 40],
      "workflow_phases": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
          "Target 40: review",
      ],
      "ss_targets": [
          "Target 20: plan",
          "Target 30: tdd",
          "Target 40: review",
      ],
      "applies_when": "Modifying scene geometry in headless Blender scripts",
      "wound": "Calling UI operators inside loops caused slow dependency updates.",
      "trap": "Scripts call bpy.ops in batch loops instead of bpy.data.",
      "circuit_breaker": "",
      "reflex": "Edit datablocks directly through bpy.data and bmesh APIs.",
      "socratic_probe": "Can bpy.data or bmesh perform this edit without bpy.ops?",
      "keywords": [
          "blender direct mesh edit",
          "headless bpy data collection",
      ],
      "license": "MIT",
      "reference_source": "Hermetic Test Fixture",
      "reference_url": None,
      "lifecycle": "active",
      "enforced_by": None,
      "active": 1,
      "vetted": 1,
  }
  if applications is not None:
    rec["applications"] = list(applications)
  if applies_versions is not None:
    rec["applies_versions"] = applies_versions
  return rec


class TestScarApplicationsSchemaAndQuery(unittest.TestCase):
  """Verifies first-class applications column migration, FTS5 indexing, builder parity, and MCP filtering (GH-620)."""

  def test_normalize_and_validate_applications_field(self) -> None:
    """Applications validators normalize lowercase slugs and reject invalid inputs fail-closed."""
    from lib.scars.db import (
        normalize_applications_list,
        validate_applications_field,
    )

    self.assertEqual(normalize_applications_list(None), [])
    self.assertEqual(normalize_applications_list([]), [])
    self.assertEqual(
        normalize_applications_list(["Blender", " blender ", "godot-4"]),
        ["blender", "godot-4"],
    )
    self.assertEqual(
        validate_applications_field(["blender", "kicad"], scar_id="SCAR-TEST-0001"),
        [],
    )
    self.assertEqual(validate_applications_field(None), [])

    bad_type = validate_applications_field("blender", scar_id="SCAR-TEST-0001")
    self.assertEqual(len(bad_type), 1)
    self.assertIn("applications", bad_type[0])

    bad_slugs = validate_applications_field(
        ["", "bad slug", "bad\napp", "-leading"],
        scar_id="SCAR-TEST-0001",
    )
    self.assertEqual(len(bad_slugs), 4)

  def test_legacy_db_migrates_applications_and_filters_by_application(self) -> None:
    """Legacy SQLite DB migrates applications in place and query_scars filters strictly by application."""
    from lib.scars.indexing import upsert_scar
    from lib.scars.query import ScarQueryFilter, format_mcp_scar, query_scars
    from lib.scars.schema import init_scars_db_schema

    with tempfile.TemporaryDirectory() as tmp:
      db_path = os.path.join(tmp, "legacy_apps.db")
      conn = sqlite3.connect(db_path)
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
              frameworks TEXT,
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
              reflex, socratic_probe, source, keywords, languages, frameworks,
              active, vetted, lifecycle
          ) VALUES (
              'SCAR-LOCAL-API-0001', 'Legacy Python Scar', 'API', 'api', 'local',
              '["Target 30: tdd"]', 'General Python scripting', 'local',
              'Legacy wound.', 'Legacy trap.', '', 'Legacy reflex.',
              'Does legacy Python code pass?', 'local', '["legacy widget"]', '["python"]',
              '[]', 1, 1, 'active'
          )
          """
      )
      conn.commit()

      # Unmigrated DB read works safely and returns empty applications
      pre_rows = query_scars(db_path, query="legacy widget", language="python")
      self.assertEqual(len(pre_rows), 1)
      self.assertEqual(pre_rows[0]["applications"], [])
      self.assertEqual(query_scars(db_path, application="blender"), [])

      # Migrate in place
      has_fts5 = init_scars_db_schema(conn)
      self.assertTrue(has_fts5)
      cur = conn.cursor()
      cur.execute("PRAGMA table_info(scars)")
      cols = {r[1] for r in cur.fetchall()}
      self.assertIn("applications", cols)
      cur.execute("PRAGMA table_info(scars_fts)")
      fts_cols = {r[1] for r in cur.fetchall()}
      self.assertIn("applications", fts_cols)
      conn.close()

      # Upsert Blender and Godot application-scoped scars
      blender_receipt = upsert_scar(
          db_path,
          _sample_app_scar(
              "SCAR-PACK-BLENDER-9901",
              title="Blender Viewport Normals Check",
              applications=["blender"],
          ),
      )
      self.assertEqual(blender_receipt["applications"], ["blender"])

      upsert_scar(
          db_path,
          _sample_app_scar(
              "SCAR-PACK-GODOT-9901",
              title="Godot Viewport Scene Check",
              languages=["gdscript"],
              frameworks=["godot"],
              applications=["godot"],
          ),
      )

      blender_rows = query_scars(db_path, application="blender")
      self.assertEqual([r["id"] for r in blender_rows], ["SCAR-PACK-BLENDER-9901"])
      self.assertEqual(blender_rows[0]["applications"], ["blender"])

      filter_rows = query_scars(
          db_path,
          query_filter=ScarQueryFilter(query="viewport", application="godot"),
      )
      self.assertEqual([r["id"] for r in filter_rows], ["SCAR-PACK-GODOT-9901"])

      slim_blender = format_mcp_scar(blender_rows[0], include_metadata=False)
      self.assertEqual(slim_blender["applications"], ["blender"])
      meta_blender = format_mcp_scar(blender_rows[0], include_metadata=True)
      self.assertEqual(meta_blender["applications"], ["blender"])

      legacy_rows = query_scars(db_path, query="legacy widget", language="python")
      self.assertEqual([r["id"] for r in legacy_rows], ["SCAR-LOCAL-API-0001"])
      slim_legacy = format_mcp_scar(legacy_rows[0], include_metadata=False)
      self.assertNotIn("applications", slim_legacy)
      meta_legacy = format_mcp_scar(legacy_rows[0], include_metadata=True)
      self.assertEqual(meta_legacy["applications"], [])

  def test_builder_round_trip_and_parity_detects_applications_drift(self) -> None:
    """build_scars_db and check_scars_db_parity compile and verify applications 1-to-1."""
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
      rec = _sample_app_scar(
          "SCAR-PACK-BLENDER-0001",
          applications=["blender"],
          applies_versions=">=4.1",
      )
      _write_json(scars_dir / "SCAR-PACK-BLENDER-0001.json", rec)

      self.assertEqual(validate_scar_json_record(rec, pack_mode=True), [])

      bad = dict(rec, applications=["Invalid App!"])
      bad_errs = validate_scar_json_record(bad, pack_mode=True)
      self.assertTrue(any("applications" in e for e in bad_errs), bad_errs)

      res = build_scars_db(str(db_path), str(scars_dir), pack_mode=True)
      self.assertEqual(res.upserted_count, 1)

      parity_ok = check_scars_db_parity(str(db_path), str(scars_dir), pack_mode=True)
      self.assertTrue(parity_ok.in_sync, parity_ok.to_dict())

      # Empty applications omitted from canonical JSON; non-empty applications emitted
      plain = _sample_app_scar("SCAR-LANG-PYTHON-API-9902", applications=None)
      self.assertEqual(
          tuple(format_canonical_scar_json(plain).keys()),
          CANONICAL_SCAR_JSON_FIELDS,
      )
      self.assertEqual(format_canonical_scar_json(rec)["applications"], ["blender"])

      # Mutating applications in SQLite triggers parity mismatch
      conn = sqlite3.connect(str(db_path))
      conn.execute(
          "UPDATE scars SET applications = '[\"kicad\"]' WHERE id = 'SCAR-PACK-BLENDER-0001'"
      )
      conn.commit()
      conn.close()

      parity_drift = check_scars_db_parity(str(db_path), str(scars_dir), pack_mode=True)
      self.assertFalse(parity_drift.in_sync)
      self.assertEqual(
          parity_drift.mismatched,
          (("SCAR-PACK-BLENDER-0001", ("applications",)),),
      )


class TestPackManifestApplicationsAndStandaloneMcpMounting(unittest.TestCase):
  """Verifies pack.json applications schema, standalone MCP mounting, and init --applications (GH-620)."""

  def test_pack_manifest_applications_and_empty_languages_policy(self) -> None:
    """application_mcp allows empty languages with non-empty applications; compliance still requires languages."""
    from lib.packs.manifest import PackValidationError, validate_pack_manifest_dict

    app_with_lang = validate_pack_manifest_dict({
        "id": "blender-mcp",
        "name": "Blender MCP Pack",
        "kind": "application_mcp",
        "version": "1.0.0",
        "languages": ["python"],
        "applications": ["Blender", "blender"],
        "license": "MIT",
    })
    self.assertEqual(app_with_lang.applications, ("blender",))
    self.assertEqual(app_with_lang.languages, ("python",))
    self.assertEqual(app_with_lang.to_dict()["applications"], ["blender"])

    app_gui_only = validate_pack_manifest_dict({
        "id": "audacity-mcp",
        "name": "Audacity MCP Pack",
        "kind": "application_mcp",
        "version": "1.0.0",
        "languages": [],
        "applications": ["audacity"],
        "license": "MIT",
    })
    self.assertEqual(app_gui_only.languages, ())
    self.assertEqual(app_gui_only.applications, ("audacity",))

    with self.assertRaises(PackValidationError):
      validate_pack_manifest_dict({
          "id": "bad-compliance",
          "name": "Bad Compliance",
          "kind": "compliance",
          "version": "1.0.0",
          "languages": [],
          "applications": ["blender"],
          "license": "MIT",
      })

    with self.assertRaises(PackValidationError):
      validate_pack_manifest_dict({
          "id": "bad-app-slug",
          "name": "Bad App Slug",
          "kind": "application_mcp",
          "version": "1.0.0",
          "languages": ["python"],
          "applications": ["Invalid App!"],
          "license": "MIT",
      })

  def test_standalone_workflow_query_scars_mounts_application_mcp_packs_with_polyglot_isolation(
      self,
  ) -> None:
    """Standalone MCP queries mount enabled application_mcp packs without polluting unrelated coding tickets."""
    from lib.packs.mounting import resolve_active_pack_scar_databases
    from lib.scars.builder import build_scars_db
    from mcp import server as mcp_server

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "workspace"
      packs_root = ws / ".workflow" / "packs"

      blender_dir = packs_root / "blender-mcp"
      _write_json(
          blender_dir / "pack.json",
          {
              "id": "blender-mcp",
              "name": "Blender MCP Pack",
              "kind": "application_mcp",
              "version": "1.0.0",
              "languages": ["python"],
              "applications": ["blender"],
              "license": "MIT",
          },
      )
      _write_json(
          blender_dir / "scars" / "SCAR-PACK-BLENDER-9901.json",
          _sample_app_scar(
              "SCAR-PACK-BLENDER-9901",
              title="Blender Viewport Normals Check",
              applications=["blender"],
          ),
      )
      build_scars_db(
          str(blender_dir / "scars_registry.db"),
          str(blender_dir / "scars"),
          pack_mode=True,
      )

      cpp_dir = packs_root / "cpp-compliance"
      _write_json(
          cpp_dir / "pack.json",
          {
              "id": "cpp-compliance",
              "name": "C++ Compliance Pack",
              "kind": "compliance",
              "version": "1.0.0",
              "languages": ["cpp"],
              "license": "MIT",
          },
      )
      _write_json(
          cpp_dir / "scars" / "SCAR-PACK-CPP-9901.json",
          _sample_app_scar(
              "SCAR-PACK-CPP-9901",
              title="C++ Viewport Buffer Rule",
              languages=["cpp"],
              frameworks=[],
              applications=None,
          ),
      )
      build_scars_db(
          str(cpp_dir / "scars_registry.db"),
          str(cpp_dir / "scars"),
          pack_mode=True,
      )

      cfg = {"packs": {"enabled": ["blender-mcp", "cpp-compliance"]}}
      _write_json(ws / ".workflow" / "config.json", cfg)

      from unittest import mock

      with mock.patch.dict(os.environ, {"HOME": str(tmp)}, clear=False):
        # 1. Explicit application="blender" mounts blender-mcp with zero Git repo or language filter
        resp_app = mcp_server.handle_tools_call(
            91,
            "workflow_query_scars",
            {
                "workspaceDir": str(ws),
                "application": "blender",
                "query": "viewport normals",
                "includeMetadata": True,
                "refreshLoaded": True,
            },
        )
        payload_app = json.loads(resp_app["result"]["content"][0]["text"])
        self.assertEqual(payload_app["status"], "OK")
        self.assertIn("SCAR-PACK-BLENDER-9901", [s["id"] for s in payload_app["scars"]])
        self.assertNotIn("SCAR-PACK-CPP-9901", [s["id"] for s in payload_app["scars"]])
        searched_app = [os.path.realpath(p) for p in payload_app["searchedDatabases"]]
        self.assertEqual(
            searched_app[0],
            str((blender_dir / "scars_registry.db").resolve()),
        )
        self.assertNotIn(str((cpp_dir / "scars_registry.db").resolve()), searched_app)

        # 2. Standalone query without language or application mounts application_mcp pack only
        resp_standalone = mcp_server.handle_tools_call(
            92,
            "workflow_query_scars",
            {
                "workspaceDir": str(ws),
                "query": "blender direct mesh",
                "includeMetadata": True,
                "refreshLoaded": True,
            },
        )
        payload_standalone = json.loads(resp_standalone["result"]["content"][0]["text"])
        self.assertEqual(payload_standalone["status"], "OK")
        self.assertIn(
            "SCAR-PACK-BLENDER-9901",
            [s["id"] for s in payload_standalone["scars"]],
        )
        searched_standalone = [
            os.path.realpath(p) for p in payload_standalone["searchedDatabases"]
        ]
        self.assertIn(
            str((blender_dir / "scars_registry.db").resolve()),
            searched_standalone,
        )
        self.assertNotIn(
            str((cpp_dir / "scars_registry.db").resolve()),
            searched_standalone,
        )

      # 3. Unrelated Rust ticket diff skips blender-mcp cleanly
      rust_dbs = resolve_active_pack_scar_databases(
          ticket_files=("src/main.rs",),
          config=cfg,
          workspace_dir=str(ws),
      )
      self.assertEqual(rust_dbs, ())

  def test_scar_pack_init_application_mcp_and_list_applications(self) -> None:
    """scar_pack.py init --kind application_mcp --applications scaffolds a valid pack."""
    import io
    from lib.packs.cli import ScarPackScript

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "ws"
      pack_dir = ws / ".workflow" / "packs" / "demo-app-mcp"

      out = io.StringIO()
      err = io.StringIO()
      rc = ScarPackScript().execute(
          [
              "init",
              str(pack_dir),
              "--kind",
              "application_mcp",
              "--applications",
              "demo-app",
              "--languages",
              "python",
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      init_payload = json.loads(out.getvalue())
      self.assertEqual(init_payload["applications"], ["demo-app"])

      manifest_data = json.loads((pack_dir / "pack.json").read_text(encoding="utf-8"))
      self.assertEqual(manifest_data["applications"], ["demo-app"])
      self.assertEqual(manifest_data["kind"], "application_mcp")

      # Build and validate scaffolded pack
      self.assertEqual(
          ScarPackScript().execute(
              ["build", str(pack_dir)], stdout=io.StringIO(), stderr=io.StringIO()
          ),
          0,
      )
      self.assertEqual(
          ScarPackScript().execute(
              ["validate", str(pack_dir), "--skip-semgrep"],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          0,
      )

      out_list = io.StringIO()
      rc_list = ScarPackScript().execute(
          ["list", "--workspace", str(ws), "--home", str(root / "home"), "--plugin-root", str(root / "plugin"), "--json"],
          stdout=out_list,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_list, 0)
      listed = json.loads(out_list.getvalue())["packs"]
      self.assertEqual(len(listed), 1)
      self.assertEqual(listed[0]["applications"], ["demo-app"])


class TestCoreCrossAppMcpScars(unittest.TestCase):
  """Verifies core MIT cross-app MCP scars SCAR-TOOL-0026..0030 in JSON and bundled SQLite (GH-620)."""

  CORE_MCP_IDS = (
      "SCAR-TOOL-0026",
      "SCAR-TOOL-0027",
      "SCAR-TOOL-0028",
      "SCAR-TOOL-0029",
      "SCAR-TOOL-0030",
  )

  def test_core_mcp_scar_json_files_and_bundled_sqlite_queries(self) -> None:
    """All five core cross-app MCP scars validate as clean-room MIT and resolve from bundled SQLite."""
    from lib.scars.builder import validate_scar_json_record
    from lib.scars.query import query_scars

    scars_root = Path(_REPO_ROOT) / "skills" / "makeflow" / "data" / "scars"
    bundled_db = Path(_REPO_ROOT) / "skills" / "makeflow" / "data" / "scars_registry.db"

    for scar_id in self.CORE_MCP_IDS:
      scar_file = scars_root / "universal" / f"{scar_id}.json"
      self.assertTrue(scar_file.is_file(), f"Missing core MCP scar JSON: {scar_file}")
      rec = json.loads(scar_file.read_text(encoding="utf-8"))
      self.assertEqual(rec["id"], scar_id)
      self.assertEqual(rec["license"], "MIT")
      self.assertEqual(rec["category"], "TOOL")
      self.assertEqual(rec["languages"], ["universal"])
      self.assertIn("mcp", rec["frameworks"])
      errs = validate_scar_json_record(
          rec, file_path=str(scar_file), scars_dir=str(scars_root)
      )
      self.assertEqual(errs, [], f"{scar_id} validation errors: {errs}")

    found = query_scars(str(bundled_db), framework="mcp", query="mcp")
    found_ids = {row["id"] for row in found}
    for scar_id in self.CORE_MCP_IDS:
      self.assertIn(scar_id, found_ids)


class TestBlenderReferencePackAndApplicationMcpTemplate(unittest.TestCase):
  """Verifies packs/blender-mcp/ and examples/packs/application-mcp-template/ (GH-620)."""

  BLENDER_DIR = Path(_REPO_ROOT) / "packs" / "blender-mcp"
  TEMPLATE_DIR = Path(_REPO_ROOT) / "examples" / "packs" / "application-mcp-template"

  def test_blender_reference_pack_validates_parity_versions_semgrep_and_freshness(
      self,
  ) -> None:
    """packs/blender-mcp/ passes manifest, 14-scar parity, Semgrep fixtures, and hermetic freshness checks."""
    import io
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.optional_tools import find_optional_tool
    from lib.packs.cli import ScarPackScript
    from lib.packs.freshness import (
        HttpResponse,
        ProbeExecutionResult,
        check_pack_freshness,
    )
    from lib.packs.manifest import load_pack_manifest
    from lib.packs.mounting import validate_pack_scars_parity
    from lib.scars.query import query_scars

    self.assertTrue(self.BLENDER_DIR.is_dir(), f"Missing {self.BLENDER_DIR}")
    manifest = load_pack_manifest(self.BLENDER_DIR)
    self.assertEqual(manifest.id, "blender-mcp")
    self.assertEqual(manifest.kind, "application_mcp")
    self.assertEqual(manifest.license, "MIT")
    self.assertEqual(manifest.languages, ("python",))
    self.assertEqual(manifest.applications, ("blender",))
    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None
    self.assertGreaterEqual(len(manifest.watchlist.upstream_repos), 1)
    self.assertGreaterEqual(len(manifest.watchlist.upstream_docs), 1)
    self.assertIn("blender", dict(manifest.watchlist.tested_versions))
    self.assertTrue(
        any(p.binary == "blender" for p in manifest.watchlist.smoke_probes)
    )
    self.assertTrue((self.BLENDER_DIR / "critic_rubric.md").is_file())
    self.assertTrue((self.BLENDER_DIR / "scars_registry.db").is_file())

    parity = validate_pack_scars_parity(self.BLENDER_DIR, pack_id=manifest.id)
    self.assertIsNotNone(parity)
    self.assertTrue(parity.in_sync, parity.to_dict())
    self.assertEqual(parity.json_count, 14)

    out_val = io.StringIO()
    err_val = io.StringIO()
    rc_val = ScarPackScript().execute(
        ["validate", str(self.BLENDER_DIR), "--workspace", _REPO_ROOT, "--json"],
        stdout=out_val,
        stderr=err_val,
    )
    self.assertEqual(rc_val, 0, f"stdout={out_val.getvalue()}\nstderr={err_val.getvalue()}")
    val_payload = json.loads(out_val.getvalue())
    self.assertTrue(val_payload["ok"])
    self.assertEqual(val_payload["errors"], [])

    # Query version-pinned scars directly via application="blender"
    all_blender = query_scars(
        str(self.BLENDER_DIR / "scars_registry.db"),
        application="blender",
    )
    self.assertEqual(len(all_blender), 14)
    by_id = {row["id"]: row for row in all_blender}
    self.assertEqual(by_id["SCAR-PACK-BLENDER-0006"]["applies_versions"], ">=4.1")
    self.assertEqual(by_id["SCAR-PACK-BLENDER-0007"]["applies_versions"], ">=4.0")
    self.assertEqual(by_id["SCAR-PACK-BLENDER-0008"]["applies_versions"], ">=4.2")

    # Verify offline Semgrep rules on positive vs negative Blender fixtures when semgrep is installed
    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if semgrep_bin:
      pos_fixture = self.BLENDER_DIR / "rules" / "fixtures" / "positive_blender_traps.py"
      neg_fixture = self.BLENDER_DIR / "rules" / "fixtures" / "negative_blender_clean.py"
      self.assertTrue(pos_fixture.is_file())
      self.assertTrue(neg_fixture.is_file())

      pos_scan = run_semgrep_scan(
          targets=[str(pos_fixture)],
          repo_root=_REPO_ROOT,
          rules_dir=str(self.BLENDER_DIR / "rules"),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(pos_scan.status, "VIOLATIONS", pos_scan.errors)
      fired_rules = {f.rule_id for f in pos_scan.findings}
      self.assertTrue(
          any("blender-no-removed-use-auto-smooth" in rid for rid in fired_rules),
          fired_rules,
      )
      self.assertTrue(
          any("blender-no-bpy-ops-in-loop" in rid for rid in fired_rules),
          fired_rules,
      )

      neg_scan = run_semgrep_scan(
          targets=[str(neg_fixture)],
          repo_root=_REPO_ROOT,
          rules_dir=str(self.BLENDER_DIR / "rules"),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(neg_scan.status, "PASSED", neg_scan.errors)
      self.assertEqual(len(neg_scan.findings), 0)

    # Hermetic watchlist freshness check with mocked HTTP and missing blender binary
    expected_tag = manifest.watchlist.upstream_repos[0].last_reviewed_tag or "v5.0.0"

    def _fake_http(method: str, url: str, _headers: object, _timeout: float) -> HttpResponse:
      if "api.github.com" in url:
        return HttpResponse(
            status_code=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"tag_name": expected_tag}).encode("utf-8"),
            final_url=url,
        )
      return HttpResponse(
          status_code=200,
          headers={"ETag": '"blender-doc-v1"'},
          body=b"<html>Blender docs</html>",
          final_url=url,
      )

    def _missing_blender(_probe: object, _timeout: float) -> ProbeExecutionResult:
      return ProbeExecutionResult(
          exit_code=None, stdout="", stderr="", missing_binary=True
      )

    fresh_report = check_pack_freshness(
        self.BLENDER_DIR,
        today_iso=manifest.watchlist.last_verified_at,
        http_client=_fake_http,
        probe_runner=_missing_blender,
    )
    self.assertTrue(fresh_report.has_watchlist)
    self.assertEqual(fresh_report.repos[0].status, "UP_TO_DATE")
    self.assertEqual(fresh_report.probes[0].status, "SKIPPED_MISSING_BINARY")

  def test_application_mcp_template_validates_and_contains_zero_copyleft_prose(
      self,
  ) -> None:
    """examples/packs/application-mcp-template/ validates cleanly and both packs contain zero copyleft text."""
    import io
    from lib.packs.cli import ScarPackScript
    from lib.packs.manifest import load_pack_manifest
    from lib.packs.mounting import validate_pack_scars_parity

    self.assertTrue(self.TEMPLATE_DIR.is_dir(), f"Missing {self.TEMPLATE_DIR}")
    manifest = load_pack_manifest(self.TEMPLATE_DIR)
    self.assertEqual(manifest.id, "application-mcp-template")
    self.assertEqual(manifest.kind, "application_mcp")
    self.assertEqual(manifest.license, "MIT")
    self.assertEqual(manifest.applications, ("example-app",))
    self.assertIsNotNone(manifest.watchlist)

    parity = validate_pack_scars_parity(self.TEMPLATE_DIR, pack_id=manifest.id)
    self.assertIsNotNone(parity)
    self.assertTrue(parity.in_sync, parity.to_dict())

    out_val = io.StringIO()
    err_val = io.StringIO()
    rc_val = ScarPackScript().execute(
        ["validate", str(self.TEMPLATE_DIR), "--workspace", _REPO_ROOT, "--json"],
        stdout=out_val,
        stderr=err_val,
    )
    self.assertEqual(rc_val, 0, f"stdout={out_val.getvalue()}\nstderr={err_val.getvalue()}")
    self.assertTrue(json.loads(out_val.getvalue())["ok"])

    forbidden_markers = (
        "cc-by-sa",
        "info_gotcha.rst",
        "all rights reserved",
        "gnu general public license",
    )
    for pack_root in (self.BLENDER_DIR, self.TEMPLATE_DIR):
      for fpath in sorted(pack_root.rglob("*")):
        if not fpath.is_file() or fpath.suffix == ".db":
          continue
        content = fpath.read_text(encoding="utf-8").lower()
        for marker in forbidden_markers:
          self.assertNotIn(marker, content, f"Forbidden marker '{marker}' in {fpath}")

  def test_packs_directory_is_staged_in_antigravity_and_opencode_runtime_allowlists(
      self,
  ) -> None:
    """Bundled opt-in packs/ directory is listed in OpenCode RUNTIME_ALLOWLIST and discoverable."""
    from lib.opencode_installer import RUNTIME_ALLOWLIST as OPENCODE_ALLOWLIST
    from lib.packs.discovery import discover_installed_packs

    self.assertIn("packs", OPENCODE_ALLOWLIST)
    bundled = discover_installed_packs(plugin_root=_REPO_ROOT)
    by_id = {dp.manifest.id: dp for dp in bundled}
    self.assertIn("blender-mcp", by_id)
    self.assertEqual(by_id["blender-mcp"].source, "bundled")

  def test_round1_blocker1_and_nbo1_nbo4_regressions(self) -> None:
    """BLOCKER-1, NBO-1, NBO-4: PackGateSpec/PackManifest to_dict, empty-lang init, blank target_applications, MCP error."""
    import io
    from lib.packs.cli import ScarPackScript
    from lib.packs.manifest import PackGateSpec, load_pack_manifest
    from lib.packs.mounting import resolve_active_pack_scar_databases
    from mcp import server as mcp_server

    # BLOCKER-1: PackGateSpec.to_dict() and PackManifest.to_dict() succeed on packs with custom gates
    gate = PackGateSpec(
        id="sample-gate",
        command=("python3", "{script}"),
        script="gates/check.py",
        languages=("c",),
        description="Sample gate",
    )
    gate_dict = gate.to_dict()
    self.assertEqual(gate_dict["id"], "sample-gate")
    self.assertNotIn("applications", gate_dict)

    c_template = Path(_REPO_ROOT) / "examples" / "packs" / "strict-embedded-c-template"
    c_manifest = load_pack_manifest(c_template)
    c_dict = c_manifest.to_dict()
    self.assertEqual(c_dict["id"], "strict-embedded-c-template")
    self.assertEqual(len(c_dict["gates"]), 1)

    # NBO-1: scar_pack.py init --kind application_mcp --applications audacity --languages ""
    with tempfile.TemporaryDirectory() as tmp:
      pack_dir = Path(tmp) / "audacity-mcp"
      out = io.StringIO()
      err = io.StringIO()
      rc = ScarPackScript().execute(
          [
              "init",
              str(pack_dir),
              "--kind",
              "application_mcp",
              "--applications",
              "audacity",
              "--languages",
              "",
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      loaded = load_pack_manifest(pack_dir)
      self.assertEqual(loaded.languages, ())
      self.assertEqual(loaded.applications, ("audacity",))
      self.assertEqual(loaded.to_dict()["applications"], ["audacity"])
      self.assertFalse((pack_dir / "rules").exists())
      self.assertEqual(
          ScarPackScript().execute(["build", str(pack_dir)], stdout=io.StringIO(), stderr=io.StringIO()),
          0,
      )
      self.assertEqual(
          ScarPackScript().execute(
              ["validate", str(pack_dir), "--skip-semgrep"],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          0,
      )

      # NBO-4: whitespace-only target_applications falls back to standalone application_mcp mounting
      ws = Path(tmp) / "ws"
      _write_json(
          ws / ".workflow" / "config.json",
          {"packs": {"paths": [str(pack_dir)]}},
      )
      dbs = resolve_active_pack_scar_databases(
          target_applications=("  ", ""),
          workspace_dir=str(ws),
          home_dir=str(tmp),
          env={},
      )
      self.assertEqual(
          [os.path.realpath(p) for p in dbs],
          [str((pack_dir / "scars_registry.db").resolve())],
      )

    # NBO-4: MCP missing-filter diagnostic mentions application
    resp = mcp_server.handle_tools_call(99, "workflow_query_scars", {})
    err_text = resp["error"]["message"] if "error" in resp else resp["result"]["content"][0]["text"]
    self.assertIn("application", err_text)


class TestApplicationMcpDocsAndSynergy(unittest.TestCase):
  """Verifies GH-620 docs updates, standalone query guide, and #383 visual synergy."""

  def test_docs_cover_application_mcp_packs_standalone_queries_and_visual_synergy(
      self,
  ) -> None:
    """docs/scar-packs.md, scar-maintenance.md, usage.md, and ref 09 document GH-620 features cleanly."""
    scar_packs = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    for token in (
        "application_mcp",
        "applications",
        "packs/blender-mcp",
        "application-mcp-template",
        "workflow_query_scars",
        "SCAR-TOOL-0026",
        "35_visual_proof.json",
        "read_file",
        "#621",
        "#631",
    ):
      self.assertIn(token, scar_packs, f"docs/scar-packs.md missing '{token}'")
    self.assertNotIn("\u2014", scar_packs)
    for contraction in ("don't", "can't", "won't", "it's", "doesn't", "isn't"):
      self.assertNotIn(contraction, scar_packs.lower())

    scar_maint = (Path(_REPO_ROOT) / "docs" / "scar-maintenance.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("`applications`", scar_maint)

    usage = (Path(_REPO_ROOT) / "docs" / "usage.md").read_text(encoding="utf-8")
    self.assertIn("workflow_query_scars", usage)
    self.assertIn("scar-packs.md", usage)

    ref09 = (
        Path(_REPO_ROOT)
        / "skills"
        / "makeflow"
        / "references"
        / "09_synthetic_scars_catalog.md"
    ).read_text(encoding="utf-8")
    self.assertIn("`application`", ref09)


if __name__ == "__main__":
  unittest.main()

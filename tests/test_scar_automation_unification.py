"""Hermetic unit tests for GH-886 unified scar automation graduation and standalone MCP telemetry."""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from lib.packs.cli import ScarPackScript
from lib.packs.management import (
    build_pack_scars,
    init_pack_skeleton,
    validate_pack_directory,
)
from lib.packs.manifest import PackValidationError
from lib.scars.automation import (
    SessionAutomationEvaluator,
    classify_enforcement_mechanisms,
)
from lib.scars.builder import build_scars_db, check_scars_db_parity
from lib.scars.indexing import init_scars_db_schema, upsert_scar
from lib.scars.maintenance import MaintainScarsScript
from lib.scars.miner import ScarMinerScript
from lib.scars.rule_authoring import (
    build_semgrep_storage_scope_prompt,
    resolve_semgrep_rule_target,
)
from lib.scars.telemetry import ScarTelemetryStore


def _make_sample_scar_row(
    scar_id: str,
    *,
    title: str = "Sample Scar",
    category: str = "SEC",
    languages=None,
    frameworks=None,
    applications=None,
    source: str = "makeflow",
    lifecycle: str = "active",
    enforced_by=None,
    active: int = 1,
):
  """Builds a minimal valid scar dict for hermetic SQLite fixtures."""
  return {
      "id": scar_id,
      "original_id": None,
      "title": title,
      "category": category,
      "languages": list(languages or ["python"]),
      "frameworks": list(frameworks or []),
      "applications": list(applications or []),
      "diagnostic_codes": [],
      "mf_targets": [15, 20, 30, 40],
      "workflow_phases": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
          "Target 40: review",
      ],
      "ss_targets": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
          "Target 40: review",
      ],
      "applies_when": "Testing scar automation workflows",
      "wound": "Repeated failures happened without deterministic enforcement.",
      "trap": "Operators relied on prose only across repeated sessions.",
      "circuit_breaker": "Stop before repeating the same manual fix.",
      "reflex": "Add a deterministic check when D is less than N times C.",
      "socratic_probe": "Does a deterministic check prevent this failure?",
      "keywords": ["automation", "deterministic check"],
      "license": "MIT",
      "reference_source": "Unit Test Fixture",
      "reference_url": None,
      "source": source,
      "lifecycle": lifecycle,
      "enforced_by": enforced_by,
      "active": active,
      "vetted": 1,
  }


class TestLayerAwareEnforcementClassification(unittest.TestCase):
  """GH-886 Slice 1: Layer-aware enforcement hints for SCAR-FW-* and SCAR-PACK-*."""

  def test_framework_scar_recommends_bundled_framework_semgrep_path(self):
    """SCAR-FW-* bundled scars recommend skills/makeflow/data/rules/frameworks/<fw>/<SCAR-ID>.yaml."""
    options = classify_enforcement_mechanisms(
        scar_id="SCAR-FW-REACT-ASYNC-0003",
        category="ASYNC",
        languages=("typescript", "javascript"),
        frameworks=("react",),
        title="Missing AbortController Cleanup in useEffect",
        source_tier="bundled",
    )
    by_mech = {opt.mechanism: opt for opt in options}
    self.assertIn("semgrep", by_mech)
    self.assertEqual(
        by_mech["semgrep"].target_hint,
        "skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
    )

  def test_framework_scar_infers_framework_from_id_when_frameworks_omitted(self):
    """SCAR-FW-* derives <fw> from its canonical ID even without explicit frameworks kwarg."""
    options = classify_enforcement_mechanisms(
        scar_id="SCAR-FW-NEXTJS-SEC-0006",
        category="SEC",
        languages=("typescript",),
        source_tier="bundled",
    )
    by_mech = {opt.mechanism: opt for opt in options}
    self.assertEqual(
        by_mech["semgrep"].target_hint,
        "skills/makeflow/data/rules/frameworks/nextjs/SCAR-FW-NEXTJS-SEC-0006.yaml",
    )

  def test_framework_scar_non_bundled_uses_workflow_framework_prefix(self):
    """Non-bundled SCAR-FW-* overrides recommend .workflow/rules/frameworks/<fw>/<SCAR-ID>.yaml."""
    options = classify_enforcement_mechanisms(
        scar_id="SCAR-FW-NODEJS-SEC-0001",
        category="SEC",
        languages=("javascript",),
        source_tier="project",
    )
    by_mech = {opt.mechanism: opt for opt in options}
    self.assertEqual(
        by_mech["semgrep"].target_hint,
        ".workflow/rules/frameworks/nodejs/SCAR-FW-NODEJS-SEC-0001.yaml",
    )

  def test_pack_scar_recommends_pack_rules_gates_and_tool_guards(self):
    """SCAR-PACK-* scars recommend packs/<id>/rules/, packs/<id>/gates/, and toolGuards."""
    options = classify_enforcement_mechanisms(
        scar_id="SCAR-PACK-DOCKER-0004",
        category="TOOL",
        languages=("dockerfile", "yaml"),
        title="Block destructive docker system prune --volumes",
        wound="Running prune with volumes deletes persistent data.",
        source_tier="pack-bundled",
        pack_id="docker-mcp",
    )
    by_mech = {opt.mechanism: opt for opt in options}
    self.assertIn("tool_guard", by_mech)
    self.assertIn("pack_gate", by_mech)
    self.assertIn("semgrep", by_mech)
    self.assertIn("packs/docker-mcp/pack.json", by_mech["tool_guard"].target_hint)
    self.assertIn("toolGuards", by_mech["tool_guard"].target_hint)
    self.assertIn("tool-guard:docker-mcp:", by_mech["tool_guard"].target_hint)
    self.assertIn("packs/docker-mcp/gates/", by_mech["pack_gate"].target_hint)
    self.assertEqual(
        by_mech["semgrep"].target_hint,
        "packs/docker-mcp/rules/dockerfile/SCAR-PACK-DOCKER-0004.yaml",
    )
    # Hook/TOOL pack scars prioritize runtime toolGuards and gates ahead of static Semgrep.
    self.assertEqual(options[0].mechanism, "tool_guard")

  def test_pack_scar_without_explicit_pack_id_uses_placeholder_slug(self):
    """Direct classify_enforcement_mechanisms on SCAR-PACK-* without pack_id uses packs/<id>/ hints."""
    options = classify_enforcement_mechanisms(
        scar_id="SCAR-PACK-PLAYWRIGHT-0004",
        category="ASYNC",
        languages=("typescript",),
        source_tier="pack-local",
    )
    by_mech = {opt.mechanism: opt for opt in options}
    self.assertEqual(options[0].mechanism, "semgrep")
    self.assertEqual(
        by_mech["semgrep"].target_hint,
        "packs/<id>/rules/typescript/SCAR-PACK-PLAYWRIGHT-0004.yaml",
    )
    self.assertIn("packs/<id>/gates/", by_mech["pack_gate"].target_hint)
    self.assertIn("packs/<id>/pack.json", by_mech["tool_guard"].target_hint)

  def test_evaluator_propagates_frameworks_and_pack_id_from_sqlite(self):
    """SessionAutomationEvaluator resolves pack.json id and SQLite frameworks into candidate hints."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      bundled_db = os.path.join(tmp_dir, "bundled.db")
      conn = sqlite3.connect(bundled_db)
      try:
        init_scars_db_schema(conn)
        upsert_scar(
            bundled_db,
            _make_sample_scar_row(
                "SCAR-FW-REACT-STATE-0009",
                title="Stale Closure in React Effect",
                category="STATE",
                languages=["typescript"],
                frameworks=["react"],
            ),
            conn=conn,
        )
      finally:
        conn.close()

      pack_dir = os.path.join(tmp_dir, "packs", "custom-mcp")
      os.makedirs(pack_dir, exist_ok=True)
      with open(os.path.join(pack_dir, "pack.json"), "w", encoding="utf-8") as fh:
        json.dump({"id": "custom-mcp", "name": "Custom MCP"}, fh)
      pack_db = os.path.join(pack_dir, "scars_registry.db")
      pconn = sqlite3.connect(pack_db)
      try:
        init_scars_db_schema(pconn)
        upsert_scar(
            pack_db,
            _make_sample_scar_row(
                "SCAR-PACK-CUSTOM-0001",
                title="Guard destructive MCP call",
                category="TOOL",
                languages=["python"],
                applications=["custom"],
            ),
            conn=pconn,
        )
      finally:
        pconn.close()

      metrics = {
          ("SCAR-FW-REACT-STATE-0009", "bundled"): {
              "nExposed": 4,
              "nCited": 2,
              "nTriggered": 0,
              "runIds": frozenset({"r1", "r2", "r3", "r4"}),
              "citedRunIds": frozenset({"r1", "r2"}),
              "triggeredRunIds": frozenset(),
              "soakHealthy": 4,
              "soakHotfix": 0,
              "soakRollback": 0,
              "soakPending": 0,
              "axis1Regressions": 0,
          },
          ("SCAR-PACK-CUSTOM-0001", "pack-local"): {
              "nExposed": 5,
              "nCited": 3,
              "nTriggered": 0,
              "runIds": frozenset({"r1", "r2", "r3", "r4", "r5"}),
              "citedRunIds": frozenset({"r1", "r2", "r3"}),
              "triggeredRunIds": frozenset(),
              "soakHealthy": 5,
              "soakHotfix": 0,
              "soakRollback": 0,
              "soakPending": 0,
              "axis1Regressions": 0,
          },
      }
      evaluator = SessionAutomationEvaluator(
          threshold=3,
          db_paths=[pack_db, bundled_db],
          bundled_db=bundled_db,
          pack_databases=[pack_db],
          telemetry_metrics=metrics,
      )
      report = evaluator.evaluate_global(tier="all", sort_by="exposed")
      by_id = {cand.scar_id: cand for cand in report.candidates}
      self.assertIn("SCAR-FW-REACT-STATE-0009", by_id)
      self.assertIn("SCAR-PACK-CUSTOM-0001", by_id)

      fw_mechs = {m.mechanism: m for m in by_id["SCAR-FW-REACT-STATE-0009"].candidate_mechanisms}
      self.assertEqual(
          fw_mechs["semgrep"].target_hint,
          "skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-STATE-0009.yaml",
      )
      pack_mechs = {m.mechanism: m for m in by_id["SCAR-PACK-CUSTOM-0001"].candidate_mechanisms}
      self.assertIn("packs/custom-mcp/pack.json", pack_mechs["tool_guard"].target_hint)
      self.assertIn("packs/custom-mcp/gates/", pack_mechs["pack_gate"].target_hint)
      self.assertEqual(
          pack_mechs["semgrep"].target_hint,
          "packs/custom-mcp/rules/python/SCAR-PACK-CUSTOM-0001.yaml",
      )


def _create_test_pack(root_dir: str, pack_id: str = "demo-pack"):
  """Creates a valid two-scar Scar Pack and compiles its SQLite database."""
  pack_dir = os.path.join(root_dir, pack_id)
  init_pack_skeleton(
      pack_dir,
      kind="application_mcp",
      pack_id=pack_id,
      name="Demo MCP Pack",
      languages=["python"],
      applications=["demo"],
      license_id="MIT",
  )
  scars_dir = os.path.join(pack_dir, "scars")
  # Replace template scar with two deterministic scars (one active, one already hybrid).
  for fname in os.listdir(scars_dir):
    if fname.endswith(".json"):
      os.unlink(os.path.join(scars_dir, fname))
  scar_a = _make_sample_scar_row(
      "SCAR-PACK-DEMO-0001",
      title="Guard Destructive Demo Tool",
      category="TOOL",
      languages=["python"],
      frameworks=["mcp"],
      applications=["demo"],
  )
  scar_a.pop("source", None)
  scar_b = _make_sample_scar_row(
      "SCAR-PACK-DEMO-0002",
      title="Check Demo Sync Rule",
      category="SEC",
      languages=["python"],
      frameworks=["mcp"],
      applications=["demo"],
  )
  scar_b.pop("source", None)
  scar_c = _make_sample_scar_row(
      "SCAR-PACK-DEMO-0003",
      title="Already Enforced Demo Scar",
      category="SEC",
      languages=["python"],
      frameworks=["mcp"],
      applications=["demo"],
      lifecycle="hybrid",
      enforced_by="gate:demo-gate",
  )
  scar_c.pop("source", None)
  for rec in (scar_a, scar_b, scar_c):
    with open(
        os.path.join(scars_dir, f"{rec['id']}.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump(rec, fh, indent=2)
  build_pack_scars(pack_dir)
  return pack_dir


def _seed_telemetry_exposures(
    telemetry_db: str,
    exposures_by_run,
    *,
    cited_by_run=None,
):
  """Populates scar_telemetry.db directly using ScarTelemetryStore schema."""
  store = ScarTelemetryStore(telemetry_db)
  conn = store._connect_rw()
  cited_map = cited_by_run or {}
  try:
    cur = conn.cursor()
    for run_id, entries in exposures_by_run.items():
      cur.execute(
          """
          INSERT OR REPLACE INTO ticket_runs (
              run_id, repo_fingerprint, ticket_id, makeflow_version,
              completed_at, critic_rounds, critic_blockers,
              bot_findings_accepted, soak_status
          ) VALUES (?, ?, ?, ?, ?, 0, 0, 0, 'healthy')
          """,
          (run_id, "repo-fp-1", f"GH-{run_id}", "1.0.0", "2026-12-30T00:00:00Z"),
      )
      for scar_id, tier in entries:
        cur.execute(
            """
            INSERT OR IGNORE INTO scar_exposures (
                run_id, scar_id, source_tier, exposure_kind
            ) VALUES (?, ?, ?, 'queried')
            """,
            (run_id, scar_id, tier),
        )
      for scar_id, tier in cited_map.get(run_id, ()):
        cur.execute(
            """
            INSERT OR IGNORE INTO scar_exposures (
                run_id, scar_id, source_tier, exposure_kind
            ) VALUES (?, ?, ?, 'cited')
            """,
            (run_id, scar_id, tier),
        )
    conn.commit()
  finally:
    conn.close()


class TestPackGraduationAndCandidateRanking(unittest.TestCase):
  """GH-886 Slice 2: Pack resolution, JSON-plus-rebuild graduation, and scar_pack automation-candidates."""

  def test_resolve_pack_directory_by_id_and_path_and_rejects_blank(self):
    """resolve_pack_directory resolves installed pack IDs and explicit paths while rejecting blanks."""
    from lib.packs.management import resolve_pack_directory

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = os.path.join(tmp_dir, "repo")
      packs_root = os.path.join(ws, ".workflow", "packs")
      os.makedirs(packs_root, exist_ok=True)
      pack_dir = _create_test_pack(packs_root, "demo-pack")

      manifest, resolved = resolve_pack_directory("demo-pack", workspace_dir=ws, home_dir=tmp_dir)
      self.assertEqual(manifest.id, "demo-pack")
      self.assertEqual(os.path.realpath(resolved), os.path.realpath(pack_dir))

      manifest2, resolved2 = resolve_pack_directory(pack_dir, workspace_dir=ws, home_dir=tmp_dir)
      self.assertEqual(manifest2.id, "demo-pack")
      self.assertEqual(os.path.realpath(resolved2), os.path.realpath(pack_dir))

      with self.assertRaises(PackValidationError):
        resolve_pack_directory("   ", workspace_dir=ws, home_dir=tmp_dir)

  def test_automate_pack_scar_edits_json_rebuilds_sqlite_and_rolls_back_on_error(self):
    """automate_pack_scar updates pack scar JSON, recompiles SQLite via build_pack_scars, and rolls back on failure."""
    from lib.packs.management import automate_pack_scar

    with tempfile.TemporaryDirectory() as tmp_dir:
      pack_dir = _create_test_pack(tmp_dir, "demo-pack")
      scar_json = os.path.join(pack_dir, "scars", "SCAR-PACK-DEMO-0001.json")
      with open(scar_json, "rb") as fh:
        orig_bytes = fh.read()

      # Failure during build_pack_scars must roll back JSON cleanly.
      with mock.patch(
          "lib.packs.management.build_pack_scars",
          side_effect=PackValidationError("Simulated compile failure"),
      ):
        with self.assertRaises(PackValidationError):
          automate_pack_scar(
              pack_dir,
              "SCAR-PACK-DEMO-0001",
              "gate:demo-gate",
              lifecycle="automated",
          )
      with open(scar_json, "rb") as fh:
        self.assertEqual(fh.read(), orig_bytes)

      # Real run updates JSON and compiles SQLite with full pack parity.
      receipt = automate_pack_scar(
          pack_dir,
          "SCAR-PACK-DEMO-0001",
          "semgrep:rules/python/SCAR-PACK-DEMO-0001.yaml",
          lifecycle="hybrid",
      )
      self.assertEqual(receipt["id"], "SCAR-PACK-DEMO-0001")
      self.assertEqual(receipt["packId"], "demo-pack")
      self.assertEqual(receipt["lifecycle"], "hybrid")
      self.assertEqual(
          receipt["enforcedBy"],
          "semgrep:rules/python/SCAR-PACK-DEMO-0001.yaml",
      )
      with open(scar_json, "r", encoding="utf-8") as fh:
        updated_doc = json.loads(fh.read())
      self.assertEqual(updated_doc["lifecycle"], "hybrid")
      self.assertEqual(
          updated_doc["enforced_by"],
          "semgrep:rules/python/SCAR-PACK-DEMO-0001.yaml",
      )
      val_report = validate_pack_directory(pack_dir, run_semgrep=False)
      self.assertTrue(val_report.ok, msg=f"Validation errors: {val_report.errors}")

  def test_scar_pack_cli_automation_candidates_ranks_pack_scars_and_excludes_unrelated(self):
    """scripts/scar_pack.py automation-candidates ranks non-enforced pack scars without unrelated DB noise."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pack_dir = _create_test_pack(tmp_dir, "demo-pack")
      tel_db = os.path.join(tmp_dir, "scar_telemetry.db")
      _seed_telemetry_exposures(
          tel_db,
          {
              "r1": [
                  ("SCAR-PACK-DEMO-0001", "pack-local"),
                  ("SCAR-PACK-DEMO-0002", "pack-local"),
                  ("SCAR-PACK-DEMO-0003", "pack-local"),
                  ("SCAR-LANG-PYTHON-SEC-9999", "bundled"),
              ],
              "r2": [
                  ("SCAR-PACK-DEMO-0001", "pack-local"),
                  ("SCAR-PACK-DEMO-0002", "pack-local"),
                  ("SCAR-PACK-DEMO-0003", "pack-local"),
              ],
              "r3": [
                  ("SCAR-PACK-DEMO-0001", "pack-local"),
                  ("SCAR-PACK-DEMO-0003", "pack-local"),
              ],
          },
          cited_by_run={
              "r1": [("SCAR-PACK-DEMO-0002", "pack-local")],
              "r2": [("SCAR-PACK-DEMO-0002", "pack-local")],
              "r3": [("SCAR-PACK-DEMO-0001", "pack-local")],
          },
      )

      out = io.StringIO()
      err = io.StringIO()
      rc = ScarPackScript().execute(
          [
              "automation-candidates",
              pack_dir,
              "--threshold",
              "2",
              "--telemetry-db",
              tel_db,
              "--home",
              tmp_dir,
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      payload = json.loads(out.getvalue())
      self.assertEqual(payload["packId"], "demo-pack")
      self.assertEqual(payload["automationExcludedUnresolvedCount"], 0)
      self.assertEqual(payload["automationExcludedEnforcedCount"], 1)
      cands = payload["automationCandidates"]
      self.assertEqual([c["scarId"] for c in cands], ["SCAR-PACK-DEMO-0001", "SCAR-PACK-DEMO-0002"])
      self.assertEqual(cands[0]["nExposed"], 3)
      self.assertEqual(cands[0]["nCited"], 1)
      self.assertEqual(cands[1]["nExposed"], 2)
      self.assertEqual(cands[1]["nCited"], 2)

      # Sort by cited flips SCAR-PACK-DEMO-0002 ahead of SCAR-PACK-DEMO-0001.
      out_cited = io.StringIO()
      err_cited = io.StringIO()
      rc_cited = ScarPackScript().execute(
          [
              "automation-candidates",
              pack_dir,
              "--threshold",
              "2",
              "--sort",
              "cited",
              "--telemetry-db",
              tel_db,
              "--home",
              tmp_dir,
              "--json",
          ],
          stdout=out_cited,
          stderr=err_cited,
      )
      self.assertEqual(rc_cited, 0, msg=err_cited.getvalue())
      cited_ids = [c["scarId"] for c in json.loads(out_cited.getvalue())["automationCandidates"]]
      self.assertEqual(cited_ids, ["SCAR-PACK-DEMO-0002", "SCAR-PACK-DEMO-0001"])

      # Text output succeeds cleanly.
      out_txt = io.StringIO()
      err_txt = io.StringIO()
      rc_txt = ScarPackScript().execute(
          [
              "automation-candidates",
              pack_dir,
              "--threshold",
              "2",
              "--telemetry-db",
              tel_db,
              "--home",
              tmp_dir,
          ],
          stdout=out_txt,
          stderr=err_txt,
      )
      self.assertEqual(rc_txt, 0, msg=err_txt.getvalue())
      self.assertIn("demo-pack", out_txt.getvalue())
      self.assertIn("SCAR-PACK-DEMO-0001", out_txt.getvalue())

      # Explicit blank --telemetry-db fails non-zero (SCAR-API-0011).
      out_bad = io.StringIO()
      err_bad = io.StringIO()
      rc_bad = ScarPackScript().execute(
          ["automation-candidates", pack_dir, "--telemetry-db", "   "],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertNotEqual(rc_bad, 0)


def _create_makeflow_checkout_fixture(ws_dir: str):
  """Creates a minimal verified Makeflow repository checkout with one SCAR-FW-* scar."""
  os.makedirs(os.path.join(ws_dir, "skills", "makeflow", "data", "rules"), exist_ok=True)
  fw_scars_dir = os.path.join(ws_dir, "skills", "makeflow", "data", "scars", "frameworks", "react")
  os.makedirs(fw_scars_dir, exist_ok=True)
  up_dir = os.path.join(ws_dir, "skills", "makeflow", "data", "scars_upstream")
  os.makedirs(up_dir, exist_ok=True)
  with open(os.path.join(ws_dir, "plugin.json"), "w", encoding="utf-8") as fh:
    json.dump({"name": "makeflow", "version": "1.0.0"}, fh)
  with open(os.path.join(ws_dir, "hooks.json"), "w", encoding="utf-8") as fh:
    json.dump({}, fh)
  fw_scar = _make_sample_scar_row(
      "SCAR-FW-REACT-ASYNC-0003",
      title="Abort fetch in useEffect cleanup",
      category="ASYNC",
      languages=["typescript", "javascript"],
      frameworks=["react"],
  )
  fw_scar.pop("source", None)
  fw_json = os.path.join(fw_scars_dir, "SCAR-FW-REACT-ASYNC-0003.json")
  with open(fw_json, "w", encoding="utf-8") as fh:
    json.dump(fw_scar, fh, indent=2)
  scars_dir = os.path.join(ws_dir, "skills", "makeflow", "data", "scars")
  db_path = os.path.join(ws_dir, "skills", "makeflow", "data", "scars_registry.db")
  build_scars_db(db_path, scars_dir, upstream_dir=up_dir, allow_empty_upstream=True)
  return db_path, scars_dir, up_dir, fw_json


class TestUnifiedGraduationClis(unittest.TestCase):
  """GH-886 Slice 3: Framework and --pack graduation across rule_authoring, maintain_scars, and scar_miner."""

  def test_resolve_semgrep_rule_target_supports_framework_and_pack_tiers(self):
    """resolve_semgrep_rule_target gates framework tier on Makeflow checkouts and routes --pack cleanly."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      ext_ws = os.path.join(tmp_dir, "external-repo")
      os.makedirs(ext_ws, exist_ok=True)

      # BLOCKER-2: External user repos must reject rule_tier='framework' and omit it from prompts.
      with self.assertRaises(ValueError):
        resolve_semgrep_rule_target(
            "SCAR-FW-REACT-ASYNC-0003",
            "typescript",
            rule_tier="framework",
            workspace_dir=ext_ws,
            home_dir=tmp_dir,
        )
      ext_prompt = build_semgrep_storage_scope_prompt(
          "SCAR-FW-REACT-ASYNC-0003",
          "typescript",
          workspace_dir=ext_ws,
          home_dir=tmp_dir,
      )
      self.assertNotIn("framework", ext_prompt["tiers"])
      self.assertNotIn("framework", ext_prompt["resolvedPaths"])

      # Verified Makeflow checkout exposes and resolves rule_tier='framework'.
      mf_ws = os.path.join(tmp_dir, "makeflow-repo")
      _create_makeflow_checkout_fixture(mf_ws)
      fw_target = resolve_semgrep_rule_target(
          "SCAR-FW-REACT-ASYNC-0003",
          "typescript",
          rule_tier="framework",
          workspace_dir=mf_ws,
          home_dir=tmp_dir,
      )
      self.assertEqual(
          fw_target.enforced_by,
          "semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
      )
      self.assertTrue(
          fw_target.rule_path.endswith(
              os.path.join(
                  "skills",
                  "makeflow",
                  "data",
                  "rules",
                  "frameworks",
                  "react",
                  "SCAR-FW-REACT-ASYNC-0003.yaml",
              )
          )
      )
      mf_prompt = build_semgrep_storage_scope_prompt(
          "SCAR-FW-REACT-ASYNC-0003",
          "typescript",
          workspace_dir=mf_ws,
          home_dir=tmp_dir,
      )
      self.assertIn("framework", mf_prompt["tiers"])
      self.assertIn("framework", mf_prompt["resolvedPaths"])

      proj_fw = resolve_semgrep_rule_target(
          "SCAR-FW-REACT-ASYNC-0003",
          "javascript",
          rule_tier="project",
          workspace_dir=ext_ws,
          home_dir=tmp_dir,
      )
      self.assertEqual(
          proj_fw.enforced_by,
          "semgrep:.workflow/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
      )

      # Parent language mismatch for react (python is not a react parent language) must fail closed.
      with self.assertRaises(ValueError):
        resolve_semgrep_rule_target(
            "SCAR-FW-REACT-ASYNC-0003",
            "python",
            rule_tier="framework",
            workspace_dir=mf_ws,
            home_dir=tmp_dir,
        )

      pack_dir = _create_test_pack(tmp_dir, "demo-pack")
      pack_target = resolve_semgrep_rule_target(
          "SCAR-PACK-DEMO-0002",
          "python",
          rule_tier="pack",
          pack_dir=pack_dir,
          home_dir=tmp_dir,
      )
      self.assertEqual(
          pack_target.enforced_by,
          "semgrep:rules/python/SCAR-PACK-DEMO-0002.yaml",
      )
      self.assertEqual(
          os.path.realpath(pack_target.rule_path),
          os.path.realpath(
              os.path.join(pack_dir, "rules", "python", "SCAR-PACK-DEMO-0002.yaml")
          ),
      )

  def test_maintain_scars_automate_and_candidates_support_pack_and_framework(self):
    """maintain_scars.py automate and automation-candidates support --pack and SCAR-FW-* JSON workflows."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = os.path.join(tmp_dir, "repo")
      packs_root = os.path.join(ws, ".workflow", "packs")
      os.makedirs(packs_root, exist_ok=True)
      pack_dir = _create_test_pack(packs_root, "demo-pack")
      tel_db = os.path.join(tmp_dir, "scar_telemetry.db")
      _seed_telemetry_exposures(
          tel_db,
          {
              "r1": [
                  ("SCAR-PACK-DEMO-0001", "pack-local"),
                  ("SCAR-LANG-PYTHON-SEC-9999", "bundled"),
              ],
              "r2": [("SCAR-PACK-DEMO-0001", "pack-local")],
              "r3": [("SCAR-PACK-DEMO-0001", "pack-local")],
          },
      )

      # automation-candidates --pack filters strictly to demo-pack.
      out_ac = io.StringIO()
      err_ac = io.StringIO()
      rc_ac = MaintainScarsScript().execute(
          [
              "automation-candidates",
              "--pack",
              "demo-pack",
              "--workspace",
              ws,
              "--home",
              tmp_dir,
              "--telemetry-db",
              tel_db,
              "--format",
              "json",
          ],
          stdout=out_ac,
          stderr=err_ac,
      )
      self.assertEqual(rc_ac, 0, msg=err_ac.getvalue())
      ac_payload = json.loads(out_ac.getvalue())
      self.assertEqual(ac_payload["packId"], "demo-pack")
      self.assertEqual(ac_payload["tier"], "pack")
      self.assertEqual(ac_payload["automationExcludedUnresolvedCount"], 0)
      self.assertEqual(
          [c["scarId"] for c in ac_payload["automationCandidates"]],
          ["SCAR-PACK-DEMO-0001"],
      )

      # NBO-2: Incompatible non-pack --tier alongside --pack fails fast non-zero.
      out_bad_tier = io.StringIO()
      err_bad_tier = io.StringIO()
      rc_bad_tier = MaintainScarsScript().execute(
          [
              "automation-candidates",
              "--pack",
              "demo-pack",
              "--tier",
              "project",
              "--workspace",
              ws,
              "--home",
              tmp_dir,
              "--telemetry-db",
              tel_db,
          ],
          stdout=out_bad_tier,
          stderr=err_bad_tier,
      )
      self.assertNotEqual(rc_bad_tier, 0)

      # NBO-3: Bundled SCAR-FW-* JSON graduation preserves frameworks/<fw>/ JSON-to-SQLite parity.
      mf_ws = os.path.join(tmp_dir, "makeflow-fw")
      fw_db, fw_scars_dir, fw_up_dir, fw_json = _create_makeflow_checkout_fixture(mf_ws)
      out_fw = io.StringIO()
      err_fw = io.StringIO()
      rc_fw = MaintainScarsScript().execute(
          [
              "automate",
              "--db-path",
              fw_db,
              "--scars-dir",
              fw_scars_dir,
              "--upstream-dir",
              fw_up_dir,
              "--id",
              "SCAR-FW-REACT-ASYNC-0003",
              "--lifecycle",
              "hybrid",
              "--enforced-by",
              "semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
          ],
          stdout=out_fw,
          stderr=err_fw,
      )
      self.assertEqual(rc_fw, 0, msg=err_fw.getvalue())
      with open(fw_json, "r", encoding="utf-8") as fh:
        fw_doc = json.loads(fh.read())
      self.assertEqual(
          fw_doc["enforced_by"],
          "semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
      )
      parity = check_scars_db_parity(fw_db, fw_scars_dir)
      self.assertTrue(
          parity.in_sync, msg=f"Parity errors: {parity.validation_errors}, {parity.mismatched}"
      )

      # BLOCKER-3: Explicit blank optional CLI flags must fail non-zero (SCAR-API-0011).
      for bad_flag in ("--telemetry-db", "--workspace", "--home", "--plugin-root", "--agent"):
        rc_blank = MaintainScarsScript().execute(
            ["automation-candidates", bad_flag, "   "],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        self.assertNotEqual(rc_blank, 0, msg=f"Expected non-zero for blank {bad_flag}")

      # automate --pack edits pack JSON and rebuilds SQLite via build_pack_scars().
      out_auto = io.StringIO()
      err_auto = io.StringIO()
      rc_auto = MaintainScarsScript().execute(
          [
              "automate",
              "--pack",
              "demo-pack",
              "--workspace",
              ws,
              "--home",
              tmp_dir,
              "--id",
              "SCAR-PACK-DEMO-0001",
              "--lifecycle",
              "automated",
              "--enforced-by",
              "gate:demo-gate",
          ],
          stdout=out_auto,
          stderr=err_auto,
      )
      self.assertEqual(rc_auto, 0, msg=err_auto.getvalue())
      auto_payload = json.loads(out_auto.getvalue())
      self.assertEqual(auto_payload["packId"], "demo-pack")
      self.assertEqual(auto_payload["enforced_by"], "gate:demo-gate")
      val_report = validate_pack_directory(pack_dir, run_semgrep=False)
      self.assertTrue(val_report.ok, msg=f"Validation errors: {val_report.errors}")

      # Blank --pack fails non-zero (SCAR-API-0011).
      out_bad = io.StringIO()
      err_bad = io.StringIO()
      rc_bad = MaintainScarsScript().execute(
          [
              "automate",
              "--pack",
              "   ",
              "--id",
              "SCAR-PACK-DEMO-0001",
              "--enforced-by",
              "gate:demo-gate",
          ],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertNotEqual(rc_bad, 0)

  def test_scar_miner_pack_and_framework_automate_plan_and_author_rule(self):
    """scar_miner.py automate, automate-plan, and author-rule support --pack and SCAR-FW-*."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = os.path.join(tmp_dir, "repo")
      packs_root = os.path.join(ws, ".workflow", "packs")
      os.makedirs(packs_root, exist_ok=True)
      pack_dir = _create_test_pack(packs_root, "demo-pack")

      # 1. scar_miner automate-plan --pack demo-pack
      out_plan = io.StringIO()
      err_plan = io.StringIO()
      rc_plan = ScarMinerScript().execute(
          [
              "automate-plan",
              "--pack",
              "demo-pack",
              "--workspace",
              ws,
              "--home",
              tmp_dir,
              "--id",
              "SCAR-PACK-DEMO-0002",
          ],
          stdout=out_plan,
          stderr=err_plan,
      )
      self.assertEqual(rc_plan, 0, msg=err_plan.getvalue())
      plan_payload = json.loads(out_plan.getvalue())
      self.assertEqual(plan_payload["packId"], "demo-pack")
      self.assertIn("tool_guard", plan_payload["formatPrompt"]["formats"])
      self.assertIn("pack_gate", plan_payload["formatPrompt"]["formats"])
      self.assertTrue(
          plan_payload["storageScopePrompt"]["resolvedPaths"]["pack"].endswith(
              os.path.join("rules", "python", "SCAR-PACK-DEMO-0002.yaml")
          )
      )

      # 2. scar_miner author-rule --pack demo-pack writes rule YAML, edits scar JSON, rebuilds SQLite
      out_ar = io.StringIO()
      err_ar = io.StringIO()
      with mock.patch(
          "lib.scars.rule_authoring.validate_rules_with_semgrep",
          return_value=("PASSED", []),
      ):
        rc_ar = ScarMinerScript().execute(
            [
                "author-rule",
                "--pack",
                "demo-pack",
                "--workspace",
                ws,
                "--home",
                tmp_dir,
                "--id",
                "SCAR-PACK-DEMO-0002",
                "--language",
                "python",
                "--pattern",
                "os.system($CMD)",
                "--lifecycle",
                "hybrid",
            ],
            stdout=out_ar,
            stderr=err_ar,
        )
      self.assertEqual(rc_ar, 0, msg=err_ar.getvalue())
      ar_payload = json.loads(out_ar.getvalue())
      self.assertEqual(ar_payload["enforcedBy"], "semgrep:rules/python/SCAR-PACK-DEMO-0002.yaml")
      self.assertEqual(ar_payload["lifecycle"], "hybrid")
      self.assertTrue(
          os.path.isfile(os.path.join(pack_dir, "rules", "python", "SCAR-PACK-DEMO-0002.yaml"))
      )
      with open(
          os.path.join(pack_dir, "scars", "SCAR-PACK-DEMO-0002.json"),
          "r",
          encoding="utf-8",
      ) as fh:
        scar_doc = json.loads(fh.read())
      self.assertEqual(scar_doc["enforced_by"], "semgrep:rules/python/SCAR-PACK-DEMO-0002.yaml")
      val_report = validate_pack_directory(pack_dir, run_semgrep=False)
      self.assertTrue(val_report.ok, msg=f"Validation errors: {val_report.errors}")

      # 3. scar_miner automate --pack demo-pack edits JSON + rebuilds SQLite
      out_ma = io.StringIO()
      err_ma = io.StringIO()
      rc_ma = ScarMinerScript().execute(
          [
              "automate",
              "--pack",
              "demo-pack",
              "--workspace",
              ws,
              "--home",
              tmp_dir,
              "--id",
              "SCAR-PACK-DEMO-0001",
              "--enforced-by",
              "gate:demo-gate",
              "--lifecycle",
              "automated",
          ],
          stdout=out_ma,
          stderr=err_ma,
      )
      self.assertEqual(rc_ma, 0, msg=err_ma.getvalue())
      ma_payload = json.loads(out_ma.getvalue())
      self.assertEqual(ma_payload["packId"], "demo-pack")
      self.assertEqual(ma_payload["enforcedBy"], "gate:demo-gate")
      val_report2 = validate_pack_directory(pack_dir, run_semgrep=False)
      self.assertTrue(val_report2.ok, msg=f"Validation errors: {val_report2.errors}")

      # 4. BLOCKER-2: scar_miner author-rule --rule-tier framework works in Makeflow checkout without --tier
      #    and updates frameworks/<fw>/<SCAR-ID>.json + rebuilds scars_registry.db atomically.
      mf_ws = os.path.join(tmp_dir, "makeflow-checkout")
      fw_db, fw_scars_dir, fw_up_dir, fw_json = _create_makeflow_checkout_fixture(mf_ws)

      out_fw_plan = io.StringIO()
      err_fw_plan = io.StringIO()
      rc_fw_plan = ScarMinerScript().execute(
          [
              "automate-plan",
              "--tier",
              "framework",
              "--workspace",
              mf_ws,
              "--home",
              tmp_dir,
              "--id",
              "SCAR-FW-REACT-ASYNC-0003",
          ],
          stdout=out_fw_plan,
          stderr=err_fw_plan,
      )
      self.assertEqual(rc_fw_plan, 0, msg=err_fw_plan.getvalue())
      fw_plan = json.loads(out_fw_plan.getvalue())
      self.assertEqual(fw_plan["framework"], "react")
      self.assertIn(
          "frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
          fw_plan["storageScopePrompt"]["resolvedPaths"]["framework"].replace("\\", "/"),
      )

      # Rollback check on bundled framework author-rule when DB compilation fails.
      with open(fw_json, "rb") as fh:
        orig_fw_bytes = fh.read()
      fw_rule_path = os.path.join(
          mf_ws,
          "skills",
          "makeflow",
          "data",
          "rules",
          "frameworks",
          "react",
          "SCAR-FW-REACT-ASYNC-0003.yaml",
      )
      with mock.patch(
          "lib.scars.rule_authoring.validate_rules_with_semgrep",
          return_value=("PASSED", []),
      ), mock.patch(
          "lib.scars.builder.build_scars_db",
          side_effect=ValueError("Simulated framework rebuild error"),
      ):
        rc_fw_fail = ScarMinerScript().execute(
            [
                "author-rule",
                "--rule-tier",
                "framework",
                "--workspace",
                mf_ws,
                "--home",
                tmp_dir,
                "--id",
                "SCAR-FW-REACT-ASYNC-0003",
                "--language",
                "typescript",
                "--pattern",
                "useEffect($FN, $DEPS)",
                "--lifecycle",
                "hybrid",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
      self.assertNotEqual(rc_fw_fail, 0)
      self.assertFalse(os.path.exists(fw_rule_path))
      with open(fw_json, "rb") as fh:
        self.assertEqual(fh.read(), orig_fw_bytes)

      out_fw_ar = io.StringIO()
      err_fw_ar = io.StringIO()
      with mock.patch(
          "lib.scars.rule_authoring.validate_rules_with_semgrep",
          return_value=("PASSED", []),
      ):
        rc_fw_ar = ScarMinerScript().execute(
            [
                "author-rule",
                "--rule-tier",
                "framework",
                "--workspace",
                mf_ws,
                "--home",
                tmp_dir,
                "--id",
                "SCAR-FW-REACT-ASYNC-0003",
                "--language",
                "typescript",
                "--pattern",
                "useEffect($FN, $DEPS)",
                "--lifecycle",
                "hybrid",
            ],
            stdout=out_fw_ar,
            stderr=err_fw_ar,
        )
      self.assertEqual(rc_fw_ar, 0, msg=err_fw_ar.getvalue())
      fw_ar = json.loads(out_fw_ar.getvalue())
      self.assertEqual(
          fw_ar["enforcedBy"],
          "semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
      )
      self.assertTrue(os.path.isfile(fw_rule_path))
      with open(fw_json, "r", encoding="utf-8") as fh:
        updated_fw_doc = json.loads(fh.read())
      self.assertEqual(
          updated_fw_doc["enforced_by"],
          "semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
      )
      fw_parity = check_scars_db_parity(fw_db, fw_scars_dir)
      self.assertTrue(
          fw_parity.in_sync,
          msg=f"Framework parity errors: {fw_parity.validation_errors}, {fw_parity.mismatched}",
      )

      # NBO-3: author-rule --pack rolls back written rule YAML if automate_pack_scar fails.
      rb_rule_path = os.path.join(pack_dir, "rules", "python", "SCAR-PACK-DEMO-0003.yaml")
      with mock.patch(
          "lib.scars.rule_authoring.validate_rules_with_semgrep",
          return_value=("PASSED", []),
      ), mock.patch(
          "lib.packs.management.automate_pack_scar",
          side_effect=PackValidationError("Simulated pack rebuild failure"),
      ):
        rc_rb = ScarMinerScript().execute(
            [
                "author-rule",
                "--pack",
                "demo-pack",
                "--workspace",
                ws,
                "--home",
                tmp_dir,
                "--id",
                "SCAR-PACK-DEMO-0003",
                "--language",
                "python",
                "--pattern",
                "eval($X)",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
      self.assertNotEqual(rc_rb, 0)
      self.assertFalse(os.path.exists(rb_rule_path))

      # BLOCKER-3: Conflicting flags with --pack and blank optional flags fail non-zero.
      for bad_argv in (
          [
              "author-rule",
              "--pack",
              "demo-pack",
              "--workspace",
              ws,
              "--home",
              tmp_dir,
              "--id",
              "SCAR-PACK-DEMO-0002",
              "--language",
              "python",
              "--pattern",
              "eval($X)",
              "--framework",
              "react",
          ],
          [
              "author-rule",
              "--pack",
              "demo-pack",
              "--workspace",
              ws,
              "--home",
              tmp_dir,
              "--id",
              "SCAR-PACK-DEMO-0002",
              "--language",
              "python",
              "--pattern",
              "eval($X)",
              "--custom-rule-dir",
              tmp_dir,
          ],
          [
              "author-rule",
              "--pack",
              "demo-pack",
              "--workspace",
              ws,
              "--home",
              tmp_dir,
              "--id",
              "SCAR-PACK-DEMO-0002",
              "--language",
              "python",
              "--pattern",
              "eval($X)",
              "--register-config-scope",
              "project-local",
          ],
          [
              "automate-plan",
              "--pack",
              "demo-pack",
              "--workspace",
              "   ",
              "--id",
              "SCAR-PACK-DEMO-0002",
          ],
      ):
        rc_conf = ScarMinerScript().execute(
            bad_argv, stdout=io.StringIO(), stderr=io.StringIO()
        )
        self.assertNotEqual(rc_conf, 0, msg=f"Expected non-zero for {bad_argv}")


class TestStandaloneMcpExposureTelemetry(unittest.TestCase):
  """GH-886 Slice 4: Idempotent standalone interactive application_mcp exposure telemetry."""

  def test_record_standalone_mcp_exposures_is_idempotent_and_accumulates_across_sessions(self):
    """ScarTelemetryStore.record_standalone_mcp_exposures deduplicates within a session and counts across sessions."""
    from lib.packs.management import evaluate_pack_automation_candidates

    with tempfile.TemporaryDirectory() as tmp_dir:
      pack_dir = _create_test_pack(tmp_dir, "demo-pack")
      tel_db = os.path.join(tmp_dir, "scar_telemetry.db")
      store = ScarTelemetryStore(tel_db)

      # Empty exposures no-op without creating ticket_runs rows.
      empty_res = store.record_standalone_mcp_exposures(
          [],
          session_id="sess-empty",
          repo_fingerprint="standalone-mcp",
      )
      self.assertEqual(empty_res["exposuresRecorded"], 0)
      self.assertFalse(os.path.exists(tel_db))

      # Blank session_id and control characters in repo_fingerprint fail fast (NBO-1).
      with self.assertRaises(ValueError):
        store.record_standalone_mcp_exposures(
            [{"scarId": "SCAR-PACK-DEMO-0001", "sourceTier": "pack-local"}],
            session_id="   ",
        )
      with self.assertRaises(ValueError):
        store.record_standalone_mcp_exposures(
            [{"scarId": "SCAR-PACK-DEMO-0001", "sourceTier": "pack-local"}],
            session_id="sess-ctrl",
            repo_fingerprint="bad\nfp",
        )
      with self.assertRaises(ValueError):
        store.record_standalone_mcp_exposures(
            [{"scarId": "SCAR-PACK-DEMO-0001", "sourceTier": "pack-local"}],
            session_id="sess-ctrl",
            repo_fingerprint="bad\x00fp",
        )

      # Repeated calls in the same session are strictly idempotent.
      first = store.record_standalone_mcp_exposures(
          [{"scarId": "SCAR-PACK-DEMO-0001", "sourceTier": "pack-local"}],
          session_id="sess-alpha",
          repo_fingerprint="standalone-mcp",
      )
      second = store.record_standalone_mcp_exposures(
          [{"scarId": "SCAR-PACK-DEMO-0001", "sourceTier": "pack-local"}],
          session_id="sess-alpha",
          repo_fingerprint="standalone-mcp",
      )
      self.assertEqual(first["runId"], second["runId"])
      self.assertEqual(first["newExposuresInserted"], 1)
      self.assertEqual(second["newExposuresInserted"], 0)

      # Distinct sessions accumulate nExposed cleanly.
      store.record_standalone_mcp_exposures(
          [{"scarId": "SCAR-PACK-DEMO-0001", "sourceTier": "pack-local"}],
          session_id="sess-beta",
          repo_fingerprint="standalone-mcp",
      )
      store.record_standalone_mcp_exposures(
          [{"scarId": "SCAR-PACK-DEMO-0001", "sourceTier": "pack-local"}],
          session_id="sess-gamma",
          repo_fingerprint="standalone-mcp",
      )

      metrics = store.get_scar_exposure_metrics(
          scar_ids=["SCAR-PACK-DEMO-0001"], tier="all"
      )
      row = metrics[("SCAR-PACK-DEMO-0001", "pack-local")]
      self.assertEqual(row["nExposed"], 3)

      # Pack candidate discovery immediately surfaces the accumulated standalone scar.
      ranked = evaluate_pack_automation_candidates(
          pack_dir,
          threshold=3,
          telemetry_db=tel_db,
          home_dir=tmp_dir,
      )
      self.assertEqual(
          [c["scarId"] for c in ranked["automationCandidates"]],
          ["SCAR-PACK-DEMO-0001"],
      )

  def test_mcp_workflow_query_scars_records_standalone_application_mcp_and_skips_active_tickets(self):
    """MCP workflow_query_scars records standalone application_mcp exposures idempotently without double counting active tickets."""
    import mcp.server as mcp_server
    from lib.scars.telemetry import resolve_telemetry_db_path

    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_home = os.path.join(tmp_dir, "home")
      ws = os.path.join(tmp_dir, "workspace")
      packs_root = os.path.join(ws, ".workflow", "packs")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(packs_root, exist_ok=True)
      _create_test_pack(packs_root, "demo-pack")

      # Configure demo-pack enabled in project .workflow/config.json.
      cfg_path = os.path.join(ws, ".workflow", "config.json")
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"packs": {"enabled": ["demo-pack"]}}, fh)

      env_patch = {
          "HOME": fake_home,
          "MAKEFLOW_DISABLE_STANDALONE_TELEMETRY": "",
      }
      with mock.patch.dict(os.environ, env_patch, clear=False):
        tel_db = resolve_telemetry_db_path(home_dir=fake_home)
        mcp_server.reset_standalone_mcp_session_id("standalone-session-1")

        # Two queries in the same standalone session record only 1 exposure.
        resp1 = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "workspaceDir": ws,
                "application": "demo",
                "query": "destructive",
            },
        )
        payload1 = json.loads(resp1["result"]["content"][0]["text"])
        self.assertEqual(payload1["status"], "OK")
        self.assertTrue(
            any(s["id"] == "SCAR-PACK-DEMO-0001" for s in payload1["scars"])
        )

        resp2 = mcp_server.handle_tools_call(
            2,
            "workflow_query_scars",
            {
                "workspaceDir": ws,
                "application": "demo",
                "query": "destructive",
                "refreshLoaded": True,
            },
        )
        payload2 = json.loads(resp2["result"]["content"][0]["text"])
        self.assertEqual(payload2["status"], "OK")

        store = ScarTelemetryStore(tel_db)
        m1 = store.get_scar_exposure_metrics(
            scar_ids=["SCAR-PACK-DEMO-0001"], tier="all"
        )
        self.assertEqual(m1[("SCAR-PACK-DEMO-0001", "pack-local")]["nExposed"], 1)

        # New standalone session increments nExposed to 2.
        mcp_server.reset_standalone_mcp_session_id("standalone-session-2")
        mcp_server.handle_tools_call(
            3,
            "workflow_query_scars",
            {
                "workspaceDir": ws,
                "application": "demo",
                "query": "destructive",
                "refreshLoaded": True,
            },
        )
        m2 = store.get_scar_exposure_metrics(
            scar_ids=["SCAR-PACK-DEMO-0001"], tier="all"
        )
        self.assertEqual(m2[("SCAR-PACK-DEMO-0001", "pack-local")]["nExposed"], 2)

        # Active Git ticket session in .workflow/state/10_ticket.json must NOT record standalone exposures.
        state_dir = os.path.join(ws, ".workflow", "state")
        os.makedirs(state_dir, exist_ok=True)
        with open(
            os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
        ) as fh:
          json.dump({"ticket_id": "GH-886", "title": "Active Ticket"}, fh)
        with open(
            os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
        ) as fh:
          json.dump({"target": "T30", "status": "ACTIVE"}, fh)

        mcp_server.reset_standalone_mcp_session_id("ticket-session-should-skip")
        mcp_server.handle_tools_call(
            4,
            "workflow_query_scars",
            {
                "workspaceDir": ws,
                "application": "demo",
                "query": "destructive",
                "refreshLoaded": True,
            },
        )
        m3 = store.get_scar_exposure_metrics(
            scar_ids=["SCAR-PACK-DEMO-0001"], tier="all"
        )
        self.assertEqual(m3[("SCAR-PACK-DEMO-0001", "pack-local")]["nExposed"], 2)

        # NBO-3: Terminal COMPLETE or CANCELED ticket state resumes standalone telemetry.
        with open(
            os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
        ) as fh:
          json.dump({"target": "T90", "status": "COMPLETE"}, fh)
        mcp_server.reset_standalone_mcp_session_id("post-complete-session")
        mcp_server.handle_tools_call(
            5,
            "workflow_query_scars",
            {
                "workspaceDir": ws,
                "application": "demo",
                "query": "destructive",
                "refreshLoaded": True,
            },
        )
        m4 = store.get_scar_exposure_metrics(
            scar_ids=["SCAR-PACK-DEMO-0001"], tier="all"
        )
        self.assertEqual(m4[("SCAR-PACK-DEMO-0001", "pack-local")]["nExposed"], 3)

      # BLOCKER-1: MAKEFLOW_DISABLE_STANDALONE_TELEMETRY=1 suppresses standalone writes completely.
      disabled_home = os.path.join(tmp_dir, "disabled_home")
      os.makedirs(disabled_home, exist_ok=True)
      with mock.patch.dict(
          os.environ,
          {
              "HOME": disabled_home,
              "MAKEFLOW_DISABLE_STANDALONE_TELEMETRY": "1",
          },
          clear=False,
      ):
        mcp_server.reset_standalone_mcp_session_id("disabled-session")
        mcp_server.handle_tools_call(
            6,
            "workflow_query_scars",
            {
                "workspaceDir": ws,
                "application": "demo",
                "query": "destructive",
                "refreshLoaded": True,
            },
        )
        disabled_tel_db = resolve_telemetry_db_path(home_dir=disabled_home)
        self.assertFalse(os.path.exists(disabled_tel_db))

  def test_scar_pack_automation_candidates_fails_cleanly_when_compiled_db_missing(self):
    """NBO-3: scar_pack.py automation-candidates raises actionable error if scars_registry.db is absent."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pack_dir = _create_test_pack(tmp_dir, "unbuilt-pack")
      os.unlink(os.path.join(pack_dir, "scars_registry.db"))
      out = io.StringIO()
      err = io.StringIO()
      rc = ScarPackScript().execute(
          ["automation-candidates", pack_dir, "--home", tmp_dir],
          stdout=out,
          stderr=err,
      )
      self.assertNotEqual(rc, 0)
      self.assertIn("scar_pack.py build", err.getvalue())


if __name__ == "__main__":
  unittest.main()

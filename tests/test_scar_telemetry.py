"""Hermetic behavioral tests for user-local scar_telemetry.db, soak/stats CLI, and plain-English T90 briefing (GH-394)."""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.config.agent_paths import (
    SUPPORTED_AGENTS,
    AgentPathProfile,
    AgentPathRegistry,
)


class TestAgentTelemetryPaths(unittest.TestCase):
  """Tests cross-agent telemetry_db_path registration across all six supported agents (GH-394)."""

  def test_all_six_agents_expose_telemetry_db_path_beside_scars_db_path(self) -> None:
    """GH-394: Every supported agent profile resolves scar_telemetry.db beside scars_registry.db."""
    with tempfile.TemporaryDirectory() as fake_home:
      registry = AgentPathRegistry(home_dir=fake_home)
      for agent_name in SUPPORTED_AGENTS:
        with self.subTest(agent=agent_name):
          profile = registry.get_profile(agent_name)
          expected_telemetry = os.path.join(
              profile.plugin_data_dir, "scar_telemetry.db"
          )
          self.assertEqual(profile.telemetry_db_path, expected_telemetry)
          self.assertEqual(
              os.path.dirname(profile.telemetry_db_path),
              os.path.dirname(profile.scars_db_path),
          )

      ordered = registry.telemetry_db_paths(active_agent="claude")
      self.assertEqual(len(ordered), 7)
      self.assertEqual(
          ordered[0],
          os.path.join(
              fake_home, ".claude", "plugin_data", "makeflow", "scar_telemetry.db"
          ),
      )

      summary = registry.to_dict(agent="codex", workspace_dir=fake_home)
      self.assertEqual(
          summary["userTelemetryDbPath"],
          os.path.join(
              fake_home, ".codex", "plugin_data", "makeflow", "scar_telemetry.db"
          ),
      )
      for agent_name in SUPPORTED_AGENTS:
        self.assertEqual(
            summary["allAgents"][agent_name]["telemetryDbPath"],
            registry.get_profile(agent_name).telemetry_db_path,
        )

      # Additive backward-compatibility: 4-arg AgentPathProfile defaults telemetry_db_path to ""
      minimal_profile = AgentPathProfile(
          "gemini", "/tmp/data", "/tmp/data/config.json", "/tmp/data/scars_registry.db"
      )
      self.assertEqual(minimal_profile.telemetry_db_path, "")


def _write_json(path: str, payload: dict) -> None:
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    json.dump(payload, fh, indent=2)


class TestScarTelemetryStoreAndCloseoutIngestion(unittest.TestCase):
  """Tests scar_telemetry.db schema, idempotent ingestion, and scar_miner.py closeout hook (GH-394)."""

  def test_telemetry_store_schema_and_idempotent_receipt_ingestion(self) -> None:
    """GH-394: ScarTelemetryStore creates all three tables and ingests receipts idempotently."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import (
        ScarTelemetryStore,
        compute_repo_fingerprint,
        read_makeflow_version,
    )

    telemetry_mod_path = os.path.join(REPO_ROOT, "lib", "scars", "telemetry.py")
    with open(telemetry_mod_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))

    self.assertTrue(read_makeflow_version(REPO_ROOT))

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "scar_telemetry.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo_a"))
      self.assertEqual(len(fp), 64)
      self.assertNotIn("repo_a", fp)

      receipt = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-394",
          disposition="saved",
          reason="Saved one real model trap.",
          regret_signal_count=2,
          axis_triage=(
              {
                  "axis": "axis1",
                  "disposition": "saved",
                  "reason": "Saved local scar.",
              },
          ),
          saved_scar_ids=("SCAR-LOCAL-DB-0001",),
          automated_scar_ids=(),
          scars_exposed=(
              {
                  "scarId": "SCAR-WIRE-0001",
                  "sourceTier": "bundled",
                  "exposureKind": "queried",
              },
              {
                  "scarId": "SCAR-PROC-102",
                  "sourceTier": "core-md",
                  "exposureKind": "cited",
              },
              {
                  "scarId": "SCAR-HCI-08",
                  "sourceTier": "core-md",
                  "exposureKind": "triggered",
              },
              {
                  "scarId": "SCAR-LOCAL-DB-0001",
                  "sourceTier": "project",
                  "exposureKind": "queried",
              },
          ),
          critic_rounds=2,
          critic_blockers=1,
          bot_findings_accepted=1,
          retracted_premise_bounces=0,
          tdd_forensic_anomalies=0,
          sealed_at="2026-12-05T23:00:00Z",
      )

      first = store.ingest_receipt(
          receipt, repo_fingerprint=fp, makeflow_version="0.0.1"
      )
      self.assertEqual(first["ticketId"], "GH-394")
      self.assertEqual(first["exposuresRecorded"], 4)
      self.assertEqual(first["axisEventsRecorded"], 1)

      # Re-ingesting the same ticket for the same repo must stay idempotent
      second = store.ingest_receipt(
          receipt, repo_fingerprint=fp, makeflow_version="0.0.1"
      )
      self.assertEqual(second["runId"], first["runId"])

      conn = sqlite3.connect(db_path)
      try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cur.fetchall()}
        self.assertTrue(
            {"meta", "ticket_runs", "scar_exposures", "axis_events"}.issubset(
                tables
            )
        )
        cur.execute("PRAGMA table_info(ticket_runs)")
        run_cols = {row[1] for row in cur.fetchall()}
        self.assertTrue(
            {
                "run_id",
                "repo_fingerprint",
                "ticket_id",
                "makeflow_version",
                "completed_at",
                "critic_rounds",
                "critic_blockers",
                "bot_findings_accepted",
                "soak_status",
                "soak_invariant",
                "soak_updated_at",
            }.issubset(run_cols)
        )
        cur.execute("SELECT COUNT(*) FROM ticket_runs")
        self.assertEqual(cur.fetchone()[0], 1)
        cur.execute("SELECT COUNT(*) FROM scar_exposures")
        self.assertEqual(cur.fetchone()[0], 4)
        cur.execute("SELECT COUNT(*) FROM axis_events")
        self.assertEqual(cur.fetchone()[0], 1)
        cur.execute("SELECT soak_status, critic_rounds, critic_blockers, bot_findings_accepted FROM ticket_runs")
        self.assertEqual(cur.fetchone(), ("pending", 2, 1, 1))
      finally:
        conn.close()

  def test_scar_miner_closeout_ingests_receipt_into_user_telemetry_db(self) -> None:
    """GH-394: scripts/scar_miner.py closeout automatically ingests receipt into scar_telemetry.db."""
    from lib.scars.miner import ScarMinerScript

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(state_dir, exist_ok=True)

      _write_json(os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-555"})
      _write_json(
          os.path.join(state_dir, "loaded_scars.json"),
          {"ticketId": "GH-555", "loadedIds": ["SCAR-WIRE-0001", "SCAR-USER-API-0002"]},
      )

      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--agent",
              "claude",
              "--no-scars",
              "--reason",
              "Zero blockers and zero findings.",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      payload = json.loads(out.getvalue())
      expected_db = os.path.join(
          fake_home, ".claude", "plugin_data", "makeflow", "scar_telemetry.db"
      )
      self.assertTrue(payload["telemetryIngested"])
      self.assertEqual(payload["telemetryDbPath"], expected_db)
      self.assertTrue(os.path.isfile(expected_db))

      conn = sqlite3.connect(expected_db)
      try:
        cur = conn.cursor()
        cur.execute("SELECT ticket_id, soak_status FROM ticket_runs")
        self.assertEqual(cur.fetchall(), [("GH-555", "pending")])
        cur.execute(
            "SELECT scar_id, source_tier, exposure_kind FROM scar_exposures ORDER BY scar_id"
        )
        self.assertEqual(
            cur.fetchall(),
            [
                ("SCAR-USER-API-0002", "user", "queried"),
                ("SCAR-WIRE-0001", "bundled", "queried"),
            ],
        )
      finally:
        conn.close()


class TestMaintainScarsSoakAndStats(unittest.TestCase):
  """Tests scripts/maintain_scars.py soak and stats subcommands (GH-394)."""

  def test_soak_updates_without_dirtying_repo_and_stats_rolls_up_cross_repo_tiers(
      self,
  ) -> None:
    """GH-394: maintain_scars soak updates W_soak and stats aggregates N_exposed, Axis rates, and zero-exposure scars."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.db import upsert_scar
    from lib.scars.maintenance import MaintainScarsScript
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      repo_a = os.path.join(tmp_root, "repo_alpha")
      repo_b = os.path.join(tmp_root, "repo_beta")
      plugin_root = os.path.join(tmp_root, "plugin")
      for directory in (fake_home, repo_a, repo_b, plugin_root):
        os.makedirs(directory, exist_ok=True)

      # Seed fake Tier 1a Markdown spokes and bundled SQLite catalog
      spokes_dir = os.path.join(
          plugin_root, "skills", "makeflow", "references", "scars"
      )
      os.makedirs(spokes_dir, exist_ok=True)
      with open(os.path.join(spokes_dir, "process.md"), "w", encoding="utf-8") as fh:
        fh.write("### SCAR-PROC-0102: Human Declaration Authority\n### SCAR-GIT-0025: Destructive Guards\n")
      bundled_db = os.path.join(
          plugin_root, "skills", "makeflow", "data", "scars_registry.db"
      )
      for sid in ("SCAR-WIRE-0001", "SCAR-ARCH-0022"):
        upsert_scar(
            bundled_db,
            {
                "id": sid,
                "title": f"Title {sid}",
                "category": "ARCH",
                "wound": "Sample wound.",
                "trap": "Sample trap.",
                "reflex": "Sample reflex.",
                "socratic_probe": "Did you check the schema?",
                "source": "upstream",
            },
        )

      telemetry_db = os.path.join(
          fake_home, ".gemini", "antigravity-cli", "plugin_data", "makeflow", "scar_telemetry.db"
      )
      store = ScarTelemetryStore(telemetry_db)
      fp_a = compute_repo_fingerprint(repo_a)
      fp_b = compute_repo_fingerprint(repo_b)

      r1 = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-100",
          disposition="no_scars",
          reason="Clean run.",
          regret_signal_count=0,
          scars_exposed=(
              {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              {"scarId": "SCAR-PROC-0102", "sourceTier": "core-md", "exposureKind": "cited"},
              {"scarId": "SCAR-LOCAL-DB-0001", "sourceTier": "project", "exposureKind": "queried"},
          ),
          critic_rounds=1,
          critic_blockers=0,
          bot_findings_accepted=0,
          sealed_at="2026-12-05T10:00:00Z",
      )
      r2 = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-200",
          disposition="dismissed",
          reason="Harness hook bug.",
          regret_signal_count=1,
          axis_triage=(
              {"axis": "axis3b", "disposition": "dismissed", "reason": "Harness bug"},
          ),
          scars_exposed=(
              {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
          ),
          critic_rounds=2,
          critic_blockers=1,
          bot_findings_accepted=0,
          sealed_at="2026-12-05T12:00:00Z",
      )
      store.ingest_receipt(r1, repo_fingerprint=fp_a, makeflow_version="0.0.1")
      store.ingest_receipt(r2, repo_fingerprint=fp_b, makeflow_version="0.0.1")

      # 1. soak updates GH-100 to healthy without touching repo_a filesystem
      out, err = io.StringIO(), io.StringIO()
      rc = MaintainScarsScript().execute(
          args=[
              "soak",
              "--ticket",
              "GH-100",
              "--workspace",
              repo_a,
              "--status",
              "healthy",
              "--invariant",
              "Zero regressions over 7-day soak",
              "--telemetry-db",
              telemetry_db,
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      soak_res = json.loads(out.getvalue())
      self.assertEqual(soak_res["soakStatus"], "healthy")
      self.assertEqual(soak_res["soakInvariant"], "Zero regressions over 7-day soak")
      self.assertEqual(os.listdir(repo_a), [])

      # 2. soak updates GH-200 to hotfix
      out2, err2 = io.StringIO(), io.StringIO()
      rc2 = MaintainScarsScript().execute(
          args=[
              "soak",
              "--ticket",
              "GH-200",
              "--workspace",
              repo_b,
              "--status",
              "hotfix",
              "--telemetry-db",
              telemetry_db,
          ],
          stdout=out2,
          stderr=err2,
      )
      self.assertEqual(rc2, 0, msg=err2.getvalue())

      # 3. stats --tier bundled rolls up across both repos and reports zero-exposure scars
      out_s, err_s = io.StringIO(), io.StringIO()
      rc_s = MaintainScarsScript().execute(
          args=[
              "stats",
              "--tier",
              "bundled",
              "--telemetry-db",
              telemetry_db,
              "--plugin-root",
              plugin_root,
              "--home",
              fake_home,
          ],
          stdout=out_s,
          stderr=err_s,
      )
      self.assertEqual(rc_s, 0, msg=err_s.getvalue())
      stats = json.loads(out_s.getvalue())
      self.assertEqual(stats["tier"], "bundled")
      self.assertEqual(stats["summary"]["totalRuns"], 2)
      self.assertEqual(stats["summary"]["soakOutcomes"]["healthy"], 1)
      self.assertEqual(stats["summary"]["soakOutcomes"]["hotfix"], 1)
      self.assertEqual(stats["summary"]["axis3bCount"], 1)

      self.assertEqual(len(stats["scars"]), 1)
      wire_stat = stats["scars"][0]
      self.assertEqual(wire_stat["scarId"], "SCAR-WIRE-0001")
      self.assertEqual(wire_stat["nExposed"], 2)
      self.assertEqual(wire_stat["soakHealthy"], 1)
      self.assertEqual(wire_stat["soakHotfix"], 1)
      self.assertEqual(wire_stat["axis1Regressions"], 1)
      self.assertEqual(wire_stat["axis1FailureRate"], 0.5)
      self.assertEqual(wire_stat["axis3bCount"], 1)

      self.assertEqual(
          stats["zeroExposureScars"],
          [{"scarId": "SCAR-ARCH-0022", "sourceTier": "bundled"}],
      )

      # 4. stats --tier core-md isolates Tier 1a Markdown spokes
      out_md, err_md = io.StringIO(), io.StringIO()
      rc_md = MaintainScarsScript().execute(
          args=[
              "stats",
              "--tier",
              "core-md",
              "--telemetry-db",
              telemetry_db,
              "--plugin-root",
              plugin_root,
              "--home",
              fake_home,
          ],
          stdout=out_md,
          stderr=err_md,
      )
      self.assertEqual(rc_md, 0, msg=err_md.getvalue())
      md_stats = json.loads(out_md.getvalue())
      self.assertEqual([s["scarId"] for s in md_stats["scars"]], ["SCAR-PROC-0102"])
      self.assertEqual(
          md_stats["zeroExposureScars"],
          [{"scarId": "SCAR-GIT-0025", "sourceTier": "core-md"}],
      )

      # 5. Unknown ticket soak fails cleanly
      out_bad, err_bad = io.StringIO(), io.StringIO()
      rc_bad = MaintainScarsScript().execute(
          args=[
              "soak",
              "--ticket",
              "GH-99999",
              "--status",
              "healthy",
              "--telemetry-db",
              telemetry_db,
          ],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertNotEqual(rc_bad, 0)


class TestPlainEnglishTarget90Briefing(unittest.TestCase):
  """Tests plain-English Target 90 review briefing template and jargon-free glossary (GH-394)."""

  def test_audit_renders_numbered_per_item_plain_english_briefing_without_jargon(
      self,
  ) -> None:
    """GH-394: audit emits numbered per-item breakdown and plain-English glossary without D < N * C or regret signals."""
    from lib.scars.closeout import (
        PLAIN_LANGUAGE_TRI_AXIS,
        audit_target90_state,
        render_target90_briefing,
    )
    from lib.scars.miner import ScarMinerScript

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _write_json(os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-402"})
      _write_json(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          {
              "round": 1,
              "verdict": "REJECTED",
              "blockers": [
                  {
                      "id": "BLOCKER-1",
                      "pillar": "Architecture",
                      "location": "lib/gates/intake_gates.py:44",
                      "wound": "Release intake deleted an active Target 90 closeout receipt.",
                      "trap": "Assumed release-intake only runs after finish.",
                      "diagnostic_invariant": "Preserve active Target 90 receipts during release-intake.",
                  },
                  {
                      "id": "BLOCKER-2",
                      "pillar": "Verification",
                      "location": "lib/guards/turn_boundary.py:88",
                      "wound": "System prompt injection was treated as human approval.",
                      "trap": "Matched USER_INPUT without filtering SYSTEM source.",
                      "diagnostic_invariant": "Reject USER_INPUT records with source == SYSTEM.",
                  },
              ],
              "non_blocking_observations": [],
          },
      )
      _write_json(
          os.path.join(state_dir, "70_bot_triage.json"),
          {
              "hosting_mode": "GITHUB",
              "pr_number": 406,
              "ci_status": "PASSING",
              "quiescence_satisfied": True,
              "checks": [{"name": "ci", "status": "SUCCESS", "details": "ok"}],
              "findings": [
                  {
                      "source": "copilot",
                      "location": "lib/scars/closeout.py:120",
                      "summary": "Missing version validation on loaded receipt.",
                      "action": "Accept",
                      "rationale": "Added schemaVersion check.",
                      "resolved": True,
                  }
              ],
              "ready_to_land": True,
          },
      )

      report = audit_target90_state(state_dir)
      data = report.to_dict()
      self.assertIn("humanBriefingTemplate", data)
      self.assertIn("plainLanguageOptions", data)
      self.assertEqual(set(PLAIN_LANGUAGE_TRI_AXIS.keys()), {"axis1", "axis2", "axis3a", "axis3b"})

      briefing = render_target90_briefing(report)
      self.assertEqual(briefing, data["humanBriefingTemplate"])
      self.assertIn("GH-402", briefing)
      self.assertIn("### 1.", briefing)
      self.assertIn("### 2.", briefing)
      self.assertIn("### 3.", briefing)
      self.assertIn("lib/gates/intake_gates.py:44", briefing)
      self.assertIn("lib/guards/turn_boundary.py:88", briefing)
      self.assertIn("lib/scars/closeout.py:120", briefing)
      self.assertIn("automated", briefing.lower())
      self.assertIn("Makeflow", briefing)
      self.assertNotIn("D < N * C", briefing)
      self.assertNotIn("regret signal", briefing.lower())

      # CLI --format markdown emits the briefing directly
      out_md, err_md = io.StringIO(), io.StringIO()
      rc_md = ScarMinerScript().execute(
          args=["audit", "--workspace", ws_dir, "--format", "markdown"],
          stdout=out_md,
          stderr=err_md,
      )
      self.assertEqual(rc_md, 0, msg=err_md.getvalue())
      self.assertEqual(out_md.getvalue().strip(), briefing.strip())
      self.assertNotIn("asking the user", briefing.lower())

  def test_round1_remediation_telemetry_lifecycle_tier_isolation_and_edge_cases(
      self,
  ) -> None:
    """GH-394 Round 1 remediation: tests soak preservation, multi-repo collision, record_axis_event, dormant/graduated zero-exposure exclusion, anonymous run IDs, tier-disjoint stats, absent DB, and zero-issue briefing."""
    from lib.scars.closeout import (
        CloseoutAuditReport,
        ScarMiningReceipt,
        render_target90_briefing,
    )
    from lib.scars.db import upsert_scar
    from lib.scars.telemetry import (
        ScarTelemetryStore,
        collect_known_scars_by_tier,
        compute_repo_fingerprint,
    )

    with tempfile.TemporaryDirectory() as tmp_root:
      # 1. Absent telemetry DB returns clean zero summary + zero-exposure scars
      absent_db = os.path.join(tmp_root, "never_created.db")
      absent_stats = ScarTelemetryStore(absent_db).compute_stats(
          tier="bundled",
          known_scars_by_tier={"bundled": ["SCAR-WIRE-0001"]},
      )
      self.assertEqual(absent_stats["summary"]["totalRuns"], 0)
      self.assertEqual(
          absent_stats["zeroExposureScars"],
          [{"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled"}],
      )

      # 2. Soak preservation across closeout re-ingest + effective soakInvariant return (NBO-1)
      db_path = os.path.join(tmp_root, "scar_telemetry.db")
      store = ScarTelemetryStore(db_path)
      fp_a = compute_repo_fingerprint(os.path.join(tmp_root, "repo_a"))
      fp_b = compute_repo_fingerprint(os.path.join(tmp_root, "repo_b"))

      receipt_a = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-10",
          disposition="no_scars",
          reason="Clean run.",
          regret_signal_count=0,
          scars_exposed=(
              {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
          ),
          sealed_at="2026-12-05T10:00:00Z",
      )
      res_a = store.ingest_receipt(receipt_a, repo_fingerprint=fp_a, makeflow_version="0.0.1")
      store.update_soak(
          ticket_id="GH-10",
          repo_fingerprint=fp_a,
          soak_status="healthy",
          soak_invariant="Zero errors after 7d",
      )
      # Re-ingesting must preserve soak_status and soak_invariant
      store.ingest_receipt(receipt_a, repo_fingerprint=fp_a, makeflow_version="0.0.1")
      upd_no_inv = store.update_soak(
          ticket_id="GH-10",
          repo_fingerprint=fp_a,
          soak_status="hotfix",
      )
      self.assertEqual(upd_no_inv["soakStatus"], "hotfix")
      self.assertEqual(upd_no_inv["soakInvariant"], "Zero errors after 7d")

      # 3. Multi-repo ticket collision without repo_fingerprint/run_id raises ValueError
      store.ingest_receipt(receipt_a, repo_fingerprint=fp_b, makeflow_version="0.0.1")
      with self.assertRaises(ValueError):
        store.update_soak(ticket_id="GH-10", soak_status="healthy")

      # 4. record_axis_event validation + tier-disjoint attribution (SCAR-LOCAL-DATA-0002)
      with self.assertRaises(ValueError):
        store.record_axis_event(run_id="missing", axis="axis1", disposition="saved")
      with self.assertRaises(ValueError):
        store.record_axis_event(run_id=res_a["runId"], axis="bad", disposition="saved")
      with self.assertRaises(ValueError):
        store.record_axis_event(run_id=res_a["runId"], axis="axis1", disposition="bad")
      with self.assertRaisesRegex(ValueError, "Invalid disposition 'graduated'"):
        store.record_axis_event(
            run_id=res_a["runId"], axis="axis1", disposition="graduated"
        )

      # Ingest a run that exposes SCAR-WIRE-0001 in bundled AND project tiers, with axis1 event ONLY on project tier
      fp_c = compute_repo_fingerprint(os.path.join(tmp_root, "repo_c"))
      receipt_c = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-20",
          disposition="no_scars",
          reason="Clean.",
          regret_signal_count=0,
          scars_exposed=(
              {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              {"scarId": "SCAR-WIRE-0001", "sourceTier": "project", "exposureKind": "queried"},
          ),
          sealed_at="2026-12-05T11:00:00Z",
      )
      res_c = store.ingest_receipt(receipt_c, repo_fingerprint=fp_c, makeflow_version="0.0.1")
      store.record_axis_event(
          run_id=res_c["runId"],
          axis="axis1",
          disposition="saved",
          scar_id="SCAR-WIRE-0001",
          source_tier="project",
      )
      # Use a fresh store to assert exact tier isolation cleanly
      tier_db = os.path.join(tmp_root, "tier_isolation.db")
      tier_store = ScarTelemetryStore(tier_db)
      rc_iso = tier_store.ingest_receipt(receipt_c, repo_fingerprint=fp_c, makeflow_version="0.0.1")
      tier_store.record_axis_event(
          run_id=rc_iso["runId"],
          axis="axis1",
          disposition="saved",
          scar_id="SCAR-WIRE-0001",
          source_tier="project",
      )
      iso_stats = tier_store.compute_stats(tier="all")
      by_key = {(s["scarId"], s["sourceTier"]): s for s in iso_stats["scars"]}
      self.assertEqual(by_key[("SCAR-WIRE-0001", "bundled")]["axis1Regressions"], 0)
      self.assertEqual(by_key[("SCAR-WIRE-0001", "project")]["axis1Regressions"], 1)

      # 5. Anonymous receipts (blank ticket_id) produce distinct run IDs without collision
      anon_1 = ScarMiningReceipt(
          schema_version=1,
          ticket_id="",
          disposition="no_scars",
          reason="Anon 1.",
          regret_signal_count=0,
          sealed_at="2026-12-05T12:00:01Z",
      )
      anon_2 = ScarMiningReceipt(
          schema_version=1,
          ticket_id="",
          disposition="no_scars",
          reason="Anon 2.",
          regret_signal_count=0,
          sealed_at="2026-12-05T12:00:02Z",
      )
      r_a1 = tier_store.ingest_receipt(anon_1, repo_fingerprint=fp_c, makeflow_version="0.0.1")
      r_a2 = tier_store.ingest_receipt(anon_2, repo_fingerprint=fp_c, makeflow_version="0.0.1")
      self.assertNotEqual(r_a1["runId"], r_a2["runId"])

      # 6. Dormant and automated scars (with active = 1) excluded from zeroExposureScars while active and hybrid stay included
      plugin_root = os.path.join(tmp_root, "plugin_lifecycle")
      bundled_db = os.path.join(
          plugin_root, "skills", "makeflow", "data", "scars_registry.db"
      )
      upsert_scar(
          bundled_db,
          {
              "id": "SCAR-ACTIVE-0001",
              "title": "Active Scar",
              "category": "ARCH",
              "wound": "Wound.",
              "trap": "Trap.",
              "reflex": "Reflex.",
              "socratic_probe": "Did you check?",
              "lifecycle": "active",
          },
      )
      upsert_scar(
          bundled_db,
          {
              "id": "SCAR-DORMANT-0002",
              "title": "Dormant Scar",
              "category": "ARCH",
              "wound": "Wound.",
              "trap": "Trap.",
              "reflex": "Reflex.",
              "socratic_probe": "Did you check?",
              "lifecycle": "dormant",
          },
      )
      upsert_scar(
          bundled_db,
          {
              "id": "SCAR-AUTO-0003",
              "title": "Automated Scar",
              "category": "ARCH",
              "wound": "Wound.",
              "trap": "Trap.",
              "reflex": "Reflex.",
              "socratic_probe": "Did you check?",
              "lifecycle": "automated",
              "enforced_by": "lib/guards/ast_scrub.py",
          },
      )
      upsert_scar(
          bundled_db,
          {
              "id": "SCAR-HYBRID-0004",
              "title": "Hybrid Scar",
              "category": "TOOL",
              "wound": "Wound.",
              "trap": "Trap.",
              "reflex": "Reflex.",
              "socratic_probe": "Did you check?",
              "lifecycle": "hybrid",
              "enforced_by": "lib/guards/output_limit_guard.py",
          },
      )
      known = collect_known_scars_by_tier(
          home_dir=tmp_root,
          plugin_root=plugin_root,
      )
      self.assertEqual(known["bundled"], ["SCAR-ACTIVE-0001", "SCAR-HYBRID-0004"])

      legacy_db = os.path.join(tmp_root, "legacy_scars.db")
      lconn = sqlite3.connect(legacy_db)
      try:
        lconn.execute("CREATE TABLE scars (id TEXT PRIMARY KEY)")
        lconn.execute("INSERT INTO scars (id) VALUES ('SCAR-LEGACY-0001')")
        lconn.commit()
      finally:
        lconn.close()
      legacy_known = collect_known_scars_by_tier(
          home_dir=tmp_root,
          plugin_root=plugin_root,
          bundled_db_override=legacy_db,
      )
      self.assertEqual(legacy_known["bundled"], ["SCAR-LEGACY-0001"])

      # 7. Zero-issue plain-English briefing renders cleanly
      empty_report = CloseoutAuditReport(
          ticket_id="GH-999",
          regret_signals=(),
          scars_exposed=(),
          critic_rounds=1,
          critic_blockers=0,
          bot_findings_accepted=0,
          retracted_premise_bounces=0,
          tdd_forensic_anomalies=0,
      )
      zero_brief = render_target90_briefing(empty_report)
      self.assertIn("Zero issues were caught", zero_brief)
      self.assertNotIn("D < N * C", zero_brief)
      self.assertNotIn("regret signal", zero_brief.lower())


class TestFourDigitCoreMdTelemetry(unittest.TestCase):
  """Verifies 4-digit Tier 1a core-md classification and legacy fallback (GH-540)."""

  def test_classify_scar_tier_distinguishes_four_digit_core_md_and_bundled(self) -> None:
    """4-digit Tier 1a IDs classify as core-md while non-spoke 4-digit IDs stay bundled."""
    from lib.scars.telemetry import _classify_scar_tier, collect_known_scars_by_tier

    self.assertEqual(_classify_scar_tier("SCAR-PROC-0102"), "core-md")
    self.assertEqual(_classify_scar_tier("SCAR-TEST-0008"), "core-md")
    self.assertEqual(_classify_scar_tier("SCAR-GIT-0025"), "core-md")
    self.assertEqual(_classify_scar_tier("SCAR-WIRE-0001"), "bundled")
    self.assertEqual(_classify_scar_tier("SCAR-LANG-PYTHON-DB-0001"), "bundled")
    self.assertEqual(_classify_scar_tier("SCAR-LOCAL-DB-0001"), "project")
    self.assertEqual(_classify_scar_tier("SCAR-USER-API-0001"), "user")
    self.assertEqual(_classify_scar_tier("SCAR-CUSTOM-SEC-0001"), "custom")
    # Legacy 2-digit and 3-digit rows from pre-GH-540 telemetry still classify as core-md
    self.assertEqual(_classify_scar_tier("SCAR-PROC-102"), "core-md")
    self.assertEqual(_classify_scar_tier("SCAR-GIT-25"), "core-md")

    with tempfile.TemporaryDirectory() as tmp_root:
      known = collect_known_scars_by_tier(
          home_dir=tmp_root,
          plugin_root=REPO_ROOT,
          bundled_db_override=os.path.join(tmp_root, "missing.db"),
      )
      self.assertIn("SCAR-PROC-0102", known["core-md"])
      self.assertIn("SCAR-TEST-0050", known["core-md"])
      self.assertNotIn("SCAR-PROC-102", known["core-md"])

  def test_read_core_md_scar_ids_rejects_malformed_suffixed_headings(self) -> None:
    """_read_core_md_scar_ids delegates to spoke_parity and ignores suffixed headings."""
    from lib.scars import telemetry

    self.assertFalse(
        hasattr(telemetry, "_CORE_MD_HEADING_RE"),
        "telemetry.py must reuse spoke_parity parser instead of duplicating _CORE_MD_HEADING_RE",
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
      spoke_path = os.path.join(tmp_dir, "process.md")
      with open(spoke_path, "w", encoding="utf-8") as fh:
        fh.write(
            "### SCAR-PROC-0102: Valid Heading\n"
            "### SCAR-PROC-0103-EXTRA: Malformed Suffix Heading\n"
            "### SCAR-PROC-99: Legacy Short Heading\n"
        )
      found = telemetry._read_core_md_scar_ids([spoke_path])
      self.assertEqual(found, {"SCAR-PROC-0102"})


if __name__ == "__main__":
  unittest.main()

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
      self.assertEqual(len(ordered), 8)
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
      # GH-663: unscoped scar_id=None axis3b stays in summary.axis3bCount, not per-scar
      self.assertEqual(wire_stat["axis3bCount"], 0)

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


class TestCollidingScarTelemetryKeying(unittest.TestCase):
  """Verifies collision-safe telemetry exposure and axis attribution across core-md and bundled tiers (GH-571)."""

  def test_single_tier_bundled_colliding_scar_attributes_axis_triage_and_automated_to_bundled(
      self,
  ) -> None:
    """GH-571: Single-tier bundled colliding scar attributes axis_triage, automated_scar_ids, and citations to bundled."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "scar_telemetry.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))

      receipt = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-571",
          disposition="automated",
          reason="Automated bundled colliding scar.",
          regret_signal_count=2,
          axis_triage=(
              {
                  "candidateIndex": 1,
                  "axis": "axis1",
                  "disposition": "automated",
                  "scarId": "SCAR-ARCH-0005",
                  "reason": "Automated bundled scar.",
              },
              {
                  "candidateIndex": 2,
                  "axis": "axis3a",
                  "disposition": "dismissed",
                  "scarId": "SCAR-ARCH-0005",
                  "reason": "Local fixture issue.",
              },
          ),
          automated_scar_ids=("SCAR-ARCH-0005",),
          scars_exposed=(
              {
                  "scarId": "SCAR-ARCH-0005",
                  "sourceTier": "bundled",
                  "exposureKind": "queried",
              },
          ),
          sealed_at="2026-12-19T17:00:00Z",
      )

      store.ingest_receipt(
          receipt,
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
          cited_scar_ids=("SCAR-ARCH-0005",),
      )

      conn = sqlite3.connect(db_path)
      try:
        cur = conn.cursor()
        cur.execute(
            "SELECT scar_id, source_tier, exposure_kind FROM scar_exposures "
            "ORDER BY scar_id, source_tier, exposure_kind"
        )
        self.assertEqual(
            cur.fetchall(),
            [
                ("SCAR-ARCH-0005", "bundled", "cited"),
                ("SCAR-ARCH-0005", "bundled", "queried"),
            ],
        )
        cur.execute(
            "SELECT scar_id, source_tier, axis, disposition FROM axis_events "
            "ORDER BY axis, disposition"
        )
        self.assertEqual(
            cur.fetchall(),
            [
                ("SCAR-ARCH-0005", "bundled", "axis1", "automated"),
                ("SCAR-ARCH-0005", "bundled", "axis3a", "dismissed"),
            ],
        )
      finally:
        conn.close()

      stats = store.compute_stats(tier="all")
      by_key = {(row["scarId"], row["sourceTier"]): row for row in stats["scars"]}
      self.assertEqual(set(by_key.keys()), {("SCAR-ARCH-0005", "bundled")})
      self.assertEqual(by_key[("SCAR-ARCH-0005", "bundled")]["nExposed"], 1)
      self.assertEqual(by_key[("SCAR-ARCH-0005", "bundled")]["nCited"], 1)
      self.assertEqual(by_key[("SCAR-ARCH-0005", "bundled")]["axis1Regressions"], 1)
      self.assertEqual(by_key[("SCAR-ARCH-0005", "bundled")]["axis3aCount"], 1)

  def test_dual_tier_colliding_scar_honors_explicit_tier_nulls_ambiguous_and_is_order_independent(
      self,
  ) -> None:
    """GH-571: Dual-tier collision honors explicit sourceTier, stores NULL when omitted, and ignores exposure ordering."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    exposed_bundled_first = (
        {"scarId": "SCAR-ARCH-0005", "sourceTier": "bundled", "exposureKind": "queried"},
        {"scarId": "SCAR-ARCH-0005", "sourceTier": "core-md", "exposureKind": "triggered"},
    )
    exposed_core_first = (
        {"scarId": "SCAR-ARCH-0005", "sourceTier": "core-md", "exposureKind": "triggered"},
        {"scarId": "SCAR-ARCH-0005", "sourceTier": "bundled", "exposureKind": "queried"},
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))
      results = []
      for label, exposed_seq in (
          ("bundled_first", exposed_bundled_first),
          ("core_first", exposed_core_first),
      ):
        db_path = os.path.join(tmp_dir, f"{label}.db")
        store = ScarTelemetryStore(db_path)
        receipt = ScarMiningReceipt(
            schema_version=1,
            ticket_id="GH-571",
            disposition="automated",
            reason="Dual-tier collision triage.",
            regret_signal_count=3,
            axis_triage=(
                {
                    "candidateIndex": 1,
                    "axis": "axis1",
                    "disposition": "automated",
                    "scarId": "SCAR-ARCH-0005",
                    "sourceTier": "bundled",
                    "reason": "Automated bundled scar.",
                },
                {
                    "candidateIndex": 2,
                    "axis": "axis3b",
                    "disposition": "dismissed",
                    "scarId": "SCAR-ARCH-0005",
                    "sourceTier": "core-md",
                    "reason": "Harness bug on core-md hook.",
                },
                {
                    "candidateIndex": 3,
                    "axis": "axis2",
                    "disposition": "dismissed",
                    "scarId": "SCAR-ARCH-0005",
                    "reason": "Untiered slip.",
                },
            ),
            automated_scar_ids=("SCAR-ARCH-0005",),
            scars_exposed=exposed_seq,
            sealed_at="2026-12-19T17:05:00Z",
        )
        store.ingest_receipt(
            receipt,
            repo_fingerprint=fp,
            makeflow_version="1.0.0",
            cited_scar_ids=("SCAR-ARCH-0005",),
        )
        conn = sqlite3.connect(db_path)
        try:
          cur = conn.cursor()
          cur.execute(
              "SELECT scar_id, source_tier, exposure_kind FROM scar_exposures "
              "ORDER BY scar_id, source_tier, exposure_kind"
          )
          exp_rows = cur.fetchall()
          cur.execute(
              "SELECT scar_id, source_tier, axis, disposition FROM axis_events "
              "ORDER BY axis, disposition, COALESCE(source_tier, '')"
          )
          ax_rows = cur.fetchall()
        finally:
          conn.close()
        stats = store.compute_stats(tier="all")
        results.append((exp_rows, ax_rows, stats["scars"]))

      expected_exposures = [
          ("SCAR-ARCH-0005", "bundled", "queried"),
          ("SCAR-ARCH-0005", "core-md", "triggered"),
      ]
      expected_axis = [
          ("SCAR-ARCH-0005", "bundled", "axis1", "automated"),
          ("SCAR-ARCH-0005", None, "axis2", "dismissed"),
          ("SCAR-ARCH-0005", "core-md", "axis3b", "dismissed"),
      ]
      for exp_rows, ax_rows, scar_stats in results:
        self.assertEqual(exp_rows, expected_exposures)
        self.assertEqual(ax_rows, expected_axis)
        by_key = {(row["scarId"], row["sourceTier"]): row for row in scar_stats}
        self.assertEqual(by_key[("SCAR-ARCH-0005", "bundled")]["nExposed"], 1)
        self.assertEqual(by_key[("SCAR-ARCH-0005", "bundled")]["nTriggered"], 0)
        self.assertEqual(by_key[("SCAR-ARCH-0005", "bundled")]["axis1Regressions"], 1)
        self.assertEqual(by_key[("SCAR-ARCH-0005", "bundled")]["axis3bCount"], 0)
        self.assertEqual(by_key[("SCAR-ARCH-0005", "core-md")]["nExposed"], 1)
        self.assertEqual(by_key[("SCAR-ARCH-0005", "core-md")]["nTriggered"], 1)
        self.assertEqual(by_key[("SCAR-ARCH-0005", "core-md")]["axis1Regressions"], 0)
        self.assertEqual(by_key[("SCAR-ARCH-0005", "core-md")]["axis3bCount"], 1)

      self.assertEqual(results[0], results[1])

  def test_dual_tier_explicit_same_disposition_axis_triage_entries_are_both_recorded(
      self,
  ) -> None:
    """GH-571: Distinct explicit sourceTier entries sharing (disposition, scarId) are not collapsed."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "dual_same_disp.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))
      receipt = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-571",
          disposition="automated",
          reason="Both tiers explicitly triaged.",
          regret_signal_count=2,
          axis_triage=(
              {
                  "candidateIndex": 1,
                  "axis": "axis1",
                  "disposition": "automated",
                  "scarId": "SCAR-ARCH-0005",
                  "sourceTier": "bundled",
              },
              {
                  "candidateIndex": 2,
                  "axis": "axis1",
                  "disposition": "automated",
                  "scarId": "SCAR-ARCH-0005",
                  "sourceTier": "core-md",
              },
          ),
          automated_scar_ids=("SCAR-ARCH-0005",),
          scars_exposed=(
              {"scarId": "SCAR-ARCH-0005", "sourceTier": "bundled", "exposureKind": "queried"},
              {"scarId": "SCAR-ARCH-0005", "sourceTier": "core-md", "exposureKind": "triggered"},
          ),
          sealed_at="2026-12-19T17:10:00Z",
      )
      store.ingest_receipt(receipt, repo_fingerprint=fp, makeflow_version="1.0.0")
      conn = sqlite3.connect(db_path)
      try:
        cur = conn.cursor()
        cur.execute(
            "SELECT scar_id, source_tier, axis, disposition FROM axis_events "
            "ORDER BY source_tier"
        )
        self.assertEqual(
            cur.fetchall(),
            [
                ("SCAR-ARCH-0005", "bundled", "axis1", "automated"),
                ("SCAR-ARCH-0005", "core-md", "axis1", "automated"),
            ],
        )
      finally:
        conn.close()

  def test_record_axis_event_consults_run_exposures_when_source_tier_omitted(
      self,
  ) -> None:
    """GH-571: record_axis_event resolves single exposed tier, NULLs ambiguous collisions, and falls back when unexposed."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "record_axis.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))

      r_single = store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-571-A",
              disposition="no_scars",
              reason="Single bundled exposure.",
              regret_signal_count=0,
              scars_exposed=(
                  {"scarId": "SCAR-ARCH-0005", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-19T17:11:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      r_dual = store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-571-B",
              disposition="no_scars",
              reason="Dual tier collision.",
              regret_signal_count=0,
              scars_exposed=(
                  {"scarId": "SCAR-ARCH-0005", "sourceTier": "bundled", "exposureKind": "queried"},
                  {"scarId": "SCAR-ARCH-0005", "sourceTier": "core-md", "exposureKind": "triggered"},
              ),
              sealed_at="2026-12-19T17:12:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      r_none = store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-571-C",
              disposition="no_scars",
              reason="No exposure.",
              regret_signal_count=0,
              scars_exposed=(),
              sealed_at="2026-12-19T17:13:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )

      ev_single = store.record_axis_event(
          run_id=r_single["runId"],
          axis="axis1",
          disposition="dismissed",
          scar_id="SCAR-ARCH-0005",
      )
      ev_dual = store.record_axis_event(
          run_id=r_dual["runId"],
          axis="axis1",
          disposition="dismissed",
          scar_id="SCAR-ARCH-0005",
      )
      ev_none = store.record_axis_event(
          run_id=r_none["runId"],
          axis="axis1",
          disposition="dismissed",
          scar_id="SCAR-ARCH-0005",
      )
      self.assertEqual(ev_single["sourceTier"], "bundled")
      self.assertIsNone(ev_dual["sourceTier"])
      self.assertEqual(ev_none["sourceTier"], "core-md")

  def test_end_to_end_closeout_to_telemetry_preserves_colliding_tiers(self) -> None:
    """GH-571: seal_scar_mining_receipt -> ingest_receipt -> compute_stats preserves colliding bundled and core-md tiers."""
    from lib.scars.closeout import seal_scar_mining_receipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws_dir = os.path.join(tmp_dir, "workspace")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-571"})
      _write_json(
          os.path.join(state_dir, "loaded_scars.json"),
          {"ticketId": "GH-571", "loadedIds": ["SCAR-ARCH-0005"]},
      )
      transcript_path = os.path.join(tmp_dir, "transcript.jsonl")
      with open(transcript_path, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "type": "TOOL_RESULT",
                    "content": (
                        "tool call denied by pre-tool hook: "
                        "[SCAR-ID: ARCH-0005] LAYER_SEPARATION_VIOLATION\n"
                        "TRIGGER (THIS): cross-script import\n"
                    ),
                }
            )
            + "\n"
        )

      receipt = seal_scar_mining_receipt(
          state_dir,
          disposition="no_scars",
          reason="Clean end-to-end collision test.",
          transcript_path=transcript_path,
      )
      db_path = os.path.join(tmp_dir, "e2e_telemetry.db")
      store = ScarTelemetryStore(db_path)
      store.ingest_receipt(
          receipt,
          repo_fingerprint=compute_repo_fingerprint(ws_dir),
          makeflow_version="1.0.0",
      )

      bundled_stats = store.compute_stats(tier="bundled")
      core_stats = store.compute_stats(tier="core-md")
      self.assertEqual(len(bundled_stats["scars"]), 1)
      self.assertEqual(bundled_stats["scars"][0]["scarId"], "SCAR-ARCH-0005")
      self.assertEqual(bundled_stats["scars"][0]["nExposed"], 1)
      self.assertEqual(bundled_stats["scars"][0]["nTriggered"], 0)

      self.assertEqual(len(core_stats["scars"]), 1)
      self.assertEqual(core_stats["scars"][0]["scarId"], "SCAR-ARCH-0005")
      self.assertEqual(core_stats["scars"][0]["nExposed"], 1)
      self.assertEqual(core_stats["scars"][0]["nTriggered"], 1)

  def test_ambiguous_null_tier_axis_events_do_not_double_attribute_colliding_tiers(
      self,
  ) -> None:
    """GH-571 BLOCKER-1: Non-null scar_id with NULL source_tier counts in summary only, never in either colliding tier rollup."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "blocker1_rollup.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))

      # Run 1: ingest untiered axis1, axis3a, and axis3b events on a dual-tier colliding scar
      receipt_ambig = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-571-AMBIG",
          disposition="dismissed",
          reason="Ambiguous dual-tier events.",
          regret_signal_count=3,
          axis_triage=(
              {
                  "candidateIndex": 1,
                  "axis": "axis1",
                  "disposition": "dismissed",
                  "scarId": "SCAR-ARCH-0005",
              },
              {
                  "candidateIndex": 2,
                  "axis": "axis3a",
                  "disposition": "dismissed",
                  "scarId": "SCAR-ARCH-0005",
              },
              {
                  "candidateIndex": 3,
                  "axis": "axis3b",
                  "disposition": "dismissed",
                  "scarId": "SCAR-ARCH-0005",
              },
          ),
          scars_exposed=(
              {"scarId": "SCAR-ARCH-0005", "sourceTier": "bundled", "exposureKind": "queried"},
              {"scarId": "SCAR-ARCH-0005", "sourceTier": "core-md", "exposureKind": "triggered"},
          ),
          sealed_at="2026-12-19T17:20:00Z",
      )
      store.ingest_receipt(receipt_ambig, repo_fingerprint=fp, makeflow_version="1.0.0")

      # Run 2: record_axis_event omitting source_tier on dual-tier colliding scar
      r_rec = store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-571-REC",
              disposition="no_scars",
              reason="Clean base run.",
              regret_signal_count=0,
              scars_exposed=(
                  {"scarId": "SCAR-PROC-0102", "sourceTier": "bundled", "exposureKind": "queried"},
                  {"scarId": "SCAR-PROC-0102", "sourceTier": "core-md", "exposureKind": "triggered"},
              ),
              sealed_at="2026-12-19T17:21:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      ev = store.record_axis_event(
          run_id=r_rec["runId"],
          axis="axis1",
          disposition="dismissed",
          scar_id="SCAR-PROC-0102",
      )
      self.assertIsNone(ev["sourceTier"])

      # Run 3: untargeted run-level event (scar_id=None, source_tier=None) aggregates in summary only (GH-663)
      r_run_level = store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-571-RUN",
              disposition="dismissed",
              reason="Untargeted run-level axis3b.",
              regret_signal_count=1,
              axis_triage=(
                  {"candidateIndex": 1, "axis": "axis3b", "disposition": "dismissed"},
              ),
              scars_exposed=(
                  {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-19T17:22:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      self.assertTrue(r_run_level["runId"])

      stats = store.compute_stats(tier="all")
      self.assertEqual(stats["summary"]["axisCounts"]["axis1"], 2)
      self.assertEqual(stats["summary"]["axisCounts"]["axis3a"], 1)
      self.assertEqual(stats["summary"]["axisCounts"]["axis3b"], 2)

      by_key = {(row["scarId"], row["sourceTier"]): row for row in stats["scars"]}
      for colliding_key in (
          ("SCAR-ARCH-0005", "bundled"),
          ("SCAR-ARCH-0005", "core-md"),
          ("SCAR-PROC-0102", "bundled"),
          ("SCAR-PROC-0102", "core-md"),
      ):
        self.assertEqual(by_key[colliding_key]["axis1Regressions"], 0, msg=colliding_key)
        self.assertEqual(by_key[colliding_key]["axis3aCount"], 0, msg=colliding_key)
        self.assertEqual(by_key[colliding_key]["axis3bCount"], 0, msg=colliding_key)

      # GH-663: untargeted run-level event (scar_id=None) does not pollute unrelated exposed scars
      self.assertEqual(by_key[("SCAR-WIRE-0001", "bundled")]["axis3bCount"], 0)

      metrics = store.get_scar_exposure_metrics(scar_ids=("SCAR-ARCH-0005",))
      self.assertEqual(metrics[("SCAR-ARCH-0005", "bundled")]["axis1Regressions"], 0)
      self.assertEqual(metrics[("SCAR-ARCH-0005", "core-md")]["axis1Regressions"], 0)

  def test_mixed_untiered_and_explicit_tiered_axis_triage_entries_preserve_both_without_splicing(
      self,
  ) -> None:
    """GH-571 BLOCKER-2: Untiered entry followed by explicit-tier entry sharing (disp, scarId) keeps exact (axis, tier) pairs."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    triage_untiered_first = (
        {
            "candidateIndex": 1,
            "axis": "axis3a",
            "disposition": "automated",
            "scarId": "SCAR-ARCH-0005",
        },
        {
            "candidateIndex": 2,
            "axis": "axis1",
            "disposition": "automated",
            "scarId": "SCAR-ARCH-0005",
            "sourceTier": "core-md",
        },
    )
    triage_tiered_first = (triage_untiered_first[1], triage_untiered_first[0])

    with tempfile.TemporaryDirectory() as tmp_dir:
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))
      for label, triage_seq in (
          ("untiered_first", triage_untiered_first),
          ("tiered_first", triage_tiered_first),
      ):
        db_path = os.path.join(tmp_dir, f"{label}.db")
        store = ScarTelemetryStore(db_path)
        receipt = ScarMiningReceipt(
            schema_version=1,
            ticket_id="GH-571",
            disposition="automated",
            reason="Mixed untiered and tiered triage.",
            regret_signal_count=2,
            axis_triage=triage_seq,
            automated_scar_ids=("SCAR-ARCH-0005",),
            scars_exposed=(
                {"scarId": "SCAR-ARCH-0005", "sourceTier": "bundled", "exposureKind": "queried"},
                {"scarId": "SCAR-ARCH-0005", "sourceTier": "core-md", "exposureKind": "triggered"},
            ),
            sealed_at="2026-12-19T17:25:00Z",
        )
        store.ingest_receipt(receipt, repo_fingerprint=fp, makeflow_version="1.0.0")
        conn = sqlite3.connect(db_path)
        try:
          cur = conn.cursor()
          cur.execute(
              "SELECT scar_id, source_tier, axis, disposition FROM axis_events "
              "ORDER BY axis, COALESCE(source_tier, '')"
          )
          self.assertEqual(
              cur.fetchall(),
              [
                  ("SCAR-ARCH-0005", "core-md", "axis1", "automated"),
                  ("SCAR-ARCH-0005", None, "axis3a", "automated"),
              ],
              msg=label,
          )
        finally:
          conn.close()

  def test_record_axis_event_deduplicates_mixed_case_exposed_tiers(self) -> None:
    """GH-571 NBO-1: record_axis_event deduplicates case-variant source_tier rows in scar_exposures."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "mixed_case_tiers.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))
      res = store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-571-CASE",
              disposition="no_scars",
              reason="Seed run.",
              regret_signal_count=0,
              scars_exposed=(
                  {"scarId": "SCAR-ARCH-0005", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-19T17:26:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      # Simulate an externally written mixed-case tier row for the same scar and run
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind) "
            "VALUES (?, ?, ?, ?)",
            (res["runId"], "SCAR-ARCH-0005", " BUNDLED ", "cited"),
        )
        conn.commit()
      finally:
        conn.close()

      ev = store.record_axis_event(
          run_id=res["runId"],
          axis="axis1",
          disposition="dismissed",
          scar_id="SCAR-ARCH-0005",
      )
      self.assertEqual(ev["sourceTier"], "bundled")

  def test_unscoped_null_scar_id_axis_events_do_not_pollute_unrelated_exposed_scars(
      self,
  ) -> None:
    """GH-663: scar_id=None axis events update summary.axisCounts without polluting exposed scars while preserving soak regressions."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "unscoped_isolation.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))

      # Run 1: broad search hit SCAR-A2UI-0001 (N_cited=0) + unscoped scar_id=None axis1/axis3a/axis3b events
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-663-R1",
              disposition="dismissed",
              reason="Unscoped run-level events.",
              regret_signal_count=3,
              axis_triage=(
                  {"candidateIndex": 1, "axis": "axis1", "disposition": "dismissed", "reason": "Unscoped trap"},
                  {"candidateIndex": 2, "axis": "axis3a", "disposition": "dismissed", "reason": "Unscoped harness"},
                  {"candidateIndex": 3, "axis": "axis3b", "disposition": "dismissed", "reason": "Unscoped makeflow bug"},
              ),
              scars_exposed=(
                  {"scarId": "SCAR-A2UI-0001", "sourceTier": "bundled", "exposureKind": "queried"},
                  {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-24T10:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
          cited_scar_ids=("SCAR-WIRE-0001",),
      )

      # Run 2: explicit scar-scoped axis1 event for SCAR-WIRE-0001 only
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-663-R2",
              disposition="saved",
              reason="Scoped axis1 on SCAR-WIRE-0001.",
              regret_signal_count=1,
              saved_scar_ids=("SCAR-WIRE-0001",),
              axis_triage=(
                  {
                      "candidateIndex": 1,
                      "axis": "axis1",
                      "disposition": "saved",
                      "scarId": "SCAR-WIRE-0001",
                      "sourceTier": "bundled",
                  },
              ),
              scars_exposed=(
                  {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-24T11:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )

      # Run 3 & 4: soak hotfix and rollback still credit axis1Regressions on exposed scars
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-663-R3",
              disposition="no_scars",
              reason="Clean closeout before hotfix.",
              regret_signal_count=0,
              scars_exposed=(
                  {"scarId": "SCAR-A2UI-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-24T12:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      store.update_soak(ticket_id="GH-663-R3", soak_status="hotfix", repo_fingerprint=fp)

      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-663-R4",
              disposition="no_scars",
              reason="Clean closeout before rollback.",
              regret_signal_count=0,
              scars_exposed=(
                  {"scarId": "SCAR-A2UI-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-24T13:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      store.update_soak(ticket_id="GH-663-R4", soak_status="rollback", repo_fingerprint=fp)

      stats = store.compute_stats(tier="all")
      self.assertEqual(stats["summary"]["axisCounts"]["axis1"], 2)
      self.assertEqual(stats["summary"]["axisCounts"]["axis3a"], 1)
      self.assertEqual(stats["summary"]["axisCounts"]["axis3b"], 1)

      by_key = {(row["scarId"], row["sourceTier"]): row for row in stats["scars"]}
      a2ui = by_key[("SCAR-A2UI-0001", "bundled")]
      self.assertEqual(a2ui["nExposed"], 3)
      self.assertEqual(a2ui["nCited"], 0)
      self.assertEqual(a2ui["soakHotfix"], 1)
      self.assertEqual(a2ui["soakRollback"], 1)
      self.assertEqual(a2ui["axis1Regressions"], 2)
      self.assertEqual(a2ui["axis3aCount"], 0)
      self.assertEqual(a2ui["axis3bCount"], 0)

      wire = by_key[("SCAR-WIRE-0001", "bundled")]
      self.assertEqual(wire["nExposed"], 2)
      self.assertEqual(wire["nCited"], 1)
      self.assertEqual(wire["axis1Regressions"], 1)
      self.assertEqual(wire["axis3aCount"], 0)
      self.assertEqual(wire["axis3bCount"], 0)

  def test_autopilot_deferred_events_do_not_inflate_human_axis2_and_list_read_only(
      self,
  ) -> None:
    """GH-663: autopilot_deferred records stay out of human axis2 counts and list cleanly read-only."""
    from lib.scars.closeout import VALID_TRI_AXIS, ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    self.assertEqual(VALID_TRI_AXIS, ("axis1", "axis2", "axis3a", "axis3b"))

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "deferred.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))

      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-663-HUMAN",
              disposition="dismissed",
              reason="Human stochastic slip.",
              regret_signal_count=1,
              axis_triage=(
                  {
                      "candidateIndex": 1,
                      "axis": "axis2",
                      "disposition": "dismissed",
                      "reason": "One-off slip",
                  },
              ),
              scars_exposed=(
                  {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-24T15:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )

      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-663-AUTO",
              disposition="autopilot_deferred",
              reason="Autopilot deferred triage.",
              regret_signal_count=1,
              axis_triage=(
                  {
                      "candidateIndex": 1,
                      "axis": "deferred",
                      "disposition": "autopilot_deferred",
                      "autopilotDeferred": True,
                      "summary": "Round 1 missing edge test.",
                      "reference": "GH-663-AUTO",
                      "reason": "Autopilot deferred triage.",
                  },
              ),
              scars_exposed=(
                  {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-24T15:10:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )

      stats = store.compute_stats(tier="all")
      self.assertEqual(stats["summary"]["axisCounts"]["axis2"], 1)
      self.assertEqual(stats["summary"]["autopilotDeferredCount"], 1)

      deferred = store.list_deferred_regrets()
      self.assertEqual(len(deferred), 1)
      self.assertEqual(deferred[0]["ticketId"], "GH-663-AUTO")
      self.assertEqual(deferred[0]["disposition"], "autopilot_deferred")
      self.assertEqual(deferred[0]["summary"], "Round 1 missing edge test.")
      self.assertEqual(deferred[0]["reference"], "GH-663-AUTO")

      filtered_empty = store.list_deferred_regrets(ticket_id="GH-663-HUMAN")
      self.assertEqual(filtered_empty, [])
      filtered_match = store.list_deferred_regrets(ticket_id="GH-663-AUTO")
      self.assertEqual(len(filtered_match), 1)

  def test_legacy_telemetry_db_without_summary_columns_reads_and_migrates_idempotently(
      self,
  ) -> None:
    """GH-663 / SCAR-DB-0004: Legacy scar_telemetry.db without axis_events summary/reference columns reads cleanly and upgrades idempotently."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "legacy_telemetry.db")
      conn = sqlite3.connect(db_path)
      try:
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE ticket_runs (
                run_id TEXT PRIMARY KEY,
                repo_fingerprint TEXT NOT NULL,
                ticket_id TEXT NOT NULL,
                makeflow_version TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                critic_rounds INTEGER NOT NULL DEFAULT 0,
                critic_blockers INTEGER NOT NULL DEFAULT 0,
                bot_findings_accepted INTEGER NOT NULL DEFAULT 0,
                soak_status TEXT NOT NULL DEFAULT 'pending',
                soak_invariant TEXT,
                soak_updated_at TEXT
            );
            CREATE TABLE scar_exposures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                scar_id TEXT NOT NULL,
                source_tier TEXT NOT NULL,
                exposure_kind TEXT NOT NULL
            );
            CREATE TABLE axis_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                scar_id TEXT,
                source_tier TEXT,
                axis TEXT NOT NULL,
                disposition TEXT NOT NULL,
                recorded_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO ticket_runs (run_id, repo_fingerprint, ticket_id, makeflow_version, completed_at) "
            "VALUES ('legacy-r1', 'fp1', 'GH-10', '1.0.0', '2026-12-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO axis_events (run_id, scar_id, source_tier, axis, disposition, recorded_at) "
            "VALUES ('legacy-r1', NULL, NULL, 'axis2', 'dismissed', '2026-12-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO axis_events (run_id, scar_id, source_tier, axis, disposition, recorded_at) "
            "VALUES ('legacy-r1', NULL, NULL, 'axis2', 'autopilot_deferred', '2026-12-01T00:01:00Z')"
        )
        conn.commit()
      finally:
        conn.close()

      store = ScarTelemetryStore(db_path)
      # Read-only calls succeed without mutating legacy schema
      stats = store.compute_stats(tier="all")
      self.assertEqual(stats["summary"]["axisCounts"]["axis2"], 1)
      self.assertEqual(stats["summary"]["autopilotDeferredCount"], 1)
      deferred = store.list_deferred_regrets()
      self.assertEqual(len(deferred), 1)
      self.assertEqual(deferred[0]["ticketId"], "GH-10")
      self.assertEqual(deferred[0]["summary"], "")
      self.assertEqual(deferred[0]["reference"], "")

      # Read-write ingestion migrates nullable columns idempotently and preserves legacy rows
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-11",
              disposition="autopilot_deferred",
              reason="Deferred after upgrade.",
              regret_signal_count=1,
              axis_triage=(
                  {
                      "candidateIndex": 1,
                      "axis": "deferred",
                      "disposition": "autopilot_deferred",
                      "autopilotDeferred": True,
                      "summary": "Post-upgrade deferred note.",
                      "reference": "GH-11",
                  },
              ),
              sealed_at="2026-12-24T16:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      after_deferred = store.list_deferred_regrets()
      self.assertEqual(len(after_deferred), 2)
      self.assertEqual(after_deferred[0]["ticketId"], "GH-11")
      self.assertEqual(after_deferred[0]["summary"], "Post-upgrade deferred note.")
      self.assertEqual(after_deferred[1]["ticketId"], "GH-10")

  def test_record_axis_event_autopilot_deferred_contract_and_validation(
      self,
  ) -> None:
    """GH-663 NBO-2: record_axis_event supports autopilot_deferred/deferred with summary and reference and rejects mismatched axes."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "record_deferred.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))
      ing = store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-663-EVT",
              disposition="no_scars",
              reason="Seed run.",
              regret_signal_count=0,
              sealed_at="2026-12-24T17:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      store.record_axis_event(
          run_id=ing["runId"],
          axis="deferred",
          disposition="autopilot_deferred",
          summary="Direct event deferred note.",
          reference="GH-663-EVT",
      )
      stats = store.compute_stats(tier="all")
      self.assertEqual(stats["summary"]["axisCounts"]["axis2"], 0)
      self.assertEqual(stats["summary"]["autopilotDeferredCount"], 1)
      items = store.list_deferred_regrets(ticket_id="GH-663-EVT")
      self.assertEqual(len(items), 1)
      self.assertEqual(items[0]["summary"], "Direct event deferred note.")
      self.assertEqual(items[0]["reference"], "GH-663-EVT")

      with self.assertRaises(ValueError):
        store.record_axis_event(
            run_id=ing["runId"],
            axis="axis2",
            disposition="autopilot_deferred",
        )
      with self.assertRaises(ValueError):
        store.record_axis_event(
            run_id=ing["runId"],
            axis="deferred",
            disposition="dismissed",
        )

  def test_pack_tiers_storage_legacy_bundled_read_compat_and_known_scars_separation(
      self,
  ) -> None:
    """GH-884: pack-bundled and pack-local tiers preserve legacy bundled rows read-only and separate known scars."""
    import json
    import sqlite3
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.sanitizer import (
        build_sanitized_telemetry_export,
        validate_telemetry_export_payload,
    )
    from lib.scars.schema import init_scars_db_schema
    from lib.scars.telemetry import (
        VALID_SOURCE_TIERS,
        VALID_STATS_TIERS,
        ScarTelemetryStore,
        collect_known_scars_by_tier,
        compute_repo_fingerprint,
        init_telemetry_db_schema,
    )

    self.assertIn("pack-bundled", VALID_SOURCE_TIERS)
    self.assertIn("pack-local", VALID_SOURCE_TIERS)
    self.assertIn("pack-bundled", VALID_STATS_TIERS)
    self.assertIn("pack-local", VALID_STATS_TIERS)

    def _seed_scar_db(db_path: str, scar_id: str) -> None:
      os.makedirs(os.path.dirname(db_path), exist_ok=True)
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        conn.execute(
            "INSERT INTO scars (id, title, category, wound, trap, reflex, socratic_probe) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (scar_id, "Test scar", "ARCH", "Wound.", "Trap.", "Reflex.", "Probe?"),
        )
        conn.commit()
      finally:
        conn.close()

    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_plugin = os.path.join(tmp_dir, "plugin_root")
      bundled_pack_dir = os.path.join(fake_plugin, "packs", "demo-pack")
      private_pack_dir = os.path.join(tmp_dir, "enterprise_packs", "acme")
      ws_dir = os.path.join(tmp_dir, "workspace")
      home_dir = os.path.join(tmp_dir, "home")
      os.makedirs(os.path.join(ws_dir, ".workflow"))
      os.makedirs(home_dir)

      _seed_scar_db(
          os.path.join(bundled_pack_dir, "scars_registry.db"),
          "SCAR-PACK-DEMO-0001",
      )
      _seed_scar_db(
          os.path.join(private_pack_dir, "scars_registry.db"),
          "SCAR-PACK-ACME-0001",
      )
      custom_db = os.path.join(tmp_dir, "team_custom.db")
      _seed_scar_db(custom_db, "SCAR-CUSTOM-SEC-0001")

      for pdir, pid in (
          (bundled_pack_dir, "demo-pack"),
          (private_pack_dir, "acme"),
      ):
        with open(os.path.join(pdir, "pack.json"), "w", encoding="utf-8") as fh:
          json.dump(
              {
                  "schemaVersion": 1,
                  "id": pid,
                  "name": f"Pack {pid}",
                  "version": "1.0.0",
                  "kind": "domain",
                  "description": "Test pack.",
                  "license": "MIT",
                  "languages": ["python"],
              },
              fh,
          )
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "scars": {"databases": [custom_db]},
                "packs": {"enabled": ["demo-pack"], "paths": [private_pack_dir]},
            },
            fh,
        )
      with open(os.path.join(ws_dir, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("x = 1\n")

      # Seed populated legacy scar_telemetry.db where packs were written under 'bundled'
      telemetry_db = os.path.join(tmp_dir, "scar_telemetry.db")
      conn = sqlite3.connect(telemetry_db)
      try:
        init_telemetry_db_schema(conn)
        conn.execute(
            "INSERT INTO ticket_runs (run_id, repo_fingerprint, ticket_id, makeflow_version, completed_at, soak_status) "
            "VALUES ('legacy-pack-r1', 'fp-legacy', 'GH-100', '1.5.0', '2026-12-20T00:00:00Z', 'healthy')"
        )
        conn.executemany(
            "INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind) VALUES (?, ?, ?, ?)",
            [
                ("legacy-pack-r1", "SCAR-PACK-DEMO-0001", "bundled", "queried"),
                ("legacy-pack-r1", "SCAR-PACK-ACME-0001", "bundled", "queried"),
                ("legacy-pack-r1", "SCAR-FW-REACT-STATE-0001", "bundled", "queried"),
            ],
        )
        conn.execute(
            "INSERT INTO axis_events (run_id, scar_id, source_tier, axis, disposition, recorded_at) "
            "VALUES ('legacy-pack-r1', 'SCAR-PACK-DEMO-0001', 'bundled', 'axis1', 'saved', '2026-12-20T00:01:00Z')"
        )
        conn.commit()
      finally:
        conn.close()

      store = ScarTelemetryStore(telemetry_db, plugin_root=fake_plugin)
      stats_all = store.compute_stats(tier="all")
      by_id = {row["scarId"]: row for row in stats_all["scars"]}
      self.assertEqual(by_id["SCAR-PACK-DEMO-0001"]["sourceTier"], "pack-bundled")
      self.assertEqual(by_id["SCAR-PACK-DEMO-0001"]["axis1Regressions"], 1)
      self.assertEqual(by_id["SCAR-PACK-ACME-0001"]["sourceTier"], "pack-local")
      self.assertEqual(by_id["SCAR-FW-REACT-STATE-0001"]["sourceTier"], "bundled")

      self.assertEqual(
          [r["scarId"] for r in store.compute_stats(tier="pack-bundled")["scars"]],
          ["SCAR-PACK-DEMO-0001"],
      )
      self.assertEqual(
          [r["scarId"] for r in store.compute_stats(tier="pack-local")["scars"]],
          ["SCAR-PACK-ACME-0001"],
      )
      self.assertEqual(
          [r["scarId"] for r in store.compute_stats(tier="bundled")["scars"]],
          ["SCAR-FW-REACT-STATE-0001"],
      )

      # Legacy private pack row must never leak into upstream sanitized export
      export = build_sanitized_telemetry_export(
          store, makeflow_version="2.0.0", plugin_root=fake_plugin
      )
      self.assertEqual(
          validate_telemetry_export_payload(export, plugin_root=fake_plugin), []
      )
      self.assertEqual(
          {(r["scar_id"], r["source_tier"]) for r in export["scars"]},
          {
              ("SCAR-FW-REACT-STATE-0001", "bundled"),
              ("SCAR-PACK-DEMO-0001", "pack-bundled"),
          },
      )

      # New run merges cleanly with legacy run under canonical pack tiers
      fp = compute_repo_fingerprint(ws_dir)
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-884",
              disposition="no_scars",
              reason="Second run.",
              regret_signal_count=0,
              scars_exposed=(
                  {"scarId": "SCAR-PACK-DEMO-0001", "sourceTier": "pack-bundled", "exposureKind": "queried"},
                  {"scarId": "SCAR-PACK-ACME-0001", "sourceTier": "pack-local", "exposureKind": "queried"},
              ),
              sealed_at="2026-12-30T15:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="2.0.0",
      )
      metrics = store.get_scar_exposure_metrics(tier="all")
      self.assertEqual(metrics[("SCAR-PACK-DEMO-0001", "pack-bundled")]["nExposed"], 2)
      self.assertEqual(metrics[("SCAR-PACK-ACME-0001", "pack-local")]["nExposed"], 2)
      self.assertNotIn(("SCAR-PACK-DEMO-0001", "bundled"), metrics)
      self.assertNotIn(("SCAR-PACK-ACME-0001", "bundled"), metrics)

      # collect_known_scars_by_tier separates bundled packs, local packs, and custom DBs
      known = collect_known_scars_by_tier(
          workspace_dir=ws_dir,
          home_dir=home_dir,
          plugin_root=fake_plugin,
      )
      self.assertIn("SCAR-PACK-DEMO-0001", known["pack-bundled"])
      self.assertIn("SCAR-PACK-ACME-0001", known["pack-local"])
      self.assertIn("SCAR-CUSTOM-SEC-0001", known["custom"])
      self.assertNotIn("SCAR-PACK-DEMO-0001", known["custom"])
      self.assertNotIn("SCAR-PACK-ACME-0001", known["custom"])

  def test_collect_known_scars_discovers_user_global_packs_without_workspace_and_forwards_plugin_root(
      self,
  ) -> None:
    """GH-884 BLOCKER-2 & NBO-2: User-global packs.paths resolve without workspace_dir and _classify_scar_tier forwards plugin_root."""
    import json
    import sqlite3
    from lib.config.agent_paths import AgentPathRegistry
    from lib.scars.schema import init_scars_db_schema
    from lib.scars.telemetry import (
        _classify_scar_tier,
        collect_known_scars_by_tier,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_plugin = os.path.join(tmp_dir, "plugin_root")
      spokes_dir = os.path.join(fake_plugin, "skills", "makeflow", "references", "scars")
      private_pack_dir = os.path.join(tmp_dir, "enterprise_packs", "acme")
      home_dir = os.path.join(tmp_dir, "home")
      os.makedirs(spokes_dir)
      os.makedirs(private_pack_dir)
      os.makedirs(home_dir)

      # Seed custom Tier 1a spoke scar inside fake_plugin (NBO-2)
      with open(os.path.join(spokes_dir, "process.md"), "w", encoding="utf-8") as fh:
        fh.write("### SCAR-PROC-9999: Custom Plugin Spoke\n")
      self.assertEqual(
          _classify_scar_tier("SCAR-PROC-9999", plugin_root=fake_plugin),
          "core-md",
      )

      # Seed user-global private pack with no workspace_dir (BLOCKER-2)
      with open(os.path.join(private_pack_dir, "pack.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "schemaVersion": 1,
                "id": "acme",
                "name": "Acme Pack",
                "version": "1.0.0",
                "kind": "domain",
                "description": "User-global pack.",
                "license": "MIT",
                "languages": ["python"],
            },
            fh,
        )
      conn = sqlite3.connect(os.path.join(private_pack_dir, "scars_registry.db"))
      try:
        init_scars_db_schema(conn)
        conn.execute(
            "INSERT INTO scars (id, title, category, wound, trap, reflex, socratic_probe) "
            "VALUES ('SCAR-PACK-ACME-0001', 'Private', 'ARCH', 'W.', 'T.', 'R.', 'P?')"
        )
        conn.commit()
      finally:
        conn.close()

      user_cfg = AgentPathRegistry(home_dir=home_dir).get_profile("claude").global_config_path
      os.makedirs(os.path.dirname(user_cfg), exist_ok=True)
      with open(user_cfg, "w", encoding="utf-8") as fh:
        json.dump({"packs": {"paths": [private_pack_dir]}}, fh)

      known = collect_known_scars_by_tier(
          workspace_dir=None,
          agent="claude",
          home_dir=home_dir,
          plugin_root=fake_plugin,
      )
      self.assertIn("SCAR-PACK-ACME-0001", known["pack-local"])
      self.assertNotIn("SCAR-PACK-ACME-0001", known["custom"])


if __name__ == "__main__":
  unittest.main()

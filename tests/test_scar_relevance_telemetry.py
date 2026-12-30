"""Hermetic behavioral tests for per-query scar relevance feedback and Target 90 keyword telemetry (GH-520)."""

import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


class TestQueryTermNormalizationAndStageReports(unittest.TestCase):
  """Tests query-term normalization, filter-only detection, and stage report scar_relevance (GH-520)."""

  def test_filter_only_detection_and_query_term_normalization(self) -> None:
    """GH-520: Separates non-empty FTS5 keyword queries from filter-only scans and scar ID lookups."""
    from lib.scars.relevance import (
        is_filter_only_query,
        normalize_query_terms,
    )

    relevance_mod_path = os.path.join(REPO_ROOT, "lib", "scars", "relevance.py")
    with open(relevance_mod_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))

    self.assertTrue(is_filter_only_query(None))
    self.assertTrue(is_filter_only_query(""))
    self.assertTrue(is_filter_only_query("   \t\n  "))
    self.assertTrue(is_filter_only_query("SCAR-LANG-PYTHON-DB-0001"))
    self.assertTrue(is_filter_only_query("scar-arch-0022 SCAR-TEST-0008"))

    self.assertFalse(is_filter_only_query("sqlite locking"))
    self.assertFalse(is_filter_only_query("SCAR-ARCH-0022 wire schema"))

    self.assertEqual(
        normalize_query_terms("SQLite Locking & Foreign-Keys (a the in 123 sqlite)"),
        ("foreign-keys", "locking", "sqlite"),
    )
    self.assertEqual(
        normalize_query_terms("SCAR-LANG-PYTHON-DB-0001 foreign_keys"),
        ("foreign_keys",),
    )
    self.assertEqual(normalize_query_terms(""), ())
    self.assertEqual(normalize_query_terms("SCAR-DB-0001"), ())

  def test_validate_scar_relevance_entries_accepts_valid_and_rejects_malformed(
      self,
  ) -> None:
    """GH-520: Validates scar_relevance entries with strict boolean and non-empty string checks."""
    from lib.scars.relevance import validate_scar_relevance_entries

    normalized, errors = validate_scar_relevance_entries([
        {"query": "  sqlite locking ", "scar_id": "scar-lang-python-db-0001", "relevant": True},
        {"query": "cache invalidation", "scar_id": "SCAR-ARCH-0021", "relevant": False},
    ])
    self.assertEqual(errors, [])
    self.assertEqual(
        normalized,
        [
            {"query": "sqlite locking", "scar_id": "SCAR-LANG-PYTHON-DB-0001", "relevant": True},
            {"query": "cache invalidation", "scar_id": "SCAR-ARCH-0021", "relevant": False},
        ],
    )

    _, non_list_errs = validate_scar_relevance_entries("not-a-list")
    self.assertTrue(any("must be a list" in e for e in non_list_errs))

    _, bad_item_errs = validate_scar_relevance_entries([
        {"query": "", "scar_id": "SCAR-DB-0001", "relevant": 1},
        {"query": "sqlite", "scar_id": "", "relevant": "true"},
    ])
    self.assertTrue(any("query" in e for e in bad_item_errs))
    self.assertTrue(any("scar_id" in e for e in bad_item_errs))
    self.assertTrue(any("relevant" in e and "boolean" in e for e in bad_item_errs))

  def test_state_report_store_accepts_optional_scar_relevance_on_stage_reports(
      self,
  ) -> None:
    """GH-520: archaeology, tdd_report, and critic_review accept optional scar_relevance and render Markdown."""
    from lib.state_reports import StateReportStore

    with tempfile.TemporaryDirectory() as state_dir:
      store = StateReportStore(state_dir)

      # Archaeology with scar_relevance
      arch_payload = {
          "ticket_id": "GH-520",
          "hosting_mode": "GITHUB",
          "subprojects": ["."],
          "belnap_facts": [
              {"claim": "SQLite store exists", "truth_state": "ESTABLISHED", "evidence": "lib/scars/telemetry.py"}
          ],
          "testing_strategy": {
              "failure_mechanism": "Noisy keywords",
              "burden_balance": "Hermetic temp SQLite tests",
              "scenarios": ["Given query When cited Then relevant"],
          },
          "consulted_references": ["skills/makeflow/references/02_archaeology_and_planning.md"],
          "applicable_scars": [],
          "scar_relevance": [
              {"query": "sqlite foreign keys", "scar_id": "SCAR-LANG-PYTHON-DB-0002", "relevant": True},
              {"query": "sqlite foreign keys", "scar_id": "SCAR-API-0008", "relevant": False},
          ],
      }
      arch_res = store.submit("archaeology", arch_payload)
      self.assertTrue(arch_res.ok, msg=arch_res.errors)
      with open(arch_res.md_path, "r", encoding="utf-8") as fh:
        arch_md = fh.read()
      self.assertIn("## Scar Relevance Feedback", arch_md)
      self.assertIn("SCAR-LANG-PYTHON-DB-0002", arch_md)
      self.assertIn("relevant", arch_md)
      self.assertIn("irrelevant", arch_md)

      # TDD report without scar_relevance remains backward-compatible
      tdd_payload = {
          "ticket_id": "GH-520",
          "changed_files": ["lib/scars/relevance.py"],
          "test_commands_run": [{"command": "python3 -m unittest", "exit_code": 0, "phase": "green"}],
          "applied_scars": [],
          "summary": "Implemented relevance helper.",
      }
      tdd_res = store.submit("tdd_report", tdd_payload)
      self.assertTrue(tdd_res.ok, msg=tdd_res.errors)
      with open(tdd_res.md_path, "r", encoding="utf-8") as fh:
        self.assertNotIn("## Scar Relevance Feedback", fh.read())

      # Critic review rejects non-boolean relevant value
      bad_critic = {
          "round": 1,
          "verdict": "APPROVED",
          "pillars": {
              "intent": "Matches GH-520 scope cleanly.",
              "verification": "All tests pass hermetically.",
              "architecture": "Cohesive module separation.",
              "blast_radius": "Additive changes only.",
              "reviewer_defense": "Strict allowlists verified.",
              "immune_defenses": "Parameterized SQL verified.",
          },
          "blockers": [],
          "non_blocking_observations": [],
          "scar_relevance": [
              {"query": "sqlite", "scar_id": "SCAR-DB-0001", "relevant": 1},
          ],
      }
      critic_res = store.submit("critic_review", bad_critic)
      self.assertFalse(critic_res.ok)
      self.assertTrue(any("scar_relevance[0].relevant" in e for e in critic_res.errors))

  def test_mcp_schema_documents_scar_relevance_and_preserves_unlimited_query_limit(
      self,
  ) -> None:
    """GH-520: MCP tools/list exposes 11 tools, documents scar_relevance, and keeps queryLimit unlimited."""
    from mcp.server import handle_tools_list
    from lib.config.defaults import DEFAULT_SCAR_QUERY_LIMIT

    self.assertIsNone(DEFAULT_SCAR_QUERY_LIMIT)
    resp = handle_tools_list(1)
    tools = {t["name"]: t for t in resp["result"]["tools"]}
    self.assertEqual(len(tools), 11)
    submit_desc = tools["workflow_submit_report"]["inputSchema"]["properties"]["payload"]["description"]
    self.assertIn("scar_relevance", submit_desc)


class TestPassiveExtractionAndReconciliation(unittest.TestCase):
  """Tests passive transcript extraction, explicit override reconciliation, and T90 audit wiring (GH-520)."""

  def test_passive_extraction_skips_filter_only_and_private_scars(self) -> None:
    """GH-520: Passive extraction scores only non-empty FTS5 queries for bundled SCAR-* IDs."""
    from lib.scars.relevance import (
        QueryRelevanceDelta,
        extract_passive_query_relevance,
    )
    from lib.transcript_audit import ScarQueryCall

    calls = [
        ScarQueryCall(
            transcript_path="/tmp/t.jsonl",
            step_index=1,
            arguments={"query": "sqlite locking", "language": "python"},
            returned_scar_ids=(
                "SCAR-LANG-PYTHON-DB-0001",
                "SCAR-API-0008",
                "SCAR-LOCAL-DB-0001",
                "SCAR-USER-API-0002",
                "SCAR-CUSTOM-NET-0003",
            ),
            total_results=5,
            response_missing=False,
        ),
        ScarQueryCall(
            transcript_path="/tmp/t.jsonl",
            step_index=2,
            arguments={"query": "", "language": "universal"},
            returned_scar_ids=("SCAR-WIRE-0001",),
            total_results=1,
            response_missing=False,
        ),
        ScarQueryCall(
            transcript_path="/tmp/t.jsonl",
            step_index=3,
            arguments={"query": "SCAR-WIRE-0001"},
            returned_scar_ids=("SCAR-WIRE-0001",),
            total_results=1,
            response_missing=False,
        ),
        ScarQueryCall(
            transcript_path="/tmp/t.jsonl",
            step_index=4,
            arguments={"query": "missing response"},
            returned_scar_ids=("SCAR-ARCH-0022",),
            total_results=1,
            response_missing=True,
        ),
    ]
    deltas = extract_passive_query_relevance(
        calls, cited_scar_ids=("SCAR-LANG-PYTHON-DB-0001",)
    )
    self.assertEqual(
        deltas,
        [
            QueryRelevanceDelta("locking", "SCAR-API-0008", 0, 1),
            QueryRelevanceDelta("locking", "SCAR-LANG-PYTHON-DB-0001", 1, 0),
            QueryRelevanceDelta("sqlite", "SCAR-API-0008", 0, 1),
            QueryRelevanceDelta("sqlite", "SCAR-LANG-PYTHON-DB-0001", 1, 0),
        ],
    )

  def test_reconcile_explicit_overrides_passive_and_excludes_private_tiers(
      self,
  ) -> None:
    """GH-520: Explicit stage-report ratings override passive citation inference without double counting."""
    from lib.scars.relevance import (
        QueryRelevanceDelta,
        ScarRelevanceRating,
        reconcile_session_query_relevance,
    )

    passive = [
        QueryRelevanceDelta("sqlite", "SCAR-API-0008", 0, 1),
        QueryRelevanceDelta("sqlite", "SCAR-LANG-PYTHON-DB-0001", 1, 0),
    ]
    explicit = [
        ScarRelevanceRating("sqlite", "SCAR-API-0008", True),
        ScarRelevanceRating("sqlite", "SCAR-LOCAL-DB-0001", False),
        ScarRelevanceRating("cache", "SCAR-ARCH-0021", False),
    ]
    reconciled = reconcile_session_query_relevance(explicit, passive)
    self.assertEqual(
        reconciled,
        (
            QueryRelevanceDelta("cache", "SCAR-ARCH-0021", 0, 1),
            QueryRelevanceDelta("sqlite", "SCAR-API-0008", 1, 0),
            QueryRelevanceDelta("sqlite", "SCAR-LANG-PYTHON-DB-0001", 1, 0),
        ),
    )

  def test_target90_audit_and_closeout_reconcile_transcript_and_stage_reports(
      self,
  ) -> None:
    """GH-520: audit_target90_state and seal_scar_mining_receipt combine passive transcript and explicit report ratings."""
    import json
    from lib.scars.closeout import (
        audit_target90_state,
        seal_scar_mining_receipt,
    )
    from lib.transcript_audit import (
        audit_transcripts,
        extract_passive_query_relevance_from_report,
    )

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8") as fh:
        json.dump({"ticketId": "GH-520"}, fh)
      with open(os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8") as fh:
        fh.write("# Plan\n\nApplies SCAR-LANG-PYTHON-DB-0001.\n")
      with open(
          os.path.join(state_dir, "15_archaeology_receipt.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "ticket_id": "GH-520",
                "scar_relevance": [
                    {
                        "query": "sqlite locking",
                        "scar_id": "SCAR-API-0008",
                        "relevant": True,
                    },
                ],
            },
            fh,
        )

      transcript_path = os.path.join(tmp, "transcript.jsonl")
      records = [
          {
              "type": "PLANNER_RESPONSE",
              "step_index": 1,
              "tool_calls": [
                  {
                      "name": "call_mcp_tool",
                      "args": {
                          "ToolName": "workflow_query_scars",
                          "Arguments": json.dumps(
                              {"query": "sqlite locking", "language": "python"}
                          ),
                      },
                  },
                  {
                      "name": "call_mcp_tool",
                      "args": {
                          "ToolName": "workflow_query_scars",
                          "Arguments": json.dumps(
                              {"query": "", "language": "universal"}
                          ),
                      },
                  },
              ],
          },
          {
              "type": "GENERIC",
              "step_index": 2,
              "content": json.dumps({
                  "status": "OK",
                  "totalResults": 2,
                  "scars": [
                      {"id": "SCAR-LANG-PYTHON-DB-0001"},
                      {"id": "SCAR-API-0008"},
                  ],
                  "alreadyLoaded": [],
              }),
          },
          {
              "type": "GENERIC",
              "step_index": 3,
              "content": json.dumps({
                  "status": "OK",
                  "totalResults": 1,
                  "scars": [{"id": "SCAR-WIRE-0001"}],
                  "alreadyLoaded": [],
              }),
          },
      ]
      with open(transcript_path, "w", encoding="utf-8") as fh:
        for rec in records:
          fh.write(json.dumps(rec) + "\n")

      t_report = audit_transcripts(
          transcript_path, plan_path=os.path.join(state_dir, "20_plan.md")
      )
      passive_from_report = extract_passive_query_relevance_from_report(t_report)
      self.assertEqual(len(passive_from_report), 4)
      self.assertTrue(
          all(d.scar_id != "SCAR-WIRE-0001" for d in passive_from_report)
      )

      audit_res = audit_target90_state(
          state_dir, workspace_dir=tmp, transcript_path=transcript_path
      )
      # Explicit rating flipped SCAR-API-0008 from irrelevant to relevant
      deltas_by_key = {
          (d["query_term"], d["scar_id"]): (d["relevant_delta"], d["irrelevant_delta"])
          for d in audit_res.query_relevance_deltas
      }
      self.assertEqual(deltas_by_key[("sqlite", "SCAR-API-0008")], (1, 0))
      self.assertEqual(deltas_by_key[("sqlite", "SCAR-LANG-PYTHON-DB-0001")], (1, 0))
      self.assertNotIn(("universal", "SCAR-WIRE-0001"), deltas_by_key)

      receipt = seal_scar_mining_receipt(
          state_dir,
          disposition="no_scars",
          reason="Zero regret signals.",
          transcript_path=transcript_path,
      )
      self.assertEqual(len(receipt.query_relevance_deltas), 4)


class TestTelemetryQueryRelevanceStorage(unittest.TestCase):
  """Tests scar_query_relevance persistence, v1 upgrade, bundled-only filtering, and idempotency (GH-520)."""

  def test_telemetry_store_records_bundled_only_and_upgrades_populated_v1_db(
      self,
  ) -> None:
    """GH-520: Upgrades populated v1 scar_telemetry.db and stores bundled-only (query_term, scar_id) counters."""
    import sqlite3
    from lib.scars.relevance import QueryRelevanceDelta
    from lib.scars.telemetry import (
        TELEMETRY_SCHEMA_VERSION,
        ScarTelemetryStore,
    )

    self.assertEqual(TELEMETRY_SCHEMA_VERSION, 2)

    with tempfile.TemporaryDirectory() as tmp:
      db_path = os.path.join(tmp, "scar_telemetry.db")
      # Seed a populated v1 database snapshot (SCAR-DB-0004)
      conn = sqlite3.connect(db_path)
      try:
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO meta VALUES ('schema_version', '1');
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
            INSERT INTO ticket_runs (run_id, repo_fingerprint, ticket_id, makeflow_version, completed_at)
            VALUES ('run_legacy_1', 'fp_1', 'GH-100', '1.0.0', '2026-12-01T00:00:00Z');
            """
        )
        conn.commit()
      finally:
        conn.close()

      store = ScarTelemetryStore(db_path)
      # Record direct deltas including private IDs that must be excluded
      res1 = store.record_query_relevance([
          QueryRelevanceDelta("sqlite", "SCAR-LANG-PYTHON-DB-0001", 1, 0),
          QueryRelevanceDelta("sqlite", "SCAR-API-0008", 0, 2),
          QueryRelevanceDelta("sqlite", "SCAR-LOCAL-DB-0001", 0, 5),
          QueryRelevanceDelta("sqlite", "SCAR-USER-API-0002", 1, 0),
          QueryRelevanceDelta("sqlite", "SCAR-CUSTOM-NET-0003", 0, 1),
      ])
      self.assertEqual(res1["recorded"], 2)
      self.assertEqual(res1["skippedPrivate"], 3)

      # Accumulate second call
      store.record_query_relevance([
          QueryRelevanceDelta("sqlite", "SCAR-API-0008", 0, 1),
      ])

      stats_all = store.get_query_relevance_stats(min_irrelevant=0)
      by_key = {
          (r["query_term"], r["scar_id"]): (r["relevant_count"], r["irrelevant_count"])
          for r in stats_all
      }
      self.assertEqual(
          by_key,
          {
              ("sqlite", "SCAR-API-0008"): (0, 3),
              ("sqlite", "SCAR-LANG-PYTHON-DB-0001"): (1, 0),
          },
      )

      noisy_only = store.get_query_relevance_stats(
          min_irrelevant=2, only_zero_relevant=True
      )
      self.assertEqual(len(noisy_only), 1)
      self.assertEqual(noisy_only[0]["scar_id"], "SCAR-API-0008")
      self.assertEqual(noisy_only[0]["irrelevant_count"], 3)

      # Legacy v1 row must remain intact
      conn = sqlite3.connect(db_path)
      try:
        cur = conn.cursor()
        cur.execute("SELECT ticket_id FROM ticket_runs WHERE run_id = 'run_legacy_1'")
        self.assertEqual(cur.fetchone(), ("GH-100",))
      finally:
        conn.close()

  def test_closeout_ingests_query_relevance_idempotently_into_user_telemetry_db(
      self,
  ) -> None:
    """GH-520: scar_miner.py closeout persists session relevance counters idempotently in scar_telemetry.db."""
    import io
    import json
    from lib.scars.miner import ScarMinerScript
    from lib.scars.telemetry import ScarTelemetryStore

    with tempfile.TemporaryDirectory() as tmp:
      fake_home = os.path.join(tmp, "home")
      ws_dir = os.path.join(tmp, "repo")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(state_dir, exist_ok=True)

      with open(os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8") as fh:
        json.dump({"ticketId": "GH-520"}, fh)
      with open(
          os.path.join(state_dir, "15_archaeology_receipt.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "ticket_id": "GH-520",
                "scar_relevance": [
                    {"query": "sqlite locking", "scar_id": "SCAR-LANG-PYTHON-DB-0001", "relevant": True},
                    {"query": "sqlite locking", "scar_id": "SCAR-API-0008", "relevant": False},
                    {"query": "sqlite locking", "scar_id": "SCAR-LOCAL-DB-0001", "relevant": False},
                ],
            },
            fh,
        )

      args = [
          "closeout",
          "--workspace",
          ws_dir,
          "--home",
          fake_home,
          "--agent",
          "gemini",
          "--no-scars",
          "--reason",
          "Zero blockers.",
      ]
      out1, err1 = io.StringIO(), io.StringIO()
      self.assertEqual(ScarMinerScript().execute(args=args, stdout=out1, stderr=err1), 0, msg=err1.getvalue())
      payload1 = json.loads(out1.getvalue())
      db_path = payload1["telemetryDbPath"]
      self.assertTrue(db_path.startswith(fake_home))

      # Re-running closeout must stay idempotent without double counting
      out2, err2 = io.StringIO(), io.StringIO()
      self.assertEqual(ScarMinerScript().execute(args=args, stdout=out2, stderr=err2), 0, msg=err2.getvalue())

      stats = ScarTelemetryStore(db_path).get_query_relevance_stats(min_irrelevant=0)
      by_key = {
          (r["query_term"], r["scar_id"]): (r["relevant_count"], r["irrelevant_count"])
          for r in stats
      }
      self.assertEqual(
          by_key,
          {
              ("locking", "SCAR-API-0008"): (0, 1),
              ("locking", "SCAR-LANG-PYTHON-DB-0001"): (1, 0),
              ("sqlite", "SCAR-API-0008"): (0, 1),
              ("sqlite", "SCAR-LANG-PYTHON-DB-0001"): (1, 0),
          },
      )


class TestTarget90RelevancePreviewAndPosting(unittest.TestCase):
  """Tests Target 90 sanitized relevance preview, --drop-term, and opt-in GitHub comment posting (GH-520)."""

  def test_sanitize_relevance_deltas_redacts_workspace_and_drops_user_terms(
      self,
  ) -> None:
    """GH-520: Auto-drops private workspace terms, honors --drop-term, and renders versioned JSON comment."""
    from lib.scars.relevance import (
        RELEVANCE_COMMENT_TAG,
        QueryRelevanceDelta,
        sanitize_session_relevance_deltas,
    )

    with tempfile.TemporaryDirectory() as tmp:
      ws_dir = os.path.join(tmp, "acme_billing")
      os.makedirs(ws_dir, exist_ok=True)
      deltas = [
          QueryRelevanceDelta("sqlite", "SCAR-LANG-PYTHON-DB-0001", 1, 0),
          QueryRelevanceDelta("sqlite", "SCAR-API-0008", 0, 1),
          QueryRelevanceDelta("acme_billing", "SCAR-API-0008", 0, 1),
          QueryRelevanceDelta("secret_codename", "SCAR-API-0008", 0, 1),
      ]
      preview = sanitize_session_relevance_deltas(
          deltas,
          workspace_dir=ws_dir,
          env={"USER": "alice_dev"},
          drop_terms=("secret_codename",),
          makeflow_version="2.1.0",
      )
      self.assertEqual(
          [(d.query_term, d.scar_id) for d in preview.deltas],
          [
              ("sqlite", "SCAR-API-0008"),
              ("sqlite", "SCAR-LANG-PYTHON-DB-0001"),
          ],
      )
      self.assertIn("acme_billing", preview.redacted_terms)
      self.assertIn("secret_codename", preview.dropped_terms)
      self.assertIn(RELEVANCE_COMMENT_TAG, preview.comment_markdown)
      self.assertNotIn("acme_billing", preview.comment_markdown)
      self.assertNotIn("secret_codename", preview.comment_markdown)

  def test_scar_miner_upstream_feedback_relevance_preview_and_approved_comment(
      self,
  ) -> None:
    """GH-520: upstream-feedback --mode relevance previews with zero gh calls and posts with --approved."""
    import io
    import json
    from unittest import mock
    from lib.scars.miner import ScarMinerScript

    with tempfile.TemporaryDirectory() as tmp:
      ws_dir = os.path.join(tmp, "proprietary_widget")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "90_scar_mining_receipt.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "schemaVersion": 1,
                "ticketId": "GH-520",
                "disposition": "no_scars",
                "reason": "Clean run.",
                "regretSignalCount": 0,
                "queryRelevanceDeltas": [
                    {
                        "query_term": "sqlite",
                        "scar_id": "SCAR-API-0008",
                        "relevant_delta": 0,
                        "irrelevant_delta": 1,
                    },
                    {
                        "query_term": "proprietary_widget",
                        "scar_id": "SCAR-API-0008",
                        "relevant_delta": 0,
                        "irrelevant_delta": 1,
                    },
                    {
                        "query_term": "internal_feature",
                        "scar_id": "SCAR-API-0008",
                        "relevant_delta": 0,
                        "irrelevant_delta": 1,
                    },
                ],
            },
            fh,
        )

      # 1. Preview mode must make zero gh calls
      with mock.patch("lib.scars.miner.subprocess.run") as mock_run:
        out, err = io.StringIO(), io.StringIO()
        rc = ScarMinerScript().execute(
            args=[
                "upstream-feedback",
                "--mode",
                "relevance",
                "--workspace",
                ws_dir,
                "--drop-term",
                "internal_feature",
            ],
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 0, msg=err.getvalue())
        mock_run.assert_not_called()
        preview = json.loads(out.getvalue())
        self.assertTrue(preview["previewOnly"])
        self.assertFalse(preview["submitted"])
        self.assertEqual(len(preview["deltas"]), 1)
        self.assertEqual(preview["deltas"][0]["query_term"], "sqlite")
        self.assertIn("proprietary_widget", preview["redactedTerms"])
        self.assertIn("internal_feature", preview["droppedTerms"])

      # 2. Approved mode with auto-discovery posts comment via gh issue comment --body-file
      posted_bodies = []

      def _fake_subprocess(cmd, **kwargs):
        res = mock.Mock()
        res.returncode = 0
        res.stderr = ""
        if cmd[:3] == ["gh", "auth", "status"]:
          res.stdout = "Logged in"
        elif cmd[:3] == ["gh", "repo", "view"]:
          res.stdout = '{"nameWithOwner": "hedges333/makeflow-skill"}'
        elif cmd[:3] == ["gh", "issue", "list"]:
          res.stdout = json.dumps([
              {
                  "number": 777,
                  "title": "[TELEMETRY] Scar Keyword Relevance Feedback",
                  "labels": [{"name": "scar-telemetry"}],
              }
          ])
        elif cmd[:3] == ["gh", "issue", "comment"]:
          body_idx = cmd.index("--body-file") + 1
          with open(cmd[body_idx], "r", encoding="utf-8") as bf:
            posted_bodies.append((cmd[3], bf.read()))
          res.stdout = "https://github.com/hedges333/makeflow-skill/issues/777#issuecomment-1\n"
        else:
          res.stdout = ""
        return res

      with (
          mock.patch("lib.scars.miner.shutil.which", return_value="/usr/bin/gh"),
          mock.patch("lib.scars.miner.subprocess.run", side_effect=_fake_subprocess),
      ):
        out2, err2 = io.StringIO(), io.StringIO()
        rc2 = ScarMinerScript().execute(
            args=[
                "upstream-feedback",
                "--mode",
                "relevance",
                "--workspace",
                ws_dir,
                "--drop-term",
                "internal_feature",
                "--approved",
            ],
            stdout=out2,
            stderr=err2,
        )
        self.assertEqual(rc2, 0, msg=err2.getvalue())
        submitted = json.loads(out2.getvalue())
        self.assertTrue(submitted["submitted"])
        self.assertEqual(submitted["issueNumber"], 777)
        self.assertEqual(len(posted_bodies), 1)
        self.assertEqual(posted_bodies[0][0], "777")
        self.assertIn("makeflow-scar-relevance-v1", posted_bodies[0][1])
        self.assertNotIn("proprietary_widget", posted_bodies[0][1])
        self.assertNotIn("internal_feature", posted_bodies[0][1])

      # 3. Fail closed when auto-discovery finds zero tracking issues and --issue is omitted
      def _empty_list_subprocess(cmd, **kwargs):
        res = mock.Mock()
        res.returncode = 0
        res.stderr = ""
        if cmd[:3] == ["gh", "issue", "list"]:
          res.stdout = "[]"
        else:
          res.stdout = '{"nameWithOwner": "hedges333/makeflow-skill"}'
        return res

      with (
          mock.patch("lib.scars.miner.shutil.which", return_value="/usr/bin/gh"),
          mock.patch(
              "lib.scars.miner.subprocess.run", side_effect=_empty_list_subprocess
          ),
      ):
        out3, err3 = io.StringIO(), io.StringIO()
        rc3 = ScarMinerScript().execute(
            args=[
                "upstream-feedback",
                "--mode",
                "relevance",
                "--workspace",
                ws_dir,
                "--approved",
            ],
            stdout=out3,
            stderr=err3,
        )
        self.assertNotEqual(rc3, 0)
        self.assertIn("--issue", err3.getvalue())


class TestMaintainerKeywordFeedbackAggregation(unittest.TestCase):
  """Tests passive comment parsing, noisy keyword highlighting, and maintain_scars keyword-feedback CLI (GH-520)."""

  def test_parse_relevance_comment_blocks_enforces_schema_bounds_and_allowlists(
      self,
  ) -> None:
    """GH-520: Parses valid comment payloads and skips malformed, private-ID, or out-of-envelope blocks safely."""
    import json
    from lib.scars.relevance import (
        MAX_RELEVANCE_DELTA_PER_ENTRY,
        RELEVANCE_COMMENT_TAG,
        parse_relevance_comment_blocks,
    )

    valid_payload = {
        "schema": RELEVANCE_COMMENT_TAG,
        "schemaVersion": 1,
        "makeflow_version": "2.1.0",
        "deltas": [
            ["sqlite", "SCAR-API-0008", 0, 2],
            ["sqlite", "SCAR-LANG-PYTHON-DB-0001", 1, 0],
            # Bad entries inside valid block must be skipped safely
            ["sqlite", "SCAR-LOCAL-DB-0001", 0, 5],
            ["sqlite", "SCAR-API-0008", True, 1],
            ["sqlite", "SCAR-API-0008", 0, MAX_RELEVANCE_DELTA_PER_ENTRY + 1],
            ["../etc/passwd", "SCAR-API-0008", 0, 1],
        ],
    }
    malformed_comment = {
        "body": f"<!-- {RELEVANCE_COMMENT_TAG} -->\n```json\n{{not valid json\n```"
    }
    wrong_version_comment = {
        "body": (
            f"<!-- {RELEVANCE_COMMENT_TAG} -->\n```json\n"
            + json.dumps({
                "schema": RELEVANCE_COMMENT_TAG,
                "schemaVersion": 99,
                "deltas": [["sqlite", "SCAR-API-0008", 0, 1]],
            })
            + "\n```"
        )
    }
    unrelated_comment = {"body": "Thanks for the update!"}
    valid_comment = {
        "body": (
            f"### Deltas\n<!-- {RELEVANCE_COMMENT_TAG} -->\n```json\n"
            + json.dumps(valid_payload)
            + "\n```"
        )
    }

    deltas, blocks_parsed, blocks_skipped = parse_relevance_comment_blocks([
        unrelated_comment,
        valid_comment,
        malformed_comment,
        wrong_version_comment,
    ])
    self.assertEqual(blocks_parsed, 1)
    self.assertEqual(blocks_skipped, 2)
    self.assertEqual(
        [(d.query_term, d.scar_id, d.relevant_delta, d.irrelevant_delta) for d in deltas],
        [
            ("sqlite", "SCAR-API-0008", 0, 2),
            ("sqlite", "SCAR-LANG-PYTHON-DB-0001", 1, 0),
        ],
    )

  def test_maintain_scars_keyword_feedback_aggregates_and_flags_noisy_keywords(
      self,
  ) -> None:
    """GH-520: scripts/maintain_scars.py keyword-feedback highlights zero-relevant / high-irrelevant pairs with JSON paths."""
    import io
    import json
    from unittest import mock
    from lib.scars.maintenance import MaintainScarsScript
    from lib.scars.relevance import (
        RELEVANCE_COMMENT_TAG,
        QueryRelevanceDelta,
    )
    from lib.scars.telemetry import ScarTelemetryStore

    with tempfile.TemporaryDirectory() as tmp:
      scars_dir = os.path.join(tmp, "scars")
      upstream_dir = os.path.join(tmp, "scars_upstream")
      os.makedirs(os.path.join(scars_dir, "universal"), exist_ok=True)
      os.makedirs(os.path.join(upstream_dir, "python"), exist_ok=True)

      scar_json_path = os.path.join(scars_dir, "universal", "SCAR-API-0008.json")
      with open(scar_json_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "id": "SCAR-API-0008",
                "title": "Sample API Scar",
                "keywords": ["sqlite cache", "fifo eviction"],
            },
            fh,
        )

      comments_path = os.path.join(tmp, "comments.json")
      c1_body = (
          f"<!-- {RELEVANCE_COMMENT_TAG} -->\n```json\n"
          + json.dumps({
              "schema": RELEVANCE_COMMENT_TAG,
              "schemaVersion": 1,
              "deltas": [
                  ["sqlite", "SCAR-API-0008", 0, 2],
                  ["sqlite", "SCAR-LANG-PYTHON-DB-0001", 2, 1],
              ],
          })
          + "\n```"
      )
      c2_body = (
          f"<!-- {RELEVANCE_COMMENT_TAG} -->\n```json\n"
          + json.dumps({
              "schema": RELEVANCE_COMMENT_TAG,
              "schemaVersion": 1,
              "deltas": [
                  ["sqlite", "SCAR-API-0008", 0, 3],
              ],
          })
          + "\n```"
      )
      with open(comments_path, "w", encoding="utf-8") as fh:
        json.dump({"comments": [{"body": c1_body}, {"body": c2_body}]}, fh)

      # Seed local telemetry DB for --include-local-db merge test
      telemetry_db = os.path.join(tmp, "scar_telemetry.db")
      ScarTelemetryStore(telemetry_db).record_query_relevance([
          QueryRelevanceDelta("sqlite", "SCAR-API-0008", 0, 1),
      ])

      out, err = io.StringIO(), io.StringIO()
      rc = MaintainScarsScript().execute(
          args=[
              "keyword-feedback",
              "--comments-json",
              comments_path,
              "--include-local-db",
              "--telemetry-db",
              telemetry_db,
              "--scars-dir",
              scars_dir,
              "--upstream-dir",
              upstream_dir,
              "--min-irrelevant",
              "3",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      report = json.loads(out.getvalue())
      self.assertEqual(report["blocks_parsed"], 2)
      self.assertEqual(len(report["noisy_candidates"]), 1)
      cand = report["noisy_candidates"][0]
      self.assertEqual(cand["query_term"], "sqlite")
      self.assertEqual(cand["scar_id"], "SCAR-API-0008")
      self.assertEqual(cand["relevant_count"], 0)
      self.assertEqual(cand["irrelevant_count"], 6)
      self.assertTrue(cand["in_keywords"])
      self.assertTrue(cand["source_file"].endswith("SCAR-API-0008.json"))

      # Markdown format renders table
      out_md, err_md = io.StringIO(), io.StringIO()
      rc_md = MaintainScarsScript().execute(
          args=[
              "keyword-feedback",
              "--comments-json",
              comments_path,
              "--scars-dir",
              scars_dir,
              "--upstream-dir",
              upstream_dir,
              "--format",
              "markdown",
          ],
          stdout=out_md,
          stderr=err_md,
      )
      self.assertEqual(rc_md, 0, msg=err_md.getvalue())
      self.assertIn("SCAR-API-0008", out_md.getvalue())
      self.assertIn("make build-scars", out_md.getvalue())

      # Mocked gh auto-discovery + gh issue view
      def _fake_gh(cmd, **kwargs):
        res = mock.Mock()
        res.returncode = 0
        res.stderr = ""
        if cmd[:3] == ["gh", "issue", "list"]:
          res.stdout = json.dumps([
              {
                  "number": 777,
                  "title": "[TELEMETRY] Scar Keyword Relevance Feedback",
                  "labels": [],
              }
          ])
        elif cmd[:3] == ["gh", "issue", "view"]:
          res.stdout = json.dumps({"comments": [{"body": c1_body}]})
        else:
          res.stdout = ""
        return res

      with mock.patch("lib.scars.maintenance.subprocess.run", side_effect=_fake_gh):
        out_gh, err_gh = io.StringIO(), io.StringIO()
        rc_gh = MaintainScarsScript().execute(
            args=[
                "keyword-feedback",
                "--scars-dir",
                scars_dir,
                "--upstream-dir",
                upstream_dir,
                "--min-irrelevant",
                "2",
            ],
            stdout=out_gh,
            stderr=err_gh,
        )
        self.assertEqual(rc_gh, 0, msg=err_gh.getvalue())
        gh_report = json.loads(out_gh.getvalue())
        self.assertEqual(gh_report["issue_number"], 777)
        self.assertEqual(gh_report["noisy_candidates"][0]["irrelevant_count"], 2)


class TestRound1NboRollup(unittest.TestCase):
  """Tests Round 1 NBO-1 through NBO-4 fixes (GH-520)."""

  def test_nbo1_public_manifest_package_names_helper_used_by_relevance(self) -> None:
    """NBO-1: lib/scars/sanitizer exposes public extract_manifest_package_names and relevance uses it."""
    from lib.scars.sanitizer import extract_manifest_package_names

    relevance_path = os.path.join(REPO_ROOT, "lib", "scars", "relevance.py")
    with open(relevance_path, "r", encoding="utf-8") as fh:
      src = fh.read()
    self.assertNotIn("_extract_manifest_package_names", src)
    self.assertIn("extract_manifest_package_names", src)

    with tempfile.TemporaryDirectory() as tmp:
      with open(os.path.join(tmp, "pyproject.toml"), "w", encoding="utf-8") as fh:
        fh.write('[project]\nname = "acme-core"\n')
      self.assertIn("acme-core", extract_manifest_package_names(tmp))

  def test_nbo2_and_nbo3_keyword_feedback_wraps_gh_errors_and_clarifies_help(
      self,
  ) -> None:
    """NBO-2 & NBO-3: Wraps gh timeout/JSON errors in RuntimeError and clarifies --include-local-db help."""
    import io
    import subprocess
    from unittest import mock
    from lib.scars.maintenance import MaintainScarsScript

    # NBO-3: help text clarifies local-only vs combined behavior
    help_out, help_err = io.StringIO(), io.StringIO()
    rc_help = MaintainScarsScript().execute(
        args=["keyword-feedback", "--help"], stdout=help_out, stderr=help_err
    )
    self.assertEqual(rc_help, 0, msg=help_err.getvalue())
    help_text = " ".join(help_out.getvalue().split())
    self.assertIn("local-only", help_text)
    self.assertIn("--issue", help_text)

    # NBO-2: TimeoutExpired on gh issue list -> contextual RuntimeError
    with mock.patch(
        "lib.scars.maintenance.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["gh"], timeout=30),
    ):
      out1, err1 = io.StringIO(), io.StringIO()
      rc1 = MaintainScarsScript().execute(
          args=["keyword-feedback"], stdout=out1, stderr=err1
      )
      self.assertEqual(rc1, 1)
      self.assertIn("gh issue list failed", err1.getvalue())

    # NBO-2: Invalid JSON from gh issue view -> contextual RuntimeError
    bad_json_res = mock.Mock(returncode=0, stdout="{not-json", stderr="")
    with mock.patch(
        "lib.scars.maintenance.subprocess.run", return_value=bad_json_res
    ):
      out2, err2 = io.StringIO(), io.StringIO()
      rc2 = MaintainScarsScript().execute(
          args=["keyword-feedback", "--issue", "777"], stdout=out2, stderr=err2
      )
      self.assertEqual(rc2, 1)
      self.assertIn("gh issue view returned invalid JSON", err2.getvalue())

  def test_nbo4_explicit_relevance_orders_numeric_rounds_before_promoted_review(
      self,
  ) -> None:
    """NBO-4: extract_explicit_relevance_from_state sorts round<N> numerically and loads 40_critic_review.json last."""
    import json
    from lib.scars.relevance import (
        extract_explicit_relevance_from_state,
        reconcile_session_query_relevance,
    )

    with tempfile.TemporaryDirectory() as state_dir:
      for fname, rel_val in (
          ("40_critic_review_round2.json", False),
          ("40_critic_review_round10.json", True),
          ("40_critic_review.json", False),
      ):
        with open(os.path.join(state_dir, fname), "w", encoding="utf-8") as fh:
          json.dump(
              {
                  "scar_relevance": [
                      {
                          "query": "sqlite",
                          "scar_id": "SCAR-API-0008",
                          "relevant": rel_val,
                      }
                  ]
              },
              fh,
          )

      ratings = extract_explicit_relevance_from_state(state_dir)
      self.assertEqual(
          [r.source for r in ratings],
          [
              "40_critic_review_round2.json",
              "40_critic_review_round10.json",
              "40_critic_review.json",
          ],
      )
      # Promoted 40_critic_review.json (relevant=False) takes final precedence
      reconciled = reconcile_session_query_relevance(ratings, ())
      self.assertEqual(len(reconciled), 1)
      self.assertEqual((reconciled[0].relevant_delta, reconciled[0].irrelevant_delta), (0, 1))

  def test_framework_and_bundled_pack_relevance_recorded_while_private_pack_blocked(
      self,
  ) -> None:
    """GH-884: SCAR-FW-* and bundled SCAR-PACK-* record keyword relevance while private SCAR-PACK-* drops."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.relevance import (
        QueryRelevanceDelta,
        ScarRelevanceRating,
        aggregate_relevance_feedback,
        is_filter_only_query,
        normalize_query_terms,
        parse_relevance_comment_blocks,
        reconcile_session_query_relevance,
        sanitize_session_relevance_deltas,
    )
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    self.assertTrue(is_filter_only_query("SCAR-FW-REACT-STATE-0001"))
    self.assertTrue(is_filter_only_query("SCAR-PACK-CHROME-DEVTOOLS-0001"))
    self.assertEqual(
        normalize_query_terms("SCAR-FW-REACT-STATE-0001 hydration mismatch"),
        ("hydration", "mismatch"),
    )
    self.assertEqual(
        normalize_query_terms("SCAR-PACK-CHROME-DEVTOOLS-0001 network throttle"),
        ("network", "throttle"),
    )

    ratings = (
        ScarRelevanceRating(
            query="hydration mismatch",
            scar_id="SCAR-FW-REACT-STATE-0001",
            relevant=True,
        ),
        ScarRelevanceRating(
            query="network throttle",
            scar_id="SCAR-PACK-CHROME-DEVTOOLS-0001",
            relevant=False,
        ),
        ScarRelevanceRating(
            query="internal secrets",
            scar_id="SCAR-PACK-ACME-INTERNAL-0001",
            relevant=True,
        ),
    )
    reconciled = reconcile_session_query_relevance(ratings, ())
    reconciled_ids = {d.scar_id for d in reconciled}
    self.assertEqual(
        reconciled_ids,
        {"SCAR-FW-REACT-STATE-0001", "SCAR-PACK-CHROME-DEVTOOLS-0001"},
    )
    self.assertNotIn("SCAR-PACK-ACME-INTERNAL-0001", reconciled_ids)

    with tempfile.TemporaryDirectory() as tmp_root:
      db_path = os.path.join(tmp_root, "scar_telemetry.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_root, "repo"))
      receipt = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-884",
          disposition="no_scars",
          reason="Clean run.",
          regret_signal_count=0,
          sealed_at="2026-12-30T14:00:00Z",
      )
      raw_deltas = (
          QueryRelevanceDelta("hydration", "SCAR-FW-REACT-STATE-0001", 1, 0),
          QueryRelevanceDelta("network", "SCAR-PACK-CHROME-DEVTOOLS-0001", 0, 2),
          QueryRelevanceDelta("secrets", "SCAR-PACK-ACME-INTERNAL-0001", 3, 0),
      )
      ingest = store.ingest_receipt(
          receipt,
          repo_fingerprint=fp,
          makeflow_version="2.0.0",
          query_relevance_deltas=raw_deltas,
      )
      self.assertEqual(ingest["queryRelevanceRecorded"], 2)
      rows = store.get_query_relevance_stats(min_irrelevant=0)
      stored_ids = {r["scar_id"] for r in rows}
      self.assertEqual(
          stored_ids,
          {"SCAR-FW-REACT-STATE-0001", "SCAR-PACK-CHROME-DEVTOOLS-0001"},
      )

      preview = sanitize_session_relevance_deltas(
          raw_deltas, makeflow_version="2.0.0"
      )
      self.assertEqual(
          {d.scar_id for d in preview.deltas},
          {"SCAR-FW-REACT-STATE-0001", "SCAR-PACK-CHROME-DEVTOOLS-0001"},
      )
      parsed, blocks_parsed, _ = parse_relevance_comment_blocks(
          [{"body": preview.comment_markdown}]
      )
      self.assertEqual(blocks_parsed, 1)
      self.assertEqual(
          {d.scar_id for d in parsed},
          {"SCAR-FW-REACT-STATE-0001", "SCAR-PACK-CHROME-DEVTOOLS-0001"},
      )
      agg = aggregate_relevance_feedback(raw_deltas, min_irrelevant=2)
      agg_ids = {p["scar_id"] for p in agg["pairs"]}
      self.assertEqual(
          agg_ids,
          {"SCAR-FW-REACT-STATE-0001", "SCAR-PACK-CHROME-DEVTOOLS-0001"},
      )


if __name__ == "__main__":
  unittest.main()

"""Hermetic behavioral tests for Target 90 closeout audit, Tri-Axis triage, and receipts (GH-402)."""

import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


def _write_json(path: str, payload: dict) -> None:
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    json.dump(payload, fh, indent=2)


def _write_jsonl(path: str, records: list) -> None:
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    for rec in records:
      fh.write(json.dumps(rec) + "\n")


class TestTarget90CloseoutEngine(unittest.TestCase):
  """Tests Target 90 regret-signal extraction, Tri-Axis closeout, and receipt validation (GH-402)."""

  def test_audit_extracts_critic_blockers_bounces_bot_accepts_tdd_anomalies_and_scars(
      self,
  ) -> None:
    """GH-402: audit_target90_state aggregates all four regret signal sources and exposed scars."""
    from lib.scars.closeout import audit_target90_state

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)

      _write_json(
          os.path.join(state_dir, "10_ticket.json"),
          {"ticketId": "GH-402", "branch": "feat/402-closeout"},
      )
      _write_json(
          os.path.join(state_dir, "active_target.json"),
          {
              "target": "T90",
              "targetName": "codified-scars-consolidated",
              "previousTarget": "T80",
              "status": "ACTIVE",
              "complete": False,
              "ticketId": "GH-402",
              "retractedPremiseBounces": 1,
          },
      )
      _write_json(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          {
              "round": 1,
              "verdict": "REJECTED",
              "blockers": [
                  {
                      "id": "BLK-1",
                      "pillar": "Architecture",
                      "location": "lib/guards/turn_boundary.py:210",
                      "wound": "Hook injection collision broke release check.",
                      "trap": "Assumed T90 used pause-gate entry rules.",
                      "diagnostic_invariant": "Keep T90 out of PAUSE_GATE_TARGETS.",
                  }
              ],
              "non_blocking_observations": [],
          },
      )
      _write_json(
          os.path.join(state_dir, "40_critic_review_round2.json"),
          {
              "round": 2,
              "verdict": "APPROVED",
              "blockers": [],
              "non_blocking_observations": [],
          },
      )
      _write_json(
          os.path.join(state_dir, "70_bot_triage.json"),
          {
              "hosting_mode": "GITHUB",
              "pr_number": 402,
              "ci_status": "PASSING",
              "quiescence_satisfied": True,
              "checks": [{"name": "ci", "status": "SUCCESS", "details": "ok"}],
              "findings": [
                  {
                      "source": "copilot",
                      "location": "lib/scars/closeout.py:55",
                      "summary": "Missing schemaVersion check.",
                      "action": "Accept",
                      "rationale": "Added schemaVersion == 1 check.",
                      "resolved": True,
                      "missed_by_local_critic": "Critic skipped forward-compat parser path.",
                  }
              ],
              "ready_to_land": True,
          },
      )
      _write_json(
          os.path.join(state_dir, "30_tdd_receipt.json"),
          {
              "forensic_log": [
                  {"event": "TEST_DRIFT", "detail": "Test file edited mid-green"}
              ]
          },
      )
      _write_json(
          os.path.join(state_dir, "loaded_scars.json"),
          {
              "ticketId": "GH-402",
              "loadedIds": [
                  "SCAR-WIRE-0001",
                  "SCAR-LOCAL-DATA-0001",
                  "SCAR-USER-API-0003",
              ],
          },
      )
      _write_json(
          os.path.join(state_dir, "30_tdd_report.json"),
          {
              "ticket_id": "GH-402",
              "changed_files": ["lib/scars/closeout.py"],
              "test_commands_run": [
                  {"command": "unittest", "exit_code": 0, "phase": "green"}
              ],
              "applied_scars": ["SCAR-PROC-0102", "SCAR-WIRE-0001"],
              "summary": "Implemented closeout.",
          },
      )

      report = audit_target90_state(state_dir, workspace_dir=ws_dir)
      self.assertEqual(report.ticket_id, "GH-402")
      self.assertEqual(report.critic_rounds, 2)
      self.assertEqual(report.critic_blockers, 1)
      self.assertEqual(report.bot_findings_accepted, 1)
      self.assertEqual(report.retracted_premise_bounces, 1)
      self.assertEqual(report.tdd_forensic_anomalies, 1)
      self.assertEqual(len(report.regret_signals), 4)

      signal_types = {sig.signal_type for sig in report.regret_signals}
      self.assertEqual(
          signal_types,
          {
              "critic_blocker",
              "retracted_premise_bounce",
              "bot_triage_accept",
              "tdd_forensic_anomaly",
          },
      )
      bot_sig = [s for s in report.regret_signals if s.signal_type == "bot_triage_accept"][0]
      self.assertEqual(
          bot_sig.missed_by_local_critic,
          "Critic skipped forward-compat parser path.",
      )

      exposed_by_id = {e.scar_id: e for e in report.scars_exposed}
      self.assertEqual(exposed_by_id["SCAR-WIRE-0001"].source_tier, "bundled")
      self.assertEqual(exposed_by_id["SCAR-WIRE-0001"].exposure_kind, "queried")
      self.assertEqual(exposed_by_id["SCAR-LOCAL-DATA-0001"].source_tier, "project")
      self.assertEqual(exposed_by_id["SCAR-USER-API-0003"].source_tier, "user")
      self.assertEqual(exposed_by_id["SCAR-PROC-0102"].source_tier, "core-md")
      self.assertEqual(exposed_by_id["SCAR-PROC-0102"].exposure_kind, "cited")
      self.assertIn("D < N * C", report.automation_prompt)
      self.assertIn("D < N * C", report.to_dict()["automationPrompt"])
      self.assertNotIn("graduationPrompt", report.to_dict())

  def test_closeout_enforces_tri_axis_human_dismissal_and_versioned_receipt(
      self,
  ) -> None:
    """GH-402: seal_scar_mining_receipt enforces zero-signal, Tri-Axis, human turn, and schemaVersion."""
    from lib.scars.closeout import (
        SCAR_MINING_RECEIPT_FILENAME,
        seal_scar_mining_receipt,
        validate_scar_mining_receipt,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(
          os.path.join(state_dir, "10_ticket.json"),
          {"ticketId": "GH-402"},
      )

      # Zero regret signals allows no_scars directly
      receipt_zero = seal_scar_mining_receipt(
          state_dir,
          disposition="no_scars",
          reason="Clean zero-blocker session.",
      )
      self.assertEqual(receipt_zero.schema_version, 1)
      self.assertEqual(receipt_zero.disposition, "no_scars")
      ok, msg, loaded = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-402"
      )
      self.assertTrue(ok, msg)
      self.assertIsNotNone(loaded)

      # Add a critic blocker so regret signals > 0
      _write_json(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          {
              "round": 1,
              "verdict": "REJECTED",
              "blockers": [
                  {
                      "id": "BLK-1",
                      "pillar": "Verification",
                      "location": "lib/scars/closeout.py:10",
                      "wound": "Flaky fixture.",
                      "trap": "Shared temp path.",
                      "diagnostic_invariant": "Use TemporaryDirectory.",
                  }
              ],
              "non_blocking_observations": [],
          },
      )

      # Existing no_scars receipt is now invalid because regret signals > 0
      ok_stale, stale_reason, _ = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-402"
      )
      self.assertFalse(ok_stale)
      self.assertIn("regret", stale_reason.lower())

      # Attempting no_scars fails when regret signals > 0
      with self.assertRaises(ValueError):
        seal_scar_mining_receipt(
            state_dir, disposition="no_scars", reason="Trying to skip"
        )

      # Attempting dismissed without valid Tri-Axis fails
      with self.assertRaises(ValueError):
        seal_scar_mining_receipt(
            state_dir,
            disposition="dismissed",
            axis="invalid_axis",
            reason="Bad axis",
        )

      # Attempting dismissed without post-T90 human confirmation turn fails when transcript exists
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_json(
          os.path.join(state_dir, "gate_entry.json"),
          {
              "gate": "T90",
              "entryStepIndex": 5,
              "transcriptPath": transcript_path,
          },
      )
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 4, "type": "USER_INPUT", "content": "Merge"},
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
          ],
      )
      with self.assertRaises(PermissionError):
        seal_scar_mining_receipt(
            state_dir,
            disposition="dismissed",
            axis="axis3a",
            reason="Stale test fixture in consumer repo.",
            transcript_path=transcript_path,
        )

      # After human confirmation response, dismissed with axis3a seals cleanly
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 4, "type": "USER_INPUT", "content": "Merge"},
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Dismiss Axis 3a fixture debt?",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Dismiss regret signal?",
                                      "options": ["Dismiss (Axis 3a)", "Save scar"],
                                  }
                              ]
                          },
                      }
                  ],
              },
              {"step_index": 7, "type": "GENERIC", "content": "A1: Dismiss (Axis 3a)"},
          ],
      )
      receipt_dis = seal_scar_mining_receipt(
          state_dir,
          disposition="dismissed",
          axis="axis3a",
          reason="Stale test fixture in consumer repo.",
          transcript_path=transcript_path,
      )
      self.assertEqual(receipt_dis.disposition, "dismissed")
      self.assertEqual(receipt_dis.axis_triage[0]["axis"], "axis3a")

      # Forward-compat: tolerates unknown extra keys in JSON (SCAR-WIRE-0001)
      receipt_path = os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME)
      with open(receipt_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
      raw["futureTelemetryTag"] = "gh-394"
      _write_json(receipt_path, raw)

      ok_valid, msg_valid, _ = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-402"
      )
      self.assertTrue(ok_valid, msg_valid)

      # Ticket ID mismatch fails validation
      ok_mis, mis_reason, _ = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-999"
      )
      self.assertFalse(ok_mis)
      self.assertIn("GH-999", mis_reason)

  def test_round1_remediation_system_input_denied_ask_and_short_scar_id_extraction(
      self,
  ) -> None:
    """GH-402 Round 1 remediation: rejects SYSTEM USER_INPUT, denied ask_question, and extracts [SCAR-ID: ...] triggers."""
    from lib.scars.closeout import (
        audit_target90_state,
        seal_scar_mining_receipt,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(
          os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-402"}
      )
      _write_json(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          {
              "round": 1,
              "verdict": "REJECTED",
              "blockers": [
                  {
                      "id": "BLK-1",
                      "pillar": "Verification",
                      "location": "lib/scars/closeout.py:10",
                      "wound": "Missing short scar extraction.",
                      "trap": "Matched only full SCAR- tokens.",
                      "diagnostic_invariant": "Normalize [SCAR-ID: CAT-NN].",
                  }
              ],
              "non_blocking_observations": [],
          },
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_json(
          os.path.join(state_dir, "gate_entry.json"),
          {
              "gate": "T90",
              "entryStepIndex": 5,
              "transcriptPath": transcript_path,
          },
      )

      # 1. SYSTEM USER_INPUT and denied ask_question + later unrelated GENERIC must NOT satisfy dismissal
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "Enter T90"},
              {
                  "step_index": 6,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Reminder: check hooks.",
              },
              {
                  "step_index": 7,
                  "type": "PLANNER_RESPONSE",
                  "content": "Prose mentioning [SCAR-ID: PROC-99] should not trigger.",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {"questions": [{"question": "Dismiss?", "options": ["Yes", "No"]}]},
                      }
                  ],
              },
              {
                  "step_index": 8,
                  "type": "GENERIC",
                  "content": (
                      "================================================================================\n"
                      "[SCAR-ID: HCI-08] ASK_QUESTION_WITHOUT_CHAT_CONTEXT\n"
                      "--------------------------------------------------------------------------------\n"
                      "TRIGGER (THIS):  Denied ask_question.\n"
                  ),
              },
              {
                  "step_index": 9,
                  "type": "PLANNER_RESPONSE",
                  "content": "Running another tool instead.",
                  "tool_calls": [
                      {"name": "read_file", "args": {"Path": "/tmp/a.py"}}
                  ],
              },
              {"step_index": 10, "type": "GENERIC", "content": "file contents ok"},
          ],
      )

      with self.assertRaises(PermissionError):
        seal_scar_mining_receipt(
            state_dir,
            disposition="dismissed",
            axis="axis2",
            reason="Attempted bypass via SYSTEM USER_INPUT and denied ask_question.",
            transcript_path=transcript_path,
        )

      # 2. _extract_exposed_scars extracts [SCAR-ID: HCI-08] from tool-result denial only (ignores PLANNER_RESPONSE PROC-99)
      report = audit_target90_state(state_dir, transcript_path=transcript_path)
      exposed = {e.scar_id: e for e in report.scars_exposed}
      self.assertIn("SCAR-HCI-08", exposed)
      self.assertEqual(exposed["SCAR-HCI-08"].source_tier, "core-md")
      self.assertEqual(exposed["SCAR-HCI-08"].exposure_kind, "triggered")
      self.assertNotIn("SCAR-PROC-99", exposed)

  def test_closeout_runs_scoped_session_audit_persists_receipt_and_updates_history(
      self,
  ) -> None:
    """GH-419: Target 90 audit/closeout runs scoped transcript audit, persists receipt, and updates history.json."""
    from lib.scars.closeout import (
        SCAR_MINING_RECEIPT_FILENAME,
        ScarMiningReceipt,
        audit_target90_state,
        record_session_audit_in_history,
        render_target90_briefing,
        seal_scar_mining_receipt,
        validate_scar_mining_receipt,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(
          os.path.join(state_dir, "10_ticket.json"),
          {"ticketId": "GH-419", "branch": "feat/419-audit"},
      )
      with open(
          os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Plan\nEnforce `SCAR-WIRE-0001` and `SCAR-ARCH-08`.\n")
      with open(
          os.path.join(state_dir, "40_critic_review.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Review\nChecked `SCAR-WIRE-0001`.\n")

      transcript_path = os.path.join(
          ws_dir, "brain", "sess-active", ".system_generated", "logs", "transcript.jsonl"
      )
      _write_jsonl(
          transcript_path,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ToolName": '"workflow_query_scars"',
                              "Arguments": json.dumps({"language": "universal"}),
                          },
                      }
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": json.dumps({
                      "totalResults": 2,
                      "scars": [
                          {"id": "SCAR-WIRE-0001"},
                          {"id": "SCAR-LOCAL-DATA-0001"},
                      ],
                  }),
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "make check-plan"}}
                  ],
              },
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": (
                      "Command exited with code 2.\n\nCommand output:\n"
                      "[SCAR-ID: PROC-160] INVALID_PLAN_SPEC\n"
                      "TRIGGER (THIS):  Missing heading.\n"
                  ),
              },
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "git push"}}
                  ],
              },
              {
                  "step_index": 6,
                  "type": "GENERIC",
                  "content": "tool call denied by pre-tool hook: BLOCKED: [SCAR-ID: PROC-102] T60.",
              },
          ],
      )
      _write_json(
          os.path.join(state_dir, "gate_entry.json"),
          {"gate": "T90", "entryStepIndex": 6, "transcriptPath": transcript_path},
      )

      report = audit_target90_state(state_dir)
      self.assertIsNotNone(report.session_audit)
      assert report.session_audit is not None
      self.assertEqual(report.session_audit["total_calls"], 1)
      self.assertEqual(
          report.session_audit["citation_comparison"],
          {
              "returned_and_cited": ["SCAR-WIRE-0001"],
              "returned_not_cited": ["SCAR-LOCAL-DATA-0001"],
              "cited_not_returned": ["SCAR-ARCH-08"],
          },
      )
      self.assertEqual(
          report.session_audit["flight_recorder"]["pre_tool_denials"], 1
      )
      self.assertEqual(report.to_dict()["sessionAudit"], report.session_audit)

      briefing = render_target90_briefing(report)
      self.assertIn("## Session Audit Summary", briefing)
      self.assertIn("SCAR-WIRE-0001", briefing)
      self.assertIn("SCAR-LOCAL-DATA-0001", briefing)
      self.assertIn("SCAR-ARCH-08", briefing)
      self.assertNotIn("D < N * C", briefing)
      self.assertNotIn("regret signal", briefing.lower())

      receipt = seal_scar_mining_receipt(
          state_dir,
          disposition="no_scars",
          reason="Clean zero-blocker session.",
      )
      self.assertEqual(receipt.schema_version, 1)
      self.assertIsNotNone(receipt.session_audit)
      ok, msg, loaded = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-419"
      )
      self.assertTrue(ok, msg)
      self.assertIsNotNone(loaded)
      assert loaded is not None
      self.assertEqual(loaded.session_audit, receipt.session_audit)

      # Legacy receipt without sessionAudit still deserializes cleanly (SCAR-WIRE-0001)
      legacy = ScarMiningReceipt.from_dict({
          "schemaVersion": 1,
          "ticketId": "GH-402",
          "disposition": "no_scars",
          "reason": "Legacy",
          "regretSignalCount": 0,
      })
      self.assertIsNone(legacy.session_audit)

      # record_session_audit_in_history writes path-free metrics to matching ticket entry
      history_path = os.path.join(ws_dir, ".workflow", "history.json")
      _write_json(
          history_path,
          [
              {"id": "GH-400", "title": "Older ticket"},
              {"id": "GH-419", "title": "Target 90 scoped audit"},
          ],
      )
      updated = record_session_audit_in_history(
          history_path, "GH-419", receipt.session_audit
      )
      self.assertTrue(updated)
      with open(history_path, "r", encoding="utf-8") as fh:
        entries = json.load(fh)
      self.assertNotIn("session_audit", entries[0])
      self.assertIn("session_audit", entries[1])
      self.assertNotIn("transcript_path", entries[1]["session_audit"])
      self.assertEqual(
          entries[1]["session_audit"]["citation_comparison"]["returned_and_cited"],
          ["SCAR-WIRE-0001"],
      )
      self.assertEqual(
          entries[1]["session_audit"]["flight_recorder"]["pre_tool_denials"], 1
      )

      # Missing ticket returns False without error
      self.assertFalse(
          record_session_audit_in_history(
              history_path, "GH-999", receipt.session_audit
          )
      )
      self.assertTrue(
          os.path.isfile(os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME))
      )

  def test_nbo1_and_nbo2_exposed_scars_anchors_hook_denial_and_history_handles_malformed_json(
      self,
  ) -> None:
    """GH-419 NBO-1/NBO-2: Anchors hook-denial scar extraction and rejects malformed history.json cleanly."""
    from lib.scars.closeout import (
        audit_target90_state,
        record_session_audit_in_history,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(
          os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-419"}
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              # Executed command output mentioning hook denial text must NOT trigger SCAR-PROC-102
              {
                  "step_index": 1,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-08T10:00:00Z\n"
                      "Command exited with code 0.\n\n"
                      "Command output:\n"
                      "tool call denied by pre-tool hook: [SCAR-ID: PROC-102]\n"
                  ),
              },
              # Passive read_file output mentioning hook denial text must NOT trigger SCAR-PROC-124
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      "Showing lines 1-5 of 5\n"
                      "1: # checks tool call denied by pre-tool hook: [SCAR-ID: PROC-124]\n"
                  ),
              },
              # Real anchored PreToolUse hook denial with timestamp header MUST trigger SCAR-PROC-161
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-08T10:01:00Z\n"
                      "Completed At: 2026-12-08T10:01:00Z\n"
                      "tool call denied by pre-tool hook: [SCAR-ID: PROC-161] No ask_question at T20."
                  ),
              },
          ],
      )
      report = audit_target90_state(state_dir, transcript_path=transcript_path)
      exposed = {entry.scar_id: entry for entry in report.scars_exposed}
      self.assertIn("SCAR-PROC-161", exposed)
      self.assertEqual(exposed["SCAR-PROC-161"].exposure_kind, "triggered")
      self.assertNotIn("SCAR-PROC-102", exposed)
      self.assertNotIn("SCAR-PROC-124", exposed)

      # NBO-2: record_session_audit_in_history handles missing, malformed, and non-list history.json
      sample_audit = {"total_calls": 1, "hit_calls": 1, "zero_hit_calls": 0}
      missing_history = os.path.join(ws_dir, "missing_history.json")
      self.assertFalse(
          record_session_audit_in_history(missing_history, "GH-419", sample_audit)
      )

      malformed_history = os.path.join(ws_dir, "malformed_history.json")
      with open(malformed_history, "w", encoding="utf-8") as fh:
        fh.write("{not valid json")
      self.assertFalse(
          record_session_audit_in_history(malformed_history, "GH-419", sample_audit)
      )

      non_list_history = os.path.join(ws_dir, "object_history.json")
      _write_json(non_list_history, {"id": "GH-419"})
      self.assertFalse(
          record_session_audit_in_history(non_list_history, "GH-419", sample_audit)
      )


class TestTarget90PerCandidateTriageCoverage(unittest.TestCase):
  """Focused hermetic tests for 1-to-1 Target 90 triage, askQuestionSpec, and SCAR-HCI-08 parity (GH-414)."""

  _EXPECTED_PLAIN_OPTIONS = [
      "Real coding or workflow mistake (prevent it next time)",
      "One-off AI slip (no saved lesson needed)",
      "This project's own test or setup issue",
      "Makeflow tool or workflow bug",
  ]

  def _seed_blockers_state(self, ws_dir: str, count: int) -> str:
    """Seeds a Target 90 state directory with ``count`` critic blockers."""
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    _write_json(
        os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-414"}
    )
    if count > 0:
      blockers = [
          {
              "id": f"BLK-{idx}",
              "pillar": "Architecture" if idx % 2 else "Verification",
              "location": f"lib/scars/closeout.py:{idx * 40}",
              "wound": f"Blocker {idx} wound.",
              "trap": f"Blocker {idx} trap.",
              "diagnostic_invariant": f"Blocker {idx} invariant.",
          }
          for idx in range(1, count + 1)
      ]
      _write_json(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          {
              "round": 1,
              "verdict": "REJECTED",
              "blockers": blockers,
              "non_blocking_observations": [],
          },
      )
    return state_dir

  def _write_t90_gate_entry(
      self, state_dir: str, transcript_path: str, entry_step_index: int = 5
  ) -> None:
    """Writes a Target 90 gate_entry.json pointing at ``transcript_path``."""
    _write_json(
        os.path.join(state_dir, "gate_entry.json"),
        {
            "gate": "T90",
            "entryStepIndex": entry_step_index,
            "transcriptPath": transcript_path,
        },
    )

  def test_audit_ask_question_spec_and_next_required_action_across_counts(
      self,
  ) -> None:
    """GH-414: audit emits 1-to-1 askQuestionSpec and nextRequiredAction for 0, 1, and 3 issues."""
    from lib.scars.closeout import audit_target90_state

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 0)
      report_zero = audit_target90_state(state_dir).to_dict()
      self.assertEqual(report_zero["regretSignalCount"], 0)
      self.assertEqual(report_zero["askQuestionSpec"], [])
      self.assertIn("closeout", report_zero["nextRequiredAction"])
      self.assertIn("--no-scars", report_zero["nextRequiredAction"])

      self._seed_blockers_state(ws_dir, 1)
      report_one = audit_target90_state(state_dir).to_dict()
      self.assertEqual(len(report_one["askQuestionSpec"]), 1)
      q1 = report_one["askQuestionSpec"][0]
      self.assertIn("Item 1 of 1", q1["question"])
      self.assertIn("Code review blocker", q1["question"])
      self.assertIn("retrospective", q1["question"].lower())
      self.assertNotIn("lib/scars/closeout.py:40", q1["question"])
      self.assertNotIn("regret signal", q1["question"].lower())
      self.assertNotIn("D < N * C", q1["question"])
      self.assertEqual(q1["options"], self._EXPECTED_PLAIN_OPTIONS)
      self.assertFalse(q1["is_multi_select"])
      self.assertIn("humanBriefingTemplate", report_one["nextRequiredAction"])
      self.assertIn("askQuestionSpec", report_one["nextRequiredAction"])
      self.assertIn("PLANNER_RESPONSE", report_one["nextRequiredAction"])

      self._seed_blockers_state(ws_dir, 2)
      _write_json(
          os.path.join(state_dir, "70_bot_triage.json"),
          {
              "hosting_mode": "GITHUB",
              "pr_number": 414,
              "ci_status": "PASSING",
              "quiescence_satisfied": True,
              "checks": [{"name": "ci", "status": "SUCCESS", "details": "ok"}],
              "findings": [
                  {
                      "source": "copilot",
                      "location": "lib/scars/miner.py:1688",
                      "summary": "Mixed closeout skipped dismissal check.",
                      "action": "Accept",
                      "rationale": "Enforced dismissal check.",
                      "resolved": True,
                  }
              ],
              "ready_to_land": True,
          },
      )
      report_three = audit_target90_state(state_dir).to_dict()
      spec = report_three["askQuestionSpec"]
      self.assertEqual(report_three["regretSignalCount"], 3)
      self.assertEqual(len(spec), 3)
      self.assertIn("Item 1 of 3", spec[0]["question"])
      self.assertIn("Item 2 of 3", spec[1]["question"])
      self.assertIn("Item 3 of 3", spec[2]["question"])
      self.assertIn("Pull request review finding", spec[2]["question"])
      for item in spec:
        self.assertEqual(item["options"], self._EXPECTED_PLAIN_OPTIONS)
        self.assertFalse(item["is_multi_select"])

  def test_verify_dismissal_rejects_collapsed_ask_question_for_generic_and_user_input(
      self,
  ) -> None:
    """GH-414: collapsed 1-of-2 ask_question fails closed with SCAR-HCI-08 reflex for both GENERIC and USER_INPUT replies."""
    from lib.guards.turn_boundary import (
        load_transcript_steps,
        summarize_completed_ask_question_steps,
    )
    from lib.scars.closeout import (
        audit_target90_state,
        verify_human_dismissal_turn,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 2)
      audit_dict = audit_target90_state(state_dir).to_dict()
      spec = audit_dict["askQuestionSpec"]
      briefing = audit_dict["humanBriefingTemplate"]
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      self._write_t90_gate_entry(state_dir, transcript_path)

      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": briefing,
                  "tool_calls": [{"name": "ask_question", "args": {"questions": [spec[0]]}}],
              },
              {"step_index": 7, "type": "GENERIC", "content": "A1: Dismiss both"},
          ],
      )
      ok_gen, reason_gen = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=2
      )
      self.assertFalse(ok_gen)
      self.assertIn("SCAR-ID: HCI-0008", reason_gen)
      self.assertIn("TRIGGER (THIS):", reason_gen)
      self.assertIn("REFLEX (ACTION):", reason_gen)
      self.assertIn("1 of 2", reason_gen)
      self.assertIn("askQuestionSpec", reason_gen)

      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": briefing,
                  "tool_calls": [{"name": "ask_question", "args": {"questions": [spec[0]]}}],
              },
              {
                  "step_index": 7,
                  "type": "USER_INPUT",
                  "source": "USER_EXPLICIT",
                  "content": "Dismiss both",
              },
          ],
      )
      summary = summarize_completed_ask_question_steps(
          load_transcript_steps(transcript_path), 5
      )
      self.assertEqual(summary["completedCalls"], 1)
      self.assertEqual(summary["answeredQuestions"], 1)
      self.assertFalse(summary["hasPlainHumanReply"])
      ok_user, reason_user = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=2
      )
      self.assertFalse(ok_user)
      self.assertIn("1 of 2", reason_user)

  def test_verify_dismissal_accepts_full_batch_sequential_calls_and_class1_plain_chat(
      self,
  ) -> None:
    """GH-414: passes on full 2-question batch, sequential 1+1 calls, and Class 1 plain-chat replies."""
    from lib.scars.closeout import (
        audit_target90_state,
        verify_human_dismissal_turn,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 2)
      audit_dict = audit_target90_state(state_dir).to_dict()
      spec = audit_dict["askQuestionSpec"]
      briefing = audit_dict["humanBriefingTemplate"]
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      self._write_t90_gate_entry(state_dir, transcript_path)

      # Single 2-question batch
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": briefing,
                  "tool_calls": [{"name": "ask_question", "args": {"questions": spec}}],
              },
              {"step_index": 7, "type": "GENERIC", "content": "A1: Slip\nA2: Bug"},
          ],
      )
      ok_batch, msg_batch = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=2
      )
      self.assertTrue(ok_batch, msg_batch)

      # Sequential 1+1 calls
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": briefing,
                  "tool_calls": [{"name": "ask_question", "args": {"questions": [spec[0]]}}],
              },
              {"step_index": 7, "type": "GENERIC", "content": "A1: Slip"},
              {
                  "step_index": 8,
                  "type": "PLANNER_RESPONSE",
                  "content": "Item 2 of 2.",
                  "tool_calls": [{"name": "ask_question", "args": {"questions": [spec[1]]}}],
              },
              {"step_index": 9, "type": "GENERIC", "content": "A1: Bug"},
          ],
      )
      ok_seq, msg_seq = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=2
      )
      self.assertTrue(ok_seq, msg_seq)

      # Class 1 plain-chat reply without ask_question
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {"step_index": 6, "type": "PLANNER_RESPONSE", "content": briefing, "tool_calls": []},
              {
                  "step_index": 7,
                  "type": "USER_INPUT",
                  "source": "USER_EXPLICIT",
                  "content": "Item 1: axis2. Item 2: axis3b.",
              },
          ],
      )
      ok_class1, msg_class1 = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=2
      )
      self.assertTrue(ok_class1, msg_class1)

  def test_verify_dismissal_excludes_release_and_step2b_pickers_without_spoofing(
      self,
  ) -> None:
    """GH-414: excludes SemVer release and Step 2b pickers from triage counts and never lets their USER_INPUT spoof plain replies."""
    from lib.guards.turn_boundary import (
        load_transcript_steps,
        summarize_completed_ask_question_steps,
    )
    from lib.scars.closeout import (
        CloseoutCoverageError,
        audit_target90_state,
        seal_scar_mining_receipt,
        verify_human_dismissal_turn,
    )

    tier_picker = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": "Which scar storage tier should we save this lesson to?",
                    "options": [
                        "Project-local (.workflow/scars/scars_registry.db)",
                        "User-wide",
                        "Custom SQLite database",
                    ],
                }
            ]
        },
    }
    scope_picker = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": "Where should we save this custom database in scars.databases?",
                    "options": ["project-local", "user-global", "both"],
                }
            ]
        },
    }
    upstream_picker = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": "Share this lesson upstream on hedges333/makeflow-skill?",
                    "options": ["Yes, preview upstream issue", "No, keep local only"],
                }
            ]
        },
    }

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 2)
      audit_dict = audit_target90_state(state_dir).to_dict()
      spec = audit_dict["askQuestionSpec"]
      briefing = audit_dict["humanBriefingTemplate"]
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      self._write_t90_gate_entry(state_dir, transcript_path)

      # Release prompt with JSON-encoded tool name answered via USER_INPUT must fail closed
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Choose release version.",
                  "tool_calls": [
                      {
                          "name": '"ask_question"',
                          "args": {
                              "questions": [
                                  {
                                      "question": "Cut release?",
                                      "options": ["Unreleased", "patch", "minor", "major"],
                                  }
                              ]
                          },
                      }
                  ],
              },
              {
                  "step_index": 7,
                  "type": "USER_INPUT",
                  "source": "USER_EXPLICIT",
                  "content": "Unreleased",
              },
          ],
      )
      rel_summary = summarize_completed_ask_question_steps(
          load_transcript_steps(transcript_path), 5
      )
      self.assertEqual(rel_summary["completedCalls"], 0)
      self.assertFalse(rel_summary["hasPlainHumanReply"])
      ok_rel, _ = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=2
      )
      self.assertFalse(ok_rel)

      # Class 1 plain-chat triage followed by all three Step 2b pickers must pass
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {"step_index": 6, "type": "PLANNER_RESPONSE", "content": briefing, "tool_calls": []},
              {
                  "step_index": 7,
                  "type": "USER_INPUT",
                  "source": "USER_EXPLICIT",
                  "content": "Item 1: save axis1. Item 2: dismiss axis2.",
              },
              {"step_index": 8, "type": "PLANNER_RESPONSE", "content": "Tier?", "tool_calls": [tier_picker]},
              {"step_index": 9, "type": "GENERIC", "content": "A1: Project-local"},
              {"step_index": 10, "type": "PLANNER_RESPONSE", "content": "Scope?", "tool_calls": [scope_picker]},
              {"step_index": 11, "type": "GENERIC", "content": "A1: project-local"},
              {"step_index": 12, "type": "PLANNER_RESPONSE", "content": "Upstream?", "tool_calls": [upstream_picker]},
              {"step_index": 13, "type": "GENERIC", "content": "A1: No"},
          ],
      )
      ok_c1, msg_c1 = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=2
      )
      self.assertTrue(ok_c1, msg_c1)

      # Collapsed 1-of-2 triage + Step 2b tier picker must NOT sum to 2
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": briefing,
                  "tool_calls": [{"name": "ask_question", "args": {"questions": [spec[0]]}}],
              },
              {"step_index": 7, "type": "GENERIC", "content": "A1: Save 1 dismiss 2"},
              {"step_index": 8, "type": "PLANNER_RESPONSE", "content": "Tier?", "tool_calls": [tier_picker]},
              {"step_index": 9, "type": "GENERIC", "content": "A1: Project-local"},
          ],
      )
      with self.assertRaises(CloseoutCoverageError) as ctx_cov:
        seal_scar_mining_receipt(
            state_dir,
            reason="Mixed closeout with collapsed triage + tier picker.",
            candidates=[
                {"candidateIndex": 1, "disposition": "saved", "axis": "axis1", "scarId": "SCAR-LOCAL-PROC-0001"},
                {"candidateIndex": 2, "disposition": "dismissed", "axis": "axis2", "reason": "Slip."},
            ],
            transcript_path=transcript_path,
        )
      self.assertEqual(ctx_cov.exception.exit_code, 2)
      self.assertIn("1 of 2", str(ctx_cov.exception))

  def test_step2a_preserves_pr413_scar_hci_08_turn_boundary_parity(self) -> None:
    """GH-414: Step 2a passes PR #413 SCAR-HCI-08 when humanBriefingTemplate is in content and denies empty content."""
    from lib.guards.turn_boundary import (
        evaluate_ask_question_turn_boundary,
        load_transcript_steps,
    )
    from lib.scars.closeout import (
        audit_target90_state,
        verify_human_dismissal_turn,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 2)
      audit_dict = audit_target90_state(state_dir).to_dict()
      spec = audit_dict["askQuestionSpec"]
      briefing = audit_dict["humanBriefingTemplate"]
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      self._write_t90_gate_entry(state_dir, transcript_path)

      base_steps = [
          {"step_index": 4, "type": "USER_INPUT", "content": "Proceed to T90"},
          {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "Enter T90"},
          {
              "step_index": 6,
              "type": "PLANNER_RESPONSE",
              "content": "Running audit.",
              "tool_calls": [
                  {"name": "run_command", "args": {"CommandLine": "python3 scripts/scar_miner.py audit --workspace ."}}
              ],
          },
          {"step_index": 7, "type": "GENERIC", "content": '{"regretSignalCount": 2}'},
      ]

      # With briefing in content -> allowed by PR #413 guard
      _write_jsonl(
          transcript_path,
          base_steps
          + [
              {
                  "step_index": 8,
                  "type": "PLANNER_RESPONSE",
                  "content": briefing,
                  "tool_calls": [{"name": "ask_question", "args": {"questions": spec}}],
              }
          ],
      )
      allowed_ok, deny_ok = evaluate_ask_question_turn_boundary(
          transcript_path, state_dir=state_dir
      )
      self.assertTrue(allowed_ok, deny_ok)

      # With empty content -> denied by PR #413 guard and denied call fails dismissal check
      _write_jsonl(
          transcript_path,
          base_steps
          + [
              {
                  "step_index": 8,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{"name": "ask_question", "args": {"questions": spec}}],
              }
          ],
      )
      allowed_empty, deny_empty = evaluate_ask_question_turn_boundary(
          transcript_path, state_dir=state_dir
      )
      self.assertFalse(allowed_empty)
      self.assertIn("ASK_QUESTION_WITHOUT_CHAT_CONTEXT", deny_empty)

      _write_jsonl(
          transcript_path,
          load_transcript_steps(transcript_path)
          + [{"step_index": 9, "type": "GENERIC", "content": deny_empty}],
      )
      ok_denied, _ = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=2
      )
      self.assertFalse(ok_denied)

  def test_seal_closeout_rejects_collapsed_partial_duplicate_and_contradictory_inputs(
      self,
  ) -> None:
    """GH-414: seal_scar_mining_receipt raises CloseoutValidationError (exit_code 2) on invalid multi-issue inputs."""
    from lib.scars.closeout import (
        CloseoutValidationError,
        seal_scar_mining_receipt,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 2)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      self._write_t90_gate_entry(state_dir, transcript_path)

      invalid_calls = [
          dict(disposition="dismissed", axis="axis2", reason="Collapsed."),
          dict(
              disposition="dismissed",
              reason="Partial.",
              candidates=[{"candidateIndex": 1, "disposition": "dismissed", "axis": "axis2"}],
          ),
          dict(
              disposition="dismissed",
              reason="Duplicate.",
              candidates=[
                  {"candidateIndex": 1, "disposition": "dismissed", "axis": "axis2"},
                  {"candidateIndex": 1, "disposition": "dismissed", "axis": "axis3a"},
              ],
          ),
          dict(
              disposition="saved",
              saved_scar_ids=("SCAR-LOCAL-PROC-0099",),
              reason="Contradictory saved.",
              candidates=[
                  {"candidateIndex": 1, "disposition": "dismissed", "axis": "axis2", "reason": "Slip 1."},
                  {"candidateIndex": 2, "disposition": "dismissed", "axis": "axis3a", "reason": "Fixture 2."},
              ],
          ),
          dict(
              disposition="automated",
              automated_scar_ids=("SCAR-LOCAL-PROC-0099",),
              reason="Contradictory automated.",
              candidates=[
                  {"candidateIndex": 1, "disposition": "dismissed", "axis": "axis2", "reason": "Slip 1."},
                  {"candidateIndex": 2, "disposition": "dismissed", "axis": "axis3a", "reason": "Fixture 2."},
              ],
          ),
      ]
      for kwargs in invalid_calls:
        with self.assertRaises(CloseoutValidationError) as ctx:
          seal_scar_mining_receipt(
              state_dir, transcript_path=transcript_path, **kwargs
          )
        self.assertEqual(ctx.exception.exit_code, 2)

  def test_seal_mixed_dispositions_preserves_session_audit_and_records_accurate_telemetry(
      self,
  ) -> None:
    """GH-414 + GH-419: mixed per-candidate closeout preserves sessionAudit and records accurate per-candidate telemetry axes."""
    import sqlite3
    from lib.scars.closeout import (
        audit_target90_state,
        seal_scar_mining_receipt,
        validate_scar_mining_receipt,
    )
    from lib.scars.telemetry import ScarTelemetryStore

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 2)
      spec = audit_target90_state(state_dir).to_dict()["askQuestionSpec"]
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      self._write_t90_gate_entry(state_dir, transcript_path)
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Briefing.",
                  "tool_calls": [{"name": "ask_question", "args": {"questions": spec}}],
              },
              {"step_index": 7, "type": "GENERIC", "content": "A1: Dismiss\nA2: Save"},
          ],
      )

      receipt = seal_scar_mining_receipt(
          state_dir,
          reason="Reverse mixed closeout.",
          candidates=[
              {"candidateIndex": 1, "disposition": "dismissed", "axis": "axis2", "reason": "Random slip."},
              {"candidateIndex": 2, "disposition": "saved", "axis": "axis1", "scarId": "SCAR-LOCAL-PROC-0002"},
          ],
          transcript_path=transcript_path,
      )
      self.assertEqual(receipt.disposition, "saved")
      self.assertEqual(receipt.saved_scar_ids, ("SCAR-LOCAL-PROC-0002",))
      self.assertIsInstance(receipt.session_audit, dict)
      self.assertEqual(len(receipt.axis_triage), 2)
      self.assertEqual(receipt.axis_triage[0]["candidateIndex"], 1)
      self.assertEqual(receipt.axis_triage[1]["candidateIndex"], 2)

      ok_val, msg_val, loaded = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-414"
      )
      self.assertTrue(ok_val, msg_val)
      self.assertIsNotNone(loaded)
      self.assertEqual(loaded.axis_triage[0]["candidateIndex"], 1)
      self.assertEqual(loaded.axis_triage[1]["candidateIndex"], 2)

      tel_db = os.path.join(ws_dir, "scar_telemetry.db")
      ScarTelemetryStore(tel_db).ingest_receipt(
          receipt, repo_fingerprint="fp-gh414", makeflow_version="1.0.0"
      )
      conn = sqlite3.connect(tel_db)
      try:
        rows = conn.execute(
            "SELECT scar_id, axis, disposition FROM axis_events ORDER BY disposition"
        ).fetchall()
      finally:
        conn.close()
      self.assertEqual(
          rows,
          [
              (None, "axis2", "dismissed"),
              ("SCAR-LOCAL-PROC-0002", "axis1", "saved"),
          ],
      )

  def test_validate_receipt_rejects_shortfall_duplicate_missing_scar_id_and_empty_reason(
      self,
  ) -> None:
    """GH-414: validate_scar_mining_receipt rejects collapsed, duplicate, missing-scarId, and empty-reason receipts."""
    from lib.scars.closeout import (
        SCAR_MINING_RECEIPT_FILENAME,
        validate_scar_mining_receipt,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 2)
      receipt_path = os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME)
      base = {
          "schemaVersion": 1,
          "ticketId": "GH-414",
          "disposition": "saved",
          "reason": "Mixed.",
          "regretSignalCount": 2,
          "savedScarIds": ["SCAR-LOCAL-PROC-0001"],
          "automatedScarIds": [],
      }

      cases = [
          (
              [{"candidateIndex": 1, "disposition": "saved", "axis": "axis1", "scarId": "SCAR-LOCAL-PROC-0001", "reason": "a"}],
              "2",
          ),
          (
              [
                  {"candidateIndex": 1, "disposition": "dismissed", "axis": "axis2", "reason": "a"},
                  {"candidateIndex": 1, "disposition": "saved", "axis": "axis1", "scarId": "SCAR-LOCAL-PROC-0001", "reason": "b"},
              ],
              "candidate",
          ),
          (
              [
                  {"candidateIndex": 1, "disposition": "saved", "axis": "axis1", "reason": "Saved."},
                  {"candidateIndex": 2, "disposition": "dismissed", "axis": "axis2", "reason": "Slip."},
              ],
              "scarId",
          ),
          (
              [
                  {"candidateIndex": 1, "disposition": "saved", "axis": "axis1", "scarId": "SCAR-LOCAL-PROC-0001", "reason": "Saved."},
                  {"candidateIndex": 2, "disposition": "dismissed", "axis": "axis2", "reason": ""},
              ],
              "reason",
          ),
      ]
      for triage_entries, expected_token in cases:
        payload = dict(base, axisTriage=triage_entries)
        _write_json(receipt_path, payload)
        ok, msg, _ = validate_scar_mining_receipt(
            state_dir, expected_ticket_id="GH-414"
        )
        self.assertFalse(ok)
        self.assertIn(expected_token.lower(), msg.lower())

  def test_single_candidate_backward_compatibility_synthesizes_candidate_index_one(
      self,
  ) -> None:
    """GH-414: single-candidate (N == 1) closeout synthesizes candidateIndex == 1 without --candidate."""
    from lib.scars.closeout import seal_scar_mining_receipt

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_blockers_state(ws_dir, 1)
      rec = seal_scar_mining_receipt(
          state_dir,
          disposition="saved",
          saved_scar_ids=("SCAR-LOCAL-PROC-0001",),
          reason="Saved single lesson.",
      )
      self.assertEqual(len(rec.axis_triage), 1)
      self.assertEqual(rec.axis_triage[0]["candidateIndex"], 1)
      self.assertEqual(rec.axis_triage[0]["scarId"], "SCAR-LOCAL-PROC-0001")

  def test_candidate_spec_parser_and_triage_json_loader_boundaries(self) -> None:
    """GH-414: parse_candidate_disposition_spec and load_candidate_triage_json enforce strict exit-code-2 validation."""
    from lib.scars.closeout import (
        CloseoutValidationError,
        load_candidate_triage_json,
        parse_candidate_disposition_spec,
    )

    bad_specs = [
        "",
        "1:saved",
        "1:saved:axis1:SCAR-1:extra",
        "0:dismissed:axis2",
        "-1:dismissed:axis2",
        "²:dismissed:axis2",
        "1:unknown:axis2",
        "1:dismissed:axis9",
        "1:saved:axis1",
        "1:automated:axis1",
        "1:graduated:axis1:SCAR-LOCAL-PROC-0001",
        "1:dismissed:axis2:SCAR-LOCAL-PROC-0001",
    ]
    for bad in bad_specs:
      with self.assertRaises(CloseoutValidationError, msg=f"Spec should fail: {bad!r}") as ctx:
        parse_candidate_disposition_spec(bad)
      self.assertEqual(ctx.exception.exit_code, 2)

    with tempfile.TemporaryDirectory() as ws_dir:
      with self.assertRaises(CloseoutValidationError):
        load_candidate_triage_json("")
      with self.assertRaises(CloseoutValidationError):
        load_candidate_triage_json(os.path.join(ws_dir, "missing.json"))

      bad_json = os.path.join(ws_dir, "bad.json")
      with open(bad_json, "w", encoding="utf-8") as fh:
        fh.write("{not valid json")
      with self.assertRaises(CloseoutValidationError):
        load_candidate_triage_json(bad_json)

      for fname, raw_payload in (
          ("prim.json", "just a string"),
          ("no_key.json", {"other": []}),
          ("bad_entry.json", {"candidates": ["not-a-dict"]}),
      ):
        p = os.path.join(ws_dir, fname)
        with open(p, "w", encoding="utf-8") as fh:
          json.dump(raw_payload, fh)
        with self.assertRaises(CloseoutValidationError):
          load_candidate_triage_json(p)

      arr_json = os.path.join(ws_dir, "arr.json")
      with open(arr_json, "w", encoding="utf-8") as fh:
        json.dump([{"candidateIndex": 1, "disposition": "dismissed", "axis": "axis2"}], fh)
      arr_cands, arr_reason = load_candidate_triage_json(arr_json)
      self.assertEqual(len(arr_cands), 1)
      self.assertEqual(arr_reason, "")

      axis_key_json = os.path.join(ws_dir, "axis_key.json")
      _write_json(
          axis_key_json,
          {
              "reason": "Default triage reason.",
              "axisTriage": [{"candidateIndex": 1, "disposition": "dismissed", "axis": "axis2"}],
          },
      )
      ak_cands, ak_reason = load_candidate_triage_json(axis_key_json)
      self.assertEqual(len(ak_cands), 1)
      self.assertEqual(ak_reason, "Default triage reason.")

  def test_reference_manual_documents_step2a_step2b_and_session_audit(
      self,
  ) -> None:
    """GH-414 + GH-419: 12_request_history_ledger.md documents Step 2a/2b, per-candidate flags, and session audit."""
    manual_path = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "references",
        "12_request_history_ledger.md",
    )
    with open(manual_path, "r", encoding="utf-8") as fh:
      text = fh.read()
    for token in (
        "Step 2a",
        "Step 2b",
        "askQuestionSpec",
        "humanBriefingTemplate",
        "PLANNER_RESPONSE",
        "tool_calls: []",
        "--candidate",
        "--triage-json",
        "sessionAudit",
        "--update-history",
    ):
      self.assertIn(token, text)


class TestTarget90SimpleEnglishAndPreTriage(unittest.TestCase):
  """Hermetic behavioral tests for GH-427 Simple English retrospective briefings and pre-triage."""

  def _seed_state(
      self,
      ws_dir: str,
      *,
      blockers: list,
      round2_approved: bool = True,
      bot_findings: list = (),
  ) -> str:
    """Seeds a Target 90 state directory for GH-427 behavioral tests."""
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    _write_json(
        os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-427"}
    )
    if blockers:
      _write_json(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          {
              "round": 1,
              "verdict": "REJECTED",
              "blockers": blockers,
              "non_blocking_observations": [],
          },
      )
      if round2_approved:
        _write_json(
            os.path.join(state_dir, "40_critic_review_round2.json"),
            {
                "round": 2,
                "verdict": "APPROVED",
                "blockers": [],
                "non_blocking_observations": [],
            },
        )
    if bot_findings:
      _write_json(
          os.path.join(state_dir, "70_bot_triage.json"),
          {
              "hosting_mode": "GITHUB",
              "pr_number": 427,
              "ci_status": "PASSING",
              "quiescence_satisfied": True,
              "checks": [{"name": "ci", "status": "SUCCESS", "details": "ok"}],
              "findings": list(bot_findings),
              "ready_to_land": True,
          },
      )
    return state_dir

  def test_audit_emits_retrospective_status_simple_english_guidance_and_path_free_spec(
      self,
  ) -> None:
    """GH-427: audit marks resolved retrospectives, embeds Be brief rule and pre-triage buckets, and cleans askQuestionSpec."""
    from lib.scars.closeout import (
        SIMPLE_ENGLISH_WRITING_RULE,
        TARGET90_TRIAGE_GUIDANCE,
        audit_target90_state,
        render_target90_briefing,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_state(
          ws_dir,
          blockers=[
              {
                  "id": "BLK-1",
                  "pillar": "Architecture",
                  "location": "lib/scars/miner.py:1412-1440",
                  "wound": (
                      "Contradictory `--candidate` and `--axis` flags were accepted. "
                      "Internal `_run_closeout()` helper skipped validation."
                  ),
                  "trap": "Checked flags only in single-item branch.",
                  "diagnostic_invariant": "Reject contradictory CLI flag combinations.",
              }
          ],
          round2_approved=True,
          bot_findings=[
              {
                  "source": "copilot",
                  "location": "lib/scars/closeout.py:88",
                  "summary": "Missing reference check on closeout entry.",
                  "action": "Accept",
                  "rationale": "Added non-empty reference validation.",
                  "resolved": True,
              },
              {
                  "source": "copilot",
                  "location": "lib/scars/closeout.py:120",
                  "summary": "Unresolved follow-up gap in docs.",
                  "action": "Accept",
                  "rationale": "Track in follow-up ticket.",
                  "resolved": False,
              },
          ],
      )

      report = audit_target90_state(state_dir)
      data = report.to_dict()

      self.assertTrue(SIMPLE_ENGLISH_WRITING_RULE.startswith("Be brief."))
      self.assertIn("Do not use contractions", SIMPLE_ENGLISH_WRITING_RULE)
      self.assertEqual(data["triageGuidance"], TARGET90_TRIAGE_GUIDANCE)

      guidance = data["triageGuidance"]
      self.assertIn("Be brief.", guidance["simpleEnglishRule"])
      self.assertIn("potential resolutions", guidance["simpleEnglishRule"].lower())
      self.assertIn("verbatim", guidance["noVerbatimPaste"].lower())
      self.assertIn(
          "Contradictory CLI flags were accepted", guidance["noVerbatimPaste"]
      )
      self.assertIn("retrospective", guidance["retrospectiveFraming"].lower())
      self.assertIn("one-off", guidance["abstractionRule"].lower())
      self.assertIn("actionable", guidance["buckets"])
      self.assertIn("already_handled", guidance["buckets"])
      self.assertIn(
          "ask_question", guidance["buckets"]["already_handled"].lower()
      )
      self.assertIn(
          "details", guidance["buckets"]["already_handled"].lower()
      )

      candidates = data["candidates"]
      self.assertEqual(len(candidates), 3)
      self.assertIn("resolved", candidates[0]["retrospectiveStatus"].lower())
      self.assertIn("round 1", candidates[0]["retrospectiveStatus"].lower())
      self.assertIn("resolved", candidates[1]["retrospectiveStatus"].lower())
      self.assertIn("open", candidates[2]["retrospectiveStatus"].lower())

      spec = data["askQuestionSpec"]
      self.assertEqual(len(spec), 3)
      q0 = spec[0]["question"]
      self.assertIn("retrospective", q0.lower())
      self.assertNotIn("lib/scars/miner.py:1412-1440", q0)
      self.assertNotIn("`", q0)
      self.assertNotIn("_run_closeout()", q0)
      self.assertIn("Contradictory --candidate and --axis flags were accepted", q0)

      briefing = render_target90_briefing(report)
      self.assertIn("retrospective", briefing.lower())
      self.assertIn("## Pre-Triage Buckets", briefing)
      self.assertIn("Actionable", briefing)
      self.assertIn("Already handled", briefing)
      self.assertIn("Resolved in an earlier review round", briefing)
      self.assertNotIn("D < N * C", briefing)
      self.assertNotIn("regret signal", briefing.lower())
      self.assertNotIn("asking the user", briefing.lower())

      next_action = data["nextRequiredAction"]
      self.assertIn("Simple English", next_action)
      self.assertIn("already_handled", next_action)
      self.assertIn("verbatim", next_action.lower())
      self.assertIn("humanBriefingTemplate", next_action)
      self.assertIn("askQuestionSpec", next_action)

  def test_mixed_already_handled_and_actionable_enforces_actionable_only_coverage_and_telemetry(
      self,
  ) -> None:
    """GH-427: mixed closeout enforces ask_question coverage strictly on actionable items and preserves telemetry."""
    import sqlite3
    from lib.scars.closeout import (
        CloseoutCoverageError,
        audit_target90_state,
        seal_scar_mining_receipt,
        validate_scar_mining_receipt,
    )
    from lib.scars.telemetry import ScarTelemetryStore

    with tempfile.TemporaryDirectory() as ws_dir:
      blockers = [
          {
              "id": f"BLK-{idx}",
              "pillar": "Architecture",
              "location": f"lib/scars/closeout.py:{idx * 30}",
              "wound": f"Earlier blocker {idx} happened.",
              "trap": f"Trap {idx}.",
              "diagnostic_invariant": f"Invariant {idx}.",
          }
          for idx in range(1, 4)
      ]
      state_dir = self._seed_state(ws_dir, blockers=blockers, round2_approved=True)
      spec = audit_target90_state(state_dir).to_dict()["askQuestionSpec"]
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_json(
          os.path.join(state_dir, "gate_entry.json"),
          {"gate": "T90", "entryStepIndex": 5, "transcriptPath": transcript_path},
      )
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Summary of 2 already-handled items and 1 actionable item.",
                  "tool_calls": [
                      {"name": "ask_question", "args": {"questions": [spec[2]]}}
                  ],
              },
              {"step_index": 7, "type": "GENERIC", "content": "A1: One-off slip"},
          ],
      )

      # 2 already_handled + 1 actionable dismissed -> 1 answered ask_question passes!
      receipt = seal_scar_mining_receipt(
          state_dir,
          reason="Mixed actionable and already-handled closeout.",
          candidates=[
              {
                  "candidateIndex": 1,
                  "disposition": "already_handled",
                  "axis": "axis2",
                  "summary": "Contradictory CLI flags were accepted.",
                  "reference": "PR #426 / tests/test_scar_miner.py",
              },
              {
                  "candidateIndex": 2,
                  "disposition": "already_handled",
                  "axis": "axis3b",
                  "summary": "Target 90 briefing echoed raw critic jargon.",
                  "reference": "GH-427",
              },
              {
                  "candidateIndex": 3,
                  "disposition": "dismissed",
                  "axis": "axis2",
                  "reason": "One-off typo during draft.",
              },
          ],
          transcript_path=transcript_path,
      )
      self.assertEqual(receipt.disposition, "dismissed")
      self.assertEqual(receipt.regret_signal_count, 3)
      rec_dict = receipt.to_dict()
      self.assertEqual(rec_dict["actionableCount"], 1)
      self.assertEqual(rec_dict["alreadyHandledCount"], 2)
      self.assertEqual(
          receipt.axis_triage[0]["summary"],
          "Contradictory CLI flags were accepted.",
      )
      self.assertEqual(
          receipt.axis_triage[0]["reference"],
          "PR #426 / tests/test_scar_miner.py",
      )

      ok_val, msg_val, loaded = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-427"
      )
      self.assertTrue(ok_val, msg_val)
      self.assertIsNotNone(loaded)
      assert loaded is not None
      self.assertEqual(loaded.axis_triage[1]["reference"], "GH-427")

      tel_db = os.path.join(ws_dir, "scar_telemetry.db")
      ingest = ScarTelemetryStore(tel_db).ingest_receipt(
          receipt, repo_fingerprint="fp-gh427", makeflow_version="1.0.0"
      )
      self.assertEqual(ingest["axisEventsRecorded"], 3)
      conn = sqlite3.connect(tel_db)
      try:
        rows = conn.execute(
            "SELECT axis, disposition FROM axis_events ORDER BY axis, disposition"
        ).fetchall()
      finally:
        conn.close()
      self.assertEqual(
          rows,
          [
              ("axis2", "already_handled"),
              ("axis2", "dismissed"),
              ("axis3b", "already_handled"),
          ],
      )

      # 1 already_handled + 2 actionable (saved + dismissed) with only 1 answered ask_question MUST fail closed!
      with self.assertRaises(CloseoutCoverageError) as ctx_cov:
        seal_scar_mining_receipt(
            state_dir,
            reason="Two actionable items with only one question answered.",
            candidates=[
                {
                    "candidateIndex": 1,
                    "disposition": "already_handled",
                    "axis": "axis2",
                    "summary": "Fixed in PR.",
                    "reference": "PR #426",
                },
                {
                    "candidateIndex": 2,
                    "disposition": "saved",
                    "axis": "axis1",
                    "scarId": "SCAR-LOCAL-PROC-0001",
                },
                {
                    "candidateIndex": 3,
                    "disposition": "dismissed",
                    "axis": "axis2",
                    "reason": "One-off slip.",
                },
            ],
            transcript_path=transcript_path,
        )
      self.assertEqual(ctx_cov.exception.exit_code, 2)
      self.assertIn("SCAR-ID: HCI-0008", str(ctx_cov.exception))
      self.assertIn("1 of 2", str(ctx_cov.exception))

  def test_all_already_handled_closeout_omits_ask_question_and_validates_evidence(
      self,
  ) -> None:
    """GH-427: all-already-handled closeout seals without ask_question, enforces summary+reference, and validates receipts."""
    from lib.scars.closeout import (
        SCAR_MINING_RECEIPT_FILENAME,
        CloseoutValidationError,
        parse_candidate_disposition_spec,
        seal_scar_mining_receipt,
        validate_scar_mining_receipt,
        verify_human_dismissal_turn,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      blockers = [
          {
              "id": f"BLK-{idx}",
              "pillar": "Verification",
              "location": f"lib/scars/closeout.py:{idx * 25}",
              "wound": f"Ticket-specific defect {idx}.",
              "trap": f"Trap {idx}.",
              "diagnostic_invariant": f"Invariant {idx}.",
          }
          for idx in range(1, 3)
      ]
      state_dir = self._seed_state(ws_dir, blockers=blockers, round2_approved=True)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_json(
          os.path.join(state_dir, "gate_entry.json"),
          {"gate": "T90", "entryStepIndex": 5, "transcriptPath": transcript_path},
      )
      # Transcript has ZERO ask_question calls and ZERO post-T90 USER_INPUT turns
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "Enter T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Both earlier items are already handled. Ask if you want full details.",
              },
          ],
      )

      ok_zero, msg_zero = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=0
      )
      self.assertTrue(ok_zero, msg_zero)

      receipt = seal_scar_mining_receipt(
          state_dir,
          reason="All retrospective items already handled.",
          candidates=[
              {
                  "candidateIndex": 1,
                  "disposition": "already_handled",
                  "axis": "axis2",
                  "summary": "Contradictory flags were accepted.",
                  "reference": "PR #426 / tests/test_scar_miner.py:1340",
              },
              {
                  "candidateIndex": 2,
                  "disposition": "already_handled",
                  "axis": "axis3b",
                  "summary": "Briefing copied raw critic text.",
                  "reference": "GH-427",
              },
          ],
          transcript_path=transcript_path,
      )
      self.assertEqual(receipt.disposition, "already_handled")
      self.assertEqual(receipt.to_dict()["actionableCount"], 0)
      self.assertEqual(receipt.to_dict()["alreadyHandledCount"], 2)

      ok_rec, msg_rec, _ = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-427"
      )
      self.assertTrue(ok_rec, msg_rec)

      # Parser accepts colons inside already_handled references and rejects missing reference
      parsed_ref = parse_candidate_disposition_spec(
          "1:already_handled:axis2:tests/test_scar_miner.py:1340"
      )
      self.assertEqual(parsed_ref["disposition"], "already_handled")
      self.assertEqual(parsed_ref["reference"], "tests/test_scar_miner.py:1340")
      with self.assertRaises(CloseoutValidationError):
        parse_candidate_disposition_spec("1:already_handled:axis2")

      # Invalid already_handled combinations fail closed with exit_code 2
      invalid_cases = [
          dict(
              reason="",
              candidates=[
                  {"candidateIndex": 1, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed."},
                  {"candidateIndex": 2, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed.", "reference": "PR #426"},
              ],
          ),
          dict(
              reason="",
              candidates=[
                  {"candidateIndex": 1, "disposition": "already_handled", "axis": "axis2", "reference": "PR #426"},
                  {"candidateIndex": 2, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed.", "reference": "PR #426"},
              ],
          ),
          dict(
              reason="No scarId allowed.",
              candidates=[
                  {"candidateIndex": 1, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed.", "reference": "PR #426", "scarId": "SCAR-LOCAL-PROC-0001"},
                  {"candidateIndex": 2, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed.", "reference": "PR #426"},
              ],
          ),
          dict(
              disposition="already_handled",
              reason="Contradictory top-level.",
              candidates=[
                  {"candidateIndex": 1, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed.", "reference": "PR #426"},
                  {"candidateIndex": 2, "disposition": "dismissed", "axis": "axis2", "reason": "Dismissed."},
              ],
          ),
          dict(
              disposition="dismissed",
              reason="Top-level dismissed with only already_handled.",
              candidates=[
                  {"candidateIndex": 1, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed.", "reference": "PR #426"},
                  {"candidateIndex": 2, "disposition": "already_handled", "axis": "axis2", "summary": "Tracked.", "reference": "GH-427"},
              ],
          ),
      ]
      for kwargs in invalid_cases:
        with self.assertRaises(CloseoutValidationError) as ctx_err:
          seal_scar_mining_receipt(
              state_dir, transcript_path=transcript_path, **kwargs
          )
        self.assertEqual(ctx_err.exception.exit_code, 2)

      # Tampered receipts missing summary, missing reference, or carrying scarId fail validate_scar_mining_receipt
      receipt_path = os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME)
      for bad_entry, token in (
          ({"candidateIndex": 1, "disposition": "already_handled", "axis": "axis2", "reference": "PR #426"}, "summary"),
          ({"candidateIndex": 1, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed."}, "reference"),
          ({"candidateIndex": 1, "disposition": "already_handled", "axis": "axis2", "summary": "Fixed.", "reference": "PR #426", "scarId": "SCAR-LOCAL-PROC-0001"}, "scarid"),
      ):
        _write_json(
            receipt_path,
            {
                "schemaVersion": 1,
                "ticketId": "GH-427",
                "disposition": "already_handled",
                "reason": "All handled.",
                "regretSignalCount": 2,
                "savedScarIds": [],
                "automatedScarIds": [],
                "axisTriage": [
                    bad_entry,
                    {
                        "candidateIndex": 2,
                        "disposition": "already_handled",
                        "axis": "axis3b",
                        "summary": "Tracked.",
                        "reference": "GH-427",
                    },
                ],
            },
        )
        ok_bad, msg_bad, _ = validate_scar_mining_receipt(
            state_dir, expected_ticket_id="GH-427"
        )
        self.assertFalse(ok_bad)
        self.assertIn(token, msg_bad.lower())

    # Single-candidate (N == 1) shorthand for already_handled
    with tempfile.TemporaryDirectory() as ws_one:
      state_one = self._seed_state(
          ws_one,
          blockers=[
              {
                  "id": "BLK-1",
                  "pillar": "Verification",
                  "location": "lib/scars/closeout.py:10",
                  "wound": "One-off bug.",
                  "trap": "Trap.",
                  "diagnostic_invariant": "Invariant.",
              }
          ],
          round2_approved=True,
      )
      rec_one = seal_scar_mining_receipt(
          state_one,
          disposition="already_handled",
          axis="axis2",
          reference="PR #426 / tests/test_target90_closeout.py",
          reason="Fixed and covered by tests in current ticket.",
      )
      self.assertEqual(rec_one.disposition, "already_handled")
      self.assertEqual(rec_one.axis_triage[0]["candidateIndex"], 1)
      self.assertEqual(
          rec_one.axis_triage[0]["reference"],
          "PR #426 / tests/test_target90_closeout.py",
      )
      self.assertEqual(
          rec_one.axis_triage[0]["summary"],
          "Fixed and covered by tests in current ticket.",
      )
      ok_one, msg_one, _ = validate_scar_mining_receipt(
          state_one, expected_ticket_id="GH-427"
      )
      self.assertTrue(ok_one, msg_one)

  def test_reference_manual_documents_simple_english_retrospective_and_already_handled(
      self,
  ) -> None:
    """GH-427: 12_request_history_ledger.md embeds Simple English rules, retrospective framing, and pre-triage buckets."""
    manual_path = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "references",
        "12_request_history_ledger.md",
    )
    with open(manual_path, "r", encoding="utf-8") as fh:
      text = fh.read()
    for token in (
        "Be brief.",
        "retrospective",
        "verbatim",
        "potential resolutions",
        "Actionable",
        "Already handled",
        "already_handled",
        "--already-handled",
        "--reference",
        "Contradictory CLI flags were accepted",
        "full details",
    ):
      self.assertIn(token, text)

  def test_round1_remediation_blockers_and_nbos(self) -> None:
    """GH-427 Round 1 remediation: verifies BLOCKER-1..3 and NBO-1..4 boundaries."""
    import re
    from lib.scars.closeout import (
        SCAR_MINING_RECEIPT_FILENAME,
        TARGET90_TRIAGE_GUIDANCE,
        CloseoutValidationError,
        ScarMiningReceipt,
        audit_target90_state,
        build_target90_ask_question_spec,
        build_target90_next_required_action,
        seal_scar_mining_receipt,
        validate_scar_mining_receipt,
        verify_human_dismissal_turn,
    )
    from lib.scars.telemetry import ScarTelemetryStore

    # NBO-1: TARGET90_TRIAGE_GUIDANCE['buckets']['actionable'] and nextRequiredAction
    # model Simple English (<= 25 words per sentence, zero semicolons)
    def _assert_simple_sentences(text: str) -> None:
      self.assertNotIn(";", text)
      for sent in re.split(r"(?<=[.!?])\s+", text.strip()):
        words = [w for w in sent.split() if w]
        self.assertLessEqual(
            len(words),
            25,
            msg=f"Sentence exceeds 25 words ({len(words)}): {sent}",
        )

    _assert_simple_sentences(TARGET90_TRIAGE_GUIDANCE["buckets"]["actionable"])

    # NBO-2: ScarMiningReceipt.to_dict() falls back to self.disposition
    handcrafted = ScarMiningReceipt(
        schema_version=1,
        ticket_id="GH-427",
        disposition="already_handled",
        reason="All handled.",
        regret_signal_count=1,
        axis_triage=(
            {
                "candidateIndex": 1,
                "axis": "axis2",
                "summary": "Fixed.",
                "reference": "PR #1",
            },
        ),
    )
    hc_dict = handcrafted.to_dict()
    self.assertEqual(hc_dict["alreadyHandledCount"], 1)
    self.assertEqual(hc_dict["actionableCount"], 0)

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_state(
          ws_dir,
          blockers=[
              {
                  "id": "BLK-1",
                  "pillar": "Intent",
                  "location": "lib/scars/closeout.py:10",
                  "wound": "Why did this happen? Second sentence detail.",
                  "trap": "Trap.",
                  "diagnostic_invariant": "Invariant.",
              },
              {
                  "id": "BLK-2",
                  "pillar": "Verification",
                  "location": "lib/scars/closeout.py:20",
                  "wound": "Urgent mismatch!",
                  "trap": "Trap 2.",
                  "diagnostic_invariant": "Invariant 2.",
              },
          ],
          round2_approved=True,
      )
      report = audit_target90_state(state_dir)
      _assert_simple_sentences(build_target90_next_required_action(report))

      # NBO-4: wounds ending in '?' or '!' produce no double punctuation
      spec = build_target90_ask_question_spec(report)
      self.assertNotIn("?. ", spec[0]["question"])
      self.assertNotIn("!. ", spec[1]["question"])
      self.assertIn("Why did this happen. How should we classify", spec[0]["question"])
      self.assertIn("Urgent mismatch. How should we classify", spec[1]["question"])

      # BLOCKER-1: TARGET90_DISMISSAL_CONFIRMATION_REQUIRED reflex forbids verbatim paste
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_json(
          os.path.join(state_dir, "gate_entry.json"),
          {"gate": "T90", "entryStepIndex": 5, "transcriptPath": transcript_path},
      )
      _write_jsonl(
          transcript_path,
          [{"step_index": 5, "type": "PLANNER_RESPONSE", "content": "Enter T90"}],
      )
      ok_conf, msg_conf = verify_human_dismissal_turn(
          transcript_path, state_dir=state_dir, expected_question_count=1
      )
      self.assertFalse(ok_conf)
      self.assertIn("TARGET90_DISMISSAL_CONFIRMATION_REQUIRED", msg_conf)
      self.assertNotIn("print humanBriefingTemplate", msg_conf)
      self.assertNotIn("ask_question(questions=askQuestionSpec)", msg_conf)
      self.assertIn("Simple English", msg_conf)
      self.assertIn("already_handled", msg_conf)
      self.assertIn("askQuestionSpec", msg_conf)

      # BLOCKER-3: Python API rejects reference with candidates
      with self.assertRaises(CloseoutValidationError) as ctx_ref_cands:
        seal_scar_mining_receipt(
            state_dir,
            reference="PR #426",
            reason="Contradictory reference with candidates.",
            candidates=[
                {
                    "candidateIndex": 1,
                    "disposition": "already_handled",
                    "axis": "axis2",
                    "summary": "Fixed 1.",
                    "reference": "PR #426",
                },
                {
                    "candidateIndex": 2,
                    "disposition": "already_handled",
                    "axis": "axis2",
                    "summary": "Fixed 2.",
                    "reference": "PR #426",
                },
            ],
            transcript_path=transcript_path,
        )
      self.assertEqual(ctx_ref_cands.exception.exit_code, 2)

      # NBO-3: compute_stats(tier='all') and record_axis_event(disposition='already_handled')
      rec_ok = seal_scar_mining_receipt(
          state_dir,
          reason="All handled.",
          candidates=[
              {
                  "candidateIndex": 1,
                  "disposition": "already_handled",
                  "axis": "axis2",
                  "summary": "Fixed 1.",
                  "reference": "PR #426",
              },
              {
                  "candidateIndex": 2,
                  "disposition": "already_handled",
                  "axis": "axis3b",
                  "summary": "Tracked.",
                  "reference": "GH-427",
              },
          ],
          transcript_path=transcript_path,
      )
      tel_db = os.path.join(ws_dir, "telemetry.db")
      tel_store = ScarTelemetryStore(tel_db)
      ingested = tel_store.ingest_receipt(
          rec_ok, repo_fingerprint="fp-nbo3", makeflow_version="1.0.0"
      )
      tel_store.record_axis_event(
          run_id=ingested["runId"],
          axis="axis2",
          disposition="already_handled",
      )
      stats = tel_store.compute_stats(tier="all")
      self.assertEqual(stats["summary"]["axisCounts"]["axis2"], 2)
      self.assertEqual(stats["summary"]["axisCounts"]["axis3b"], 1)

      # BLOCKER-2: validate_scar_mining_receipt rejects mismatched dismissed+saved on N == 2
      receipt_path = os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME)
      _write_json(
          receipt_path,
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "dismissed",
              "reason": "Mixed mismatch.",
              "regretSignalCount": 2,
              "savedScarIds": ["SCAR-LOCAL-PROC-0001"],
              "automatedScarIds": [],
              "axisTriage": [
                  {
                      "candidateIndex": 1,
                      "disposition": "dismissed",
                      "axis": "axis2",
                      "reason": "Slip.",
                  },
                  {
                      "candidateIndex": 2,
                      "disposition": "saved",
                      "axis": "axis1",
                      "scarId": "SCAR-LOCAL-PROC-0001",
                      "reason": "Saved.",
                  },
              ],
          },
      )
      ok_dis_mix, _, _ = validate_scar_mining_receipt(
          state_dir, expected_ticket_id="GH-427"
      )
      self.assertFalse(ok_dis_mix)

    # BLOCKER-2 (zero signals): already_handled with expected_count == 0 must fail
    with tempfile.TemporaryDirectory() as ws_zero:
      state_zero = self._seed_state(ws_zero, blockers=[], round2_approved=False)
      _write_json(
          os.path.join(state_zero, SCAR_MINING_RECEIPT_FILENAME),
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "already_handled",
              "reason": "Forged zero-signal receipt.",
              "regretSignalCount": 0,
              "savedScarIds": [],
              "automatedScarIds": [],
              "axisTriage": [{}],
          },
      )
      ok_zero, msg_zero, _ = validate_scar_mining_receipt(
          state_zero, expected_ticket_id="GH-427"
      )
      self.assertFalse(ok_zero)
      self.assertIn("--no-scars", msg_zero)
      self.assertNotIn("--no_scars", msg_zero)

      # BLOCKER-3: no_scars rejects non-empty reference and scar IDs
      for kwargs in (
          dict(disposition="no_scars", reason="Clean.", reference="PR #1"),
          dict(
              disposition="no_scars",
              reason="Clean.",
              saved_scar_ids=("SCAR-LOCAL-PROC-0001",),
          ),
          dict(
              disposition="no_scars",
              reason="Clean.",
              automated_scar_ids=("SCAR-LOCAL-PROC-0001",),
          ),
      ):
        with self.assertRaises(CloseoutValidationError) as ctx_z:
          seal_scar_mining_receipt(state_zero, **kwargs)
        self.assertEqual(ctx_z.exception.exit_code, 2)

    # BLOCKER-2 & BLOCKER-3 on N == 1
    with tempfile.TemporaryDirectory() as ws_one:
      state_one = self._seed_state(
          ws_one,
          blockers=[
              {
                  "id": "BLK-1",
                  "pillar": "Architecture",
                  "location": "lib/scars/closeout.py:5",
                  "wound": "Single blocker.",
                  "trap": "Trap.",
                  "diagnostic_invariant": "Invariant.",
              }
          ],
          round2_approved=True,
      )
      receipt_one = os.path.join(state_one, SCAR_MINING_RECEIPT_FILENAME)
      for forged in (
          # Top-level already_handled with dismissed entry
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "already_handled",
              "reason": "Forged.",
              "regretSignalCount": 1,
              "savedScarIds": [],
              "automatedScarIds": [],
              "axisTriage": [
                  {"candidateIndex": 1, "axis": "axis2", "disposition": "dismissed"}
              ],
          },
          # Top-level already_handled with non-empty savedScarIds
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "already_handled",
              "reason": "Forged.",
              "regretSignalCount": 1,
              "savedScarIds": ["SCAR-LOCAL-PROC-0001"],
              "automatedScarIds": [],
              "axisTriage": [
                  {
                      "candidateIndex": 1,
                      "axis": "axis2",
                      "disposition": "already_handled",
                      "summary": "Fixed.",
                      "reference": "PR #1",
                  }
              ],
          },
          # Top-level already_handled with non-empty automatedScarIds
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "already_handled",
              "reason": "Forged.",
              "regretSignalCount": 1,
              "savedScarIds": [],
              "automatedScarIds": ["SCAR-LOCAL-PROC-0001"],
              "axisTriage": [
                  {
                      "candidateIndex": 1,
                      "axis": "axis2",
                      "disposition": "already_handled",
                      "summary": "Fixed.",
                      "reference": "PR #1",
                  }
              ],
          },
          # Top-level dismissed with only already_handled entry
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "dismissed",
              "reason": "Forged.",
              "regretSignalCount": 1,
              "savedScarIds": [],
              "automatedScarIds": [],
              "axisTriage": [
                  {
                      "candidateIndex": 1,
                      "axis": "axis2",
                      "disposition": "already_handled",
                      "summary": "Fixed.",
                      "reference": "PR #1",
                  }
              ],
          },
          # Round 2 NBO-2: top-level saved with zero saved entries
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "saved",
              "reason": "Forged saved.",
              "regretSignalCount": 1,
              "savedScarIds": ["SCAR-LOCAL-PROC-0001"],
              "automatedScarIds": [],
              "axisTriage": [
                  {
                      "candidateIndex": 1,
                      "axis": "axis2",
                      "disposition": "already_handled",
                      "summary": "Fixed.",
                      "reference": "PR #1",
                  }
              ],
          },
          # Round 2 NBO-2: top-level automated with zero automated entries
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "automated",
              "reason": "Forged automated.",
              "regretSignalCount": 1,
              "savedScarIds": [],
              "automatedScarIds": ["SCAR-LOCAL-PROC-0001"],
              "axisTriage": [
                  {
                      "candidateIndex": 1,
                      "axis": "axis2",
                      "disposition": "dismissed",
                      "reason": "Slip.",
                  }
              ],
          },
      ):
        _write_json(receipt_one, forged)
        ok_f, _, _ = validate_scar_mining_receipt(
            state_one, expected_ticket_id="GH-427"
        )
        self.assertFalse(ok_f, msg=f"Should reject forged receipt: {forged}")

      # BLOCKER-3: Python API rejects incompatible reference / scar IDs on N == 1
      bad_single_calls = [
          dict(
              disposition="dismissed",
              axis="axis2",
              reason="Slip.",
              reference="PR #1",
          ),
          dict(
              disposition="saved",
              saved_scar_ids=("SCAR-LOCAL-PROC-0001",),
              reason="Saved.",
              reference="PR #1",
          ),
          dict(
              disposition="automated",
              automated_scar_ids=("SCAR-LOCAL-PROC-0001",),
              reason="Automated.",
              reference="PR #1",
          ),
          dict(
              disposition="already_handled",
              axis="axis2",
              reference="PR #1",
              reason="Fixed.",
              saved_scar_ids=("SCAR-LOCAL-PROC-0001",),
          ),
          dict(
              disposition="already_handled",
              axis="axis2",
              reference="PR #1",
              reason="Fixed.",
              automated_scar_ids=("SCAR-LOCAL-PROC-0001",),
          ),
          dict(
              disposition="dismissed",
              axis="axis2",
              reason="Slip.",
              saved_scar_ids=("SCAR-LOCAL-PROC-0001",),
          ),
      ]
      for kwargs in bad_single_calls:
        with self.assertRaises(CloseoutValidationError, msg=f"Should fail: {kwargs}") as ctx_s:
          seal_scar_mining_receipt(state_one, **kwargs)
        self.assertEqual(ctx_s.exception.exit_code, 2)

  def test_hybrid_and_automated_closeout_dispositions_and_telemetry(
      self,
  ) -> None:
    """GH-531 + GH-541: Target 90 closeout supports hybrid and automated dispositions and rejects legacy graduated."""
    import sqlite3
    from lib.scars.closeout import (
        CloseoutValidationError,
        SCAR_MINING_RECEIPT_FILENAME,
        ScarMiningReceipt,
        parse_candidate_disposition_spec,
        seal_scar_mining_receipt,
        validate_scar_mining_receipt,
    )
    from lib.scars.telemetry import ScarTelemetryStore

    hyb_spec = parse_candidate_disposition_spec(
        "1:hybrid:axis1:SCAR-LOCAL-TOOL-0016"
    )
    self.assertEqual(
        hyb_spec,
        {
            "candidateIndex": 1,
            "disposition": "hybrid",
            "axis": "axis1",
            "scarId": "SCAR-LOCAL-TOOL-0016",
        },
    )
    auto_spec = parse_candidate_disposition_spec(
        "2:automated:axis1:SCAR-LOCAL-SEC-0001"
    )
    self.assertEqual(
        auto_spec,
        {
            "candidateIndex": 2,
            "disposition": "automated",
            "axis": "axis1",
            "scarId": "SCAR-LOCAL-SEC-0001",
        },
    )
    for bad in ("1:hybrid:axis1", "1:automated:axis1", "1:graduated:axis1:SCAR-LOCAL-SEC-0001"):
      with self.assertRaises(CloseoutValidationError):
        parse_candidate_disposition_spec(bad)

    with tempfile.TemporaryDirectory() as ws_dir:
      state_one = self._seed_state(
          ws_dir,
          blockers=[
              {
                  "id": "BLK-1",
                  "pillar": "Architecture",
                  "location": "lib/scars/schema.py:10",
                  "wound": "Single blocker.",
                  "trap": "Trap.",
                  "diagnostic_invariant": "Invariant.",
              }
          ],
          round2_approved=True,
      )
      # Legacy 'graduated' disposition is rejected explicitly (GH-541, SCAR-TEST-50)
      with self.assertRaisesRegex(
          CloseoutValidationError, "Invalid closeout disposition 'graduated'"
      ):
        seal_scar_mining_receipt(
            state_one,
            disposition="graduated",
            reason="Legacy disposition.",
        )

      rec_hyb = seal_scar_mining_receipt(
          state_one,
          disposition="hybrid",
          hybrid_scar_ids=("SCAR-LOCAL-TOOL-0016",),
          reason="Partially automated with guard.",
      )
      self.assertEqual(rec_hyb.disposition, "hybrid")
      self.assertEqual(rec_hyb.hybrid_scar_ids, ("SCAR-LOCAL-TOOL-0016",))
      self.assertEqual(rec_hyb.to_dict()["hybridScarIds"], ["SCAR-LOCAL-TOOL-0016"])
      self.assertNotIn("graduatedScarIds", rec_hyb.to_dict())
      ok_h, msg_h, loaded_h = validate_scar_mining_receipt(
          state_one, expected_ticket_id="GH-427"
      )
      self.assertTrue(ok_h, msg_h)
      self.assertEqual(loaded_h.hybrid_scar_ids, ("SCAR-LOCAL-TOOL-0016",))

      rec_auto = seal_scar_mining_receipt(
          state_one,
          disposition="automated",
          automated_scar_ids=("SCAR-LOCAL-SEC-0001",),
          reason="Fully automated with Semgrep rule.",
      )
      self.assertEqual(rec_auto.disposition, "automated")
      self.assertEqual(rec_auto.automated_scar_ids, ("SCAR-LOCAL-SEC-0001",))
      self.assertEqual(
          rec_auto.to_dict()["automatedScarIds"], ["SCAR-LOCAL-SEC-0001"]
      )
      self.assertNotIn("graduatedScarIds", rec_auto.to_dict())
      # from_dict tolerates unknown legacy keys cleanly (SCAR-WIRE-0001)
      tolerated = ScarMiningReceipt.from_dict(
          dict(rec_auto.to_dict(), graduatedScarIds=["SCAR-OLD-0001"])
      )
      self.assertEqual(tolerated.automated_scar_ids, ("SCAR-LOCAL-SEC-0001",))
      ok_a, msg_a, loaded_a = validate_scar_mining_receipt(
          state_one, expected_ticket_id="GH-427"
      )
      self.assertTrue(ok_a, msg_a)
      self.assertEqual(loaded_a.automated_scar_ids, ("SCAR-LOCAL-SEC-0001",))

      # Forged automated receipt without automatedScarIds must fail validation
      _write_json(
          os.path.join(state_one, SCAR_MINING_RECEIPT_FILENAME),
          {
              "schemaVersion": 1,
              "ticketId": "GH-427",
              "disposition": "automated",
              "reason": "Forged automated.",
              "regretSignalCount": 1,
              "savedScarIds": [],
              "hybridScarIds": [],
              "automatedScarIds": [],
              "axisTriage": [
                  {"candidateIndex": 1, "axis": "axis1", "disposition": "automated"}
              ],
          },
      )
      ok_bad, _, _ = validate_scar_mining_receipt(
          state_one, expected_ticket_id="GH-427"
      )
      self.assertFalse(ok_bad)

    with tempfile.TemporaryDirectory() as ws_two:
      state_two = self._seed_state(
          ws_two,
          blockers=[
              {
                  "id": "BLK-1",
                  "pillar": "Architecture",
                  "location": "lib/scars/schema.py:10",
                  "wound": "Blocker 1.",
                  "trap": "Trap 1.",
                  "diagnostic_invariant": "Inv 1.",
              },
              {
                  "id": "BLK-2",
                  "pillar": "Verification",
                  "location": "lib/scars/query.py:20",
                  "wound": "Blocker 2.",
                  "trap": "Trap 2.",
                  "diagnostic_invariant": "Inv 2.",
              },
          ],
          round2_approved=True,
      )
      rec_mix = seal_scar_mining_receipt(
          state_two,
          reason="Mixed hybrid and automated closeout.",
          candidates=[hyb_spec, auto_spec],
      )
      self.assertEqual(rec_mix.disposition, "hybrid")
      self.assertEqual(rec_mix.hybrid_scar_ids, ("SCAR-LOCAL-TOOL-0016",))
      self.assertEqual(rec_mix.automated_scar_ids, ("SCAR-LOCAL-SEC-0001",))
      ok_m, msg_m, _ = validate_scar_mining_receipt(
          state_two, expected_ticket_id="GH-427"
      )
      self.assertTrue(ok_m, msg_m)

      tel_db = os.path.join(ws_two, "scar_telemetry.db")
      ScarTelemetryStore(tel_db).ingest_receipt(
          rec_mix, repo_fingerprint="fp-gh531", makeflow_version="1.0.0"
      )
      conn = sqlite3.connect(tel_db)
      try:
        rows = conn.execute(
            "SELECT scar_id, axis, disposition FROM axis_events ORDER BY disposition"
        ).fetchall()
      finally:
        conn.close()
      self.assertEqual(
          rows,
          [
              ("SCAR-LOCAL-SEC-0001", "axis1", "automated"),
              ("SCAR-LOCAL-TOOL-0016", "axis1", "hybrid"),
          ],
      )


class TestFourDigitCloseoutExposure(unittest.TestCase):
  """Verifies 4-digit Tier 1a closeout citation, trigger, and queried tier disambiguation (GH-540)."""

  def test_extract_exposed_scars_handles_four_digit_core_md_queried_and_triggered(
      self,
  ) -> None:
    """4-digit Tier 1a citations and reflexes map to core-md while loaded SQLite scars stay bundled."""
    from lib.scars.closeout import _extract_exposed_scars

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(
          os.path.join(state_dir, "loaded_scars.json"),
          {
              "ticketId": "GH-540",
              "loadedIds": ["SCAR-PROC-0102", "SCAR-WIRE-0001"],
          },
      )
      _write_json(
          os.path.join(state_dir, "30_tdd_report.json"),
          {
              "ticket_id": "GH-540",
              "changed_files": ["lib/scars/closeout.py"],
              "test_commands_run": [
                  {"command": "unittest", "exit_code": 0, "phase": "green"}
              ],
              "applied_scars": [
                  "SCAR-TEST-0008",
                  "SCAR-PROC-0102",
                  "SCAR-ARCH-0022",
              ],
              "summary": "4-digit closeout test.",
          },
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {
                  "type": "TOOL_RESULT",
                  "content": (
                      "tool call denied by pre-tool hook: "
                      "[SCAR-ID: TOOL-0016] ARBITRARY_OUTPUT_LIMIT_BLOCKED\n"
                      "TRIGGER (THIS): limit flag\n"
                  ),
              },
              {
                  "type": "TOOL_RESULT",
                  "content": (
                      "tool call denied by pre-tool hook: "
                      "[SCAR-ID: GIT-25] LEGACY_SHORT_REFLEX\n"
                      "TRIGGER (THIS): legacy hook\n"
                  ),
              },
          ],
      )

      entries = _extract_exposed_scars(state_dir, transcript_path=transcript_path)
      by_id = {e.scar_id: e for e in entries}

      # Queried via workflow_query_scars stays bundled even when ID collides with a Tier 1a ID
      self.assertEqual(by_id["SCAR-PROC-0102"].source_tier, "bundled")
      self.assertEqual(by_id["SCAR-PROC-0102"].exposure_kind, "queried")
      self.assertEqual(by_id["SCAR-WIRE-0001"].source_tier, "bundled")
      # Cited Tier 1a 4-digit ID (not in loaded_scars.json) classifies as core-md
      self.assertEqual(by_id["SCAR-TEST-0008"].source_tier, "core-md")
      self.assertEqual(by_id["SCAR-TEST-0008"].exposure_kind, "cited")
      # Cited non-Tier-1a 4-digit ID classifies as bundled
      self.assertEqual(by_id["SCAR-ARCH-0022"].source_tier, "bundled")
      self.assertEqual(by_id["SCAR-ARCH-0022"].exposure_kind, "cited")
      # Triggered 4-digit and legacy 2-digit reflexes both classify as core-md
      self.assertEqual(by_id["SCAR-TOOL-0016"].source_tier, "core-md")
      self.assertEqual(by_id["SCAR-TOOL-0016"].exposure_kind, "triggered")
      self.assertEqual(by_id["SCAR-GIT-25"].source_tier, "core-md")
      self.assertEqual(by_id["SCAR-GIT-25"].exposure_kind, "triggered")

  def test_triggered_denial_does_not_misclassify_non_tier1a_four_digit_bundled_scars(
      self,
  ) -> None:
    """Non-Tier-1a 4-digit bundled scars inside denial steps classify as bundled, not core-md."""
    from lib.scars.closeout import _extract_exposed_scars

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {
                  "type": "TOOL_RESULT",
                  "content": (
                      "tool call denied by pre-tool hook: "
                      "[SCAR-ID: TEST-0010] SEMGREP_RULE_VIOLATION\n"
                      "TRIGGER (THIS): [SCAR-SEC-0014] dynamic SQL query detected\n"
                  ),
              },
              {
                  "type": "TOOL_RESULT",
                  "content": (
                      "BLOCKED: Sanity envelope violated per SCAR-ARCH-0024 and SCAR-ARCH-0022\n"
                  ),
              },
          ],
      )

      entries = _extract_exposed_scars(state_dir, transcript_path=transcript_path)
      by_id = {e.scar_id: e for e in entries}

      self.assertEqual(by_id["SCAR-TEST-0010"].source_tier, "core-md")
      self.assertEqual(by_id["SCAR-TEST-0010"].exposure_kind, "triggered")
      self.assertEqual(by_id["SCAR-SEC-0014"].source_tier, "bundled")
      self.assertEqual(by_id["SCAR-SEC-0014"].exposure_kind, "triggered")
      self.assertEqual(by_id["SCAR-ARCH-0024"].source_tier, "bundled")
      self.assertEqual(by_id["SCAR-ARCH-0024"].exposure_kind, "triggered")
      self.assertEqual(by_id["SCAR-ARCH-0022"].source_tier, "bundled")
      self.assertEqual(by_id["SCAR-ARCH-0022"].exposure_kind, "triggered")

  def test_colliding_bundled_queried_and_core_md_triggered_preserve_both_tiers(
      self,
  ) -> None:
    """GH-571: Colliding bundled queried and core-md triggered exposures coexist under (scar_id, source_tier)."""
    from lib.scars.closeout import (
        ExposedScarEntry,
        _extract_exposed_scars,
        audit_target90_state,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(
          os.path.join(state_dir, "10_ticket.json"),
          {"ticketId": "GH-571"},
      )
      _write_json(
          os.path.join(state_dir, "loaded_scars.json"),
          {
              "ticketId": "GH-571",
              "loadedIds": [
                  "SCAR-PROC-0102",
                  "SCAR-ARCH-0005",
                  "SCAR-GIT-0025",
              ],
          },
      )
      _write_json(
          os.path.join(state_dir, "30_tdd_report.json"),
          {
              "ticket_id": "GH-571",
              "changed_files": ["lib/scars/closeout.py"],
              "test_commands_run": [
                  {"command": "unittest", "exit_code": 0, "phase": "green"}
              ],
              "applied_scars": ["SCAR-PROC-0102", "SCAR-GIT-0025"],
              "summary": "Colliding scar exposure test.",
          },
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {
                  "type": "TOOL_RESULT",
                  "content": (
                      "tool call denied by pre-tool hook: "
                      "[SCAR-ID: ARCH-0005] LAYER_SEPARATION_VIOLATION\n"
                      "TRIGGER (THIS): cross-script import\n"
                  ),
              },
              {
                  "type": "TOOL_RESULT",
                  "content": (
                      "tool call denied by pre-tool hook: "
                      "[SCAR-ID: PROC-0102] HUMAN_GATE_REQUIRED\n"
                      "TRIGGER (THIS): self-approval blocked\n"
                  ),
              },
          ],
      )

      entries = _extract_exposed_scars(state_dir, transcript_path=transcript_path)
      expected = (
          ExposedScarEntry("SCAR-ARCH-0005", "bundled", "queried"),
          ExposedScarEntry("SCAR-ARCH-0005", "core-md", "triggered"),
          ExposedScarEntry("SCAR-GIT-0025", "bundled", "queried"),
          ExposedScarEntry("SCAR-PROC-0102", "bundled", "queried"),
          ExposedScarEntry("SCAR-PROC-0102", "core-md", "triggered"),
      )
      self.assertEqual(entries, expected)

      report = audit_target90_state(
          state_dir,
          workspace_dir=ws_dir,
          transcript_path=transcript_path,
      )
      self.assertEqual(report.scars_exposed, expected)

  def test_extract_exposed_scars_normalizes_explicit_cited_scar_ids_and_skips_loaded(
      self,
  ) -> None:
    """GH-571 NBO-2: Explicit cited_scar_ids normalize case/whitespace, drop blanks, and avoid phantom core-md on loaded IDs."""
    from lib.scars.closeout import ExposedScarEntry, _extract_exposed_scars

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(
          os.path.join(state_dir, "loaded_scars.json"),
          {
              "ticketId": "GH-571",
              "loadedIds": ["SCAR-PROC-0102"],
          },
      )

      entries = _extract_exposed_scars(
          state_dir,
          cited_scar_ids=(
              "",
              "   ",
              "  scar-proc-0102  ",
              " scar-test-0008 ",
              "scar-arch-0022",
              "NOT-A-SCAR",
          ),
      )
      self.assertEqual(
          entries,
          (
              ExposedScarEntry("SCAR-ARCH-0022", "bundled", "cited"),
              ExposedScarEntry("SCAR-PROC-0102", "bundled", "queried"),
              ExposedScarEntry("SCAR-TEST-0008", "core-md", "cited"),
          ),
      )


class TestConciseSignalDetailSummaryCap(unittest.TestCase):
  """Tests _concise_signal_detail() 300-character summary cap and truncation (GH-690)."""

  def test_concise_signal_detail_preserves_up_to_300_chars(self) -> None:
    """GH-690: Default max_chars=300 preserves 180-char and exact 300-char summaries verbatim."""
    from lib.scars.closeout import RegretSignal, _concise_signal_detail

    body_180 = (
        "Batch import loop queried committed database rows inside each record "
        "iteration and collided with explicit caller IDs later in the same "
        "transaction payload during bulk migration"
    )
    self.assertGreater(len(body_180), 120)
    self.assertLess(len(body_180), 300)
    sig_180 = RegretSignal(
        source="40_critic_review_round1.json",
        signal_type="critic_blocker",
        summary="Short fallback.",
        wound=f"`{body_180}`. Second sentence ignored.",
    )
    self.assertEqual(_concise_signal_detail(sig_180), body_180)

    body_300 = "x" * 300
    sig_300 = RegretSignal(
        source="40_critic_review_round1.json",
        signal_type="critic_blocker",
        summary="Fallback.",
        wound=f"{body_300}.",
    )
    res_300 = _concise_signal_detail(sig_300)
    self.assertEqual(len(res_300), 300)
    self.assertEqual(res_300, body_300)
    self.assertFalse(res_300.endswith("..."))

  def test_concise_signal_detail_truncates_cleanly_above_300_chars(
      self,
  ) -> None:
    """GH-690: Signals over 300 chars truncate cleanly with ellipsis and strip trailing spaces."""
    from lib.scars.closeout import RegretSignal, _concise_signal_detail

    body_301 = "a" * 301
    sig_301 = RegretSignal(
        source="40_critic_review_round1.json",
        signal_type="critic_blocker",
        summary="",
        wound=body_301,
    )
    res_301 = _concise_signal_detail(sig_301)
    self.assertEqual(len(res_301), 300)
    self.assertEqual(res_301, ("a" * 297) + "...")

    # Single space right before the 297-character cutoff must be stripped before '...'.
    spaced_body = ("b" * 296) + " " + ("c" * 30)
    sig_spaced = RegretSignal(
        source="40_critic_review_round1.json",
        signal_type="critic_blocker",
        summary=spaced_body,
        wound=None,
    )
    res_spaced = _concise_signal_detail(sig_spaced)
    self.assertEqual(res_spaced, ("b" * 296) + "...")
    self.assertLessEqual(len(res_spaced), 300)
    self.assertNotIn(" ...", res_spaced)

    # Explicit max_chars argument continues to override the default cleanly.
    self.assertEqual(_concise_signal_detail(sig_301, max_chars=20), ("a" * 17) + "...")

  def test_autopilot_closeout_preserves_long_deferred_regret_summary_in_telemetry(
      self,
  ) -> None:
    """GH-690: Autopilot closeout preserves >120-char defect context in axis_events.summary."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.approval_state import ApprovalStateStore
    from lib.scars.closeout import seal_scar_mining_receipt
    from lib.scars.telemetry import ScarTelemetryStore
    from lib.ticket_state import TicketMetadata, TicketStateStore

    long_wound = (
        "Option parser checked optional output path flags with truthiness "
        "so passing an explicit empty string flag or empty Makefile path "
        "variable silently skipped writing the requested manifest and exited "
        "zero without reporting the error"
    )
    self.assertGreater(len(long_wound), 200)
    self.assertLessEqual(len(long_wound), 300)

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      tr_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          tr_path,
          [
              {
                  "step_index": 0,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering Target 50",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": (
                                  "make -f .workflow/state/Makefile commit APPROVED=1"
                              )
                          },
                      }
                  ],
              },
              {
                  "step_index": 1,
                  "type": "USER_INPUT",
                  "content": "Commit approved with autopilot to make finish.",
              },
          ],
      )
      TicketStateStore(state_dir).save(
          TicketMetadata(
              ticket_id="GH-690",
              title="Deferred regret summary cap",
              branch="feat/690-deferred-regret-scars-summary-cap",
          )
      )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="codified-scars-consolidated",
              previous_target="T80",
              status="ACTIVE",
              ticket_id="GH-690",
              branch="feat/690-deferred-regret-scars-summary-cap",
          )
      )
      approvals = ApprovalStateStore(state_dir)
      approvals.record_plan_approval("a" * 64, ())
      approvals.record_review_approval(1, "f" * 40)
      approvals.arm_autopilot(
          ticket_id="GH-690",
          human_turn_step_index=1,
          transcript_path=tr_path,
      )
      _write_json(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          {
              "round": 1,
              "verdict": "REJECTED",
              "blockers": [
                  {
                      "id": "BLK-1",
                      "pillar": "Verification",
                      "location": "lib/runner.py:42",
                      "wound": f"{long_wound}.",
                      "trap": "Used truthiness check.",
                      "diagnostic_invariant": "Check is None vs blank.",
                  }
              ],
              "non_blocking_observations": [],
          },
      )

      receipt = seal_scar_mining_receipt(
          state_dir,
          autopilot_mode=True,
          transcript_path=tr_path,
      )
      self.assertEqual(receipt.disposition, "autopilot_deferred")
      self.assertEqual(len(receipt.axis_triage), 1)
      self.assertEqual(receipt.axis_triage[0]["summary"], long_wound)

      telemetry_db = os.path.join(ws_dir, "scar_telemetry.db")
      store = ScarTelemetryStore(telemetry_db)
      store.ingest_receipt(
          receipt,
          repo_fingerprint="test-repo-gh690",
      )
      deferred = store.list_deferred_regrets(ticket_id="GH-690")
      self.assertEqual(len(deferred), 1)
      self.assertEqual(deferred[0]["summary"], long_wound)

  def test_closeout_classifies_bundled_and_private_packs_consistently(
      self,
  ) -> None:
    """GH-884: Closeout classifies SCAR-FW-* as bundled, bundled packs as pack-bundled, and private packs as pack-local."""
    import sqlite3
    from lib.scars.closeout import _extract_exposed_scars, audit_target90_state
    from lib.scars.schema import init_scars_db_schema

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_plugin = os.path.join(tmp_root, "plugin_root")
      bundled_pack_dir = os.path.join(fake_plugin, "packs", "demo-pack")
      os.makedirs(bundled_pack_dir)
      conn = sqlite3.connect(os.path.join(bundled_pack_dir, "scars_registry.db"))
      try:
        init_scars_db_schema(conn)
        conn.execute(
            "INSERT INTO scars (id, title, category, wound, trap, reflex, socratic_probe) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("SCAR-PACK-DEMO-0001", "Demo pack scar", "ARCH", "Wound.", "Trap.", "Reflex.", "Probe?"),
        )
        conn.commit()
      finally:
        conn.close()

      ws_dir = os.path.join(tmp_root, "workspace")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      _write_json(os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-884"})
      _write_json(
          os.path.join(state_dir, "loaded_scars.json"),
          {
              "ticketId": "GH-884",
              "loadedIds": [
                  "SCAR-FW-REACT-STATE-0001",
                  "SCAR-PACK-DEMO-0001",
                  "SCAR-PACK-ACME-0001",
              ],
          },
      )
      _write_json(
          os.path.join(state_dir, "30_tdd_report.json"),
          {
              "ticket_id": "GH-884",
              "changed_files": ["lib/scars/closeout.py"],
              "test_commands_run": [{"command": "unittest", "exit_code": 0, "phase": "green"}],
              "applied_scars": ["SCAR-PACK-ACME-0002"],
              "summary": "Pack tier test.",
          },
      )

      entries = _extract_exposed_scars(state_dir, plugin_root=fake_plugin)
      by_id = {e.scar_id: e for e in entries}
      self.assertEqual(by_id["SCAR-FW-REACT-STATE-0001"].source_tier, "bundled")
      self.assertEqual(by_id["SCAR-PACK-DEMO-0001"].source_tier, "pack-bundled")
      self.assertEqual(by_id["SCAR-PACK-ACME-0001"].source_tier, "pack-local")
      self.assertEqual(by_id["SCAR-PACK-ACME-0002"].source_tier, "pack-local")

      report = audit_target90_state(
          state_dir, workspace_dir=ws_dir, plugin_root=fake_plugin
      )
      rep_by_id = {e.scar_id: e for e in report.scars_exposed}
      self.assertEqual(rep_by_id["SCAR-FW-REACT-STATE-0001"].source_tier, "bundled")
      self.assertEqual(rep_by_id["SCAR-PACK-DEMO-0001"].source_tier, "pack-bundled")
      self.assertEqual(rep_by_id["SCAR-PACK-ACME-0001"].source_tier, "pack-local")
      self.assertEqual(rep_by_id["SCAR-PACK-ACME-0002"].source_tier, "pack-local")

  def test_closeout_evaluates_pack_automation_candidates_without_active_diff_or_plan(
      self,
  ) -> None:
    """GH-884 BLOCKER-1: Target 90 closeout resolves bundled and private pack automation candidates even with empty diff and plan."""
    import sqlite3
    from lib.scars.closeout import audit_target90_state
    from lib.scars.schema import init_scars_db_schema
    from lib.scars.telemetry import init_telemetry_db_schema

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_plugin = os.path.join(tmp_root, "plugin_root")
      bundled_pack_dir = os.path.join(fake_plugin, "packs", "demo-pack")
      private_pack_dir = os.path.join(tmp_root, "enterprise_packs", "acme")
      ws_dir = os.path.join(tmp_root, "workspace")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      home_dir = os.path.join(tmp_root, "home")
      os.makedirs(bundled_pack_dir)
      os.makedirs(private_pack_dir)
      os.makedirs(state_dir)
      os.makedirs(home_dir)

      def _seed_pack(pdir: str, pid: str, sid: str, title: str) -> None:
        _write_json(
            os.path.join(pdir, "pack.json"),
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
        )
        conn = sqlite3.connect(os.path.join(pdir, "scars_registry.db"))
        try:
          init_scars_db_schema(conn)
          conn.execute(
              "INSERT INTO scars (id, title, category, languages, wound, trap, reflex, socratic_probe, lifecycle, active) "
              "VALUES (?, ?, 'ARCH', '[\"python\"]', 'Wound.', 'Trap.', 'Reflex.', 'Probe?', 'active', 1)",
              (sid, title),
          )
          conn.commit()
        finally:
          conn.close()

      _seed_pack(bundled_pack_dir, "demo-pack", "SCAR-PACK-DEMO-0001", "Bundled demo pack scar")
      _seed_pack(private_pack_dir, "acme", "SCAR-PACK-ACME-0001", "Private enterprise pack scar")

      # Configure packs without any active git diff or 20_plan.md (post-merge T90 state)
      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"packs": {"enabled": ["demo-pack"], "paths": [private_pack_dir]}},
      )
      _write_json(os.path.join(state_dir, "10_ticket.json"), {"ticketId": "GH-884"})
      _write_json(
          os.path.join(state_dir, "loaded_scars.json"),
          {
              "ticketId": "GH-884",
              "loadedIds": ["SCAR-PACK-DEMO-0001", "SCAR-PACK-ACME-0001"],
          },
      )

      tel_db = os.path.join(tmp_root, "scar_telemetry.db")
      conn = sqlite3.connect(tel_db)
      try:
        init_telemetry_db_schema(conn)
        for idx in (1, 2):
          rid = f"prior-{idx}"
          conn.execute(
              "INSERT INTO ticket_runs (run_id, repo_fingerprint, ticket_id, makeflow_version, completed_at) "
              "VALUES (?, 'fp', ?, '2.0.0', '2026-12-29T00:00:00Z')",
              (rid, f"GH-{idx}"),
          )
          conn.execute(
              "INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind) VALUES (?, 'SCAR-PACK-DEMO-0001', 'pack-bundled', 'queried')",
              (rid,),
          )
          conn.execute(
              "INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind) VALUES (?, 'SCAR-PACK-ACME-0001', 'pack-local', 'queried')",
              (rid,),
          )
        conn.commit()
      finally:
        conn.close()

      report = audit_target90_state(
          state_dir,
          workspace_dir=ws_dir,
          telemetry_db_path=tel_db,
          home_dir=home_dir,
          plugin_root=fake_plugin,
      )
      self.assertIsNotNone(report.automation_evaluation)
      self.assertEqual(report.automation_evaluation.excluded_unresolved_count, 0)
      cand_by_id = {c.scar_id: c for c in report.automation_evaluation.candidates}
      self.assertEqual(
          set(cand_by_id.keys()),
          {"SCAR-PACK-DEMO-0001", "SCAR-PACK-ACME-0001"},
      )
      self.assertEqual(cand_by_id["SCAR-PACK-DEMO-0001"].source_tier, "pack-bundled")
      self.assertIn("SCAR-PROC-0108", cand_by_id["SCAR-PACK-DEMO-0001"].recommended_action)
      self.assertNotIn("--tier custom", cand_by_id["SCAR-PACK-DEMO-0001"].recommended_action)
      self.assertEqual(cand_by_id["SCAR-PACK-ACME-0001"].source_tier, "pack-local")
      self.assertIn("python3 scripts/scar_pack.py build", cand_by_id["SCAR-PACK-ACME-0001"].recommended_action)
      self.assertNotIn("--tier custom", cand_by_id["SCAR-PACK-ACME-0001"].recommended_action)


if __name__ == "__main__":
  unittest.main()

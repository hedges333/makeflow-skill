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
              "applied_scars": ["SCAR-PROC-102", "SCAR-WIRE-0001"],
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
      self.assertEqual(exposed_by_id["SCAR-PROC-102"].source_tier, "core-md")
      self.assertEqual(exposed_by_id["SCAR-PROC-102"].exposure_kind, "cited")
      self.assertIn("D < N * C", report.graduation_prompt)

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


if __name__ == "__main__":
  unittest.main()

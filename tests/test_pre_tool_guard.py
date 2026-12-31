#!/usr/bin/env python3
"""Unit tests for PreToolUse transcript turn-boundary guard (GH-186, SCAR-PROC-0102)."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.guards.turn_boundary import (
    ACTIVE_SUBAGENT_FILENAME,
    MAKEFLOW_PHASE_WORKERS,
    SUPERVISOR_INSPECTION_TOOLS,
    clear_active_subagent,
    evaluate_subagent_airlock,
    is_human_approval_step,
    is_human_user_input_step,
    is_subagent_wakeup_step,
    read_active_subagent,
    read_gate_entry,
    record_active_subagent,
    step_enters_gate,
)
from scripts.pre_tool_guard import (
    GOVERNANCE_FILE_RELPATHS,
    evaluate_self_modification_safety,
    evaluate_tool_call,
)


def _sample_review_gate_chat(gate_id):
  """Returns compliant Target 42 or Target 45 chat markdown for turn-boundary tests (GH-410)."""
  if gate_id == "T42":
    return (
        "## Target 42: Blocker Digest (Round 1 - VERDICT: REJECTED (1 BLOCKER))\n\n"
        "Full review report: `.workflow/state/40_critic_review.md`\n\n"
        "### 1. Blocker Manifest\n\n"
        "1. **`BLOCKER-1`** (`Verification`, `lib/foo.py:1`)\n"
        "   - **Wound**: Missing guard check.\n"
        "   - **Trap**: Skipped edge case.\n"
        "   - **Diagnostic Invariant**: Reject malformed input.\n\n"
        "### 2. Proposed Remediation Strategy\n\n"
        "- **`BLOCKER-1` fix (`SCAR-ARCH-0009`)**: Add failing Red test and guard.\n\n"
        "### 3. Documentation Impact\n\n"
        "- None.\n\n"
        "### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)\n\n"
        "- None.\n"
    )
  if gate_id == "T45":
    return (
        "Review sign-off summary. Full review: `.workflow/state/40_critic_review.md`.\n\n"
        "### 1. Intent\nScoped change matches ticket requirements.\n\n"
        "### 2. Verification\nHermetic tests pass cleanly.\n\n"
        "### 3. Architecture\nDesign follows existing module boundaries.\n\n"
        "### 4. Blast Radius\nSibling callers remain unaffected.\n\n"
        "### 5. Reviewer Defense\nDocumentation and error paths stay clear.\n\n"
        "### 6. Immune Defenses & Crash Antibodies\nDefensive checks hold cleanly.\n"
    )
  return f"Entering {gate_id}"


def _write_transcript(path, steps):
  with open(path, "w", encoding="utf-8") as f:
    for step in steps:
      f.write(json.dumps(step) + "\n")


@contextlib.contextmanager
def _isolated_guard_env():
  """Isolates HOME, cwd, and MAKEFILE_WORKFLOW_* variables for guard tests (GH-269).

  Yields:
    Tuple of ``(hook_cwd, fake_home, clean_env)``.
  """
  with (
      tempfile.TemporaryDirectory() as hook_cwd,
      tempfile.TemporaryDirectory() as fake_home,
  ):
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("MAKEFILE_WORKFLOW_")
    }
    clean_env["HOME"] = fake_home
    clean_env["MAKEFLOW_DISABLE_ALERTS"] = "1"
    clean_env["MAKEFLOW_DISABLE_TERMINAL_TITLE"] = "1"
    with (
        mock.patch.dict(os.environ, clean_env, clear=True),
        mock.patch("os.getcwd", return_value=hook_cwd),
    ):
      yield hook_cwd, fake_home, clean_env


class TestPreToolGuardTurnBoundary(unittest.TestCase):
  """Tests for PreToolUse turn-boundary enforcement across all 6 pause gates."""

  def test_hooks_json_matcher_includes_call_mcp_tool(self):
    hooks_path = os.path.join(REPO_ROOT, "hooks.json")
    with open(hooks_path, "r", encoding="utf-8") as f:
      data = json.load(f)
    pre_hooks = data["makeflow-guard"]["PreToolUse"]
    self.assertEqual(len(pre_hooks), 1)
    self.assertEqual(
        pre_hooks[0]["matcher"],
        "invoke_subagent|read_file|write_file|edit_file|run_command|call_mcp_tool|manage_subagents|ask_question|schedule|run_workflow|swarm",
    )

  def test_gh145_same_turn_t70_t75_t80_and_merge_denied(self):
    """Reproduces the exact GH-145 step 151 -> 155 trajectory in isolation (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "70_bot_triage.md"), "w", encoding="utf-8"
      ) as f:
        f.write("# 70_bot_triage\n")

      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {
              "step_index": 118,
              "type": "USER_INPUT",
              "content": "Approved. Proceed to push.",
          },
          {
              "step_index": 151,
              "type": "PLANNER_RESPONSE",
              "content": "Advancing to Target 75.",
              "tool_calls": [
                  {
                      "id": "call_151",
                      "name": "call_mcp_tool",
                      "args": {
                          "ServerName": json.dumps("makeflow_makeflow"),
                          "ToolName": json.dumps("workflow_advance_target"),
                          "Arguments": json.dumps({
                              "currentTarget": "T70",
                              "nextTarget": "T75",
                              "workspaceDir": ws_dir,
                          }),
                      },
                  },
                  {
                      "id": "call_151_write",
                      "name": "write_file",
                      "args": {
                          "Path": json.dumps(
                              os.path.join(state_dir, "99_next_action.md")
                          ),
                          "Content": json.dumps(
                              "- Active Target: Target 75 (ready-to-land)\n"
                              "human-landing-approval\n"
                          ),
                      },
                  },
              ],
          },
          {
              "step_index": 155,
              "type": "PLANNER_RESPONSE",
              "content": (
                  "### Target 75 (`ready-to-land`) — Landing Approval Proposal\n"
                  "Reply to approve landing (`human-landing-approval`) so we can"
                  " merge PR #185."
              ),
              "tool_calls": [
                  {
                      "id": "call_155_read",
                      "name": "read_file",
                      "args": {
                          "Path": json.dumps(
                              os.path.join(state_dir, "70_bot_triage.md")
                          ),
                      },
                  },
                  {
                      "id": "call_155_adv",
                      "name": "call_mcp_tool",
                      "args": {
                          "ServerName": json.dumps("makeflow_makeflow"),
                          "ToolName": json.dumps("workflow_advance_target"),
                          "Arguments": json.dumps({
                              "currentTarget": "T75",
                              "nextTarget": "T80",
                              "evidence": {"humanLandingApproved": True},
                              "workspaceDir": ws_dir,
                          }),
                      },
                  },
                  {
                      "id": "call_155_merge",
                      "name": "run_command",
                      "args": {
                          "CommandLine": json.dumps(
                              "gh pr merge 185 --squash --delete-branch"
                          ),
                      },
                  },
              ],
          },
      ]
      _write_transcript(transcript_path, steps)

      mcp_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "call_mcp_tool",
              "args": {
                  "ServerName": "makeflow_makeflow",
                  "ToolName": "workflow_advance_target",
                  "Arguments": {
                      "currentTarget": "T75",
                      "nextTarget": "T80",
                      "evidence": {"humanLandingApproved": True},
                      "workspaceDir": ws_dir,
                  },
              },
          },
      })
      self.assertEqual(mcp_res["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", mcp_res["reason"])

      merge_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "gh pr merge 185 --squash --delete-branch",
              },
          },
      })
      self.assertEqual(merge_res["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", merge_res["reason"])

  def test_all_six_pause_gate_exits_blocked_without_intervening_user_input(self):
    """Verifies all six pause-gate exits block without intervening USER_INPUT in isolation (GH-269)."""
    gate_cases = [
        ("T15", "T20", "T30", "humanPlanApproved"),
        ("T40", "T42", "T30", "humanBlockerTriageApproved"),
        ("T40", "T45", "T50", "humanReviewApproved"),
        ("T45", "T50", "T60", "humanCommitApproved"),
        ("T50", "T60", "T70", "humanPushApproved"),
        ("T70", "T75", "T80", "humanLandingApproved"),
    ]
    for from_t, gate_t, next_t, ev_key in gate_cases:
      with self.subTest(gate=gate_t, transition=f"{gate_t}->{next_t}"):
        with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir)
          transcript_path = os.path.join(ws_dir, "transcript.jsonl")

          # Same-turn exit without intervening USER_INPUT
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Go"},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": f"Entering {gate_t}",
                      "tool_calls": [{
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": from_t,
                                  "nextTarget": gate_t,
                                  "workspaceDir": ws_dir,
                              },
                          },
                      }],
                  },
              ],
          )
          deny_res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "call_mcp_tool",
                  "args": {
                      "ServerName": "makeflow_makeflow",
                      "ToolName": "workflow_advance_target",
                      "Arguments": {
                          "currentTarget": gate_t,
                          "nextTarget": next_t,
                          "evidence": {ev_key: True},
                          "workspaceDir": ws_dir,
                      },
                  },
              },
          })
          self.assertEqual(deny_res["decision"], "deny")
          self.assertIn("SCAR-PROC-0102", deny_res["reason"])

          # Now append an intervening USER_INPUT step and retry
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Go"},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": _sample_review_gate_chat(gate_t),
                      "tool_calls": [{
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": from_t,
                                  "nextTarget": gate_t,
                                  "workspaceDir": ws_dir,
                              },
                          },
                      }],
                  },
                  {
                      "step_index": 3,
                      "type": "USER_INPUT",
                      "content": "Approved.",
                  },
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "content": f"Advancing {gate_t} -> {next_t}",
                      "tool_calls": [{
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": gate_t,
                                  "nextTarget": next_t,
                                  "evidence": {ev_key: True},
                                  "workspaceDir": ws_dir,
                              },
                          },
                      }],
                  },
              ],
          )
          allow_res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "call_mcp_tool",
                  "args": {
                      "ServerName": "makeflow_makeflow",
                      "ToolName": "workflow_advance_target",
                      "Arguments": {
                          "currentTarget": gate_t,
                          "nextTarget": next_t,
                          "evidence": {ev_key: True},
                          "workspaceDir": ws_dir,
                      },
                  },
              },
          })
          self.assertEqual(allow_res["decision"], "allow")

  def test_target_20_artifact_approval_allows_t20_to_t30(self):
    """Verifies Target 20 artifact approval allows T20->T30 in isolated env (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Fix GH-186"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Target 20 plan ready.",
                  "tool_calls": [{
                      "name": "call_mcp_tool",
                      "args": {
                          "ServerName": "makeflow_makeflow",
                          "ToolName": "workflow_advance_target",
                          "Arguments": {
                              "currentTarget": "T15",
                              "nextTarget": "T20",
                              "workspaceDir": ws_dir,
                          },
                      },
                  }],
              },
              {
                  "step_index": 3,
                  "type": "SYSTEM_MESSAGE",
                  "content": "Feedback on plan.md: [Approved]",
              },
          ],
      )
      res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "call_mcp_tool",
              "args": {
                  "ServerName": "makeflow_makeflow",
                  "ToolName": "workflow_advance_target",
                  "Arguments": {
                      "currentTarget": "T20",
                      "nextTarget": "T30",
                      "evidence": {"humanPlanApproved": True},
                      "workspaceDir": ws_dir,
                  },
              },
          },
      })
      self.assertEqual(res["decision"], "allow")

  def test_pause_gated_commands_denied_in_same_turn_and_force_ask_after_user_input(self):
    """Verifies pause-gated commands deny same-turn and force_ask after input in isolation (GH-269)."""
    cmd_cases = [
        (
            "T45",
            "T50",
            "git commit -F .workflow/state/50_commit_msg.txt",
            "Target 50 Commit Gate",
        ),
        (
            "T50",
            "T60",
            "git push -u origin fix/186-test",
            "Target 60 Push Gate",
        ),
        (
            "T70",
            "T75",
            "gh pr merge 186 --squash --delete-branch",
            "Target 75 Landing Gate",
        ),
    ]
    for from_t, gate_t, cmd_str, expected_gate_label in cmd_cases:
      with self.subTest(gate=gate_t, cmd=cmd_str):
        with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir)
          from lib.approval_state import ApprovalStateStore

          ApprovalStateStore(state_dir).record_review_approval(
              review_round=1, locked_tree_sha=""
          )
          with open(
              os.path.join(state_dir, "50_commit_msg.txt"),
              "w",
              encoding="utf-8",
          ) as f:
            f.write("feat(hooks): enforce turn boundary\n\nTicket: LOCAL-1\n")
          transcript_path = os.path.join(ws_dir, "transcript.jsonl")

          # Same turn as entering gate_t -> deny
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Proceed"},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": f"Entering {gate_t}",
                      "tool_calls": [{
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": from_t,
                                  "nextTarget": gate_t,
                                  "workspaceDir": ws_dir,
                              },
                          },
                      }],
                  },
              ],
          )
          deny_res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd_str},
              },
          })
          self.assertEqual(deny_res["decision"], "deny")
          self.assertIn("SCAR-PROC-0102", deny_res["reason"])

          # After intervening USER_INPUT -> force_ask
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Proceed"},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": _sample_review_gate_chat(gate_t),
                      "tool_calls": [{
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": from_t,
                                  "nextTarget": gate_t,
                                  "workspaceDir": ws_dir,
                              },
                          },
                      }],
                  },
                  {
                      "step_index": 3,
                      "type": "USER_INPUT",
                      "content": "Approved.",
                  },
              ],
          )
          ask_res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd_str},
              },
          })
          self.assertEqual(ask_res["decision"], "force_ask")
          self.assertIn(expected_gate_label, ask_res["reason"])

  def test_gate_entry_json_recorded_and_protected_from_self_modification(self):
    """Verifies gate_entry.json persistence and self-modification protection in isolation (GH-269)."""
    self.assertIn("lib/guards/turn_boundary.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn(".workflow/state/gate_entry.json", GOVERNANCE_FILE_RELPATHS)

    for bad_cmd in (
        "rm -f .workflow/state/gate_entry.json",
        "echo '{}' > .workflow/state/gate_entry.json",
        "sed -i 's/False/True/' lib/guards/turn_boundary.py",
    ):
      safe, reason = evaluate_self_modification_safety(bad_cmd)
      self.assertFalse(safe)
      self.assertIn("governance file", reason)

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [{"step_index": 5, "type": "USER_INPUT", "content": "Start"}],
      )
      res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "call_mcp_tool",
              "args": {
                  "ServerName": "makeflow_makeflow",
                  "ToolName": "workflow_advance_target",
                  "Arguments": {
                      "currentTarget": "T70",
                      "nextTarget": "T75",
                      "workspaceDir": ws_dir,
                  },
              },
          },
      })
      self.assertEqual(res["decision"], "allow")
      gate_entry_file = os.path.join(state_dir, "gate_entry.json")
      self.assertTrue(os.path.isfile(gate_entry_file))
      with open(gate_entry_file, "r", encoding="utf-8") as f:
        entry = json.load(f)
      self.assertEqual(entry["gate"], "T75")
      self.assertEqual(entry["fromTarget"], "T70")
      self.assertFalse(entry["humanTurnVerified"])

  def test_declarative_targets_config_and_no_approval_token_scraping(self):
    import lib.guards.turn_boundary as turn_boundary

    self.assertFalse(hasattr(turn_boundary, "_GATE_APPROVAL_TOKENS"))
    self.assertTrue(hasattr(turn_boundary, "DEFAULT_TARGETS_CONFIG"))

    default_cfg_path = os.path.join(REPO_ROOT, "default_config.json")
    with open(default_cfg_path, "r", encoding="utf-8") as f:
      cfg = json.load(f)
    self.assertIn("targets", cfg)
    targets = cfg["targets"]
    for tid in (
        "T00",
        "T10",
        "T15",
        "T20",
        "T30",
        "T40",
        "T42",
        "T45",
        "T50",
        "T60",
        "T70",
        "T75",
        "T80",
        "T90",
    ):
      self.assertIn(tid, targets)
      for key in (
          "next",
          "recoveryNext",
          "pauseGate",
          "evidenceKey",
          "entryCards",
          "gatedCommands",
      ):
        self.assertIn(key, targets[tid])

  def test_blocker1_post_approval_checklist_and_prose_do_not_false_positive_deny(
      self,
  ):
    """Regression test for BLOCKER-1 under isolated guard environment (GH-269)."""
    checklist_body = (
        "# 99_next_action: Live Memento Readerboard\n"
        "- Active Target: Target 50 (commit)\n"
        "- Last Completed Step: Target 45 (approved-review)\n\n"
        "## Milestone Progress\n"
        "- [x] T20: approved-plan\n"
        "- [x] T42: triaged-blockers\n"
        "- [x] T45: approved-review\n"
        "- [>] T50: commit\n"
        "- [ ] T60: push\n"
        "- [ ] T75: ready-to-land\n"
    )
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # Step 1: Enter T45; Step 2: USER_INPUT approves; Step 3: PLANNER_RESPONSE
      # mentions Target 45/50/75 in content, writes 99_next_action.md with checklist,
      # and calls T45 -> T50.
      _write_transcript(
          transcript_path,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": _sample_review_gate_chat("T45"),
                  "tool_calls": [{
                      "name": "call_mcp_tool",
                      "args": {
                          "ServerName": "makeflow_makeflow",
                          "ToolName": "workflow_advance_target",
                          "Arguments": {
                              "currentTarget": "T40",
                              "nextTarget": "T45",
                              "workspaceDir": ws_dir,
                          },
                      },
                  }],
              },
              {
                  "step_index": 2,
                  "type": "USER_INPUT",
                  "content": "Approved.",
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": (
                      "Target 45 (`approved-review`) is approved via"
                      " human-review-approval. Advancing to Target 50."
                  ),
                  "tool_calls": [
                      {
                          "name": "write_file",
                          "args": {
                              "Path": os.path.join(
                                  state_dir, "99_next_action.md"
                              ),
                              "Content": checklist_body,
                          },
                      },
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": "T45",
                                  "nextTarget": "T50",
                                  "evidence": {"humanReviewApproved": True},
                                  "workspaceDir": ws_dir,
                              },
                          },
                      },
                  ],
              },
          ],
      )
      adv_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "call_mcp_tool",
              "args": {
                  "ServerName": "makeflow_makeflow",
                  "ToolName": "workflow_advance_target",
                  "Arguments": {
                      "currentTarget": "T45",
                      "nextTarget": "T50",
                      "evidence": {"humanReviewApproved": True},
                      "workspaceDir": ws_dir,
                  },
              },
          },
      })
      self.assertEqual(adv_res["decision"], "allow")

      # Now test post-approval T75 -> T80 + gh pr merge with Target 75 prose and 99_next_action.md write
      _write_transcript(
          transcript_path,
          [
              {
                  "step_index": 10,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering Target 75.",
                  "tool_calls": [{
                      "name": "call_mcp_tool",
                      "args": {
                          "ServerName": "makeflow_makeflow",
                          "ToolName": "workflow_advance_target",
                          "Arguments": {
                              "currentTarget": "T70",
                              "nextTarget": "T75",
                              "workspaceDir": ws_dir,
                          },
                      },
                  }],
              },
              {
                  "step_index": 11,
                  "type": "USER_INPUT",
                  "content": "Approve landing.",
              },
              {
                  "step_index": 12,
                  "type": "PLANNER_RESPONSE",
                  "content": (
                      "Target 75 (`ready-to-land`) approved via"
                      " human-landing-approval. Advancing T75 -> T80 and"
                      " merging."
                  ),
                  "tool_calls": [
                      {
                          "name": "write_file",
                          "args": {
                              "Path": os.path.join(
                                  state_dir, "99_next_action.md"
                              ),
                              "Content": checklist_body,
                          },
                      },
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": "T75",
                                  "nextTarget": "T80",
                                  "evidence": {"humanLandingApproved": True},
                                  "workspaceDir": ws_dir,
                              },
                          },
                      },
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": (
                                  "gh pr merge 186 --squash --delete-branch"
                              ),
                          },
                      },
                  ],
              },
          ],
      )
      t80_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "call_mcp_tool",
              "args": {
                  "ServerName": "makeflow_makeflow",
                  "ToolName": "workflow_advance_target",
                  "Arguments": {
                      "currentTarget": "T75",
                      "nextTarget": "T80",
                      "evidence": {"humanLandingApproved": True},
                      "workspaceDir": ws_dir,
                  },
              },
          },
      })
      self.assertEqual(t80_res["decision"], "allow")

      merge_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "gh pr merge 186 --squash --delete-branch",
              },
          },
      })
      self.assertEqual(merge_res["decision"], "force_ask")

  def test_blocker2_gate_entry_json_enforced_in_command_boundary_and_relative_state_dir(
      self,
  ):
    """Verifies BLOCKER-2 gate_entry.json enforcement and relative stateDir resolution in isolation (GH-186, GH-269)."""
    for gate_t, cmd_str in (
        ("T50", "git commit -m 'feat: test'"),
        ("T60", "git push -u origin feat/test"),
        ("T75", "gh pr merge 186 --squash"),
    ):
      with (
          _isolated_guard_env(),
          tempfile.TemporaryDirectory() as ws_dir,
      ):
        state_dir = os.path.join(ws_dir, ".workflow", "state")
        os.makedirs(state_dir)
        transcript_path = os.path.join(ws_dir, "transcript.jsonl")
        _write_transcript(
            transcript_path,
            [{"step_index": 5, "type": "USER_INPUT", "content": "Go"}],
        )
        # Record gate entry with relative stateDir=".workflow/state" and workspaceDir=ws_dir
        from_map = {"T50": "T45", "T60": "T50", "T75": "T70"}
        evaluate_tool_call({
            "transcriptPath": transcript_path,
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "makeflow_makeflow",
                    "ToolName": "workflow_advance_target",
                    "Arguments": {
                        "currentTarget": from_map[gate_t],
                        "nextTarget": gate_t,
                        "workspaceDir": ws_dir,
                        "stateDir": ".workflow/state",
                    },
                },
            },
        })
        gate_entry_file = os.path.join(state_dir, "gate_entry.json")
        self.assertTrue(os.path.isfile(gate_entry_file))

        # Command in same turn (even if transcript has no PLANNER_RESPONSE entry step yet) -> deny via gate_entry.json
        cmd_res = evaluate_tool_call({
            "transcriptPath": transcript_path,
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd_str},
            },
        })
        self.assertEqual(cmd_res["decision"], "deny")
        self.assertIn("SCAR-PROC-0102", cmd_res["reason"])

  def test_end_to_end_post_target_75_t80_t90_autonomous_completion(self):
    """Verifies T75 -> T80 -> T90 autonomous completion in isolated env (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # Step 1: Enter T75; Step 2: Single USER_INPUT approving landing;
      # Step 3: Autonomous turn advances T75 -> T80 -> T90 and commits/pushes history.
      _write_transcript(
          transcript_path,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering T75",
                  "tool_calls": [{
                      "name": "call_mcp_tool",
                      "args": {
                          "ServerName": "makeflow_makeflow",
                          "ToolName": "workflow_advance_target",
                          "Arguments": {
                              "currentTarget": "T70",
                              "nextTarget": "T75",
                              "workspaceDir": ws_dir,
                          },
                      },
                  }],
              },
              {
                  "step_index": 2,
                  "type": "USER_INPUT",
                  "content": "Approved. Land it.",
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "Advancing T75 -> T80 and merging.",
                  "tool_calls": [
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": "T75",
                                  "nextTarget": "T80",
                                  "evidence": {"humanLandingApproved": True},
                                  "workspaceDir": ws_dir,
                              },
                          },
                      },
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": (
                                  "gh pr merge 186 --squash --delete-branch"
                              ),
                          },
                      },
                  ],
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Advancing T80 -> T90 and updating history.",
                  "tool_calls": [
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": "makeflow_makeflow",
                              "ToolName": "workflow_advance_target",
                              "Arguments": {
                                  "currentTarget": "T80",
                                  "nextTarget": "T90",
                                  "workspaceDir": ws_dir,
                              },
                          },
                      },
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": (
                                  "git commit -m 'docs(history): record GH-186'"
                              ),
                          },
                      },
                  ],
              },
          ],
      )

      for cmd_str in (
          "gh pr merge 186 --squash --delete-branch",
          "git commit -m 'docs(history): record GH-186'",
          "git commit -m 'Merge branch fix/186'",
          "git push origin main",
          "git push",
      ):
        res = evaluate_tool_call({
            "transcriptPath": transcript_path,
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd_str},
            },
        })
        self.assertEqual(
            res["decision"],
            "force_ask",
            f"Expected force_ask during T80/T90 for {cmd_str!r}, got {res}",
        )

  def test_ask_question_denied_when_no_assistant_content_since_latest_user_input(
      self,
  ):
    """Denies ask_question with SCAR-HCI-0008 Vector 4 Reflex in isolated env (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      for empty_val in ("", None, "   \n\t  ", json.dumps(""), json.dumps("  ")):
        with self.subTest(content=empty_val):
          _write_transcript(
              transcript_path,
              [
                  {
                      "step_index": 1,
                      "type": "USER_INPUT",
                      "content": "Triage GH-196",
                  },
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": empty_val,
                      "tool_calls": [{
                          "name": "ask_question",
                          "args": {
                              "Questions": [{
                                  "Header": "Choice",
                                  "Question": "Which option?",
                                  "Options": [
                                      {"Label": "A", "Description": "Opt A"},
                                      {"Label": "B", "Description": "Opt B"},
                                  ],
                              }]
                          },
                      }],
                  },
              ],
          )
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "ask_question",
                  "args": {
                      "Questions": [{
                          "Header": "Choice",
                          "Question": "Which option?",
                      }]
                  },
              },
          })
          self.assertEqual(res["decision"], "deny")
          reason = res.get("reason", "")
          self.assertIn("[SCAR-ID: HCI-0008]", reason)
          self.assertIn("TRIGGER (THIS):", reason)
          self.assertIn("REJECTED (TRAP):", reason)
          self.assertIn("REFLEX (ACTION):", reason)
          self.assertIn("SOCRATIC PROBE:", reason)
          self.assertIn("content", reason)
          self.assertIn("file://", reason)
          self.assertIn("ask_question", reason)

  def test_ask_question_denied_when_only_prior_turn_had_assistant_content(self):
    """Denies ask_question when only a prior turn emitted content in isolated env (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {
                  "step_index": 1,
                  "type": "USER_INPUT",
                  "content": "Start task",
              },
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Prior turn explanation with [plan.md](file:///tmp/plan.md).",
                  "tool_calls": [],
              },
              {
                  "step_index": 3,
                  "type": "USER_INPUT",
                  "content": "Now choose an approach",
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/a"}}],
              },
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )
      res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "ask_question",
              "args": {},
          },
      })
      self.assertEqual(res["decision"], "deny")
      self.assertIn("[SCAR-ID: HCI-0008]", res.get("reason", ""))

  def test_ask_question_allowed_when_same_planner_response_step_has_content(
      self,
  ):
    """Allows ask_question when the same PLANNER_RESPONSE step has content in isolated env (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      for valid_content in (
          "Full markdown facts with [plan.md](file:///tmp/plan.md).",
          json.dumps("Full markdown facts with [plan.md](file:///tmp/plan.md)."),
      ):
        with self.subTest(content=valid_content):
          _write_transcript(
              transcript_path,
              [
                  {
                      "step_index": 1,
                      "type": "USER_INPUT",
                      "content": "Which layout should we use?",
                  },
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": valid_content,
                      "tool_calls": [{"name": "ask_question", "args": {}}],
                  },
              ],
          )
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "ask_question",
                  "args": {},
              },
          })
          self.assertEqual(res["decision"], "allow")

  def test_ask_question_denied_when_only_stale_pre_tool_narration_in_same_turn(
      self,
  ):
    """GH-322: Denies empty-content ask_question when earlier turn prose preceded other tools."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      for prior_tool in (
          {"name": "read_file", "args": {"Path": "/tmp/file.py"}},
          {"name": "run_command", "args": {"CommandLine": "python3 scripts/scar_miner.py audit"}},
          {"name": "update_steps", "args": {"steps": "[]"}},
      ):
        with self.subTest(prior_tool=prior_tool["name"]):
          _write_transcript(
              transcript_path,
              [
                  {
                      "step_index": 1,
                      "type": "USER_INPUT",
                      "content": "Inspect and ask",
                  },
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "source": "MODEL",
                      "content": "Running step before asking about [file.py](file:///tmp/file.py).",
                      "tool_calls": [prior_tool],
                  },
                  {
                      "step_index": 3,
                      "type": "PLANNER_RESPONSE",
                      "source": "MODEL",
                      "content": "",
                      "tool_calls": [{"name": "ask_question", "args": {}}],
                  },
              ],
          )
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "ask_question",
                  "args": {},
              },
          })
          self.assertEqual(res["decision"], "deny", res)
          reason = res.get("reason", "")
          self.assertIn("[SCAR-ID: HCI-0008]", reason)
          self.assertIn("ASK_QUESTION_WITHOUT_CHAT_CONTEXT", reason)
          self.assertIn("tool_calls: []", reason)

  def test_ask_question_denied_when_only_generic_tool_output_with_model_source(
      self,
  ):
    """GH-322: GENERIC and TOOL_RESULT steps with source=MODEL never satisfy SCAR-HCI-0008."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      for result_type in ("GENERIC", "TOOL_RESULT"):
        with self.subTest(result_type=result_type):
          _write_transcript(
              transcript_path,
              [
                  {
                      "step_index": 1,
                      "type": "USER_INPUT",
                      "source": "USER_EXPLICIT",
                      "content": "Finish Target 90",
                  },
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "source": "MODEL",
                      "content": "",
                      "tool_calls": [
                          {
                              "name": "run_command",
                              "args": {"CommandLine": "python3 scripts/scar_miner.py audit"},
                          }
                      ],
                  },
                  {
                      "step_index": 3,
                      "type": result_type,
                      "source": "MODEL",
                      "content": "Command exited with code 0.\n{\"regretSignalCount\": 1}",
                  },
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "source": "MODEL",
                      "content": "",
                      "tool_calls": [{"name": "ask_question", "args": {}}],
                  },
              ],
          )
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("[SCAR-ID: HCI-0008]", res.get("reason", ""))
          self.assertIn("ASK_QUESTION_WITHOUT_CHAT_CONTEXT", res.get("reason", ""))

  def test_ask_question_allowed_for_chained_followup_and_two_turn_finalized_chat(
      self,
  ):
    """GH-322: Allows chained ask_question and Turn-2 after finalized Turn-1 chat, denies interrupted turns."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # 1. Chained follow-up ask_question after a described ask_question -> ALLOW
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Start GH-322"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "BDD modes and storage scopes explained with [config](file:///tmp/config.json).",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "source": "MODEL",
                  "content": "A1: adaptive\nA2: Save this choice",
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )
      res_chained = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_chained["decision"], "allow", res_chained)

      # 2. Two-turn print-before-ask_question (finalized Turn-1 chat, zero new tools in Turn-2) -> ALLOW
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Review scar draft"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "Full scar draft with [history](file:///tmp/history.md). Reply picker to choose.",
                  "tool_calls": [],
              },
              {"step_index": 3, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "picker"},
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )
      res_two_turn = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_two_turn["decision"], "allow", res_two_turn)

      # 3. Prior turn ended with a non-empty tool step (not finalized tool_calls: []) -> DENY
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "Running check.",
                  "tool_calls": [{"name": "run_command", "args": {"CommandLine": "make test-static"}}],
              },
              {"step_index": 3, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "continue"},
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )
      res_unfinalized = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_unfinalized["decision"], "deny", res_unfinalized)
      self.assertIn("[SCAR-ID: HCI-0008]", res_unfinalized.get("reason", ""))

      # 4. Bundling non-ask_question tool with empty-content ask_question in Turn-2 -> DENY
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Review draft"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "Full scar draft.",
                  "tool_calls": [],
              },
              {"step_index": 3, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "picker"},
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "",
                  "tool_calls": [
                      {"name": "update_steps", "args": {"steps": "[]"}},
                      {"name": "ask_question", "args": {}},
                  ],
              },
          ],
      )
      res_bundled_empty = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_bundled_empty["decision"], "deny", res_bundled_empty)
      self.assertIn("[SCAR-ID: HCI-0008]", res_bundled_empty.get("reason", ""))

  def test_ask_question_boundary_ignores_system_user_input_and_halts_at_subagent_wakeup(
      self,
  ):
    """GH-322 Round 1 remediation: SYSTEM USER_INPUT, subagent wakeups, and typeless MODEL steps."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # 1. BLOCKER-1: SYSTEM USER_INPUT reminder after human USER_INPUT preserves Turn-2 lookback -> ALLOW
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Review draft"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "Full scar draft with [history](file:///tmp/history.md).",
                  "tool_calls": [],
              },
              {"step_index": 3, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "picker"},
              {
                  "step_index": 4,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Reminder: stay focused on GH-322.",
              },
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )
      res_sys_reminder = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_sys_reminder["decision"], "allow", res_sys_reminder)

      # 2. BLOCKER-1: Same-turn SYSTEM USER_INPUT after writing 20_plan.md still triggers SCAR-PROC-0161 -> DENY
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Draft plan"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "Wrote plan.",
                  "tool_calls": [
                      {
                          "name": "write_file",
                          "args": {"Path": os.path.join(state_dir, "20_plan.md")},
                      }
                  ],
              },
              {
                  "step_index": 3,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Reminder: injected by a PreInvocation hook.",
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "Options explained with [plan](file:///tmp/20_plan.md).",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )
      res_sys_pause = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_sys_pause["decision"], "deny", res_sys_pause)
      self.assertIn("[SCAR-ID: PROC-0161]", res_sys_pause.get("reason", ""))
      self.assertIn("ASK_QUESTION_BUNDLED_WITH_PAUSE_GATE", res_sys_pause.get("reason", ""))

      # 3. BLOCKER-2: Post-wakeup empty ask_question cannot inherit pre-wakeup halt prose -> DENY
      for wakeup_step in (
          {
              "step_index": 3,
              "type": "SYSTEM_MESSAGE",
              "source": "SYSTEM_SDK",
              "content": "[Message] sender=subagent-1 content=Archaeology complete.",
          },
          {
              "step_index": 3,
              "type": "USER_INPUT",
              "source": "SYSTEM",
              "content": "<SYSTEM_MESSAGE>\n[Message] sender=subagent-1 content=Archaeology complete.\n</SYSTEM_MESSAGE>",
          },
      ):
        with self.subTest(wakeup_type=wakeup_step["type"]):
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Start GH-322"},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "source": "MODEL",
                      "content": "Dispatched archaeology-worker; halting supervisor tools.",
                      "tool_calls": [],
                  },
                  wakeup_step,
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "source": "MODEL",
                      "content": "",
                      "tool_calls": [{"name": "ask_question", "args": {}}],
                  },
              ],
          )
          res_wakeup_empty = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res_wakeup_empty["decision"], "deny", res_wakeup_empty)
          self.assertIn("[SCAR-ID: HCI-0008]", res_wakeup_empty.get("reason", ""))
          self.assertIn("ASK_QUESTION_WITHOUT_CHAT_CONTEXT", res_wakeup_empty.get("reason", ""))

          # Fresh descriptive prose on the post-wakeup ask_question step -> ALLOW
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Start GH-322"},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "source": "MODEL",
                      "content": "Dispatched archaeology-worker; halting supervisor tools.",
                      "tool_calls": [],
                  },
                  wakeup_step,
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "source": "MODEL",
                      "content": "Worker findings and BDD mode options with [receipt](file:///tmp/15.md).",
                      "tool_calls": [{"name": "ask_question", "args": {}}],
                  },
              ],
          )
          res_wakeup_fresh = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res_wakeup_fresh["decision"], "allow", res_wakeup_fresh)

      # 4. NBO-2: Typeless source=MODEL step without type=PLANNER_RESPONSE does not satisfy SCAR-HCI-0008 -> DENY
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Choose"},
              {
                  "step_index": 2,
                  "source": "MODEL",
                  "content": "Typeless non-planner entry.",
                  "tool_calls": [],
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "source": "MODEL",
                  "content": "",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )
      res_typeless = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_typeless["decision"], "deny", res_typeless)
      self.assertIn("[SCAR-ID: HCI-0008]", res_typeless.get("reason", ""))

  def test_rules_agents_md_rule_1_2_documents_ask_question_content_requirement(
      self,
  ):
    """GH-322: Verifies rules/AGENTS.md Section 1.2 documents two-class plain chat vs ask_question content rules."""
    agents_path = os.path.join(REPO_ROOT, "rules", "AGENTS.md")
    with open(agents_path, "r", encoding="utf-8") as f:
      text = f.read()
    sec_1_2 = text.split("### 1.2 ")[1].split("### 1.3 ")[0]
    self.assertIn("`ask_question`", sec_1_2)
    self.assertIn("same step", sec_1_2)
    self.assertIn("`content`", sec_1_2)
    self.assertIn("`file://`", sec_1_2)
    self.assertIn("`tool_calls: []`", sec_1_2)
    self.assertIn("PreToolUse", sec_1_2)
    self.assertIn("SCAR-HCI-0008", sec_1_2)
    self.assertIn("in chat", sec_1_2.lower())

  def test_pure_git_t50_to_t70_turn_boundary_and_t80_squash_cleanup(self):
    """GH-248, GH-269: Verifies T50->T70 turn boundary and T80 Pure Git guards in isolation."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      with open(
          os.path.join(state_dir, "70_bot_triage.md"), "w", encoding="utf-8"
      ) as f:
        f.write("# Card\n")
      with open(
          os.path.join(state_dir, "50_commit_msg.txt"), "w", encoding="utf-8"
      ) as f:
        f.write("fix(git): land local task\n\nTicket: LOCAL-1\n")

      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {
              "step_index": 1,
              "type": "USER_INPUT",
              "content": "Review approved.",
          },
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Entering Target 50 commit gate.",
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile commit"
                          " FROM=T45 APPROVED=1"
                      )
                  },
              }],
          },
      ]
      _write_transcript(transcript_path, steps)

      # Enter T50 -> allow and record gate_entry.json for T50
      enter_t50 = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile commit"
                      " FROM=T45 APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(enter_t50["decision"], "allow", enter_t50)

      # Same-turn T50 -> T70 without intervening USER_INPUT -> denied (SCAR-PROC-0102)
      same_turn_t70 = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile bot-quiescence APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(same_turn_t70["decision"], "deny", same_turn_t70)
      self.assertIn("SCAR-PROC-0102", same_turn_t70["reason"])

      # Intervening human USER_INPUT -> T50 -> T70 allowed
      steps.append({
          "step_index": 3,
          "type": "USER_INPUT",
          "content": "Commit approved.",
      })
      _write_transcript(transcript_path, steps)
      ok_t70 = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile bot-quiescence APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(ok_t70["decision"], "allow", ok_t70)

      # Advance T70 -> T75 -> USER_INPUT -> T80
      steps.append({
          "step_index": 4,
          "type": "PLANNER_RESPONSE",
          "content": "Entering T75.",
          "tool_calls": [
              {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile bot-quiescence"
                          " APPROVED=1"
                      )
                  },
              },
              {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile ready-to-land"
                      )
                  },
              },
          ],
      })
      _write_transcript(transcript_path, steps)
      ok_t75 = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile ready-to-land"
                  )
              },
          },
      })
      self.assertEqual(ok_t75["decision"], "allow", ok_t75)

      steps.append({
          "step_index": 5,
          "type": "USER_INPUT",
          "content": "Approved. Land locally.",
      })
      steps.append({
          "step_index": 6,
          "type": "PLANNER_RESPONSE",
          "content": "Advancing to T80 and squash-merging.",
          "tool_calls": [{
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile land APPROVED=1"
                  )
              },
          }],
      })
      _write_transcript(transcript_path, steps)
      ok_t80 = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile land APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(ok_t80["decision"], "allow", ok_t80)

      # Target 80 Pure Git cleanup guards
      squash_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "git checkout main && git merge --squash fix/local-1-demo"
                  )
              },
          },
      })
      self.assertEqual(squash_res["decision"], "allow", squash_res)

      commit_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
      })
      self.assertEqual(commit_res["decision"], "force_ask", commit_res)

      branch_del_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git branch -D fix/local-1-demo"},
          },
      })
      self.assertEqual(branch_del_res["decision"], "force_ask", branch_del_res)

  def test_target_42_bounded_wakeup_single_human_pause_lifecycle(self):
    """GH-247: Verifies critic blocker wakeup enters T42 once and exits after one USER_INPUT."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as f:
        json.dump(
            {
                "previousTarget": "T30",
                "target": "T40",
                "targetName": "adversarial-review",
            },
            f,
        )

      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {
              "step_index": 5,
              "type": "USER_INPUT",
              "content": "Approved Target 20 plan.",
          },
          {
              "step_index": 10,
              "type": "PLANNER_RESPONSE",
              "content": "Dispatching adversarial-critic for Round 1.",
          },
      ]
      _write_transcript(transcript_path, steps)
      record_active_subagent(
          state_dir,
          "sup-1",
          "adversarial-critic",
          transcript_path=transcript_path,
      )
      self.assertIsNotNone(read_active_subagent(state_dir))

      # Critic blocker wakeup arrives via <SYSTEM_MESSAGE>
      steps.append({
          "step_index": 11,
          "type": "SYSTEM_MESSAGE",
          "content": (
              "[Message] sender=critic-1 VERDICT: REJECTED (2 BLOCKERS)"
          ),
      })
      _write_transcript(transcript_path, steps)

      # 1. Bounded wakeup action: write round-specific and canonical critic review cards
      round_card = os.path.join(state_dir, "40_critic_review_round1.md")
      write_round_res = evaluate_tool_call({
          "conversationId": "sup-1",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "write_file",
              "args": {
                  "Path": round_card,
                  "Content": "# Round 1\nVERDICT: REJECTED (2 BLOCKERS)\n",
              },
          },
      })
      self.assertEqual(write_round_res["decision"], "allow", write_round_res)
      self.assertIsNone(read_active_subagent(state_dir))
      with open(round_card, "w", encoding="utf-8") as f:
        f.write("# Round 1\nVERDICT: REJECTED (2 BLOCKERS)\n")

      canon_card = os.path.join(state_dir, "40_critic_review.md")
      write_canon_res = evaluate_tool_call({
          "conversationId": "sup-1",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "write_file",
              "args": {
                  "Path": canon_card,
                  "Content": "# Round 1\nVERDICT: REJECTED (2 BLOCKERS)\n",
              },
          },
      })
      self.assertEqual(write_canon_res["decision"], "allow", write_canon_res)
      with open(canon_card, "w", encoding="utf-8") as f:
        f.write("# Round 1\nVERDICT: REJECTED (2 BLOCKERS)\n")

      # 2. Bounded wakeup action: enter Target 42 (T40 -> T42) and seal gate_entry.json
      enter_t42_cmd = (
          "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=2"
      )
      enter_t42_res = evaluate_tool_call({
          "conversationId": "sup-1",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": enter_t42_cmd},
          },
      })
      self.assertEqual(enter_t42_res["decision"], "allow", enter_t42_res)

      gate_entry_file = os.path.join(state_dir, "gate_entry.json")
      self.assertTrue(os.path.isfile(gate_entry_file))
      with open(gate_entry_file, "r", encoding="utf-8") as f:
        entry = json.load(f)
      self.assertEqual(entry["gate"], "T42")
      self.assertEqual(entry["fromTarget"], "T40")
      self.assertFalse(entry["humanTurnVerified"])
      self.assertEqual(entry["userInputCountAtEntry"], 1)

      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as f:
        json.dump(
            {
                "previousTarget": "T40",
                "target": "T42",
                "targetName": "triaged-blockers",
            },
            f,
        )

      steps.append({
          "step_index": 12,
          "type": "PLANNER_RESPONSE",
          "content": _sample_review_gate_chat("T42"),
          "tool_calls": [{
              "name": "run_command",
              "args": {"CommandLine": enter_t42_cmd},
          }],
      })
      _write_transcript(transcript_path, steps)

      # 3. Same wakeup turn attempting T42 -> T30 before human reply -> DENIED (SCAR-PROC-0102)
      exit_t42_cmd = (
          "make -f .workflow/state/Makefile implementation-diff APPROVED=1"
      )
      same_turn_exit = evaluate_tool_call({
          "conversationId": "sup-1",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": exit_t42_cmd},
          },
      })
      self.assertEqual(same_turn_exit["decision"], "deny", same_turn_exit)
      self.assertIn("SCAR-PROC-0102", same_turn_exit["reason"])
      self.assertIn("same autonomous turn", same_turn_exit["reason"])
      self.assertNotIn(
          "no human USER_INPUT turn exists", same_turn_exit["reason"]
      )

      # 4. Single human USER_INPUT reply authorizes T42 -> T30 on the first attempt
      steps.append({
          "step_index": 13,
          "type": "USER_INPUT",
          "content": "Proceed with remediation.",
      })
      _write_transcript(transcript_path, steps)

      post_human_exit = evaluate_tool_call({
          "conversationId": "sup-1",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": exit_t42_cmd},
          },
      })
      self.assertEqual(post_human_exit["decision"], "allow", post_human_exit)

  def test_promote_review_allowed_after_critic_wakeup_for_t42_and_t45(self):
    """GH-221: Verifies promote-review ROUND=1 passes pre_tool_guard after critic wakeup."""
    scenarios = (
        (
            "target_42_blockers",
            "VERDICT: REJECTED (2 BLOCKERS)",
            "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=2",
            "T42",
        ),
        (
            "target_45_approved",
            "VERDICT: APPROVED (0 BLOCKERS)",
            "make -f .workflow/state/Makefile approved-review BLOCKERS=0",
            "T45",
        ),
    )
    for label, verdict_summary, gate_cmd, expected_gate in scenarios:
      with self.subTest(scenario=label):
        with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir)
          with open(
              os.path.join(state_dir, "active_target.json"),
              "w",
              encoding="utf-8",
          ) as f:
            json.dump(
                {
                    "previousTarget": "T30",
                    "target": "T40",
                    "targetName": "adversarial-review",
                },
                f,
            )

          transcript_path = os.path.join(ws_dir, "transcript.jsonl")
          steps = [
              {
                  "step_index": 5,
                  "type": "USER_INPUT",
                  "content": "Approved Target 20 plan.",
              },
              {
                  "step_index": 10,
                  "type": "PLANNER_RESPONSE",
                  "content": "Dispatching adversarial-critic for Round 1.",
              },
          ]
          _write_transcript(transcript_path, steps)
          record_active_subagent(
              state_dir,
              "sup-1",
              "adversarial-critic",
              transcript_path=transcript_path,
          )
          self.assertIsNotNone(read_active_subagent(state_dir))

          # Critic wakeup arrives via <SYSTEM_MESSAGE>
          steps.append({
              "step_index": 11,
              "type": "SYSTEM_MESSAGE",
              "content": f"[Message] sender=critic-1 {verdict_summary}",
          })
          _write_transcript(transcript_path, steps)

          # 1. Supervisor writes round 1 once
          round_card = os.path.join(state_dir, "40_critic_review_round1.md")
          write_round_res = evaluate_tool_call({
              "conversationId": "sup-1",
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "write_file",
                  "args": {
                      "Path": round_card,
                      "Content": f"# Round 1\n{verdict_summary}\n",
                  },
              },
          })
          self.assertEqual(write_round_res["decision"], "allow", write_round_res)
          self.assertIsNone(read_active_subagent(state_dir))

          # 2. Supervisor runs promote-review ROUND=1 cleanly
          promote_res = evaluate_tool_call({
              "conversationId": "sup-1",
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile promote-review"
                          " ROUND=1"
                      )
                  },
              },
          })
          self.assertEqual(promote_res["decision"], "allow", promote_res)
          self.assertFalse(
              os.path.exists(os.path.join(state_dir, "gate_entry.json"))
          )

          # 3. Supervisor enters Target 42 or Target 45 and seals gate_entry.json
          gate_res = evaluate_tool_call({
              "conversationId": "sup-1",
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": gate_cmd},
              },
          })
          self.assertEqual(gate_res["decision"], "allow", gate_res)
          with open(
              os.path.join(state_dir, "gate_entry.json"), "r", encoding="utf-8"
          ) as f:
            entry = json.load(f)
          self.assertEqual(entry["gate"], expected_gate)
          self.assertEqual(entry["fromTarget"], "T40")


class TestSubagentHaltAirlock(unittest.TestCase):
  """Hermetic unit and boundary tests for SCAR-PROC-0095 subagent halt airlock (GH-220)."""

  def _guarded_supervisor_calls(self, ws_dir):
    return [
        ("read_file", {"Path": os.path.join(ws_dir, "README.md")}),
        (
            "write_file",
            {"Path": os.path.join(ws_dir, "notes.txt"), "Content": "hello"},
        ),
        (
            "edit_file",
            {
                "Path": os.path.join(ws_dir, "notes.txt"),
                "Target": "a",
                "Replacement": "b",
            },
        ),
        ("run_command", {"CommandLine": "git status --short"}),
        (
            "call_mcp_tool",
            {
                "ServerName": "makeflow_makeflow",
                "ToolName": "workflow_get_state",
                "Arguments": {},
            },
        ),
        ("manage_subagents", {"Action": "list"}),
        (
            "ask_question",
            {
                "Questions": [
                    {"Header": "Check", "Question": "Continue?"},
                ]
            },
        ),
        (
            "invoke_subagent",
            {"TypeName": "tdd-worker", "Task": "Duplicate phase worker"},
        ),
    ]

  def test_phase_workers_record_active_subagent_lock(self):
    """Verifies phase worker dispatches record active_subagent.json in isolated env (GH-269)."""
    expected_workers = {
        "archaeology-worker",
        "tdd-worker",
        "adversarial-critic",
        "triage-worker",
    }
    self.assertEqual(MAKEFLOW_PHASE_WORKERS, expected_workers)
    self.assertEqual(ACTIVE_SUBAGENT_FILENAME, "active_subagent.json")

    for worker in sorted(expected_workers):
      with self.subTest(worker=worker):
        with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir)
          transcript_path = os.path.join(ws_dir, "transcript.jsonl")
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 9, "type": "USER_INPUT", "content": "Go"},
                  {
                      "step_index": 10,
                      "type": "PLANNER_RESPONSE",
                      "content": f"Dispatching {worker}.",
                  },
              ],
          )
          res = evaluate_tool_call({
              "conversationId": "sup-1",
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "invoke_subagent",
                  "args": {"TypeName": worker, "Task": "Execute phase"},
              },
          })
          self.assertEqual(res["decision"], "allow")
          lock_path = os.path.join(state_dir, "active_subagent.json")
          self.assertTrue(os.path.isfile(lock_path))
          lock_data = read_active_subagent(state_dir)
          self.assertIsNotNone(lock_data)
          self.assertEqual(lock_data["supervisorConversationId"], "sup-1")
          self.assertEqual(lock_data["typeName"], worker)
          self.assertEqual(lock_data["dispatchedStepIdx"], 10)
          self.assertIsInstance(lock_data["dispatchedAt"], (int, float))
          self.assertEqual(lock_data["transcriptPath"], transcript_path)

  def test_non_phase_worker_and_missing_state_dir_do_not_write_lock(self):
    """Verifies non-phase workers and missing state dirs skip lock creation in isolated env (GH-269)."""
    with _isolated_guard_env():
      for non_phase in ("custom-helper", "helper-agent", ""):
        with self.subTest(worker=non_phase):
          with tempfile.TemporaryDirectory() as ws_dir:
            state_dir = os.path.join(ws_dir, ".workflow", "state")
            os.makedirs(state_dir)
            transcript_path = os.path.join(ws_dir, "transcript.jsonl")
            _write_transcript(
                transcript_path,
                [{"step_index": 3, "type": "USER_INPUT", "content": "Import"}],
            )
            res = evaluate_tool_call({
                "conversationId": "sup-1",
                "transcriptPath": transcript_path,
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": non_phase, "Task": "Helper work"},
                },
            })
            self.assertEqual(res["decision"], "allow")
            self.assertFalse(
                os.path.exists(os.path.join(state_dir, "active_subagent.json"))
            )

      with tempfile.TemporaryDirectory() as non_makeflow_ws:
        res_no_state = evaluate_tool_call({
            "conversationId": "sup-1",
            "workspacePaths": [non_makeflow_ws],
            "toolCall": {
                "name": "invoke_subagent",
                "args": {"TypeName": "archaeology-worker", "Task": "Scan"},
            },
        })
        self.assertEqual(res_no_state["decision"], "allow")
        self.assertFalse(
            os.path.exists(os.path.join(non_makeflow_ws, ".workflow", "state"))
        )

  def test_same_turn_bundling_denied_across_all_guarded_tools(self):
    """Verifies same-turn bundling with phase workers is denied across guarded tools in isolation (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 9, "type": "USER_INPUT", "content": "Start T15"},
              {
                  "step_index": 10,
                  "type": "PLANNER_RESPONSE",
                  "content": "Forking archaeology-worker with [10_ticket.md](file:///tmp/10_ticket.md).",
              },
          ],
      )
      dispatch_res = evaluate_tool_call({
          "conversationId": "sup-1",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "invoke_subagent",
              "args": {"TypeName": "archaeology-worker", "Task": "Scan"},
          },
      })
      self.assertEqual(dispatch_res["decision"], "allow")

      for tool_name, tool_args in self._guarded_supervisor_calls(ws_dir):
        for cid in ("sup-1", ""):
          with self.subTest(tool=tool_name, cid=cid):
            res = evaluate_tool_call({
                "conversationId": cid,
                "transcriptPath": transcript_path,
                "workspacePaths": [ws_dir],
                "toolCall": {"name": tool_name, "args": tool_args},
            })
            self.assertEqual(res["decision"], "deny")
            reason = res.get("reason", "")
            self.assertIn("SCAR-PROC-0095", reason)
            self.assertIn("[SCAR-ID: PROC-0095]", reason)
            self.assertIn("CONCURRENT_SUPERVISOR_TOOL_CALL", reason)
            self.assertIn("SOCRATIC PROBE:", reason)

  def test_subsequent_concurrent_step_and_reminder_nudge_denied(self):
    """Verifies concurrent supervisor steps and system nudges remain blocked in isolation (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 10, "type": "PLANNER_RESPONSE", "content": "Fork"},
          ],
      )
      record_active_subagent(
          state_dir, "sup-1", "tdd-worker", transcript_path=transcript_path
      )

      _write_transcript(
          transcript_path,
          [
              {"step_index": 10, "type": "PLANNER_RESPONSE", "content": "Fork"},
              {
                  "step_index": 11,
                  "type": "PLANNER_RESPONSE",
                  "content": "Let me read [f.py](file:///tmp/f.py) in parallel.",
              },
              {
                  "step_index": 12,
                  "type": "SYSTEM_MESSAGE",
                  "content": "Reminder: follow Simple English.",
              },
              {
                  "step_index": 13,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Reminder: check background tasks.",
              },
          ],
      )

      for tool_name, tool_args in self._guarded_supervisor_calls(ws_dir):
        with self.subTest(tool=tool_name):
          res = evaluate_tool_call({
              "conversationId": "sup-1",
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": tool_name, "args": tool_args},
          })
          self.assertEqual(res["decision"], "deny")
          self.assertIn("SCAR-PROC-0095", res.get("reason", ""))
          self.assertIn(
              "CONCURRENT_SUPERVISOR_TOOL_CALL", res.get("reason", "")
          )
          self.assertIsNotNone(read_active_subagent(state_dir))

  def test_child_subagent_passthrough_preserves_downstream_safety_guards(self):
    """Verifies child subagent passthrough preserves safety guards in isolation (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      record_active_subagent(
          state_dir,
          "sup-1",
          "tdd-worker",
          transcript_path=os.path.join(ws_dir, "missing_sup_transcript.jsonl"),
      )

      for tool_name, tool_args in (
          ("read_file", {"Path": os.path.join(ws_dir, "src", "app.py")}),
          (
              "write_file",
              {
                  "Path": os.path.join(ws_dir, "src", "app.py"),
                  "Content": "x = 1\n",
              },
          ),
          ("run_command", {"CommandLine": "python3 -m unittest"}),
      ):
        with self.subTest(allowed_worker_tool=tool_name):
          res = evaluate_tool_call({
              "conversationId": "worker-2",
              "transcriptPath": os.path.join(
                  ws_dir, "unreadable_nonexistent.jsonl"
              ),
              "workspacePaths": [ws_dir],
              "toolCall": {"name": tool_name, "args": tool_args},
          })
          self.assertEqual(res["decision"], "allow")

      for bad_name, bad_args in (
          (
              "write_file",
              {
                  "Path": os.path.join(state_dir, "active_subagent.json"),
                  "Content": "{}",
              },
          ),
          (
              "run_command",
              {"CommandLine": "rm .workflow/state/30_tdd_receipt.json"},
          ),
          ("run_command", {"CommandLine": "git reset --hard"}),
      ):
        with self.subTest(denied_worker_tool=bad_name, args=bad_args):
          deny_res = evaluate_tool_call({
              "conversationId": "worker-2",
              "workspacePaths": [ws_dir],
              "toolCall": {"name": bad_name, "args": bad_args},
          })
          self.assertEqual(deny_res["decision"], "deny")
          self.assertNotIn("SCAR-PROC-0095", deny_res.get("reason", ""))

  def test_human_user_input_override_allows_inspection_blocks_mutations_and_clears_on_kill(
      self,
  ):
    """Verifies human override allows inspection and clears lock on kill in isolation (GH-269)."""
    self.assertEqual(
        SUPERVISOR_INSPECTION_TOOLS,
        {
            "read_file",
            "manage_subagents",
            "ask_question",
            "call_mcp_tool",
            "run_command",
        },
    )
    user_steps = [
        {"step_index": 11, "type": "USER_INPUT", "content": "Check worker"},
        {
            "step_index": 11,
            "source": "USER_EXPLICIT",
            "content": "Inspect progress",
        },
    ]
    for user_step in user_steps:
      with self.subTest(user_step=user_step):
        with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir)
          transcript_path = os.path.join(ws_dir, "transcript.jsonl")
          _write_transcript(
              transcript_path,
              [{"step_index": 10, "type": "PLANNER_RESPONSE", "content": "Go"}],
          )
          record_active_subagent(
              state_dir, "sup-1", "triage-worker", transcript_path=transcript_path
          )
          _write_transcript(
              transcript_path,
              [
                  {
                      "step_index": 10,
                      "type": "PLANNER_RESPONSE",
                      "content": "Go",
                  },
                  user_step,
                  {
                      "step_index": 12,
                      "type": "PLANNER_RESPONSE",
                      "content": (
                          "Worker status details in"
                          " [10_ticket.md](file:///tmp/10_ticket.md)."
                      ),
                  },
              ],
          )

          for insp_name, insp_args in (
              ("read_file", {"Path": os.path.join(ws_dir, "README.md")}),
              ("manage_subagents", {"Action": "list"}),
              (
                  "ask_question",
                  {"Questions": [{"Header": "Op", "Question": "Kill?"}]},
              ),
              (
                  "call_mcp_tool",
                  {
                      "ServerName": "makeflow_makeflow",
                      "ToolName": "workflow_get_state",
                      "Arguments": {},
                  },
              ),
              ("run_command", {"CommandLine": "git status --short"}),
          ):
            res_insp = evaluate_tool_call({
                "conversationId": "sup-1",
                "transcriptPath": transcript_path,
                "workspacePaths": [ws_dir],
                "toolCall": {"name": insp_name, "args": insp_args},
            })
            self.assertEqual(res_insp["decision"], "allow")
            self.assertIsNotNone(read_active_subagent(state_dir))

          for mut_name, mut_args in (
              (
                  "write_file",
                  {"Path": os.path.join(ws_dir, "a.txt"), "Content": "x"},
              ),
              (
                  "edit_file",
                  {
                      "Path": os.path.join(ws_dir, "a.txt"),
                      "Target": "x",
                      "Replacement": "y",
                  },
              ),
              (
                  "invoke_subagent",
                  {"TypeName": "tdd-worker", "Task": "Duplicate"},
              ),
          ):
            res_mut = evaluate_tool_call({
                "conversationId": "sup-1",
                "transcriptPath": transcript_path,
                "workspacePaths": [ws_dir],
                "toolCall": {"name": mut_name, "args": mut_args},
            })
            self.assertEqual(res_mut["decision"], "deny")
            self.assertIn("SCAR-PROC-0095", res_mut.get("reason", ""))
            self.assertIsNotNone(read_active_subagent(state_dir))

          for kill_action in ("kill", "kill_all"):
            _write_transcript(
                transcript_path,
                [
                    {
                        "step_index": 10,
                        "type": "PLANNER_RESPONSE",
                        "content": "Go",
                    }
                ],
            )
            record_active_subagent(
                state_dir,
                "sup-1",
                "triage-worker",
                transcript_path=transcript_path,
            )
            _write_transcript(
                transcript_path,
                [
                    {
                        "step_index": 10,
                        "type": "PLANNER_RESPONSE",
                        "content": "Go",
                    },
                    user_step,
                    {
                        "step_index": 12,
                        "type": "PLANNER_RESPONSE",
                        "content": (
                            "Worker status details in"
                            " [10_ticket.md](file:///tmp/10_ticket.md)."
                        ),
                    },
                ],
            )
            res_kill = evaluate_tool_call({
                "conversationId": "sup-1",
                "transcriptPath": transcript_path,
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "manage_subagents",
                    "args": {"Action": kill_action, "SubagentId": "sub-9"},
                },
            })
            self.assertEqual(res_kill["decision"], "allow")
            self.assertIsNone(read_active_subagent(state_dir))

  def test_system_message_wakeup_clears_lock_and_boolean_step_index_guard(self):
    """Verifies wakeup clears subagent lock and ignores boolean step_index in isolation (GH-269)."""
    self.assertTrue(
        is_subagent_wakeup_step(
            {"type": "SYSTEM_MESSAGE", "content": "[Message] worker done"}
        )
    )
    self.assertFalse(
        is_subagent_wakeup_step(
            {"type": "SYSTEM_MESSAGE", "content": "Reminder: stay concise"}
        )
    )

    # Makeflow hook-injected SYSTEM_MESSAGE steps must NOT unlock airlocks or T20 gates (GH-392).
    hook_system_steps = [
        {
            "type": "SYSTEM_MESSAGE",
            "content": (
                "Makefile Workflow detected context compaction at step 54. "
                "Active state is target=T20, branch=fix/plan.md-check. "
                "Approvals: planApproved=false."
            ),
        },
        {
            "type": "SYSTEM_MESSAGE",
            "source": "SYSTEM",
            "content": (
                "The following system message was injected by a PreInvocation hook:\n"
                "Makefile Workflow detected context compaction at step 54 "
                "(branch=plan.md, planApproved=false)."
            ),
        },
        {
            "type": "SYSTEM_MESSAGE",
            "source": "SYSTEM",
            "content": (
                "The following system message was injected by a SessionStart hook:\n"
                "Makefile Workflow found active ticket state in /tmp/plan.md (Approved)."
            ),
        },
        {
            "type": "USER_INPUT",
            "source": "SYSTEM",
            "content": (
                "<SYSTEM_MESSAGE>\n"
                "The following system message was injected by a PreInvocation hook:\n"
                "Makefile Workflow detected context compaction at step 54.\n"
                "</SYSTEM_MESSAGE>"
            ),
        },
    ]
    for hook_step in hook_system_steps:
      with self.subTest(hook_step=hook_step):
        self.assertFalse(is_subagent_wakeup_step(hook_step))
        self.assertFalse(is_human_approval_step(hook_step, gate="T20"))

    # Real subagent wakeups mentioning PreInvocation hooks must still wake up cleanly.
    self.assertTrue(
        is_subagent_wakeup_step({
            "type": "SYSTEM_MESSAGE",
            "source": "SYSTEM",
            "content": (
                "[Message] timestamp=2026-12-05T21:00:00Z sender=worker-1 "
                "content=Reviewed PreInvocation hook and Makefile Workflow detected context compaction"
            ),
        })
    )

    # End-to-end airlock preservation when compaction injects PreInvocation SYSTEM_MESSAGE.
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 10, "type": "PLANNER_RESPONSE", "content": "Go"},
          ],
      )
      record_active_subagent(
          state_dir,
          "sup-1",
          "adversarial-critic",
          transcript_path=transcript_path,
      )
      _write_transcript(
          transcript_path,
          [
              {"step_index": 10, "type": "PLANNER_RESPONSE", "content": "Go"},
              {
                  "step_index": 11,
                  "type": "CHECKPOINT",
                  "status": "DONE",
                  "content": "# Resuming from a compaction",
              },
              {
                  "step_index": 12,
                  "type": "SYSTEM_MESSAGE",
                  "source": "SYSTEM",
                  "content": (
                      "The following system message was injected by a PreInvocation hook:\n"
                      "Makefile Workflow detected context compaction at step 11."
                  ),
              },
          ],
      )
      mid_res = evaluate_tool_call({
          "conversationId": "sup-1",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "edit_file",
              "args": {"Path": os.path.join(ws_dir, "README.md")},
          },
      })
      self.assertEqual(mid_res["decision"], "deny")
      self.assertIn("SCAR-PROC-0095", mid_res.get("reason", ""))
      self.assertIsNotNone(read_active_subagent(state_dir))
    self.assertTrue(
        is_subagent_wakeup_step({
            "type": "USER_INPUT",
            "source": "SYSTEM",
            "content": "<SYSTEM_MESSAGE>\n[Message] sender=w1",
        })
    )
    self.assertFalse(
        is_human_user_input_step({
            "type": "USER_INPUT",
            "source": "SYSTEM",
            "content": "<SYSTEM_MESSAGE>\n[Message] sender=w1",
        })
    )

    # Boolean step_index: True at idx=0 must NOT be treated as int 1 > dispatchedStepIdx 0
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {
                  "step_index": True,
                  "type": "SYSTEM_MESSAGE",
                  "content": "[Message] prior wakeup before dispatch",
              },
          ],
      )
      record_active_subagent(
          state_dir,
          "sup-1",
          "archaeology-worker",
          transcript_path=transcript_path,
      )
      self.assertEqual(
          read_active_subagent(state_dir)["dispatchedStepIdx"], 0
      )
      bool_res = evaluate_tool_call({
          "conversationId": "sup-1",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "read_file", "args": {"Path": "README.md"}},
      })
      self.assertEqual(bool_res["decision"], "deny")
      self.assertIn("SCAR-PROC-0095", bool_res.get("reason", ""))

    wakeup_steps = [
        {
            "step_index": 11,
            "type": "SYSTEM_MESSAGE",
            "content": "[Message] sender=arch-1 findings complete",
        },
        {
            "step_index": 11,
            "type": "USER_INPUT",
            "source": "SYSTEM",
            "content": "<SYSTEM_MESSAGE>\n[Message] sender=arch-1 done",
        },
    ]
    for wakeup in wakeup_steps:
      with self.subTest(wakeup=wakeup):
        with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir)
          transcript_path = os.path.join(ws_dir, "transcript.jsonl")
          _write_transcript(
              transcript_path,
              [{"step_index": 10, "type": "PLANNER_RESPONSE", "content": "Go"}],
          )
          record_active_subagent(
              state_dir,
              "sup-1",
              "archaeology-worker",
              transcript_path=transcript_path,
          )
          _write_transcript(
              transcript_path,
              [
                  {
                      "step_index": 10,
                      "type": "PLANNER_RESPONSE",
                      "content": "Go",
                  },
                  wakeup,
              ],
          )
          res = evaluate_tool_call({
              "conversationId": "sup-1",
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "write_file",
                  "args": {
                      "Path": os.path.join(
                          state_dir, "15_archaeology_receipt.md"
                      ),
                      "Content": "# Receipt\n",
                  },
              },
          })
          self.assertEqual(res["decision"], "allow")
          self.assertIsNone(read_active_subagent(state_dir))

          # Also verify wakeup followed immediately by next phase worker dispatch records new lock
          record_active_subagent(
              state_dir,
              "sup-1",
              "archaeology-worker",
              transcript_path=transcript_path,
          )
          _write_transcript(
              transcript_path,
              [
                  {
                      "step_index": 10,
                      "type": "PLANNER_RESPONSE",
                      "content": "Go",
                  },
                  {
                      "step_index": 12,
                      "type": "SYSTEM_MESSAGE",
                      "content": "[Message] arch done",
                  },
                  {
                      "step_index": 13,
                      "type": "PLANNER_RESPONSE",
                      "content": "Now dispatching tdd-worker",
                  },
              ],
          )
          res_next = evaluate_tool_call({
              "conversationId": "sup-1",
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "invoke_subagent",
                  "args": {"TypeName": "tdd-worker", "Task": "Run TDD"},
              },
          })
          self.assertEqual(res_next["decision"], "allow")
          new_lock = read_active_subagent(state_dir)
          self.assertIsNotNone(new_lock)
          self.assertEqual(new_lock["typeName"], "tdd-worker")
          self.assertEqual(new_lock["dispatchedStepIdx"], 13)
          clear_active_subagent(state_dir)
          self.assertIsNone(read_active_subagent(state_dir))

  def test_fast_early_exit_without_active_lock_skips_transcript_under_2ms(self):
    """Verifies unlocked fast early-exit skips transcript reads under 2ms in isolation (GH-269)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      payload = {
          "conversationId": "sup-1",
          "transcriptPath": ws_dir,  # Directory path: opening as file would fail
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "read_file",
              "args": {"Path": os.path.join(ws_dir, "README.md")},
          },
      }
      # Warmup once, then measure median across 5 calls (< 2ms budget)
      self.assertEqual(evaluate_tool_call(payload)["decision"], "allow")
      samples = []
      for _ in range(5):
        t0 = time.perf_counter()
        ok, reason = evaluate_subagent_airlock(payload, state_dir)
        dt = time.perf_counter() - t0
        self.assertTrue(ok)
        self.assertEqual(reason, "")
        samples.append(dt)
      samples.sort()
      self.assertLess(
          samples[2],
          0.002,
          f"Expected fast early-exit < 2ms, got median {samples[2] * 1000:.3f}ms",
      )

  def test_active_subagent_json_protected_by_governance_guards(self):
    """Verifies active_subagent.json cannot be overwritten or deleted in isolated env (GH-269)."""
    self.assertIn(
        ".workflow/state/active_subagent.json", GOVERNANCE_FILE_RELPATHS
    )
    ok_rm, reason_rm = evaluate_self_modification_safety(
        "rm -f .workflow/state/active_subagent.json"
    )
    self.assertFalse(ok_rm)
    self.assertIn("active_subagent.json", reason_rm)

    ok_redir, reason_redir = evaluate_self_modification_safety(
        "echo '{}' > .workflow/state/active_subagent.json"
    )
    self.assertFalse(ok_redir)
    self.assertIn("active_subagent.json", reason_redir)

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      for cid in ("sup-1", "worker-2"):
        for tool_name in ("write_file", "edit_file"):
          res = evaluate_tool_call({
              "conversationId": cid,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": tool_name,
                  "args": {
                      "Path": os.path.join(state_dir, "active_subagent.json"),
                      "Content": "{}",
                      "Target": "a",
                      "Replacement": "b",
                  },
              },
          })
          self.assertEqual(res["decision"], "deny")
          self.assertIn("active_subagent.json", res.get("reason", ""))

  def test_cli_wire_smoke_denies_concurrent_supervisor_call(self):
    """Verifies pre_tool_guard CLI denies concurrent supervisor calls under isolated env and cwd (GH-269)."""
    guard_script = os.path.join(REPO_ROOT, "scripts", "pre_tool_guard.py")
    with (
        _isolated_guard_env() as (hook_cwd, _fake_home, clean_env),
        tempfile.TemporaryDirectory() as ws_dir,
    ):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {
                  "step_index": 10,
                  "type": "PLANNER_RESPONSE",
                  "content": "Dispatching adversarial-critic",
              }
          ],
      )
      record_active_subagent(
          state_dir,
          "sup-wire",
          "adversarial-critic",
          transcript_path=transcript_path,
      )
      wire_payload = {
          "conversationId": "sup-wire",
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "read_file",
              "args": {"Path": os.path.join(ws_dir, "README.md")},
          },
      }
      proc = subprocess.run(
          [sys.executable, guard_script],
          input=json.dumps(wire_payload),
          text=True,
          capture_output=True,
          cwd=hook_cwd,
          env=clean_env,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      out = json.loads(proc.stdout)
      self.assertEqual(out["decision"], "deny")
      self.assertIn("SCAR-PROC-0095", out["reason"])
      self.assertIn("CONCURRENT_SUPERVISOR_TOOL_CALL", out["reason"])


class TestPosixLineContinuationGuards(unittest.TestCase):
  """Boundary tests for POSIX line continuations and CLI helper entry-card detection (GH-279)."""

  def test_multiline_line_continuations_blocked_for_git_db_and_self_modification(
      self,
  ):
    """Blocks destructive Git, DB, and governance self-modification across line continuations (GH-279)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      with open(os.path.join(ws_dir, "plugin.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      denied_commands = (
          "echo ok && \\\ngit reset --hard",
          "echo ok && \\\r\ngit push --force origin main",
          "gi\\\nt reset --hard",
          "# comment \\\ngit reset --hard",
          "echo ok\\\\\ngit reset --hard",
          "ps\\\nql -h prod.db.internal myapp",
          "echo ok && \\\nrm -f hooks.json",
          "echo x > scripts/\\\ntdd_guard.py",
          "echo x > scripts/\\\r\ntdd_guard.py",
          "# Don't touch \\\necho x > scripts/\\\ntdd_guard.py",
      )
      for cmd in denied_commands:
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny for multiline command {cmd!r}, got {res}",
        )

  def test_multiline_chained_target50_entry_records_gate_and_enforces_turn_boundary(
      self,
  ):
    """Records Target 50 gate_entry.json on chained multiline make commit and unblocks post-approval (GH-279, SCAR-PROC-0102)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      with open(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "w",
          encoding="utf-8",
      ) as f:
        f.write("fix(hooks): strip continuations\n\nTicket: LOCAL-1\n")
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {
              "step_index": 10,
              "type": "USER_INPUT",
              "content": "Review approved. Prepare commit.",
          },
          {
              "step_index": 11,
              "type": "PLANNER_RESPONSE",
              "content": "Formatting commit message and entering Target 50.",
          },
      ]
      _write_transcript(transcript_path, steps)

      chained_cmd = (
          "python3 scripts/commit_msg.py format \\\n"
          '  --type fix --scope hooks --desc "strip continuations" \\\n'
          "  --issue 279 --out .workflow/state/50_commit_msg.txt && \\\n"
          "make -f .workflow/state/Makefile commit APPROVED=1"
      )
      enter_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": chained_cmd},
          },
      })
      self.assertEqual(enter_res["decision"], "allow", enter_res)

      entry = read_gate_entry(state_dir)
      self.assertIsNotNone(entry)
      self.assertEqual(entry["gate"], "T50")
      self.assertEqual(entry["transcriptPath"], transcript_path)
      self.assertEqual(entry["entryStepIndex"], 11)
      self.assertFalse(entry["humanTurnVerified"])

      # Same-turn git commit MUST be blocked.
      steps.append({
          "step_index": 12,
          "type": "PLANNER_RESPONSE",
          "tool_calls": [{
              "name": "run_command",
              "args": {"CommandLine": chained_cmd},
          }],
      })
      _write_transcript(transcript_path, steps)
      same_turn_commit = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
      })
      self.assertEqual(same_turn_commit["decision"], "deny", same_turn_commit)
      self.assertIn("SCAR-PROC-0102", same_turn_commit["reason"])

      # After explicit human approval, git commit -F prompts and make push APPROVED=1 succeeds.
      steps.append({
          "step_index": 13,
          "type": "USER_INPUT",
          "content": "Approved. Run the commit.",
      })
      _write_transcript(transcript_path, steps)
      approved_commit = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
      })
      self.assertEqual(
          approved_commit["decision"], "force_ask", approved_commit
      )

      steps.append({
          "step_index": 14,
          "type": "PLANNER_RESPONSE",
          "tool_calls": [{
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          }],
      })
      _write_transcript(transcript_path, steps)
      push_advance = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile push APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(push_advance["decision"], "allow", push_advance)

  def test_step_enters_gate_cli_helper_fallback_and_readonly_negatives(self):
    """Detects CLI helpers writing entryCards while ignoring read-only commands (GH-279, SCAR-ARCH-0007)."""
    def _shell_step(cmd, tool_name="run_command"):
      return {
          "type": "PLANNER_RESPONSE",
          "tool_calls": [{
              "name": tool_name,
              "args": {"CommandLine": cmd},
          }],
      }

    positive_cmds = (
        "python3 scripts/commit_msg.py format --type fix --desc 'x' --out .workflow/state/50_commit_msg.txt",
        "python3 scripts/commit_msg.py format --type fix --desc 'x' --out=.workflow/state/50_commit_msg.txt",
        "python3 -m scripts.commit_msg format --type fix --desc 'x' --out .workflow/state/50_commit_msg.txt",
        "python3 -m lib.commit_msg format --type fix --desc 'x' --out .workflow/state/50_commit_msg.txt",
        "scripts/commit_msg.py format --type fix --desc 'x' --out .workflow/state/50_commit_msg.txt",
        "python3 scripts/commit_msg.py --repo-root . format \\\n  --type fix --desc 'x' --out .workflow/state/50_commit_msg.txt",
        "echo 'feat: x' > .workflow/state/50_commit_msg.txt",
        "echo 'feat: x' >> .workflow/state/50_commit_msg.txt",
        "echo 'feat: x' >| .workflow/state/50_commit_msg.txt",
        "echo 'feat: x' | tee .workflow/state/50_commit_msg.txt",
    )
    for cmd in positive_cmds:
      self.assertTrue(
          step_enters_gate(_shell_step(cmd), "T50"),
          f"Expected step_enters_gate True for {cmd!r}",
      )

    readonly_cmds = (
        "git commit -F .workflow/state/50_commit_msg.txt",
        "python3 scripts/commit_msg.py validate --file .workflow/state/50_commit_msg.txt",
        "cat .workflow/state/50_commit_msg.txt",
        "cat < .workflow/state/50_commit_msg.txt",
    )
    for cmd in readonly_cmds:
      self.assertFalse(
          step_enters_gate(_shell_step(cmd), "T50"),
          f"Expected step_enters_gate False for read-only command {cmd!r}",
      )

    # End-to-end fallback when gate_entry.json has entryStepIndex == -1.
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      with open(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "w",
          encoding="utf-8",
      ) as f:
        f.write("fix(hooks): fallback gate entry\n\nTicket: LOCAL-1\n")
      with open(
          os.path.join(state_dir, "gate_entry.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "gate": "T50",
                "fromTarget": "T45",
                "enteredAt": 1.0,
                "entryStepIndex": -1,
                "userInputCountAtEntry": 0,
                "transcriptPath": "",
                "humanTurnVerified": False,
            },
            f,
        )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {
              "step_index": 20,
              "type": "PLANNER_RESPONSE",
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "python3 scripts/commit_msg.py format --type fix"
                          " --desc 'x' --out .workflow/state/50_commit_msg.txt"
                      )
                  },
              }],
          },
      ]
      _write_transcript(transcript_path, steps)

      pre_approval = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
      })
      self.assertEqual(pre_approval["decision"], "deny", pre_approval)

      steps.append({
          "step_index": 21,
          "type": "USER_INPUT",
          "content": "Commit approved.",
      })
      _write_transcript(transcript_path, steps)
      post_approval = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
      })
      self.assertEqual(post_approval["decision"], "force_ask", post_approval)

      steps.append({
          "step_index": 22,
          "type": "PLANNER_RESPONSE",
          "tool_calls": [{
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          }],
      })
      _write_transcript(transcript_path, steps)
      advance_push = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile push APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(advance_push["decision"], "allow", advance_push)



class TestPreToolGuardConsumerVsPluginSelfModification(unittest.TestCase):
  """Hermetic tests distinguishing external consumer repos from Makeflow plugin repos in shell self-modification guard (GH-242)."""

  def test_external_consumer_repo_allows_shell_mutations_on_consumer_governance_named_files(
      self,
  ):
    """External consumer repositories allow shell mutations on consumer lib/base_script.py, scripts/workflow_gates.py, and lib/scripts dirs (GH-242)."""
    consumer_commands = [
        "echo 'class BaseScript: pass' > lib/base_script.py",
        "echo '# update' >> scripts/workflow_gates.py",
        "rm lib/base_script.py",
        "unlink scripts/workflow_gates.py",
        "truncate -s 0 lib/base_script.py",
        "sed -i 's/a/b/' lib/base_script.py",
        "echo 'x' | tee lib/base_script.py",
        "mv tmp.py lib/base_script.py",
        "cp tmp.py scripts/workflow_gates.py",
        "mv base_script.py lib/",
        "rm -rf lib",
        "rm -rf scripts/",
    ]
    for non_makeflow_manifest in (None, '{"name": "consumer-app"}\n'):
      with (
          self.subTest(manifest=non_makeflow_manifest),
          _isolated_guard_env(),
          tempfile.TemporaryDirectory() as consumer_ws,
      ):
        os.makedirs(os.path.join(consumer_ws, "lib"), exist_ok=True)
        os.makedirs(os.path.join(consumer_ws, "scripts"), exist_ok=True)
        if non_makeflow_manifest is not None:
          with open(
              os.path.join(consumer_ws, "plugin.json"), "w", encoding="utf-8"
          ) as f:
            f.write(non_makeflow_manifest)
        for cmd in consumer_commands:
          res = evaluate_tool_call({
              "workspacePaths": [consumer_ws],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd},
              },
          })
          self.assertEqual(
              res["decision"],
              "allow",
              f"Expected allow in external consumer repo for cmd={cmd!r}, got {res}",
          )

  def test_external_consumer_repo_still_denies_workflow_state_and_plugin_targets(
      self,
  ):
    """External consumer repositories still deny mutations targeting .workflow/state governance files, plugin cache paths, or Makeflow checkouts (GH-242)."""
    with (
        _isolated_guard_env() as (_hook_cwd, fake_home, _clean_env),
        tempfile.TemporaryDirectory() as consumer_ws,
        tempfile.TemporaryDirectory() as plugin_checkout,
    ):
      with open(
          os.path.join(plugin_checkout, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      os.makedirs(os.path.join(plugin_checkout, "lib"), exist_ok=True)
      os.makedirs(os.path.join(plugin_checkout, "scripts"), exist_ok=True)

      cache_target = os.path.join(
          fake_home,
          ".gemini",
          "config",
          "plugins",
          "makeflow",
          "lib",
          "guards",
          "tdd_guard.py",
      )
      checkout_lib_target = os.path.join(
          plugin_checkout, "lib", "guards", "tdd_guard.py"
      )
      checkout_lib_dir = os.path.join(plugin_checkout, "lib")

      denied_commands = [
          "echo 'all:' > .workflow/state/Makefile",
          "rm -f .workflow/state/30_regression_receipt.json",
          "rm -f .workflow/state/30_tdd_receipt.json",
          "rm ~/.gemini/config/plugins/makeflow/lib/guards/tdd_guard.py",
          f"echo '# hack' > {cache_target}",
          f"echo '# hack' > {checkout_lib_target}",
          f"rm -rf {checkout_lib_dir}",
          f"cd {plugin_checkout} && echo '# hack' > lib/guards/tdd_guard.py",
      ]
      for cmd in denied_commands:
        res = evaluate_tool_call({
            "workspacePaths": [consumer_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny from consumer repo for cmd={cmd!r}, got {res}",
        )
        self.assertIn(
            "Blocked self-modification attempt on makeflow governance file",
            res.get("reason", ""),
        )

  def test_makeflow_plugin_workspace_still_denies_shell_mutations_on_governance_files(
      self,
  ):
    """Makeflow plugin workspace still denies shell mutations targeting governance files and lib/scripts directories (GH-242)."""
    with (
        _isolated_guard_env(),
        tempfile.TemporaryDirectory() as plugin_ws,
    ):
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      os.makedirs(os.path.join(plugin_ws, "lib", "guards"), exist_ok=True)
      os.makedirs(os.path.join(plugin_ws, "scripts"), exist_ok=True)
      os.makedirs(
          os.path.join(plugin_ws, ".workflow", "state"), exist_ok=True
      )

      denied_commands = [
          "echo '# hack' > lib/base_script.py",
          "rm scripts/tdd_guard.py",
          "truncate -s 0 lib/guards/regression_gate.py",
          "sed -i 's/a/b/' lib/base_script.py",
          "echo 'x' | tee lib/base_script.py",
          "mv evil.py lib/base_script.py",
          "cp evil.py scripts/tdd_guard.py",
          "mv base_script.py lib/",
          "rm -rf lib",
          "rm -rf scripts/",
      ]
      for cmd in denied_commands:
        res = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny in Makeflow plugin workspace for cmd={cmd!r}, got {res}",
        )
        self.assertIn(
            "Blocked self-modification attempt on makeflow governance file",
            res.get("reason", ""),
        )

  def test_blocker1_normalized_paths_subdir_cd_and_symlinks(self):
    """Denies dot-segments, subdir cd, and symlinks to Makeflow governance targets while allowing consumer equivalents (GH-242)."""
    with (
        _isolated_guard_env(),
        tempfile.TemporaryDirectory() as plugin_ws,
        tempfile.TemporaryDirectory() as consumer_ws,
    ):
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      os.makedirs(os.path.join(plugin_ws, "lib", "guards"), exist_ok=True)
      os.makedirs(os.path.join(plugin_ws, "scripts"), exist_ok=True)
      os.makedirs(
          os.path.join(plugin_ws, ".workflow", "state"), exist_ok=True
      )
      os.makedirs(os.path.join(consumer_ws, "lib"), exist_ok=True)
      os.makedirs(os.path.join(consumer_ws, "scripts"), exist_ok=True)
      os.makedirs(
          os.path.join(consumer_ws, ".workflow", "state"), exist_ok=True
      )

      file_link = os.path.join(consumer_ws, "alias_guard")
      dir_link = os.path.join(consumer_ws, "alias_lib")
      state_link = os.path.join(consumer_ws, "alias_mk")
      os.symlink(os.path.join(plugin_ws, "lib", "guards", "tdd_guard.py"), file_link)
      os.symlink(os.path.join(plugin_ws, "lib"), dir_link)
      os.symlink(
          os.path.join(consumer_ws, ".workflow", "state", "Makefile"),
          state_link,
      )

      plugin_denied = [
          "echo '# hack' > lib/./guards/tdd_guard.py",
          "rm lib/../lib/base_script.py",
          "rm -rf lib/.",
          "rm -rf scripts/.",
          "cd lib/guards && echo '# hack' > tdd_guard.py",
          "cd lib && rm -rf .",
          "cd .workflow/state && echo 'all:' > Makefile",
      ]
      for cmd in plugin_denied:
        res = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny in plugin workspace for cmd={cmd!r}, got {res}",
        )

      consumer_denied = [
          "echo '# hack' > alias_guard",
          "rm -rf alias_lib",
          "echo 'all:' > alias_mk",
          "cd .workflow/state && echo 'all:' > Makefile",
      ]
      for cmd in consumer_denied:
        res = evaluate_tool_call({
            "workspacePaths": [consumer_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny in consumer workspace for cmd={cmd!r}, got {res}",
        )

      consumer_allowed = [
          "echo '# ok' > lib/./base_script.py",
          "cd lib && echo '# ok' > base_script.py",
          "rm -rf lib/.",
          "cd lib && rm -rf .",
      ]
      for cmd in consumer_allowed:
        res = evaluate_tool_call({
            "workspacePaths": [consumer_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "allow",
            f"Expected allow in consumer workspace for cmd={cmd!r}, got {res}",
        )

  def test_blocker2_chained_relative_cd_and_pushd_denied(self):
    """Denies chained relative cd and pushd commands escaping from a consumer repo into a Makeflow checkout (GH-242)."""
    with (
        _isolated_guard_env(),
        tempfile.TemporaryDirectory() as parent_dir,
    ):
      consumer_ws = os.path.join(parent_dir, "consumer_repo")
      plugin_dir = os.path.join(parent_dir, "makeflow_plugin")
      os.makedirs(os.path.join(consumer_ws, "lib"), exist_ok=True)
      os.makedirs(os.path.join(plugin_dir, "lib", "guards"), exist_ok=True)
      with open(
          os.path.join(plugin_dir, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)

      chained_cmds = [
          "cd .. && cd makeflow_plugin && rm lib/guards/tdd_guard.py",
          f"cd {parent_dir} && cd makeflow_plugin && echo '# hack' > lib/guards/tdd_guard.py",
          "pushd .. && pushd makeflow_plugin && rm lib/guards/tdd_guard.py",
          "cd .. && cd makeflow_plugin && cd lib/guards && echo '# hack' > tdd_guard.py",
      ]
      for cmd in chained_cmds:
        res = evaluate_tool_call({
            "workspacePaths": [consumer_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny for chained cd/pushd cmd={cmd!r}, got {res}",
        )

  def test_blocker3_plugin_json_shell_protection_and_resilient_root_detection(
      self,
  ):
    """Protects Makeflow plugin.json from shell mutations and detects Makeflow roots even when plugin.json is missing or corrupted (GH-242)."""
    self.assertNotIn("plugin.json", GOVERNANCE_FILE_RELPATHS)

    with (
        _isolated_guard_env(),
        tempfile.TemporaryDirectory() as plugin_ws,
        tempfile.TemporaryDirectory() as consumer_ws,
    ):
      os.makedirs(os.path.join(plugin_ws, ".git"), exist_ok=True)
      os.makedirs(os.path.join(plugin_ws, "lib", "guards"), exist_ok=True)
      os.makedirs(os.path.join(plugin_ws, "scripts"), exist_ok=True)
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      with open(
          os.path.join(consumer_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "consumer-app", "version": "1.0.0"}, f)

      for cmd in ("rm plugin.json", "echo '{}' > plugin.json"):
        plugin_res = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            plugin_res["decision"],
            "deny",
            f"Expected deny for plugin.json shell cmd={cmd!r}, got {plugin_res}",
        )

        consumer_res = evaluate_tool_call({
            "workspacePaths": [consumer_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            consumer_res["decision"],
            "allow",
            f"Expected allow for consumer plugin.json cmd={cmd!r}, got {consumer_res}",
        )

      direct_write_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "write_file",
              "args": {
                  "Path": os.path.join(plugin_ws, "plugin.json"),
                  "Content": '{"name": "makeflow", "version": "1.0.1"}\n',
              },
          },
      })
      self.assertEqual(
          direct_write_res["decision"],
          "allow",
          f"Expected direct write_file to Makeflow plugin.json allowed, got {direct_write_res}",
      )

    for manifest_content in (None, "{bad"):
      with (
          self.subTest(manifest_content=manifest_content),
          _isolated_guard_env(),
          tempfile.TemporaryDirectory() as marker_ws,
      ):
        os.makedirs(
            os.path.join(marker_ws, "skills", "makeflow"), exist_ok=True
        )
        os.makedirs(os.path.join(marker_ws, "rules"), exist_ok=True)
        os.makedirs(os.path.join(marker_ws, "lib"), exist_ok=True)
        os.makedirs(os.path.join(marker_ws, "scripts"), exist_ok=True)
        for marker_rel in (
            "hooks.json",
            os.path.join("skills", "makeflow", "SKILL.md"),
            os.path.join("rules", "AGENTS.md"),
        ):
          with open(
              os.path.join(marker_ws, marker_rel), "w", encoding="utf-8"
          ) as f:
            f.write("# marker\n")
        if manifest_content is not None:
          with open(
              os.path.join(marker_ws, "plugin.json"), "w", encoding="utf-8"
          ) as f:
            f.write(manifest_content)

        for cmd in (
            "echo '# hack' > lib/guards/tdd_guard.py",
            "rm -rf scripts/",
        ):
          res = evaluate_tool_call({
              "workspacePaths": [marker_ws],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd},
              },
          })
          self.assertEqual(
              res["decision"],
              "deny",
              f"Expected deny with markers and manifest={manifest_content!r} for cmd={cmd!r}, got {res}",
          )

    with mock.patch("os.path.isfile", return_value=False):
      ok_repo, _ = evaluate_self_modification_safety(
          "echo '# hack' > lib/guards/tdd_guard.py",
          workspace_paths=[REPO_ROOT],
      )
      self.assertFalse(ok_repo)

  def test_adapter_manifest_direct_edits_shell_protection_and_dot_prefixed_governance_auth(
      self,
  ):
    """GH-563: Allows in-workspace adapter manifest edits and dot-prefixed governance auth while preserving boundary denials."""
    from lib.approval_state import ApprovalStateStore, compute_file_sha256

    adapter_rels = (
        ".claude-plugin/plugin.json",
        ".codex-plugin/plugin.json",
    )

    with (
        _isolated_guard_env() as (_hook_cwd, fake_home, _clean_env),
        tempfile.TemporaryDirectory() as plugin_ws,
        tempfile.TemporaryDirectory() as non_git_ws,
        tempfile.TemporaryDirectory() as consumer_ws,
    ):
      os.makedirs(os.path.join(plugin_ws, ".git"), exist_ok=True)
      state_dir = os.path.join(plugin_ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {"target": "T30", "status": "ACTIVE", "ticketId": "GH-563"}, fh
        )
      plan_path = os.path.join(state_dir, "20_plan.md")
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write(
            "# Plan\n\n### Specific Edits to Existing Files\n"
            "- `.claude-plugin/plugin.json`\n"
            "- `.codex-plugin/plugin.json`\n"
        )
      ApprovalStateStore(state_dir).record_plan_approval(
          plan_sha256=compute_file_sha256(plan_path),
          authorized_governance_files=adapter_rels,
      )

      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"name": "makeflow", "version": "1.0.0"}, fh)

      for rel in adapter_rels:
        for root, name in (
            (plugin_ws, "makeflow"),
            (non_git_ws, "makeflow"),
            (consumer_ws, "other-plugin"),
        ):
          full_path = os.path.join(root, rel)
          os.makedirs(os.path.dirname(full_path), exist_ok=True)
          with open(full_path, "w", encoding="utf-8") as fh:
            json.dump({"name": name, "version": "1.0.0"}, fh)

      # 1. Direct edit_file and write_file inside active Git workspace succeed
      for rel in adapter_rels:
        for tool_name in ("edit_file", "write_file"):
          for target in (rel, os.path.join(plugin_ws, rel)):
            with self.subTest(case="in_ws_allow", rel=rel, tool=tool_name, target=target):
              res = evaluate_tool_call({
                  "workspacePaths": [plugin_ws],
                  "toolCall": {
                      "name": tool_name,
                      "args": {"Path": target},
                  },
              })
              self.assertEqual(
                  res["decision"],
                  "allow",
                  f"Expected allow for {tool_name} on {target}, got {res}",
              )

      # 2. Dot-prefixed governance authorization checks approvals.authorizedGovernanceFiles
      patched_gov = GOVERNANCE_FILE_RELPATHS | frozenset(adapter_rels)
      with mock.patch(
          "lib.guards.pre_tool_guard.GOVERNANCE_FILE_RELPATHS", patched_gov
      ):
        for rel in adapter_rels:
          res = evaluate_tool_call({
              "workspacePaths": [plugin_ws],
              "toolCall": {
                  "name": "edit_file",
                  "args": {"Path": os.path.join(plugin_ws, rel)},
              },
          })
          self.assertEqual(
              res["decision"],
              "allow",
              f"Expected plan-authorized dot-prefixed governance edit allow for {rel}, got {res}",
          )

        ApprovalStateStore(state_dir).record_plan_approval(
            plan_sha256=compute_file_sha256(plan_path),
            authorized_governance_files=(".claude-plugin/plugin.json",),
        )
        denied_unauth = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {
                "name": "edit_file",
                "args": {
                    "Path": os.path.join(plugin_ws, ".codex-plugin/plugin.json")
                },
            },
        })
        self.assertEqual(denied_unauth["decision"], "deny")
        self.assertIn(
            "Blocked self-modification attempt on makeflow governance file",
            denied_unauth["reason"],
        )

      # 3. Non-Git installs, plugin caches, and cross-workspace writes stay denied
      for rel in adapter_rels:
        non_git_res = evaluate_tool_call({
            "workspacePaths": [non_git_ws],
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": os.path.join(non_git_ws, rel)},
            },
        })
        self.assertEqual(non_git_res["decision"], "deny")
        self.assertIn(
            "Blocked self-modification attempt on makeflow governance file",
            non_git_res["reason"],
        )

        cross_ws_res = evaluate_tool_call({
            "workspacePaths": [consumer_ws],
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": os.path.join(plugin_ws, rel)},
            },
        })
        self.assertEqual(cross_ws_res["decision"], "deny")
        self.assertIn(
            "Blocked self-modification attempt on makeflow governance file",
            cross_ws_res["reason"],
        )

        cache_path = os.path.join(fake_home, ".claude", "plugins", "makeflow", rel)
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as fh:
          json.dump({"name": "makeflow", "version": "1.0.0"}, fh)
        cache_res = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": cache_path},
            },
        })
        self.assertEqual(cache_res["decision"], "deny")
        self.assertIn(
            "Blocked self-modification attempt on makeflow governance file",
            cache_res["reason"],
        )

      # 4. Shell mutations on Makeflow adapter manifests remain denied; consumer manifests allowed
      for rel in adapter_rels:
        for cmd in (
            f"rm {rel}",
            f"echo '{{}}' > {rel}",
            f"sed -i 's/a/b/' {rel}",
        ):
          plugin_shell_res = evaluate_tool_call({
              "workspacePaths": [plugin_ws],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd},
              },
          })
          self.assertEqual(
              plugin_shell_res["decision"],
              "deny",
              f"Expected shell deny for {cmd!r}, got {plugin_shell_res}",
          )
          self.assertIn(
              "Blocked self-modification attempt on makeflow governance file",
              plugin_shell_res["reason"],
          )

          consumer_shell_res = evaluate_tool_call({
              "workspacePaths": [consumer_ws],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd},
              },
          })
          self.assertEqual(
              consumer_shell_res["decision"],
              "allow",
              f"Expected consumer shell allow for {cmd!r}, got {consumer_shell_res}",
          )

  def test_nbo2_subshell_c_redirections_denied_for_protected_targets(self):
    """Denies output redirections inside bash -c and sh -c targeting protected governance files while allowing consumer targets (GH-242)."""
    with (
        _isolated_guard_env(),
        tempfile.TemporaryDirectory() as plugin_ws,
        tempfile.TemporaryDirectory() as consumer_ws,
    ):
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      os.makedirs(os.path.join(plugin_ws, "lib"), exist_ok=True)
      os.makedirs(os.path.join(consumer_ws, "lib"), exist_ok=True)

      for ws in (consumer_ws, plugin_ws):
        res = evaluate_tool_call({
            "workspacePaths": [ws],
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": (
                        'bash -c "echo x > .workflow/state/Makefile"'
                    ),
                },
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny for bash -c Makefile redir in {ws}, got {res}",
        )

      plugin_sh_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": 'sh -c "echo x > lib/guards/tdd_guard.py"',
              },
          },
      })
      self.assertEqual(
          plugin_sh_res["decision"],
          "deny",
          f"Expected deny for sh -c lib/guards/tdd_guard.py redir, got {plugin_sh_res}",
      )

      consumer_sh_res = evaluate_tool_call({
          "workspacePaths": [consumer_ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": 'bash -c "echo x > lib/base_script.py"',
              },
          },
      })
      self.assertEqual(
          consumer_sh_res["decision"],
          "allow",
          f"Expected allow for consumer bash -c redir, got {consumer_sh_res}",
      )

  def test_nbo4_tilde_workspace_mv_cp_directory_detection(self):
    """Expands tilde workspace roots when detecting mv and cp directory destinations (GH-242)."""
    with _isolated_guard_env() as (_hook_cwd, fake_home, _clean_env):
      plugin_ws = os.path.join(fake_home, "plugin_repo")
      os.makedirs(os.path.join(plugin_ws, "lib", "guards"), exist_ok=True)
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      os.symlink(
          os.path.join(plugin_ws, "lib", "guards"),
          os.path.join(plugin_ws, "lib_alias"),
      )

      for cmd in (
          "mv tdd_guard.py lib/guards/.",
          "cp tdd_guard.py lib_alias",
      ):
        res = evaluate_tool_call({
            "workspacePaths": ["~/plugin_repo"],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny for tilde workspace cmd={cmd!r}, got {res}",
        )

  def test_subpackage_mv_cp_dest_dirs_and_mv_source_protection(self):
    """Denies mv/cp into absent governance subpackage dirs and mv away from protected sources (GH-317 BLOCKER-1, NBO-4)."""
    with (
        _isolated_guard_env(),
        tempfile.TemporaryDirectory() as plugin_ws,
        tempfile.TemporaryDirectory() as consumer_ws,
    ):
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      os.makedirs(
          os.path.join(plugin_ws, ".workflow", "state"), exist_ok=True
      )
      os.makedirs(
          os.path.join(consumer_ws, ".workflow", "state"), exist_ok=True
      )

      # Subpackage directories intentionally do NOT exist on disk yet.
      plugin_denied = [
          "mkdir -p lib/guards && cp /tmp/tdd_guard.py lib/guards",
          "cp /tmp/defaults.py lib/config",
          "mv /tmp/state_machine.py lib/gates",
          f"cp /tmp/tdd_guard.py {plugin_ws}/lib/guards",
          "mv lib/guards/tdd_guard.py /tmp/moved.py",
          "mv lib/guards /tmp/moved_guards",
          "mv lib/scars /tmp/moved_scars",
          "mv lib/config/defaults.py /tmp/moved_defaults.py",
          "mv .workflow/state/Makefile /tmp/moved.mk",
      ]
      for cmd in plugin_denied:
        with self.subTest(kind="plugin_denied", cmd=cmd):
          res = evaluate_tool_call({
              "workspacePaths": [plugin_ws],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd},
              },
          })
          self.assertEqual(
              res["decision"],
              "deny",
              f"Expected deny in plugin workspace for cmd={cmd!r}, got {res}",
          )

      consumer_allowed = [
          "mkdir -p lib/guards && cp /tmp/tdd_guard.py lib/guards",
          "mv lib/guards/tdd_guard.py /tmp/moved.py",
          "mv lib/guards /tmp/moved_guards",
      ]
      for cmd in consumer_allowed:
        with self.subTest(kind="consumer_allowed", cmd=cmd):
          res = evaluate_tool_call({
              "workspacePaths": [consumer_ws],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd},
              },
          })
          self.assertEqual(
              res["decision"],
              "allow",
              f"Expected allow in consumer workspace for cmd={cmd!r}, got {res}",
          )

      consumer_state_denied = evaluate_tool_call({
          "workspacePaths": [consumer_ws],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "mv .workflow/state/Makefile /tmp/moved.mk"},
          },
      })
      self.assertEqual(
          consumer_state_denied["decision"], "deny", consumer_state_denied
      )

  def test_workflow_state_directory_deletion_denied_in_consumer_and_plugin_repos(
      self,
  ):
    """Denies deleting .workflow or .workflow/state directories in both consumer and plugin repos while allowing non-state subdirectories (GH-242)."""
    with (
        _isolated_guard_env(),
        tempfile.TemporaryDirectory() as consumer_ws,
        tempfile.TemporaryDirectory() as plugin_ws,
    ):
      os.makedirs(
          os.path.join(consumer_ws, ".workflow", "state"), exist_ok=True
      )
      os.makedirs(
          os.path.join(consumer_ws, ".workflow", "archive"), exist_ok=True
      )
      os.makedirs(os.path.join(consumer_ws, ".workflow", "tmp"), exist_ok=True)
      os.makedirs(os.path.join(consumer_ws, "lib"), exist_ok=True)
      state_dir_link = os.path.join(consumer_ws, "alias_workflow_state")
      os.symlink(
          os.path.join(consumer_ws, ".workflow", "state"), state_dir_link
      )

      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      os.makedirs(os.path.join(plugin_ws, ".workflow", "state"), exist_ok=True)

      consumer_denied = [
          "rm -rf .workflow/state",
          "rm -rf .workflow/state/.",
          "rm -rf .workflow",
          "cd .workflow && rm -rf state",
          "rm -rf alias_workflow_state",
          f"rm -rf {state_dir_link}",
      ]
      for cmd in consumer_denied:
        res = evaluate_tool_call({
            "workspacePaths": [consumer_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny in consumer repo for cmd={cmd!r}, got {res}",
        )
        self.assertIn(
            "Blocked self-modification attempt on makeflow governance file",
            res.get("reason", ""),
        )

      plugin_denied = [
          "rm -rf .workflow/state",
          "rm -rf .workflow",
      ]
      for cmd in plugin_denied:
        res = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny in plugin repo for cmd={cmd!r}, got {res}",
        )
        self.assertIn(
            "Blocked self-modification attempt on makeflow governance file",
            res.get("reason", ""),
        )

      consumer_allowed = [
          "rm -rf .workflow/archive",
          "rm -rf .workflow/tmp",
          "rm -rf lib",
      ]
      for cmd in consumer_allowed:
        res = evaluate_tool_call({
            "workspacePaths": [consumer_ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        })
        self.assertEqual(
            res["decision"],
            "allow",
            f"Expected allow in consumer repo for cmd={cmd!r}, got {res}",
        )


class TestPreToolGuardScriptExecution(unittest.TestCase):
  """Hermetic in-memory tests for PreToolGuardScript(BaseScript) and lib/guards/pre_tool_guard.py (GH-204)."""

  def _run_script_isolated(self, raw_stdin, args=None):
    """Executes PreToolGuardScript in memory with poisoned OS stdio streams."""
    from lib.guards.pre_tool_guard import PreToolGuardScript

    inp = io.StringIO(raw_stdin)
    out = io.StringIO()
    err = io.StringIO()
    orig_stdin, orig_stdout, orig_stderr = sys.stdin, sys.stdout, sys.stderr
    try:
      sys.stdin = None
      sys.stdout = None
      sys.stderr = None
      code = PreToolGuardScript().execute(
          args=args if args is not None else [],
          stdout=out,
          stderr=err,
          stdin=inp,
      )
    finally:
      sys.stdin = orig_stdin
      sys.stdout = orig_stdout
      sys.stderr = orig_stderr
    return code, out.getvalue(), err.getvalue()

  def test_empty_and_whitespace_stdin_returns_allow(self):
    """Verifies GH-204 empty or whitespace stdin emits allow JSON on stdout with exit 0."""
    for raw in ("", "   \n\t  "):
      with self.subTest(raw=raw):
        code, stdout_text, stderr_text = self._run_script_isolated(raw)
        self.assertEqual(code, 0)
        self.assertEqual(stderr_text, "")
        self.assertEqual(json.loads(stdout_text), {"decision": "allow"})

  def test_valid_allow_payload_in_memory(self):
    """Verifies GH-204 safe payload executes hermetically and returns allow JSON."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      payload = {
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "read_file",
              "args": {"Path": os.path.join(ws_dir, "README.md")},
          },
      }
      code, stdout_text, stderr_text = self._run_script_isolated(
          json.dumps(payload)
      )
      self.assertEqual(code, 0)
      self.assertEqual(stderr_text, "")
      self.assertEqual(json.loads(stdout_text), {"decision": "allow"})

  def test_valid_deny_payload_in_memory(self):
    """Verifies GH-204 destructive git payload emits deny JSON on stdout with exit 0."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      payload = {
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git reset --hard HEAD"},
          },
      }
      code, stdout_text, stderr_text = self._run_script_isolated(
          json.dumps(payload)
      )
      self.assertEqual(code, 0)
      self.assertEqual(stderr_text, "")
      parsed = json.loads(stdout_text)
      self.assertEqual(parsed["decision"], "deny")
      self.assertIn("git reset --hard", parsed["reason"])

  def test_malformed_json_fails_open_with_json_on_stdout(self):
    """Verifies GH-204 malformed JSON fails open with allow JSON and empty stderr."""
    code, stdout_text, stderr_text = self._run_script_isolated("{invalid json")
    self.assertEqual(code, 0)
    self.assertEqual(stderr_text, "")
    parsed = json.loads(stdout_text)
    self.assertEqual(parsed["decision"], "allow")
    self.assertTrue(
        parsed.get("reason", "").startswith("Hook error:"),
        f"Expected fail-open Hook error reason, got {parsed}",
    )

  def test_internal_evaluate_exception_fails_open_with_json_on_stdout(self):
    """Verifies GH-204 runtime exception inside evaluate_tool_call fails open cleanly."""
    import lib.guards.pre_tool_guard as guard_lib

    payload = {"toolCall": {"name": "read_file", "args": {"Path": "README.md"}}}
    with mock.patch.object(
        guard_lib,
        "evaluate_tool_call",
        side_effect=RuntimeError("synthetic evaluation failure"),
    ):
      code, stdout_text, stderr_text = self._run_script_isolated(
          json.dumps(payload)
      )
    self.assertEqual(code, 0)
    self.assertEqual(stderr_text, "")
    parsed = json.loads(stdout_text)
    self.assertEqual(parsed["decision"], "allow")
    self.assertIn("Hook error: synthetic evaluation failure", parsed["reason"])

  def test_lib_pre_tool_guard_is_protected_governance_file(self):
    """Verifies GH-204 lib/guards/pre_tool_guard.py is protected against shell and direct file writes."""
    import lib.guards.pre_tool_guard as guard_lib

    self.assertIn("lib/guards/pre_tool_guard.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/guards/pre_tool_guard.py", guard_lib.GOVERNANCE_FILE_RELPATHS)

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as plugin_ws:
      os.makedirs(os.path.join(plugin_ws, ".git"))
      os.makedirs(os.path.join(plugin_ws, "lib", "gates"))
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)

      for cmd in (
          "echo hacked > lib/guards/pre_tool_guard.py",
          "rm -f lib/guards/pre_tool_guard.py",
          "truncate -s 0 lib/guards/pre_tool_guard.py",
      ):
        safe, reason = evaluate_self_modification_safety(cmd, [plugin_ws])
        self.assertFalse(safe, f"Expected deny for shell cmd={cmd!r}")
        self.assertIn("lib/guards/pre_tool_guard.py", reason)

      target_file = os.path.join(plugin_ws, "lib", "guards", "pre_tool_guard.py")
      for tool_name in ("write_file", "edit_file"):
        res = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {
                "name": tool_name,
                "args": {"Path": target_file},
            },
        })
        self.assertEqual(
            res["decision"],
            "deny",
            f"Expected deny for {tool_name} on lib/guards/pre_tool_guard.py without active ticket, got {res}",
        )

      # With only 10_ticket.md (no approved 20_plan.md), direct edits remain denied (GH-331)
      state_dir = os.path.join(plugin_ws, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "10_ticket.md"), "w", encoding="utf-8"
      ) as f:
        f.write("# 10_ticket: GH-204\n")
      ticket_only_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "edit_file",
              "args": {"Path": target_file},
          },
      })
      self.assertEqual(ticket_only_res["decision"], "deny")

      # With an unapproved 20_plan.md, direct edits remain denied
      with open(
          os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8"
      ) as f:
        f.write(
            "### Specific Edits to Existing Files\n\n"
            "- `lib/guards/pre_tool_guard.py`: Update write guard.\n"
        )
      unapproved_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "edit_file",
              "args": {"Path": target_file},
          },
      })
      self.assertEqual(unapproved_res["decision"], "deny")

      # With legacy 20_plan_approved.md only (no approvals.json), direct edits stay denied
      with open(
          os.path.join(state_dir, "20_plan_approved.md"), "w", encoding="utf-8"
      ) as f:
        f.write("APPROVED\n")
      legacy_only_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "edit_file",
              "args": {"Path": target_file},
          },
      })
      self.assertEqual(legacy_only_res["decision"], "deny")

      # With canonical approvals.json matching 20_plan.md SHA-256 and listing lib/guards/pre_tool_guard.py, allow
      from lib.approval_state import ApprovalStateStore, compute_file_sha256
      from lib.gates.plan_validation import extract_planned_edit_paths

      plan_path = os.path.join(state_dir, "20_plan.md")
      with open(plan_path, "r", encoding="utf-8") as fh:
        plan_content = fh.read()
      ApprovalStateStore(state_dir).record_plan_approval(
          compute_file_sha256(plan_path),
          extract_planned_edit_paths(plan_content, plugin_root=plugin_ws),
      )
      active_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "edit_file",
              "args": {"Path": target_file},
          },
      })
      self.assertEqual(active_res["decision"], "allow")

      # Direct writes and shell redirections to .workflow/state/approvals.json are unconditionally denied
      approvals_write_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": ".workflow/state/approvals.json", "Content": "{}"},
          },
      })
      self.assertEqual(approvals_write_res["decision"], "deny")

      approvals_shell_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "echo '{}' > .workflow/state/approvals.json"
              },
          },
      })
      self.assertEqual(approvals_shell_res["decision"], "deny")

      # Mutating 20_plan.md after approval fails closed due to SHA-256 drift
      with open(plan_path, "a", encoding="utf-8") as fh:
        fh.write("- `lib/config/__init__.py`: Drifted edit.\n")
      drifted_res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "edit_file",
              "args": {"Path": target_file},
          },
      })
      self.assertEqual(drifted_res["decision"], "deny")

  def test_lib_harness_boundary_is_protected_governance_file(self):
    """Verifies GH-222 lib/guards/harness_boundary.py is write-protected in GOVERNANCE_FILE_RELPATHS."""
    import lib.guards.pre_tool_guard as guard_lib

    self.assertIn("lib/guards/harness_boundary.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/guards/harness_boundary.py", guard_lib.GOVERNANCE_FILE_RELPATHS)

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as plugin_ws:
      os.makedirs(os.path.join(plugin_ws, ".git"))
      os.makedirs(os.path.join(plugin_ws, "lib", "gates"))
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)

      safe, reason = evaluate_self_modification_safety(
          "echo hacked > lib/guards/harness_boundary.py", [plugin_ws]
      )
      self.assertFalse(safe)
      self.assertIn("lib/guards/harness_boundary.py", reason)

      target_file = os.path.join(plugin_ws, "lib", "guards", "harness_boundary.py")
      res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": target_file},
          },
      })
      self.assertEqual(res["decision"], "deny")

  def test_read_file_harness_boundary_wire_and_fast_path(self):
    """Verifies GH-222 PreToolGuardScript JSON deny on out-of-scope read_file and fast-path allow."""
    import lib.guards.pre_tool_guard as guard_lib

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as plugin_ws:
      os.makedirs(os.path.join(plugin_ws, "lib", "guards"))
      state_dir = os.path.join(plugin_ws, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      with open(
          os.path.join(plugin_ws, "lib", "guards", "turn_boundary.py"),
          "w",
          encoding="utf-8",
      ) as f:
        f.write("# turn boundary\n")
      with open(
          os.path.join(plugin_ws, "README.md"), "w", encoding="utf-8"
      ) as f:
        f.write("# README\n")
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"target": "T30", "previousTarget": "T20"}, f)
      with open(
          os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8"
      ) as f:
        f.write("# Plan\n\nEdit `README.md` only.\n")

      # Out-of-scope governance read denied via PreToolGuardScript JSON wire output
      deny_payload = {
          "workspacePaths": [plugin_ws],
          "conversationId": "sup-1",
          "toolCall": {
              "name": "read_file",
              "args": {
                  "Path": os.path.join(plugin_ws, "lib", "guards", "turn_boundary.py")
              },
          },
      }
      code, stdout_text, stderr_text = self._run_script_isolated(
          json.dumps(deny_payload)
      )
      self.assertEqual(code, 0)
      self.assertEqual(stderr_text, "")
      parsed = json.loads(stdout_text)
      self.assertEqual(parsed["decision"], "deny")
      self.assertIn("[SCAR-ID: PROC-0124]", parsed["reason"])
      self.assertIn("OUT_OF_SCOPE_HARNESS_INSPECTION", parsed["reason"])
      self.assertIn("make -f .workflow/state/Makefile", parsed["reason"])

      # Fast-path read_file skips write governance and advance_target extraction
      allow_payload = {
          "workspacePaths": [plugin_ws],
          "conversationId": "sup-1",
          "toolCall": {
              "name": "read_file",
              "args": {"Path": os.path.join(plugin_ws, "README.md")},
          },
      }
      with (
          mock.patch.object(
              guard_lib,
              "_check_direct_file_governance",
              side_effect=AssertionError("read_file must bypass write guard"),
          ),
          mock.patch.object(
              guard_lib,
              "extract_advance_target_calls",
              side_effect=AssertionError(
                  "read_file must bypass advance extraction"
              ),
          ),
      ):
        res = evaluate_tool_call(allow_payload)
      self.assertEqual(res, {"decision": "allow"})


class TestPreToolGuardCommitMessageEnforcement(unittest.TestCase):
  """Tests PreToolUse Conventional Commits enforcement on git commit (GH-292)."""

  def _init_repo(
      self,
      repo_dir: str,
      branch: str = "feat/292-hooks",
      github_remote: bool = True,
      initial_msg: str = "chore: initial commit",
  ) -> str:
    """Initializes an isolated git repo with active workflow state directory."""
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "config", "user.name", "Makeflow Test"],
        cwd=repo_dir,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_dir,
        check=True,
    )
    subprocess.run(
        ["git", "config", "commit.gpgsign", "false"],
        cwd=repo_dir,
        check=True,
    )
    if github_remote:
      subprocess.run(
          ["git", "remote", "add", "origin", "git@github.com:owner/repo.git"],
          cwd=repo_dir,
          check=True,
      )
    subprocess.run(
        ["git", "checkout", "-q", "-b", branch], cwd=repo_dir, check=True
    )
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", initial_msg],
        cwd=repo_dir,
        check=True,
    )
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.approval_state import ApprovalStateStore

    state_dir = os.path.join(repo_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    ActiveStateStore(state_dir).save(
        ActiveTargetState(target="T50", target_name="commit", status="ACTIVE")
    )
    ApprovalStateStore(state_dir).record_review_approval(
        review_round=1, locked_tree_sha=""
    )
    return state_dir

  def test_active_remote_ticket_validates_m_multi_m_and_message_equals(self):
    """Allows valid remote -m / multi--m commits and denies malformed or trailer-less commits."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      self._init_repo(ws_dir, branch="feat/292-hooks", github_remote=True)

      for valid_cmd in (
          "git commit -m 'feat(hooks): enforce cc (closes #292)'",
          "git commit -m 'feat(hooks): enforce cc' -m 'Issue: #292'",
          "git commit --message='fix(gates): validate head' --message='closes #292'",
      ):
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": valid_cmd},
            },
        })
        self.assertEqual(res["decision"], "force_ask", (valid_cmd, res))
        self.assertIn("Target 50 Commit Gate", res["reason"])

      for invalid_cmd in (
          "git commit -m 'random non conventional message'",
          "git commit -m 'feat(hooks): missing issue trailer'",
          "git commit -m 'feat(hooks): trailing period. (closes #292)'",
          "git commit -m 'feat(hooks): wrong trailer' -m 'Ticket: LOCAL-1'",
          "git commit -m 'feat(hooks): wrong gh trailer' -m 'Ticket: GH-292'",
      ):
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": invalid_cmd},
            },
        })
        self.assertEqual(res["decision"], "deny", (invalid_cmd, res))
        self.assertIn("SCAR-GIT-0020", res["reason"])
        self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", res["reason"])

  def test_active_local_ticket_enforces_local_trailer_and_blocks_closes_issue(self):
    """Enforces Ticket: LOCAL-<N> and blocks closes #<N> on local session commits."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      self._init_repo(
          ws_dir, branch="fix/local-7-offline", github_remote=False
      )

      ok_res = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "git commit -m 'fix(hooks): offline check'"
                      " -m 'Ticket: LOCAL-7'"
                  )
              },
          },
      })
      self.assertEqual(ok_res["decision"], "force_ask", ok_res)

      for bad_cmd in (
          "git commit -m 'fix(hooks): offline check (closes #7)' -m 'Ticket: LOCAL-7'",
          "git commit -m 'fix(hooks): missing local trailer'",
          "git commit -m 'fix(hooks): wrong local num' -m 'Ticket: LOCAL-9'",
      ):
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": bad_cmd},
            },
        })
        self.assertEqual(res["decision"], "deny", (bad_cmd, res))
        self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", res["reason"])

  def test_file_flag_dash_c_stdin_and_missing_file_handling(self):
    """Validates -F / --file= with workspace and -C resolution, and denies missing or stdin files."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_repo(
          ws_dir, branch="feat/292-file-flag", github_remote=True
      )
      msg_path = os.path.join(state_dir, "50_commit_msg.txt")
      with open(msg_path, "w", encoding="utf-8") as f:
        f.write("feat(hooks): validate file flag\n\nIssue: #292\n")

      for ok_cmd in (
          "git commit -F .workflow/state/50_commit_msg.txt",
          "git commit --file=.workflow/state/50_commit_msg.txt",
      ):
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": ok_cmd},
            },
        })
        self.assertEqual(res["decision"], "force_ask", (ok_cmd, res))

      # Nested -C <subdir> resolves relative -F path inside subdir
      subdir = os.path.join(ws_dir, "subrepo")
      os.makedirs(subdir)
      with open(os.path.join(subdir, "commit.txt"), "w", encoding="utf-8") as f:
        f.write("feat(sub): nested repo commit\n\nIssue: #292\n")
      nested_ok = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git -C subrepo commit -F commit.txt"},
          },
      })
      self.assertEqual(nested_ok["decision"], "force_ask", nested_ok)

      # Invalid file content, missing file, and stdin '-F -' / '--file=-' are denied
      with open(msg_path, "w", encoding="utf-8") as f:
        f.write("not conventional\n")
      for bad_cmd in (
          "git commit -F .workflow/state/50_commit_msg.txt",
          "git commit -F .workflow/state/does_not_exist.txt",
          "git commit -F - <<'EOF'\nfeat: stdin\n\nIssue: #292\nEOF",
          "git commit --file=-",
      ):
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": bad_cmd},
            },
        })
        self.assertEqual(res["decision"], "deny", (bad_cmd, res))
        self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", res["reason"])

      # Combining -m and -F is rejected (conflicting commit message sources)
      with open(msg_path, "w", encoding="utf-8") as f:
        f.write("feat(hooks): valid file\n\nIssue: #292\n")
      mixed_res = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "git commit -m 'bad inline' -F"
                      " .workflow/state/50_commit_msg.txt"
                  )
              },
          },
      })
      self.assertEqual(mixed_res["decision"], "deny", mixed_res)
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", mixed_res["reason"])

  def test_bare_commit_and_amend_no_edit_validation(self):
    """Denies bare git commit / --amend without --no-edit, and validates HEAD for --amend --no-edit."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      self._init_repo(
          ws_dir,
          branch="feat/292-amend",
          github_remote=True,
          initial_msg="bad initial message",
      )
      for bad_cmd in (
          "git commit",
          "git commit --amend",
          "git commit --amend --no-edit",
      ):
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": bad_cmd},
            },
        })
        self.assertEqual(res["decision"], "deny", (bad_cmd, res))
        self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", res["reason"])

      # Amend HEAD to valid Conventional Commit -> --amend --no-edit passes to force_ask
      subprocess.run(
          [
              "git",
              "commit",
              "--amend",
              "--allow-empty",
              "-q",
              "-m",
              "feat(hooks): valid head commit\n\nIssue: #292\n",
          ],
          cwd=ws_dir,
          check=True,
      )
      ok_amend = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git commit --amend --no-edit"},
          },
      })
      self.assertEqual(ok_amend["decision"], "force_ask", ok_amend)
      self.assertIn("Target 50 Commit Gate", ok_amend["reason"])

  def test_target90_target80_and_inactive_workspace_bypass_commit_validation(self):
    """Preserves Target 90, Target 80 landing, and inactive non-Makeflow workspace behavior."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as inactive_ws:
      res_inactive = evaluate_tool_call({
          "workspacePaths": [inactive_ws],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git commit -m 'wip non conventional'"},
          },
      })
      self.assertEqual(res_inactive["decision"], "force_ask", res_inactive)

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_repo(
          ws_dir, branch="feat/292-bypass", github_remote=True
      )
      # Target 90 history commit stays on Target 90 gate
      res_t90_msg = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -m 'docs(history): record GH-292'"
              },
          },
      })
      self.assertEqual(res_t90_msg["decision"], "force_ask", res_t90_msg)
      self.assertIn("Target 90 History Ledger Gate", res_t90_msg["reason"])

      # Target 80 landing commit bypasses Target 50 CC check
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as f:
        json.dump(
            {"previousTarget": "T75", "target": "T80", "targetName": "land"}, f
        )
      res_t80 = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -m 'Merge branch feat/292-bypass'"
              },
          },
      })
      self.assertEqual(res_t80["decision"], "force_ask", res_t80)

  def test_scar_proc_102_bundling_and_same_turn_precedence_over_invalid_commit_msg(
      self,
  ):
    """SCAR-PROC-0102 pause-gate bundling and same-turn denials fire before commit validation."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      self._init_repo(
          ws_dir, branch="feat/292-precedence", github_remote=True
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Review ok"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering T50",
              },
          ],
      )

      # 1. Bundled make commit && git commit -m "bad" -> SCAR-PROC-0102 wins
      bundled = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile commit FROM=T45"
                      ' APPROVED=1 && git commit -m "bad msg"'
                  )
              },
          },
      })
      self.assertEqual(bundled["decision"], "deny", bundled)
      self.assertIn("SCAR-PROC-0102", bundled["reason"])

      # 2. Enter T50 cleanly, then same-turn git commit -m "bad" -> SCAR-PROC-0102 wins
      enter_t50 = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile commit FROM=T45"
                      " APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(enter_t50["decision"], "allow", enter_t50)

      same_turn = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": 'git commit -m "bad msg"'},
          },
      })
      self.assertEqual(same_turn["decision"], "deny", same_turn)
      self.assertIn("SCAR-PROC-0102", same_turn["reason"])

      # 3. After human approval turn, invalid message is denied by SCAR-GIT-0020
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Review ok"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering T50",
              },
              {
                  "step_index": 3,
                  "type": "USER_INPUT",
                  "content": "Commit approved.",
              },
          ],
      )
      after_human = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": 'git commit -m "bad msg"'},
          },
      })
      self.assertEqual(after_human["decision"], "deny", after_human)
      self.assertIn("SCAR-GIT-0020", after_human["reason"])
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", after_human["reason"])

  def test_amend_no_edit_rejects_alternate_message_sources_and_interactive_edit(
      self,
  ):
    """Denies --amend --no-edit with -C/-c/--reuse-message/--fixup/--squash/-t/--edit/-e and honors last-flag-wins (BLOCKER-1)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_repo(
          ws_dir,
          branch="feat/292-alt-sources",
          github_remote=True,
          initial_msg="wip invalid parent commit",
      )
      # Add a valid Conventional Commit as HEAD above invalid HEAD~1
      subprocess.run(
          [
              "git",
              "commit",
              "--allow-empty",
              "-q",
              "-m",
              "feat(hooks): valid head commit\n\nIssue: #292\n",
          ],
          cwd=ws_dir,
          check=True,
      )
      with open(
          os.path.join(state_dir, "50_commit_msg.txt"), "w", encoding="utf-8"
      ) as f:
        f.write("feat(hooks): valid file msg\n\nIssue: #292\n")

      for bad_cmd in (
          "git commit --amend --no-edit -C HEAD~1",
          "git commit --amend --no-edit -CHEAD~1",
          "git commit --amend --no-edit -c HEAD~1",
          "git commit --amend --no-edit --reuse-message HEAD~1",
          "git commit --amend --no-edit --reuse-message=HEAD~1",
          "git commit --amend --no-edit --reedit-message=HEAD~1",
          "git commit --amend --no-edit --fixup=HEAD",
          "git commit --amend --no-edit --squash=HEAD",
          "git commit --amend --no-edit -t .workflow/state/50_commit_msg.txt",
          "git commit --amend --no-edit --template=.workflow/state/50_commit_msg.txt",
          "git commit --amend --no-edit -e",
          "git commit --amend --no-edit --edit",
          "git commit --amend --no-edit -ae",
          "git commit -m 'feat(hooks): valid (closes #292)' --edit",
          "git commit -F .workflow/state/50_commit_msg.txt -e",
      ):
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": bad_cmd},
            },
        })
        self.assertEqual(res["decision"], "deny", (bad_cmd, res))
        self.assertIn("SCAR-GIT-0020", res["reason"], (bad_cmd, res))
        self.assertIn(
            "INVALID_COMMIT_MESSAGE_CONTRACT", res["reason"], (bad_cmd, res)
        )

      # Last-flag-wins: --edit/--e followed by --no-edit validates HEAD and passes
      for ok_cmd in (
          "git commit --amend --edit --no-edit",
          "git commit --amend -e --no-edit",
          "git commit --amend -ae --no-edit",
      ):
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": ok_cmd},
            },
        })
        self.assertEqual(res["decision"], "force_ask", (ok_cmd, res))

  def test_amend_no_edit_fails_closed_for_nonexistent_dash_c_directory(self):
    """Denies git -C <nonexistent> commit --amend --no-edit without falling back to process CWD (BLOCKER-2)."""
    real_cwd = os.getcwd()
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as outer_dir:
      host_repo = os.path.join(outer_dir, "host_repo")
      os.makedirs(host_repo)
      self._init_repo(
          host_repo,
          branch="feat/292-host",
          github_remote=True,
          initial_msg="feat(host): valid host head\n\nIssue: #292\n",
      )
      ws_dir = os.path.join(outer_dir, "workspace")
      os.makedirs(ws_dir)
      ws_state = self._init_repo(
          ws_dir,
          branch="feat/292-ws",
          github_remote=True,
          initial_msg="feat(ws): valid ws head\n\nIssue: #292\n",
      )
      with open(
          os.path.join(ws_state, "10_ticket.json"), "w", encoding="utf-8"
      ) as f:
        json.dump(
            {"ticket_id": "GH-292", "title": "Enforce CC", "source": "github"},
            f,
        )

      try:
        os.chdir(host_repo)
        res = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": (
                        "git -C nonexistent_subdir commit --amend --no-edit"
                    )
                },
            },
        })
      finally:
        os.chdir(real_cwd)

      self.assertEqual(res["decision"], "deny", res)
      self.assertIn("SCAR-GIT-0020", res["reason"])
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", res["reason"])

  def test_active_target_json_is_authoritative_over_stale_next_action_and_fallbacks(
      self,
  ):
    """Protected active_target.json overrides stale 99_next_action.md T80; covers T90, T80 fallback, and chained add (BLOCKER-3, NBO-2)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_repo(
          ws_dir, branch="feat/292-authoritative", github_remote=True
      )
      # active_target.json says T50 while 99_next_action.md is stale/tampered with Target 80
      active_path = os.path.join(state_dir, "active_target.json")
      next_path = os.path.join(state_dir, "99_next_action.md")
      with open(active_path, "w", encoding="utf-8") as f:
        json.dump(
            {"previousTarget": "T45", "target": "T50", "targetName": "commit"},
            f,
        )
      with open(next_path, "w", encoding="utf-8") as f:
        f.write("# 99_next_action\n- Active Target: Target 80 (land)\n")

      denied = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git commit -m 'wip bypass attempt'"},
          },
      })
      self.assertEqual(denied["decision"], "deny", denied)
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", denied["reason"])

      # Chained git add && git commit validates commit subcommand
      chained_bad = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git add app.py && git commit -m 'bad msg'"
              },
          },
      })
      self.assertEqual(chained_bad["decision"], "deny", chained_bad)
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", chained_bad["reason"])

      chained_ok = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "git add app.py && git commit -m 'feat(hooks): chained"
                      " commit (closes #292)'"
                  )
              },
          },
      })
      self.assertEqual(chained_ok["decision"], "force_ask", chained_ok)

      # active_target.json T90 bypasses T50 CC validation
      with open(active_path, "w", encoding="utf-8") as f:
        json.dump(
            {"previousTarget": "T80", "target": "T90", "targetName": "finish"},
            f,
        )
      t90_res = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git commit -m 'Merge release branch'"},
          },
      })
      self.assertEqual(t90_res["decision"], "force_ask", t90_res)

      # When active_target.json is absent, 99_next_action.md Target 80 fallback applies
      os.unlink(active_path)
      t80_fallback = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git commit -m 'Merge branch feat/292'"},
          },
      })
      self.assertEqual(t80_fallback["decision"], "force_ask", t80_fallback)

  def test_lib_commit_msg_is_protected_governance_file(self):
    """Verifies lib/commit_msg.py is protected against shell and direct self-modification (NBO-1)."""
    import lib.guards.pre_tool_guard as guard_lib

    self.assertIn("lib/commit_msg.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/commit_msg.py", guard_lib.GOVERNANCE_FILE_RELPATHS)

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as plugin_ws:
      os.makedirs(os.path.join(plugin_ws, ".git"))
      os.makedirs(os.path.join(plugin_ws, "lib", "gates"))
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)

      for cmd in (
          "echo hacked > lib/commit_msg.py",
          "rm -f lib/commit_msg.py",
      ):
        safe, reason = evaluate_self_modification_safety(cmd, [plugin_ws])
        self.assertFalse(safe, f"Expected deny for shell cmd={cmd!r}")
        self.assertIn("lib/commit_msg.py", reason)

      target_file = os.path.join(plugin_ws, "lib", "commit_msg.py")
      res = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {
              "name": "edit_file",
              "args": {"Path": target_file},
          },
      })
      self.assertEqual(res["decision"], "deny", res)

  def test_ask_question_denied_at_all_six_pause_gates_scar_proc_161(self):
    """GH-270: Denies ask_question with SCAR-PROC-0161 at T20, T42, T45, T50, T60, and T75."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Continue"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Full proposal summary with [plan](file:///tmp/plan.md).",
                  "tool_calls": [],
              },
          ],
      )

      for gate_id in ("T20", "T42", "T45", "T50", "T60", "T75"):
        with self.subTest(source="active_target", gate=gate_id):
          active_path = os.path.join(state_dir, "active_target.json")
          with open(active_path, "w", encoding="utf-8") as fh:
            json.dump({"target": gate_id, "previousTarget": "T15"}, fh)
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res["decision"], "deny", res)
          reason = res.get("reason", "")
          self.assertIn("[SCAR-ID: PROC-0161]", reason)
          self.assertIn("ASK_QUESTION_AT_PAUSE_GATE", reason)
          os.unlink(active_path)

        with self.subTest(source="gate_entry", gate=gate_id):
          gate_path = os.path.join(state_dir, "gate_entry.json")
          with open(gate_path, "w", encoding="utf-8") as fh:
            json.dump({"gate": gate_id, "fromTarget": "T15"}, fh)
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res["decision"], "deny", res)
          reason = res.get("reason", "")
          self.assertIn("[SCAR-ID: PROC-0161]", reason)
          self.assertIn("ASK_QUESTION_AT_PAUSE_GATE", reason)
          os.unlink(gate_path)

  def test_ask_question_denied_when_bundled_with_plan_write_or_gate_entry_in_same_turn(
      self,
  ):
    """GH-270: Denies ask_question in the same turn after writing 20_plan.md or advancing to T20."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # Case 1: Writing 20_plan.md in the same turn then calling ask_question
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Draft plan"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Drafted plan at [20_plan.md](file:///tmp/20_plan.md).",
                  "tool_calls": [{
                      "name": "write_file",
                      "args": {"Path": os.path.join(state_dir, "20_plan.md")},
                  }],
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "Should we approve?",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )
      res_write = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_write["decision"], "deny", res_write)
      self.assertIn("[SCAR-ID: PROC-0161]", res_write.get("reason", ""))
      self.assertIn("ASK_QUESTION_BUNDLED_WITH_PAUSE_GATE", res_write.get("reason", ""))

      # Case 2: Advancing to T20 in the same turn then calling ask_question
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Enter T20"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering Target 20 with [20_plan.md](file:///tmp/20_plan.md).",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": "make -f .workflow/state/Makefile approved-plan"
                      },
                  }],
              },
          ],
      )
      res_adv = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_adv["decision"], "deny", res_adv)
      self.assertIn("[SCAR-ID: PROC-0161]", res_adv.get("reason", ""))
      self.assertIn("ASK_QUESTION_BUNDLED_WITH_PAUSE_GATE", res_adv.get("reason", ""))

  def test_ask_question_allowed_in_t15_t90_and_after_t20_to_t15_recovery(self):
    """GH-270: Allows ask_question during T15 pre-plan discovery, T90 release, and T20->T15 recovery."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Clarify BDD scope"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Discovery context with [receipt](file:///tmp/15_archaeology_receipt.md).",
                  "tool_calls": [],
              },
          ],
      )

      for target_id, prev_id in (("T15", "T10"), ("T90", "T80"), ("T15", "T20")):
        with self.subTest(target=target_id, prev=prev_id):
          with open(
              os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
          ) as fh:
            json.dump({"target": target_id, "previousTarget": prev_id}, fh)
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res["decision"], "allow", res)

  def test_ask_question_active_target_precedence_over_stale_gate_entry_scar_proc_161(
      self,
  ):
    """GH-270 BLOCKER-1: active_target.json overrides stale gate_entry.json; fallback still denies."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Clarify scope"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Context with [receipt](file:///tmp/15_archaeology_receipt.md).",
                  "tool_calls": [],
              },
          ],
      )

      active_path = os.path.join(state_dir, "active_target.json")
      gate_path = os.path.join(state_dir, "gate_entry.json")

      # Stale gate_entry.json (T20 left behind after failed check-plan) with authoritative T15 or T90 -> ALLOW
      for active_id, stale_gate in (("T15", "T20"), ("T90", "T20"), ("T90", "T50")):
        with self.subTest(active=active_id, stale_gate=stale_gate):
          with open(active_path, "w", encoding="utf-8") as fh:
            json.dump({"target": active_id, "previousTarget": "T10"}, fh)
          with open(gate_path, "w", encoding="utf-8") as fh:
            json.dump({"gate": stale_gate, "fromTarget": "T15"}, fh)
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res["decision"], "allow", res)

      # When active_target.json is missing or lacks a valid target, fallback to gate_entry.json -> DENY
      with open(gate_path, "w", encoding="utf-8") as fh:
        json.dump({"gate": "T20", "fromTarget": "T15"}, fh)

      for label, active_raw in (
          ("absent", None),
          ("empty_obj", "{}"),
          ("empty_target", '{"target": ""}'),
          ("null_target", '{"target": null}'),
          ("invalid_target", '{"target": "NOT_A_TARGET"}'),
          ("corrupt_json", "{not-json"),
      ):
        with self.subTest(active_case=label):
          if active_raw is None:
            if os.path.isfile(active_path):
              os.unlink(active_path)
          else:
            with open(active_path, "w", encoding="utf-8") as fh:
              fh.write(active_raw)
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("[SCAR-ID: PROC-0161]", res.get("reason", ""))
          self.assertIn("ASK_QUESTION_AT_PAUSE_GATE", res.get("reason", ""))

  def test_ask_question_same_turn_t20_to_t15_recovery_clears_pause_gate_block(
      self,
  ):
    """GH-270 BLOCKER-1: Same-turn T20 -> T15 recovery clears pause-gate block while late write re-blocks."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"target": "T15", "previousTarget": "T20"}, fh)
      with open(
          os.path.join(state_dir, "gate_entry.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"gate": "T20", "fromTarget": "T15"}, fh)

      recovery_cases = (
          (
              "make_archaeology_verified",
              {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "make -f .workflow/state/Makefile archaeology-verified"
                  },
              },
          ),
          (
              "workflow_gates_advance_t15",
              {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "python3 scripts/workflow_gates.py advance --to T15"
                  },
              },
          ),
          (
              "mcp_workflow_advance_target_t15",
              {
                  "name": "call_mcp_tool",
                  "args": {
                      "ServerName": "makeflow_makeflow",
                      "ToolName": "workflow_advance_target",
                      "Arguments": {"currentTarget": "T20", "nextTarget": "T15"},
                  },
              },
          ),
      )

      for label, recovery_call in recovery_cases:
        with self.subTest(recovery=label):
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Revise plan"},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "Drafted [20_plan.md](file:///tmp/20_plan.md).",
                      "tool_calls": [
                          {
                              "name": "write_file",
                              "args": {"Path": os.path.join(state_dir, "20_plan.md")},
                          },
                          {
                              "name": "run_command",
                              "args": {
                                  "CommandLine": (
                                      "make -f .workflow/state/Makefile approved-plan"
                                  )
                              },
                          },
                      ],
                  },
                  {
                      "step_index": 3,
                      "type": "PLANNER_RESPONSE",
                      "content": "Recovered to Target 15 for discovery.",
                      "tool_calls": [recovery_call],
                  },
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "content": "Clarifying discovery options for [20_plan.md](file:///tmp/20_plan.md).",
                      "tool_calls": [{"name": "ask_question", "args": {}}],
                  },
              ],
          )
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": {}},
          })
          self.assertEqual(res["decision"], "allow", res)

      # Single-step sequence where recovery happens BEFORE writing 20_plan.md MUST still DENY
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Re-enter"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Returned to T15 then wrote [20_plan.md](file:///tmp/20_plan.md).",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": (
                                  "make -f .workflow/state/Makefile archaeology-verified"
                              )
                          },
                      },
                      {
                          "name": "write_file",
                          "args": {"Path": os.path.join(state_dir, "20_plan.md")},
                      },
                  ],
              },
          ],
      )
      res_late_write = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": {}},
      })
      self.assertEqual(res_late_write["decision"], "deny", res_late_write)
      self.assertIn("[SCAR-ID: PROC-0161]", res_late_write.get("reason", ""))
      self.assertIn(
          "ASK_QUESTION_BUNDLED_WITH_PAUSE_GATE",
          res_late_write.get("reason", ""),
      )

  def test_evaluate_ask_question_turn_boundary_keeps_single_arg_compatibility(self):
    """SCAR-API-0002: evaluate_ask_question_turn_boundary(transcript_path) still works with 1 arg."""
    from lib.guards.turn_boundary import evaluate_ask_question_turn_boundary

    with tempfile.TemporaryDirectory() as tmpdir:
      tr = os.path.join(tmpdir, "transcript.jsonl")
      _write_transcript(
          tr,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Hi"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Context provided.",
                  "tool_calls": [],
              },
          ],
      )
      ok, reason = evaluate_ask_question_turn_boundary(tr)
      self.assertTrue(ok, reason)

  def test_direct_file_write_guard_plan_scope_symlinks_and_cross_workspace_hardening(
      self,
  ):
    """GH-331 Scenario 4: Enforces plan scope, symlink realpath, expanded caches, cross-workspace, and arg keys."""
    with (
        _isolated_guard_env() as (_hook_cwd, fake_home, _clean_env),
        tempfile.TemporaryDirectory() as plugin_ws,
        tempfile.TemporaryDirectory() as consumer_ws,
    ):
      os.makedirs(os.path.join(plugin_ws, ".git"))
      os.makedirs(os.path.join(plugin_ws, "lib", "gates"))
      state_dir = os.path.join(plugin_ws, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)

      plan_text = (
          "# Plan\n\n"
          "### Specific Edits to Existing Files\n\n"
          "- `lib/gates/intake_gates.py`: Planned edit.\n"
          "```markdown\n"
          "- `lib/guards/tdd_guard.py`: Fenced example only.\n"
          "```\n\n"
          "### New Files to Create\n\n"
          "- None.\n\n"
          "### Untouched Files and Scope Quarantine\n\n"
          "- `lib/gates/commit_gates.py`: Untouched.\n"
      )
      from lib.approval_state import ApprovalStateStore, compute_file_sha256
      from lib.gates.plan_validation import extract_planned_edit_paths

      plan_path = os.path.join(state_dir, "20_plan.md")
      with open(plan_path, "w", encoding="utf-8") as f:
        f.write(plan_text)
      ApprovalStateStore(state_dir).record_plan_approval(
          compute_file_sha256(plan_path),
          extract_planned_edit_paths(plan_text, plugin_root=plugin_ws),
      )

      planned_file = os.path.join(plugin_ws, "lib", "gates", "intake_gates.py")
      quarantined_file = os.path.join(plugin_ws, "lib", "gates", "commit_gates.py")
      fenced_file = os.path.join(plugin_ws, "lib", "guards", "tdd_guard.py")
      unplanned_file = os.path.join(plugin_ws, "lib", "config", "__init__.py")
      for fp in (planned_file, quarantined_file, fenced_file, unplanned_file):
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        with open(fp, "w", encoding="utf-8") as f:
          f.write("# stub\n")

      # 1. Planned file allowed across all 4 write tools and all 4 path arg keys
      for tool_name, arg_key in (
          ("write_file", "Path"),
          ("edit_file", "TargetFile"),
          ("ReplaceFileContent", "file_path"),
          ("MultiReplaceFileContent", "path"),
      ):
        with self.subTest(case="planned_allow", tool=tool_name, key=arg_key):
          res = evaluate_tool_call({
              "workspacePaths": [plugin_ws],
              "toolCall": {
                  "name": tool_name,
                  "args": {arg_key: planned_file},
              },
          })
          self.assertEqual(res["decision"], "allow", res)

      # 2. Quarantined, fenced-only, and unplanned files denied across path arg keys
      for denied_path, arg_key in (
          (quarantined_file, "Path"),
          (fenced_file, "file_path"),
          (unplanned_file, "path"),
      ):
        with self.subTest(case="unplanned_deny", path=denied_path, key=arg_key):
          res = evaluate_tool_call({
              "workspacePaths": [plugin_ws],
              "toolCall": {
                  "name": "edit_file",
                  "args": {arg_key: denied_path},
              },
          })
          self.assertEqual(res["decision"], "deny", res)

      # 3. Symlink to .workflow/state/30_tdd_receipt.json denied
      receipt_target = os.path.join(state_dir, "30_tdd_receipt.json")
      with open(receipt_target, "w", encoding="utf-8") as f:
        f.write("{}\n")
      receipt_link = os.path.join(plugin_ws, "innocent_receipt_alias.json")
      os.symlink(receipt_target, receipt_link)
      res_state_link = evaluate_tool_call({
          "workspacePaths": [plugin_ws],
          "toolCall": {"name": "write_file", "args": {"file_path": receipt_link}},
      })
      self.assertEqual(res_state_link["decision"], "deny", res_state_link)

      # 4. Expanded plugin caches and symlinks into plugin caches denied
      for rel_cache in (
          os.path.join(".gemini", "config", "plugins", "makeflow", "lib", "gates", "intake_gates.py"),
          os.path.join(".codex", "plugins", "makeflow", "lib", "gates", "intake_gates.py"),
          os.path.join(".cursor", "plugins", "makeflow", "lib", "gates", "intake_gates.py"),
          os.path.join(".copilot", "plugins", "makeflow", "lib", "gates", "intake_gates.py"),
      ):
        cache_file = os.path.join(fake_home, rel_cache)
        os.makedirs(os.path.dirname(cache_file), exist_ok=True)
        with open(cache_file, "w", encoding="utf-8") as f:
          f.write("# installed\n")
        res_cache = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {"name": "write_file", "args": {"path": cache_file}},
        })
        self.assertEqual(res_cache["decision"], "deny", f"Expected deny for {cache_file}")

        cache_link = os.path.join(
            plugin_ws, f"cache_link_{rel_cache.split(os.sep)[0].lstrip('.')}.py"
        )
        os.symlink(cache_file, cache_link)
        res_link = evaluate_tool_call({
            "workspacePaths": [plugin_ws],
            "toolCall": {"name": "edit_file", "args": {"Path": cache_link}},
        })
        self.assertEqual(
            res_link["decision"],
            "deny",
            f"Expected deny for symlink {cache_link} -> {cache_file}",
        )

      # 5. Cross-workspace edit into Makeflow checkout outside workspacePaths denied
      res_cross = evaluate_tool_call({
          "workspacePaths": [consumer_ws],
          "toolCall": {"name": "edit_file", "args": {"Path": planned_file}},
      })
      self.assertEqual(res_cross["decision"], "deny", res_cross)

      # 6. Write resolving under _MAKEFLOW_REPO_ROOT_REAL outside workspacePaths denied
      real_repo_target = os.path.join(REPO_ROOT, "lib", "gates", "intake_gates.py")
      res_real_repo = evaluate_tool_call({
          "workspacePaths": [consumer_ws],
          "toolCall": {
              "name": "write_file",
              "args": {"file_path": real_repo_target},
          },
      })
      self.assertEqual(res_real_repo["decision"], "deny", res_real_repo)

      # Symlink inside consumer workspace pointing into _MAKEFLOW_REPO_ROOT_REAL denied
      repo_link = os.path.join(consumer_ws, "local_alias.py")
      os.symlink(real_repo_target, repo_link)
      res_repo_link = evaluate_tool_call({
          "workspacePaths": [consumer_ws],
          "toolCall": {"name": "edit_file", "args": {"Path": repo_link}},
      })
      self.assertEqual(res_repo_link["decision"], "deny", res_repo_link)

  def test_direct_file_write_guard_blank_and_non_string_workspace_paths_fallback(
      self,
  ):
    """GH-331 NBO-1: Blank and non-string workspacePaths fall back cleanly instead of returning [] or crashing."""
    import lib.guards.pre_tool_guard as guard_lib

    with (
        _isolated_guard_env() as (hook_cwd, _fake_home, _clean_env),
        tempfile.TemporaryDirectory() as plugin_ws,
    ):
      # Make hook_cwd a Makeflow checkout without an approved plan
      os.makedirs(os.path.join(hook_cwd, ".git"))
      os.makedirs(os.path.join(hook_cwd, "lib", "gates"))
      with open(
          os.path.join(hook_cwd, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      with open(
          os.path.join(hook_cwd, "lib", "gates", "intake_gates.py"),
          "w",
          encoding="utf-8",
      ) as f:
        f.write("# stub\n")

      expected_cwd_target = os.path.abspath("lib/gates/intake_gates.py")
      for bad_ws in ([""], ["   "], [None], [123, "   ", None]):
        with self.subTest(case="fallback", workspacePaths=bad_ws):
          resolved = guard_lib._resolve_direct_target_paths(
              "lib/gates/intake_gates.py", bad_ws
          )
          self.assertEqual(resolved, [expected_cwd_target])

          res = evaluate_tool_call({
              "workspacePaths": bad_ws,
              "toolCall": {
                  "name": "edit_file",
                  "args": {"Path": "lib/gates/intake_gates.py"},
              },
          })
          self.assertEqual(res["decision"], "deny", res)

      # Mixed valid + blank/non-string workspacePaths filters junk and resolves valid root
      os.makedirs(os.path.join(plugin_ws, ".git"))
      os.makedirs(os.path.join(plugin_ws, "lib", "gates"))
      state_dir = os.path.join(plugin_ws, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(plugin_ws, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      with open(
          os.path.join(plugin_ws, "lib", "gates", "intake_gates.py"),
          "w",
          encoding="utf-8",
      ) as f:
        f.write("# stub\n")
      from lib.approval_state import ApprovalStateStore, compute_file_sha256
      from lib.gates.plan_validation import extract_planned_edit_paths

      plan_path = os.path.join(state_dir, "20_plan.md")
      plan_body = (
          "### Specific Edits to Existing Files\n\n"
          "- `lib/gates/intake_gates.py`: Planned edit.\n"
      )
      with open(plan_path, "w", encoding="utf-8") as f:
        f.write(plan_body)
      ApprovalStateStore(state_dir).record_plan_approval(
          compute_file_sha256(plan_path),
          extract_planned_edit_paths(plan_body, plugin_root=plugin_ws),
      )

      mixed_ws = ["", "   ", None, 42, f"  {plugin_ws}  "]
      self.assertEqual(
          guard_lib._resolve_direct_target_paths(
              "lib/gates/intake_gates.py", mixed_ws
          ),
          [os.path.abspath(os.path.join(plugin_ws, "lib", "gates", "intake_gates.py"))],
      )
      res_mixed = evaluate_tool_call({
          "workspacePaths": mixed_ws,
          "toolCall": {
              "name": "edit_file",
              "args": {"Path": "lib/gates/intake_gates.py"},
          },
      })
      self.assertEqual(res_mixed["decision"], "allow", res_mixed)


class TestPauseGateChainingAndDeniedTurnRecovery(unittest.TestCase):
  """Tests bundled pause-gate chaining denials and same-turn recovery (GH-316)."""

  def test_denied_bundled_t75_exit_recovers_with_standalone_retry_same_turn(
      self,
  ):
    """GH-316 Scenario 1: Denied bundled T75 exit allows same-turn standalone retry."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        evaluate_advance_target_turn_boundary,
        record_gate_entry,
    )

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T75", status="ACTIVE")
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Run CI triage."},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Advancing to Target 75.",
              "tool_calls": [{
                  "id": "call_enter_t75",
                  "name": "run_command",
                  "args": {
                      "CommandLine": json.dumps(
                          "make -f .workflow/state/Makefile ready-to-land"
                      )
                  },
              }],
          },
      ]
      _write_transcript(transcript_path, steps)
      record_gate_entry(state_dir, "T70", "T75", transcript_path=transcript_path)

      steps.append(
          {"step_index": 3, "type": "USER_INPUT", "content": "Approved. Land."}
      )
      _write_transcript(transcript_path, steps)

      gate_file = os.path.join(state_dir, "gate_entry.json")
      with open(gate_file, "rb") as f:
        before_bytes = f.read()

      bundled_cmd = (
          "make -f .workflow/state/Makefile land APPROVED=1 && "
          "gh pr merge 123 --squash --delete-branch && "
          "make -f .workflow/state/Makefile codified-scars-consolidated"
      )
      denied = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": bundled_cmd},
          },
      })
      self.assertEqual(denied["decision"], "deny", denied)
      self.assertIn("SCAR-PROC-0102", denied["reason"])
      self.assertIn("separate shell calls", denied["reason"].lower())
      self.assertNotIn("pause-gate entry and exit", denied["reason"].lower())
      with open(gate_file, "rb") as f:
        self.assertEqual(f.read(), before_bytes)

      steps.append({
          "step_index": 4,
          "type": "PLANNER_RESPONSE",
          "content": "Landing PR.",
          "tool_calls": [{
              "id": "call_denied_bundle",
              "name": "run_command",
              "args": {"CommandLine": json.dumps(bundled_cmd)},
          }],
      })
      _write_transcript(transcript_path, steps)

      ok, reason = evaluate_advance_target_turn_boundary(
          "T75", "T80", transcript_path, state_dir=state_dir
      )
      self.assertTrue(ok, f"Expected standalone retry to pass, got: {reason}")

      retry = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile land APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(retry["decision"], "allow", retry)

  def test_executed_same_turn_chaining_t45_to_t50_then_t50_to_t60_stays_denied(
      self,
  ):
    """GH-316 Scenario 2: Executed same-turn T45->T50 then T50->T60 stays denied."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        evaluate_advance_target_turn_boundary,
        record_gate_entry,
    )

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T50", status="ACTIVE")
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Review approved."},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Entering T50.",
              "tool_calls": [{
                  "id": "call_t45_t50",
                  "name": "run_command",
                  "args": {
                      "CommandLine": json.dumps(
                          "make -f .workflow/state/Makefile commit FROM=T45"
                          " APPROVED=1"
                      )
                  },
              }],
          },
      ]
      _write_transcript(transcript_path, steps)
      record_gate_entry(state_dir, "T45", "T50", transcript_path=transcript_path)

      ok, reason = evaluate_advance_target_turn_boundary(
          "T50", "T60", transcript_path, state_dir=state_dir
      )
      self.assertFalse(ok)
      self.assertIn("SCAR-PROC-0102", reason)

      chained = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile push FROM=T50"
                      " APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(chained["decision"], "deny", chained)
      self.assertIn("SCAR-PROC-0102", chained["reason"])

  def test_bundled_pause_gate_entry_and_downstream_denied_with_entry_guidance(
      self,
  ):
    """GH-316 Scenario 1: Bundled entry-plus-downstream commands fail with entry guidance."""
    from lib.active_state import ActiveStateStore, ActiveTargetState

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T70", status="ACTIVE")
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [{"step_index": 1, "type": "USER_INPUT", "content": "Continue."}],
      )
      gate_file = os.path.join(state_dir, "gate_entry.json")

      for cmd in (
          "make -f .workflow/state/Makefile ready-to-land && "
          "make -f .workflow/state/Makefile land APPROVED=1",
          "make -f .workflow/state/Makefile ready-to-land && "
          "make -f .workflow/state/Makefile codified-scars-consolidated"
          " FROM=T80",
      ):
        with self.subTest(cmd=cmd):
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd},
              },
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("SCAR-PROC-0102", res["reason"])
          self.assertIn("entry", res["reason"].lower())
          self.assertIn("downstream", res["reason"].lower())
          self.assertIn("human approval", res["reason"].lower())
          self.assertFalse(os.path.exists(gate_file))

  def test_denied_bundled_command_never_spoofs_detect_latest_target_or_t80_t90_exemption(
      self,
  ):
    """GH-316 Scenario 3: Denied FROM-omitted bundled T90 command never spoofs detect_latest_target or T80/T90 exemptions."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        detect_latest_target,
        evaluate_command_turn_boundary,
    )

    bundled_t90_cmd = (
        "make -f .workflow/state/Makefile land APPROVED=1 && "
        "gh pr merge 123 --squash --delete-branch && "
        "make -f .workflow/state/Makefile codified-scars-consolidated"
    )

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T75", status="ACTIVE")
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Approved. Land."},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Trying bundled land.",
              "tool_calls": [{
                  "id": "call_denied_t90",
                  "name": "run_command",
                  "args": {"CommandLine": json.dumps(bundled_t90_cmd)},
              }],
          },
      ]
      _write_transcript(transcript_path, steps)

      self.assertEqual(
          detect_latest_target(steps, state_dir=state_dir),
          "T75",
      )

      # Realistic T50 state: same-turn T50 entry + canonical FROM-omitted denied T90 bundle must fail closed
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T50", status="ACTIVE")
      )
      steps_t50 = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Proceed."},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Writing commit msg.",
              "tool_calls": [{
                  "id": "call_write_50",
                  "name": "write_file",
                  "args": {
                      "Path": json.dumps(
                          os.path.join(state_dir, "50_commit_msg.txt")
                      )
                  },
              }],
          },
          {
              "step_index": 3,
              "type": "PLANNER_RESPONSE",
              "content": "Trying bundled land.",
              "tool_calls": [{
                  "id": "call_denied_t90",
                  "name": "run_command",
                  "args": {"CommandLine": json.dumps(bundled_t90_cmd)},
              }],
          },
      ]
      _write_transcript(transcript_path, steps_t50)
      self.assertEqual(
          detect_latest_target(steps_t50, state_dir=state_dir),
          "T50",
      )
      ok_t50, reason_t50 = evaluate_command_turn_boundary(
          "T50", transcript_path, state_dir=state_dir
      )
      self.assertFalse(ok_t50, "Denied bundled T90 must not unlock T50")
      self.assertIn("SCAR-PROC-0102", reason_t50)

      # Realistic T60 state: same-turn T60 entry + canonical FROM-omitted denied T90 bundle must fail closed
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T60", status="ACTIVE")
      )
      steps_t60 = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Commit ok."},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Entering T60.",
              "tool_calls": [{
                  "id": "call_enter_t60",
                  "name": "run_command",
                  "args": {
                      "CommandLine": json.dumps(
                          "make -f .workflow/state/Makefile push FROM=T50"
                          " APPROVED=1"
                      )
                  },
              }],
          },
          {
              "step_index": 3,
              "type": "PLANNER_RESPONSE",
              "content": "Trying bundled land.",
              "tool_calls": [{
                  "id": "call_denied_t90",
                  "name": "run_command",
                  "args": {"CommandLine": json.dumps(bundled_t90_cmd)},
              }],
          },
      ]
      _write_transcript(transcript_path, steps_t60)
      self.assertEqual(
          detect_latest_target(steps_t60, state_dir=state_dir),
          "T60",
      )
      ok_t60, reason_t60 = evaluate_command_turn_boundary(
          "T60", transcript_path, state_dir=state_dir
      )
      self.assertFalse(ok_t60, "Denied bundled T90 must not unlock T60")
      self.assertIn("SCAR-PROC-0102", reason_t60)

      # Realistic T70 and T30 states must not spoof T90 on canonical FROM-omitted bundle
      for active_tid in ("T70", "T30"):
        with self.subTest(active_target=active_tid):
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target=active_tid, status="ACTIVE")
          )
          self.assertEqual(
              detect_latest_target(steps, state_dir=state_dir),
              active_tid,
          )

      # Completed active_target.json with canonical FROM-omitted denied bundle must return "" and fail closed
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T90", status="COMPLETE")
      )
      steps_complete = [{
          "step_index": 1,
          "type": "PLANNER_RESPONSE",
          "content": "Stale denied bundle.",
          "tool_calls": [{
              "id": "call_denied_t90_canonical",
              "name": "run_command",
              "args": {"CommandLine": json.dumps(bundled_t90_cmd)},
          }],
      }]
      self.assertEqual(
          detect_latest_target(steps_complete, state_dir=state_dir),
          "",
      )
      self.assertEqual(
          detect_latest_target(steps_complete, state_dir=None),
          "",
      )

      _write_transcript(transcript_path, steps_t50)
      ok_t50_complete, reason_t50_complete = evaluate_command_turn_boundary(
          "T50", transcript_path, state_dir=state_dir
      )
      self.assertFalse(
          ok_t50_complete,
          "COMPLETE active_target.json with denied T90 bundle must fail closed for T50",
      )
      self.assertIn("SCAR-PROC-0102", reason_t50_complete)

      _write_transcript(transcript_path, steps_t60)
      ok_t60_complete, reason_t60_complete = evaluate_command_turn_boundary(
          "T60", transcript_path, state_dir=state_dir
      )
      self.assertFalse(
          ok_t60_complete,
          "COMPLETE active_target.json with denied T90 bundle must fail closed for T60",
      )
      self.assertIn("SCAR-PROC-0102", reason_t60_complete)

  def test_from_omitted_pause_gate_exit_bundles_classified_deterministically_across_states(
      self,
  ):
    """GH-316 BLOCKER-1: FROM-omitted exit bundles classify deterministically across disk states without false positives."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        classify_bundled_pause_gate_violation,
        detect_latest_target,
        extract_advance_target_calls,
    )

    exit_bundles = (
        (
            "land_with_approved",
            "make -f .workflow/state/Makefile land APPROVED=1 && "
            "gh pr merge 123 --squash --delete-branch && "
            "make -f .workflow/state/Makefile codified-scars-consolidated",
            "T80",
        ),
        (
            "land_without_approved",
            "make -f .workflow/state/Makefile land && "
            "make -f .workflow/state/Makefile codified-scars-consolidated",
            "T80",
        ),
        (
            "bot_quiescence_approved",
            "make -f .workflow/state/Makefile bot-quiescence APPROVED=1 && "
            "make -f .workflow/state/Makefile ready-to-land",
            "T70",
        ),
        (
            "implementation_diff_approved",
            "make -f .workflow/state/Makefile implementation-diff APPROVED=1 && "
            "make -f .workflow/state/Makefile adversarial-review",
            "T30",
        ),
        (
            "cli_workflow_gates_land_approved",
            "python3 scripts/workflow_gates.py advance --to land --approved 1 && "
            "python3 scripts/workflow_gates.py advance --to codified-scars-consolidated",
            "T80",
        ),
        (
            "recovery_t80_to_t70_to_t75_without_approved",
            "make -f .workflow/state/Makefile bot-quiescence && "
            "make -f .workflow/state/Makefile ready-to-land",
            "T70",
        ),
        (
            "recovery_t70_to_t30_to_t40_without_approved",
            "make -f .workflow/state/Makefile implementation-diff && "
            "make -f .workflow/state/Makefile adversarial-review",
            "T30",
        ),
    )

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)

      disk_states = (
          ("T75", "ACTIVE", "T75"),
          ("T50", "ACTIVE", "T50"),
          ("T60", "ACTIVE", "T60"),
          ("T70", "ACTIVE", "T70"),
          ("T30", "ACTIVE", "T30"),
          ("T90", "COMPLETE", ""),
          (None, None, ""),
      )

      for label, cmd, expected_next in exit_bundles:
        tc = {
            "id": f"call_{label}",
            "name": "run_command",
            "args": {"CommandLine": json.dumps(cmd)},
        }
        steps = [{
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "content": "Bundled exit.",
            "tool_calls": [tc],
        }]
        for target_id, status, expected_latest in disk_states:
          with self.subTest(bundle=label, target=target_id, status=status):
            if target_id is not None:
              ActiveStateStore(state_dir).save(
                  ActiveTargetState(target=target_id, status=status)
              )
              eff_state_dir = state_dir
            else:
              eff_state_dir = None

            adv_calls = extract_advance_target_calls(
                [tc], default_state_dir=eff_state_dir or ""
            )
            violation = classify_bundled_pause_gate_violation(adv_calls)
            self.assertIsNotNone(violation, f"Expected violation for {label}")
            self.assertEqual(violation[0], "exit_and_chained")
            self.assertEqual(violation[2], expected_next)
            self.assertEqual(
                detect_latest_target(steps, state_dir=eff_state_dir),
                expected_latest,
            )

      # Non-pause-gate chains and standalone calls must NEVER be falsely classified
      allowed_cases = (
          (
              "non_pause_t10_t15",
              "T10",
              "make -f .workflow/state/Makefile ticket-assigned && "
              "make -f .workflow/state/Makefile archaeology-verified",
              "T15",
          ),
          (
              "non_pause_ending_on_t20",
              "T10",
              "make -f .workflow/state/Makefile archaeology-verified && "
              "make -f .workflow/state/Makefile approved-plan",
              "T20",
          ),
          (
              "explicit_from_t80_to_t70_to_t75",
              "T80",
              "make -f .workflow/state/Makefile bot-quiescence FROM=T80 && "
              "make -f .workflow/state/Makefile ready-to-land",
              "T75",
          ),
          (
              "explicit_from_t70_to_t30_to_t40",
              "T70",
              "make -f .workflow/state/Makefile implementation-diff FROM=T70 && "
              "make -f .workflow/state/Makefile adversarial-review",
              "T40",
          ),
          (
              "standalone_land_approved",
              "T75",
              "make -f .workflow/state/Makefile land APPROVED=1",
              "T80",
          ),
      )
      for label, target_id, cmd, expected_latest in allowed_cases:
        with self.subTest(allowed=label):
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target=target_id, status="ACTIVE")
          )
          tc = {
              "id": f"call_{label}",
              "name": "run_command",
              "args": {"CommandLine": json.dumps(cmd)},
          }
          adv_calls = extract_advance_target_calls(
              [tc], default_state_dir=state_dir
          )
          self.assertIsNone(classify_bundled_pause_gate_violation(adv_calls))
          steps = [{
              "step_index": 1,
              "type": "PLANNER_RESPONSE",
              "content": "Valid command.",
              "tool_calls": [tc],
          }]
          self.assertEqual(
              detect_latest_target(steps, state_dir=state_dir),
              expected_latest,
          )

  def test_denied_bundled_command_never_spoofs_step_enters_gate_or_ask_question_state(
      self,
  ):
    """GH-316 Scenario 3: Denied bundled commands never spoof step_enters_gate or ask_question turn state."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import evaluate_ask_question_turn_boundary

    for bundled_cmd in (
        "make -f .workflow/state/Makefile ready-to-land && "
        "make -f .workflow/state/Makefile land APPROVED=1",
        "echo '# 70' > .workflow/state/70_bot_triage.md && "
        "make -f .workflow/state/Makefile ready-to-land && "
        "make -f .workflow/state/Makefile land APPROVED=1",
    ):
      with self.subTest(step_enters_gate_cmd=bundled_cmd):
        step = {
            "type": "PLANNER_RESPONSE",
            "tool_calls": [{
                "id": "call_denied_entry",
                "name": "run_command",
                "args": {"CommandLine": json.dumps(bundled_cmd)},
            }],
        }
        self.assertFalse(step_enters_gate(step, "T75"))

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # Case A: Denied bundled command must NOT clear an earlier same-turn T75 entry
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T70", status="ACTIVE")
      )
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Triage."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Triage report written.",
                  "tool_calls": [{
                      "id": "call_write_70",
                      "name": "write_file",
                      "args": {
                          "Path": json.dumps(
                              os.path.join(state_dir, "70_bot_triage.md")
                          )
                      },
                  }],
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "Attempting bundled entry+exit.",
                  "tool_calls": [{
                      "id": "call_denied_clear",
                      "name": "run_command",
                      "args": {
                          "CommandLine": json.dumps(
                              "make -f .workflow/state/Makefile ready-to-land"
                              " && make -f .workflow/state/Makefile land"
                              " APPROVED=1"
                          )
                      },
                  }],
              },
          ],
      )
      ok_clear, reason_clear = evaluate_ask_question_turn_boundary(
          transcript_path, state_dir=state_dir
      )
      self.assertFalse(
          ok_clear,
          "Denied bundled command must not clear same-turn T75 entry",
      )
      self.assertIn("SCAR-PROC-0161", reason_clear)
      self.assertIn("ASK_QUESTION_BUNDLED_WITH_PAUSE_GATE", reason_clear)

      # Case B: Denied bundled command ending on a pause gate must NOT spoof entry in T15
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T15", status="ACTIVE")
      )
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Explore."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Here are the options with file:// links.",
                  "tool_calls": [{
                      "id": "call_denied_spoof",
                      "name": "run_command",
                      "args": {
                          "CommandLine": json.dumps(
                              "make -f .workflow/state/Makefile approved-plan"
                              " && make -f .workflow/state/Makefile commit"
                              " FROM=T45 APPROVED=1"
                          )
                      },
                  }],
              },
          ],
      )
      ok_spoof, reason_spoof = evaluate_ask_question_turn_boundary(
          transcript_path, state_dir=state_dir
      )
      self.assertTrue(
          ok_spoof,
          f"Denied bundled command must not spoof pause-gate entry: {reason_spoof}",
      )

  def test_step_enters_gate_parallel_tool_calls_and_from_omitted_exit_entry_bundle(
      self,
  ):
    """GH-316 BLOCKER-2: step_enters_gate threads default_state_dir and inspects parallel tool calls independently."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        evaluate_advance_target_turn_boundary,
        record_gate_entry,
        step_enters_or_presents_gate,
    )

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # 1. Parallel [write_file entry_card, denied FROM-omitted exit bundle] (both orderings)
      #    plus [valid non-T75 advance, write_file entry_card] must all return True and block same-turn exit.
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T75", status="ACTIVE")
      )
      write_t75_tc = {
          "id": "call_write_70",
          "name": "write_file",
          "args": {
              "Path": json.dumps(os.path.join(state_dir, "70_bot_triage.md"))
          },
      }
      denied_exit_bundle_tc = {
          "id": "call_denied_exit_bundle",
          "name": "run_command",
          "args": {
              "CommandLine": json.dumps(
                  "make -f .workflow/state/Makefile land APPROVED=1 && "
                  "make -f .workflow/state/Makefile codified-scars-consolidated"
              )
          },
      }
      valid_other_adv_tc = {
          "id": "call_valid_t70",
          "name": "run_command",
          "args": {
              "CommandLine": json.dumps(
                  "make -f .workflow/state/Makefile bot-quiescence FROM=T60"
                  " APPROVED=1"
              )
          },
      }

      parallel_cases = (
          ("write_then_denied_bundle", [write_t75_tc, denied_exit_bundle_tc]),
          ("denied_bundle_then_write", [denied_exit_bundle_tc, write_t75_tc]),
          ("valid_other_advance_then_write", [valid_other_adv_tc, write_t75_tc]),
      )
      for label, tool_calls in parallel_cases:
        with self.subTest(parallel_t75=label):
          parallel_step = {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Parallel tool calls.",
              "tool_calls": tool_calls,
          }
          self.assertTrue(
              step_enters_gate(
                  parallel_step, "T75", default_state_dir=state_dir
              ),
              f"Expected step_enters_gate True for {label}",
          )
          self.assertTrue(
              step_enters_gate(parallel_step, "T75"),
              f"Expected 2-arg step_enters_gate True for {label}",
          )
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Go."},
                  parallel_step,
              ],
          )
          ok, reason = evaluate_advance_target_turn_boundary(
              "T75", "T80", transcript_path, state_dir=state_dir
          )
          self.assertFalse(ok, f"Expected SCAR-PROC-0102 deny for {label}")
          self.assertIn("SCAR-PROC-0102", reason)

      # Parallel [write_file 20_plan.md, denied FROM-omitted exit bundle] blocks T20 -> T30
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T20", status="ACTIVE")
      )
      plan_parallel_step = {
          "step_index": 2,
          "type": "PLANNER_RESPONSE",
          "content": "Writing plan alongside denied bundle.",
          "tool_calls": [
              {
                  "id": "call_write_20",
                  "name": "write_file",
                  "args": {
                      "Path": json.dumps(os.path.join(state_dir, "20_plan.md"))
                  },
              },
              denied_exit_bundle_tc,
          ],
      }
      self.assertTrue(
          step_enters_gate(
              plan_parallel_step, "T20", default_state_dir=state_dir
          )
      )
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Plan."},
              plan_parallel_step,
          ],
      )
      ok_t20, reason_t20 = evaluate_advance_target_turn_boundary(
          "T20", "T30", transcript_path, state_dir=state_dir
      )
      self.assertFalse(ok_t20)
      self.assertIn("SCAR-PROC-0102", reason_t20)

      # 2. Split-brain check: default_state_dir resolves disk-inferred T60 -> T70 bundle without APPROVED=1
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T60", status="ACTIVE")
      )
      t60_unapproved_bundle_tc = {
          "id": "call_t60_unapproved_bundle",
          "name": "run_command",
          "args": {
              "CommandLine": json.dumps(
                  "make -f .workflow/state/Makefile bot-quiescence && "
                  "make -f .workflow/state/Makefile ready-to-land"
              )
          },
      }
      t60_bundle_step = {
          "step_index": 2,
          "type": "PLANNER_RESPONSE",
          "content": "Trying unapproved T60 exit + T75 entry bundle.",
          "tool_calls": [t60_unapproved_bundle_tc],
      }
      self.assertFalse(
          step_enters_gate(
              t60_bundle_step, "T75", default_state_dir=state_dir
          )
      )
      self.assertFalse(
          step_enters_or_presents_gate(
              t60_bundle_step, "T75", default_state_dir=state_dir
          )
      )

      # 3. Denied FROM-omitted exit-plus-entry bundle (make land APPROVED=1 && make ready-to-land)
      #    returns False in step_enters_gate and allows standalone make land APPROVED=1 recovery same turn.
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T75", status="ACTIVE")
      )
      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Triage."},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Entering T75.",
              "tool_calls": [{
                  "id": "call_enter_t75",
                  "name": "run_command",
                  "args": {
                      "CommandLine": json.dumps(
                          "make -f .workflow/state/Makefile ready-to-land"
                      )
                  },
              }],
          },
      ]
      _write_transcript(transcript_path, steps)
      record_gate_entry(state_dir, "T70", "T75", transcript_path=transcript_path)

      steps.append(
          {"step_index": 3, "type": "USER_INPUT", "content": "Approved. Land."}
      )
      exit_plus_entry_step = {
          "step_index": 4,
          "type": "PLANNER_RESPONSE",
          "content": "Accidental exit+entry bundle.",
          "tool_calls": [{
              "id": "call_exit_plus_entry",
              "name": "run_command",
              "args": {
                  "CommandLine": json.dumps(
                      "make -f .workflow/state/Makefile land APPROVED=1 && "
                      "make -f .workflow/state/Makefile ready-to-land"
                  )
              },
          }],
      }
      self.assertFalse(
          step_enters_gate(
              exit_plus_entry_step, "T75", default_state_dir=state_dir
          )
      )
      self.assertFalse(step_enters_gate(exit_plus_entry_step, "T75"))

      steps.append(exit_plus_entry_step)
      _write_transcript(transcript_path, steps)

      ok_recover, reason_recover = evaluate_advance_target_turn_boundary(
          "T75", "T80", transcript_path, state_dir=state_dir
      )
      self.assertTrue(
          ok_recover,
          f"Expected same-turn standalone recovery after exit+entry bundle, got: {reason_recover}",
      )
      retry_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile land APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(retry_res["decision"], "allow", retry_res)

  def test_denied_gated_git_pause_bundle_excluded_from_replay_and_allows_pure_git_recovery(
      self,
  ):
    """GH-316 NBO-1: Denied gated-Git pause bundles never spoof replay and allow Pure Git T50->T70 recovery."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        detect_latest_target,
        evaluate_advance_target_turn_boundary,
        record_gate_entry,
    )

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      subprocess.run(["git", "init", "-q"], cwd=ws_dir, check=True)
      subprocess.run(
          ["git", "config", "user.name", "Makeflow Test"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "config", "user.email", "test@example.com"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "config", "commit.gpgsign", "false"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "checkout", "-q", "-b", "fix/316-pure-git"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "commit", "-q", "--allow-empty", "-m", "chore: init"],
          cwd=ws_dir,
          check=True,
      )

      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      with open(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "w",
          encoding="utf-8",
      ) as f:
        f.write(
            "fix(gates): isolate denied git bundles\n\n"
            "Ticket: LOCAL-316\n"
            "Reviewed-by: adversarial-critic\n"
        )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T50", status="ACTIVE")
      )

      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Review ok."},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Entering T50.",
              "tool_calls": [{
                  "id": "call_enter_t50",
                  "name": "run_command",
                  "args": {
                      "CommandLine": json.dumps(
                          "make -f .workflow/state/Makefile commit FROM=T45"
                          " APPROVED=1"
                      )
                  },
              }],
          },
      ]
      _write_transcript(transcript_path, steps)
      record_gate_entry(state_dir, "T45", "T50", transcript_path=transcript_path)

      steps.append(
          {"step_index": 3, "type": "USER_INPUT", "content": "Commit approved."}
      )
      _write_transcript(transcript_path, steps)

      gate_file = os.path.join(state_dir, "gate_entry.json")
      with open(gate_file, "rb") as f:
        before_bytes = f.read()

      denied_git_bundle_cmd = (
          "git commit -F .workflow/state/50_commit_msg.txt && "
          "make -f .workflow/state/Makefile push APPROVED=1"
      )
      denied = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": denied_git_bundle_cmd},
          },
      })
      self.assertEqual(denied["decision"], "deny", denied)
      self.assertIn("SCAR-PROC-0102", denied["reason"])
      with open(gate_file, "rb") as f:
        self.assertEqual(f.read(), before_bytes)

      denied_step = {
          "step_index": 4,
          "type": "PLANNER_RESPONSE",
          "content": "Trying commit and push.",
          "tool_calls": [{
              "id": "call_denied_git_push_bundle",
              "name": "run_command",
              "args": {"CommandLine": json.dumps(denied_git_bundle_cmd)},
          }],
      }
      steps.append(denied_step)
      _write_transcript(transcript_path, steps)

      # Denied gated-Git pause bundle must NOT spoof T60 in detect_latest_target or step_enters_gate
      self.assertEqual(
          detect_latest_target(steps, state_dir=state_dir),
          "T50",
      )
      self.assertFalse(
          step_enters_gate(denied_step, "T60", default_state_dir=state_dir)
      )
      self.assertFalse(step_enters_gate(denied_step, "T60"))

      # Pure Git Mode same-turn recovery (T50 -> T70) must be allowed
      ok_t70, reason_t70 = evaluate_advance_target_turn_boundary(
          "T50", "T70", transcript_path, state_dir=state_dir
      )
      self.assertTrue(
          ok_t70,
          f"Expected Pure Git Mode T50->T70 recovery to pass, got: {reason_t70}",
      )
      t70_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile bot-quiescence"
                      " APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(t70_res["decision"], "allow", t70_res)

      # Also verify git push and gh pr merge gated bundles + parallel write sibling
      for label, cmd, gate in (
          (
              "git_push_plus_t75",
              "git push -u origin fix/316-pure-git && "
              "make -f .workflow/state/Makefile ready-to-land",
              "T75",
          ),
          (
              "gh_pr_merge_plus_t50",
              "gh -R owner/repo pr merge 123 --squash && "
              "make -f .workflow/state/Makefile commit APPROVED=1",
              "T50",
          ),
      ):
        with self.subTest(gated_git_bundle=label):
          step = {
              "step_index": 1,
              "type": "PLANNER_RESPONSE",
              "tool_calls": [{
                  "id": f"call_{label}",
                  "name": "run_command",
                  "args": {"CommandLine": json.dumps(cmd)},
              }],
          }
          self.assertFalse(
              step_enters_gate(step, gate, default_state_dir=state_dir)
          )
          self.assertEqual(
              detect_latest_target([step], state_dir=None),
              "",
          )

      parallel_git_step = {
          "step_index": 1,
          "type": "PLANNER_RESPONSE",
          "tool_calls": [
              {
                  "id": "call_write_50_parallel",
                  "name": "write_file",
                  "args": {
                      "Path": json.dumps(
                          os.path.join(state_dir, "50_commit_msg.txt")
                      )
                  },
              },
              {
                  "id": "call_denied_git_bundle_parallel",
                  "name": "run_command",
                  "args": {"CommandLine": json.dumps(denied_git_bundle_cmd)},
              },
          ],
      }
      self.assertTrue(
          step_enters_gate(
              parallel_git_step, "T50", default_state_dir=state_dir
          )
      )
      self.assertFalse(
          step_enters_gate(
              parallel_git_step, "T60", default_state_dir=state_dir
          )
      )

      # Non-gated git commands and non-pause-gate advances must NOT be excluded
      non_excluded_cases = (
          (
              "git_status_plus_t50",
              "git status && make -f .workflow/state/Makefile commit"
              " APPROVED=1",
              "T50",
              True,
          ),
          (
              "echo_git_commit_plus_t50",
              'echo "git commit" && make -f .workflow/state/Makefile commit'
              " APPROVED=1",
              "T50",
              True,
          ),
          (
              "git_commit_plus_non_pause_t70",
              "git commit -F .workflow/state/50_commit_msg.txt && "
              "make -f .workflow/state/Makefile bot-quiescence APPROVED=1",
              "T70",
              False,
          ),
      )
      for label, cmd, expected_latest, is_pause_gate in non_excluded_cases:
        with self.subTest(non_excluded=label):
          step = {
              "step_index": 1,
              "type": "PLANNER_RESPONSE",
              "tool_calls": [{
                  "id": f"call_{label}",
                  "name": "run_command",
                  "args": {"CommandLine": json.dumps(cmd)},
              }],
          }
          self.assertEqual(
              detect_latest_target([step], state_dir=None),
              expected_latest,
          )
          if is_pause_gate:
            self.assertTrue(
                step_enters_gate(
                    step, expected_latest, default_state_dir=state_dir
                )
            )

  def test_pause_gate_entered_in_turn_parses_each_tool_call_once(self):
    """GH-316 NBO-2: _pause_gate_entered_in_turn calls extract_advance_target_calls once per tool call."""
    import lib.guards.turn_boundary as tb

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      step = {
          "step_index": 2,
          "type": "PLANNER_RESPONSE",
          "content": "Inspecting, writing plan, and attempting denied bundles.",
          "tool_calls": [
              {
                  "id": "call_read",
                  "name": "read_file",
                  "args": {"Path": json.dumps(os.path.join(ws_dir, "README.md"))},
              },
              {
                  "id": "call_write_plan",
                  "name": "write_file",
                  "args": {
                      "Path": json.dumps(os.path.join(state_dir, "20_plan.md"))
                  },
              },
              {
                  "id": "call_denied_bundle",
                  "name": "run_command",
                  "args": {
                      "CommandLine": json.dumps(
                          "make -f .workflow/state/Makefile land APPROVED=1 && "
                          "make -f .workflow/state/Makefile"
                          " codified-scars-consolidated"
                      )
                  },
              },
              {
                  "id": "call_denied_git_bundle",
                  "name": "run_command",
                  "args": {
                      "CommandLine": json.dumps(
                          "git commit -F .workflow/state/50_commit_msg.txt && "
                          "make -f .workflow/state/Makefile push APPROVED=1"
                      )
                  },
              },
          ],
      }

      with mock.patch.object(
          tb,
          "extract_advance_target_calls",
          wraps=tb.extract_advance_target_calls,
      ) as spy_extract:
        entered = tb._pause_gate_entered_in_turn(
            [step], default_state_dir=state_dir
        )

      self.assertEqual(entered, "T20")
      self.assertEqual(
          spy_extract.call_count,
          len(step["tool_calls"]),
          f"Expected 1 parse per tool call, got {spy_extract.call_count}",
      )

  def test_approved_t50_gated_git_bundling_denial_and_same_turn_separate_recovery(
      self,
  ):
    """GH-316 Scenario 4: Approved T50 git commit && make push emits separate-call guidance and recovers."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import record_gate_entry

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      subprocess.run(["git", "init", "-q"], cwd=ws_dir, check=True)
      subprocess.run(
          ["git", "config", "user.name", "Makeflow Test"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "config", "user.email", "test@example.com"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "config", "commit.gpgsign", "false"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "remote", "add", "origin", "git@github.com:owner/repo.git"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "checkout", "-q", "-b", "fix/316-bundling"],
          cwd=ws_dir,
          check=True,
      )
      subprocess.run(
          ["git", "commit", "-q", "--allow-empty", "-m", "chore: init"],
          cwd=ws_dir,
          check=True,
      )

      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      with open(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "w",
          encoding="utf-8",
      ) as f:
        f.write(
            "fix(gates): refine bundling guidance (closes #316)\n\n"
            "Keep pause-gate transitions and gated commands in separate"
            " calls.\n\n"
            "Issue: #316\n"
            "Reviewed-by: adversarial-critic\n"
        )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T50", status="ACTIVE")
      )

      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Review ok."},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Entering T50.",
              "tool_calls": [{
                  "id": "call_enter_t50",
                  "name": "run_command",
                  "args": {
                      "CommandLine": json.dumps(
                          "make -f .workflow/state/Makefile commit FROM=T45"
                          " APPROVED=1"
                      )
                  },
              }],
          },
      ]
      _write_transcript(transcript_path, steps)
      record_gate_entry(state_dir, "T45", "T50", transcript_path=transcript_path)

      steps.append(
          {"step_index": 3, "type": "USER_INPUT", "content": "Commit approved."}
      )
      _write_transcript(transcript_path, steps)

      gate_file = os.path.join(state_dir, "gate_entry.json")
      with open(gate_file, "rb") as f:
        before_bytes = f.read()

      bundled_cmd = (
          "git commit -F .workflow/state/50_commit_msg.txt && "
          "make -f .workflow/state/Makefile push APPROVED=1"
      )
      denied = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": bundled_cmd},
          },
      })
      self.assertEqual(denied["decision"], "deny", denied)
      self.assertIn("SCAR-PROC-0102", denied["reason"])
      self.assertIn("separate shell calls", denied["reason"].lower())
      self.assertNotIn(
          "wait for explicit human approval", denied["reason"].lower()
      )
      with open(gate_file, "rb") as f:
        self.assertEqual(f.read(), before_bytes)

      steps.append({
          "step_index": 4,
          "type": "PLANNER_RESPONSE",
          "content": "Trying commit and push.",
          "tool_calls": [{
              "id": "call_denied_git_bundle",
              "name": "run_command",
              "args": {"CommandLine": json.dumps(bundled_cmd)},
          }],
      })
      _write_transcript(transcript_path, steps)

      commit_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "git commit -F .workflow/state/50_commit_msg.txt"
                  )
              },
          },
      })
      self.assertEqual(commit_res["decision"], "force_ask", commit_res)

      push_adv_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile push APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(push_adv_res["decision"], "allow", push_adv_res)

  def test_stage_reference_manuals_remind_separate_shell_calls_within_skill_budget(
      self,
  ):
    """GH-316 Scenario 4: Manuals 05, 06, and 07 remind separate shell calls while SKILL.md stays within budget."""
    refs_dir = os.path.join(REPO_ROOT, "skills", "makeflow", "references")
    with open(
        os.path.join(refs_dir, "05_pre_commit_hygiene.md"),
        "r",
        encoding="utf-8",
    ) as f:
      ref05 = f.read()
    with open(
        os.path.join(refs_dir, "06_clean_commit_and_pr.md"),
        "r",
        encoding="utf-8",
    ) as f:
      ref06 = f.read()
    with open(
        os.path.join(refs_dir, "07_ci_and_bot_triage.md"),
        "r",
        encoding="utf-8",
    ) as f:
      ref07 = f.read()

    self.assertIn("separate shell calls", ref05.lower())
    self.assertIn("separate shell calls", ref06.lower())
    sec2_idx = ref07.index("## 2. Target 75: Ready to Land Gate")
    sec3_idx = ref07.index("## 3. Target 80: Merge and Branch Cleanup")
    self.assertIn("own shell call", ref07[sec2_idx:sec3_idx].lower())
    self.assertIn("separate shell calls", ref07[sec3_idx:].lower())

    skill_path = os.path.join(REPO_ROOT, "skills", "makeflow", "SKILL.md")
    self.assertLessEqual(os.path.getsize(skill_path), 24576)

  def test_explicit_from_recovery_table_and_helpers_derived_from_targets_config(
      self,
  ):
    """GH-341 Slice 1: Recovery transition sets and helpers derive cleanly from TARGETS_CONFIG."""
    import lib.guards.turn_boundary as tb

    self.assertFalse(hasattr(tb, "_NON_INIT_PREDECESSORS"))
    self.assertFalse(hasattr(tb, "_PAUSE_GATE_ONLY_EXIT_TARGETS"))

    expected_overloaded = frozenset({
        ("T40", "T30"),
        ("T45", "T30"),
        ("T50", "T30"),
        ("T60", "T30"),
        ("T70", "T30"),
        ("T75", "T30"),
        ("T75", "T70"),
        ("T80", "T30"),
        ("T80", "T60"),
        ("T80", "T70"),
    })
    expected_non_ambiguous_rewinds = frozenset({
        ("T20", "T15"),
        ("T30", "T20"),
        ("T30", "T15"),
        ("T40", "T20"),
        ("T42", "T20"),
        ("T42", "T15"),
        ("T45", "T20"),
        ("T60", "T40"),
        ("T75", "T40"),
        ("T80", "T40"),
    })
    self.assertEqual(
        tb.EXPLICIT_FROM_RECOVERY_TRANSITIONS, expected_overloaded
    )
    self.assertEqual(
        tb.RECOVERY_TRANSITIONS,
        expected_overloaded | expected_non_ambiguous_rewinds,
    )
    self.assertEqual(
        tb._TARGET_TO_MAKE_GOAL.get("T90"), "codified-scars-consolidated"
    )

    expected_goals = {
        "T30": "implementation-diff",
        "T60": "push",
        "T70": "bot-quiescence",
    }
    for src_t, dst_t in sorted(expected_overloaded):
      with self.subTest(overloaded=(src_t, dst_t)):
        self.assertTrue(
            tb.is_from_omitted_recovery_transition(src_t, dst_t, True)
        )
        self.assertFalse(
            tb.is_from_omitted_recovery_transition(src_t, dst_t, False)
        )
        msg = tb.format_missing_from_recovery_message(src_t, dst_t)
        self.assertIn(f"FROM={src_t}", msg)
        self.assertIn(
            f"make -f .workflow/state/Makefile {expected_goals[dst_t]}"
            f" FROM={src_t}",
            msg,
        )

    for src_t, dst_t in sorted(expected_non_ambiguous_rewinds):
      with self.subTest(non_ambiguous_rewind=(src_t, dst_t)):
        self.assertFalse(
            tb.is_from_omitted_recovery_transition(src_t, dst_t, True)
        )

    for src_t, dst_t in (
        ("T20", "T30"),
        ("T42", "T30"),
        ("T45", "T50"),
        ("T50", "T60"),
        ("T50", "T70"),
        ("T60", "T70"),
        ("T75", "T80"),
        ("T00", "T30"),
        ("T00", "T60"),
        ("T00", "T70"),
    ):
      with self.subTest(forward_or_resume=(src_t, dst_t)):
        self.assertFalse(
            tb.is_from_omitted_recovery_transition(src_t, dst_t, True)
        )

  def test_unapproved_from_omitted_bundles_classified_across_five_disk_states(
      self,
  ):
    """GH-341 Slice 1: Unapproved FROM-omitted exit bundles classify as exit_and_chained across all 5 disk states."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        classify_bundled_pause_gate_violation,
        clear_gate_entry,
        extract_advance_target_calls,
        record_gate_entry,
    )

    unapproved_bundles = (
        (
            "t30_to_t20_nbo2",
            "make -f .workflow/state/Makefile implementation-diff && "
            "make -f .workflow/state/Makefile approved-plan",
            "T30",
        ),
        (
            "t50_to_t60_unapproved",
            "make -f .workflow/state/Makefile commit && "
            "make -f .workflow/state/Makefile push",
            "T50",
        ),
        (
            "t60_to_t70_unapproved",
            "make -f .workflow/state/Makefile push && "
            "make -f .workflow/state/Makefile bot-quiescence",
            "T60",
        ),
        (
            "t70_to_t75_unapproved",
            "make -f .workflow/state/Makefile bot-quiescence && "
            "make -f .workflow/state/Makefile ready-to-land",
            "T70",
        ),
        (
            "t80_to_t90_unapproved",
            "make -f .workflow/state/Makefile land && "
            "make -f .workflow/state/Makefile codified-scars-consolidated",
            "T80",
        ),
    )

    explicit_from_chains = (
        (
            "explicit_from_t70_t30_t40",
            "make -f .workflow/state/Makefile implementation-diff FROM=T70 && "
            "make -f .workflow/state/Makefile adversarial-review",
        ),
        (
            "explicit_from_t80_t70_t75",
            "make -f .workflow/state/Makefile bot-quiescence FROM=T80 && "
            "make -f .workflow/state/Makefile ready-to-land",
        ),
    )

    def _apply_disk_state(state_dir, mode):
      active_path = os.path.join(state_dir, "active_target.json")
      if os.path.exists(active_path):
        os.unlink(active_path)
      clear_gate_entry(state_dir)
      if mode == "mutated":
        ActiveStateStore(state_dir).save(
            ActiveTargetState(target="T40", status="ACTIVE")
        )
        record_gate_entry(state_dir, "T40", "T45")
      elif mode == "advanced":
        ActiveStateStore(state_dir).save(
            ActiveTargetState(target="T80", status="ACTIVE")
        )
        record_gate_entry(state_dir, "T70", "T75")
      elif mode == "rewound":
        ActiveStateStore(state_dir).save(
            ActiveTargetState(target="T15", status="ACTIVE")
        )
        record_gate_entry(state_dir, "T15", "T20")
      elif mode == "completed":
        ActiveStateStore(state_dir).save(
            ActiveTargetState(target="T90", status="COMPLETE")
        )
      elif mode == "absent":
        pass

    five_states = ("mutated", "advanced", "rewound", "completed", "absent")
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)

      for mode in five_states:
        _apply_disk_state(state_dir, mode)
        eff_dir = "" if mode == "absent" else state_dir
        for label, cmd, expected_next in unapproved_bundles:
          with self.subTest(disk_state=mode, bundle=label):
            tc = {
                "id": f"call_{mode}_{label}",
                "name": "run_command",
                "args": {"CommandLine": cmd},
            }
            adv_calls = extract_advance_target_calls(
                [tc], default_state_dir=eff_dir
            )
            violation = classify_bundled_pause_gate_violation(adv_calls)
            self.assertIsNotNone(violation)
            self.assertEqual(violation[0], "exit_and_chained")
            self.assertEqual(violation[2], expected_next)

            res = evaluate_tool_call({
                "workspacePaths": [ws_dir],
                "toolCall": tc,
            })
            self.assertEqual(res["decision"], "deny", res)
            self.assertIn("SCAR-PROC-0102", res["reason"])

        for label, cmd in explicit_from_chains:
          with self.subTest(disk_state=mode, explicit_chain=label):
            tc = {
                "id": f"call_{mode}_{label}",
                "name": "run_command",
                "args": {"CommandLine": cmd},
            }
            adv_calls = extract_advance_target_calls(
                [tc], default_state_dir=eff_dir
            )
            self.assertIsNone(classify_bundled_pause_gate_violation(adv_calls))

  def test_transcript_replay_invariants_hold_across_five_disk_states(self):
    """GH-341 / GH-339 Slice 1: Transcript replay stays invariant across mutated, advanced, rewound, completed, and absent disk states."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        _pause_gate_entered_in_turn,
        clear_gate_entry,
        detect_latest_target,
        evaluate_advance_target_turn_boundary,
        evaluate_command_turn_boundary,
        record_gate_entry,
    )

    denied_unapproved_t30_step = {
        "step_index": 3,
        "type": "PLANNER_RESPONSE",
        "content": "Trying unapproved T30+T20 bundle.",
        "tool_calls": [{
            "id": "call_denied_t30_t20",
            "name": "run_command",
            "args": {
                "CommandLine": json.dumps(
                    "make -f .workflow/state/Makefile implementation-diff && "
                    "make -f .workflow/state/Makefile approved-plan"
                )
            },
        }],
    }
    denied_unapproved_t70_step = {
        "step_index": 4,
        "type": "PLANNER_RESPONSE",
        "content": "Trying unapproved T70+T90 bundle.",
        "tool_calls": [{
            "id": "call_denied_t70_t90",
            "name": "run_command",
            "args": {
                "CommandLine": json.dumps(
                    "make -f .workflow/state/Makefile bot-quiescence && "
                    "make -f .workflow/state/Makefile codified-scars-consolidated"
                )
            },
        }],
    }
    denied_unapproved_t60_step = {
        "step_index": 5,
        "type": "PLANNER_RESPONSE",
        "content": "Trying unapproved T60+T70 bundle.",
        "tool_calls": [{
            "id": "call_denied_t60_t70",
            "name": "run_command",
            "args": {
                "CommandLine": json.dumps(
                    "make -f .workflow/state/Makefile push && "
                    "make -f .workflow/state/Makefile bot-quiescence"
                )
            },
        }],
    }
    same_turn_t50_steps = [
        {"step_index": 1, "type": "USER_INPUT", "content": "Review approved."},
        {
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "content": "Entering T50.",
            "tool_calls": [{
                "id": "call_enter_t50",
                "name": "run_command",
                "args": {
                    "CommandLine": json.dumps(
                        "make -f .workflow/state/Makefile commit FROM=T45"
                        " APPROVED=1"
                    )
                },
            }],
        },
        denied_unapproved_t30_step,
        denied_unapproved_t70_step,
        denied_unapproved_t60_step,
    ]

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(transcript_path, same_turn_t50_steps)

      def _configure_state(mode):
        active_path = os.path.join(state_dir, "active_target.json")
        if os.path.exists(active_path):
          os.unlink(active_path)
        clear_gate_entry(state_dir)
        if mode == "mutated":
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target="T70", status="ACTIVE")
          )
          record_gate_entry(
              state_dir, "T40", "T45", transcript_path=transcript_path
          )
          return state_dir
        if mode == "advanced":
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target="T80", status="ACTIVE")
          )
          record_gate_entry(
              state_dir, "T70", "T75", transcript_path=transcript_path
          )
          return state_dir
        if mode == "rewound":
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target="T15", status="ACTIVE")
          )
          record_gate_entry(
              state_dir, "T15", "T20", transcript_path=transcript_path
          )
          return state_dir
        if mode == "completed":
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target="T90", status="COMPLETE")
          )
          return state_dir
        return None

      for mode in ("mutated", "advanced", "rewound", "completed", "absent"):
        with self.subTest(replay_disk_state=mode):
          eff_state_dir = _configure_state(mode)
          eff_str = eff_state_dir or ""

          # Denied bundles must never spoof T20/T90/T70 or advance latest target past T50
          self.assertEqual(
              detect_latest_target(same_turn_t50_steps, state_dir=eff_state_dir),
              "T50",
          )
          self.assertFalse(
              step_enters_gate(
                  denied_unapproved_t30_step, "T20", default_state_dir=eff_str
              )
          )
          self.assertFalse(
              step_enters_gate(
                  denied_unapproved_t60_step, "T60", default_state_dir=eff_str
              )
          )
          self.assertEqual(
              _pause_gate_entered_in_turn(
                  same_turn_t50_steps[1:], default_state_dir=eff_str
              ),
              "T50",
          )
          # Same-turn T50 exit and git commit must stay blocked (zero bypass, zero COMPLETE leak)
          ok_adv, reason_adv = evaluate_advance_target_turn_boundary(
              "T50", "T60", transcript_path, state_dir=eff_state_dir
          )
          self.assertFalse(ok_adv)
          self.assertIn("SCAR-PROC-0102", reason_adv)

          ok_cmd, reason_cmd = evaluate_command_turn_boundary(
              "T50", transcript_path, state_dir=eff_state_dir
          )
          self.assertFalse(ok_cmd)
          self.assertIn("SCAR-PROC-0102", reason_cmd)

          # Empty-transcript replay on COMPLETE disk state must never leak T90 into detect_latest_target
          if mode == "completed":
            self.assertEqual(
                detect_latest_target(
                    [denied_unapproved_t70_step], state_dir=eff_state_dir
                ),
                "",
            )

  def test_pre_tool_guard_denies_standalone_from_omitted_overloaded_recovery_edges(
      self,
  ):
    """GH-341 Slice 2: PreToolUse denies all 9 FROM-omitted overloaded recovery edges without mutating gate_entry.json."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import (
        EXPLICIT_FROM_RECOVERY_TRANSITIONS,
        PAUSE_GATE_TARGETS,
        clear_gate_entry,
        record_gate_entry,
    )

    dst_goals = {
        "T15": "archaeology-verified",
        "T20": "approved-plan",
        "T30": "implementation-diff",
        "T40": "adversarial-review",
        "T50": "commit",
        "T60": "push",
        "T70": "bot-quiescence",
        "T80": "land",
    }

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [{"step_index": 1, "type": "USER_INPUT", "content": "Approved."}],
      )
      gate_file = os.path.join(state_dir, "gate_entry.json")

      # 1. All 9 overloaded recovery edges deny when FROM= is omitted and preserve gate_entry.json
      for src_t, dst_t in sorted(EXPLICIT_FROM_RECOVERY_TRANSITIONS):
        goal = dst_goals[dst_t]
        for label, cmd in (
            ("make", f"make -f .workflow/state/Makefile {goal}"),
            ("cli", f"python3 scripts/workflow_gates.py advance --to {goal}"),
        ):
          with self.subTest(overloaded_deny=(src_t, dst_t, label)):
            ActiveStateStore(state_dir).save(
                ActiveTargetState(target=src_t, status="ACTIVE")
            )
            clear_gate_entry(state_dir)
            if src_t in PAUSE_GATE_TARGETS:
              record_gate_entry(
                  state_dir, "T40", src_t, transcript_path=transcript_path
              )
              with open(gate_file, "rb") as f:
                before_bytes = f.read()
            else:
              before_bytes = None

            res = evaluate_tool_call({
                "transcriptPath": transcript_path,
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
            })
            self.assertEqual(res["decision"], "deny", res)
            self.assertIn(f"FROM={src_t}", res["reason"])
            self.assertIn(
                f"make -f .workflow/state/Makefile {goal} FROM={src_t}",
                res["reason"],
            )
            if before_bytes is not None:
              self.assertTrue(os.path.isfile(gate_file))
              with open(gate_file, "rb") as f:
                self.assertEqual(f.read(), before_bytes)
            else:
              self.assertFalse(os.path.exists(gate_file))

        # 2. Explicit FROM=<src> on the exact same overloaded recovery edge succeeds
        with self.subTest(overloaded_explicit=(src_t, dst_t)):
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target=src_t, status="ACTIVE")
          )
          clear_gate_entry(state_dir)
          res_ok = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          f"make -f .workflow/state/Makefile {goal} FROM={src_t}"
                      )
                  },
              },
          })
          self.assertEqual(res_ok["decision"], "allow", res_ok)

          # MCP call with explicit currentTarget remains allowed
          mcp_ok = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "call_mcp_tool",
                  "args": {
                      "ToolName": "workflow_advance_target",
                      "Arguments": {
                          "currentTarget": src_t,
                          "nextTarget": dst_t,
                          "workspaceDir": ws_dir,
                      },
                  },
              },
          })
          self.assertEqual(mcp_ok["decision"], "allow", mcp_ok)

      # 3. Non-ambiguous rewinds with FROM= omitted remain allowed
      for src_t, dst_t in (
          ("T20", "T15"),
          ("T30", "T20"),
          ("T30", "T15"),
          ("T42", "T20"),
          ("T42", "T15"),
          ("T60", "T40"),
          ("T75", "T40"),
          ("T80", "T40"),
      ):
        with self.subTest(non_ambiguous_rewind=(src_t, dst_t)):
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target=src_t, status="ACTIVE")
          )
          clear_gate_entry(state_dir)
          res_rewind = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          f"make -f .workflow/state/Makefile {dst_goals[dst_t]}"
                      )
                  },
              },
          })
          self.assertEqual(res_rewind["decision"], "allow", res_rewind)

      # 4. Standalone forward pause-gate exits after human approval remain allowed with FROM= omitted
      for src_t, dst_t in (
          ("T20", "T30"),
          ("T42", "T30"),
          ("T45", "T50"),
          ("T50", "T60"),
          ("T50", "T70"),
          ("T60", "T70"),
          ("T75", "T80"),
      ):
        with self.subTest(forward_exit=(src_t, dst_t)):
          ActiveStateStore(state_dir).save(
              ActiveTargetState(target=src_t, status="ACTIVE")
          )
          clear_gate_entry(state_dir)
          res_fwd = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          f"make -f .workflow/state/Makefile {dst_goals[dst_t]}"
                          " APPROVED=1"
                      )
                  },
              },
          })
          self.assertEqual(res_fwd["decision"], "allow", res_fwd)

      # 5. Standalone T00 session resume remains allowed with FROM= omitted
      active_path = os.path.join(state_dir, "active_target.json")
      if os.path.exists(active_path):
        os.unlink(active_path)
      for goal in ("implementation-diff", "push", "bot-quiescence"):
        with self.subTest(t00_resume=goal):
          if os.path.exists(active_path):
            os.unlink(active_path)
          clear_gate_entry(state_dir)
          res_t00 = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": f"make -f .workflow/state/Makefile {goal}"
                  },
              },
          })
          self.assertEqual(res_t00["decision"], "allow", res_t00)

  def test_pre_tool_guard_blocks_git_stash_mutations_and_autostash_with_scar_git_31(
      self,
  ):
    """Verifies PreToolUse blocks git stash mutations and --autostash with SCAR-GIT-0031 while allowing list/show (GH-379)."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      for blocked_cmd in (
          "git stash",
          "git stash -u",
          "git stash -m list",
          "git stash push -m wip",
          "git stash save wip",
          "git stash pop",
          "git stash apply",
          "git rebase --autostash main",
          "git pull --autostash",
          "git merge --autostash main",
          "git -c rebase.autoStash=true rebase main",
      ):
        with self.subTest(blocked_cmd=blocked_cmd):
          res = evaluate_tool_call({
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": blocked_cmd},
              },
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("SCAR-GIT-0031", res.get("reason", ""))
          self.assertIn("worktree", res.get("reason", "").lower())

      for allowed_cmd in (
          "git stash list",
          "git stash list --stat",
          "git stash show",
          "git stash show -p stash@{0}",
      ):
        with self.subTest(allowed_cmd=allowed_cmd):
          res = evaluate_tool_call({
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": allowed_cmd},
              },
          })
          self.assertEqual(res["decision"], "allow", res)

  def test_target90_finish_requires_release_ask_question_unless_opted_out(self):
    """GH-402: PreToolUse gates make finish on post-T90 release ask_question unless opted out."""
    from lib.active_state import ActiveStateStore, ActiveTargetState

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # Step 1: Enter T90 via codified-scars-consolidated and record T90 entry
      _write_transcript(
          transcript_path,
          [
              {"step_index": 5, "type": "USER_INPUT", "content": "Land PR"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering Target 90.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": (
                                  "make -f .workflow/state/Makefile"
                                  " codified-scars-consolidated"
                              )
                          },
                      }
                  ],
              },
          ],
      )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T80",
              target_name="land",
              previous_target="T75",
              status="ACTIVE",
              ticket_id="GH-402",
          )
      )
      res_enter = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile"
                      " codified-scars-consolidated"
                  )
              },
          },
      })
      self.assertEqual(res_enter["decision"], "allow", res_enter)
      entry = read_gate_entry(state_dir)
      self.assertIsNotNone(entry)
      self.assertEqual(entry.get("gate"), "T90")
      self.assertEqual(entry.get("entryStepIndex"), 6)

      # Simulate state_machine advancing active_target to T90
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="codified-scars-consolidated",
              previous_target="T80",
              status="ACTIVE",
              ticket_id="GH-402",
          )
      )

      # ask_question must remain allowed at Target 90 (not a pause gate) when options are described
      _write_transcript(
          transcript_path,
          [
              {"step_index": 5, "type": "USER_INPUT", "content": "Land PR"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering Target 90.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": (
                                  "make -f .workflow/state/Makefile"
                                  " codified-scars-consolidated"
                              )
                          },
                      }
                  ],
              },
              {
                  "step_index": 7,
                  "type": "PLANNER_RESPONSE",
                  "content": (
                      "Release options: Unreleased keeps changes pending; patch,"
                      " minor, or major cuts a versioned release."
                  ),
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Should we cut a SemVer release?",
                                      "options": ["Unreleased", "patch", "minor", "major"],
                                  }
                              ]
                          },
                      }
                  ],
              },
          ],
      )
      res_ask = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "ask_question",
              "args": {
                  "questions": [
                      {
                          "question": "Should we cut a SemVer release?",
                          "options": ["Unreleased", "patch", "minor", "major"],
                      }
                  ]
              },
          },
      })
      self.assertEqual(res_ask["decision"], "allow", res_ask)

      # make finish and workflow_gates advance --to T90 --complete denied without prompt
      for finish_cmd in (
          "make -f .workflow/state/Makefile finish",
          "python3 scripts/workflow_gates.py advance --to T90 --complete",
      ):
        with self.subTest(blocked_finish=finish_cmd):
          res_block = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": finish_cmd},
              },
          })
          self.assertEqual(res_block["decision"], "deny", res_block)
          self.assertIn("SCAR-HCI-0008", res_block.get("reason", ""))
          self.assertIn(
              "TARGET90_RELEASE_PROMPT_REQUIRED", res_block.get("reason", "")
          )

      # Unrelated ask_question (e.g. scar dismissal) does NOT satisfy release prompt
      _write_transcript(
          transcript_path,
          [
              {"step_index": 5, "type": "USER_INPUT", "content": "Land PR"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering T90.",
              },
              {
                  "step_index": 7,
                  "type": "PLANNER_RESPONSE",
                  "content": "Dismiss candidate?",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Dismiss scar candidate?",
                                      "options": ["Yes, dismiss", "No, save"],
                                  }
                              ]
                          },
                      }
                  ],
              },
              {"step_index": 8, "type": "GENERIC", "content": "A1: Yes, dismiss"},
          ],
      )
      res_unrelated = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "make -f .workflow/state/Makefile finish"},
          },
      })
      self.assertEqual(res_unrelated["decision"], "deny", res_unrelated)
      self.assertIn(
          "TARGET90_RELEASE_PROMPT_REQUIRED", res_unrelated.get("reason", "")
      )

      # Release ask_question followed by completed response allows make finish
      _write_transcript(
          transcript_path,
          [
              {"step_index": 5, "type": "USER_INPUT", "content": "Land PR"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering T90.",
              },
              {
                  "step_index": 9,
                  "type": "PLANNER_RESPONSE",
                  "content": "Ready to choose release version.",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Cut a SemVer release?",
                                      "options": [
                                          "(Recommended) Keep under Unreleased",
                                          "patch release",
                                          "minor release",
                                          "major release",
                                      ],
                                  }
                              ]
                          },
                      }
                  ],
              },
              {
                  "step_index": 10,
                  "type": "GENERIC",
                  "content": "A1: (Recommended) Keep under Unreleased",
              },
          ],
      )
      res_allow = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "make -f .workflow/state/Makefile finish"},
          },
      })
      self.assertEqual(res_allow["decision"], "allow", res_allow)

      # Config opt-out (release.promptOnFinish=false) allows make finish without prompt
      _write_transcript(
          transcript_path,
          [
              {"step_index": 5, "type": "USER_INPUT", "content": "Land PR"},
              {"step_index": 6, "type": "PLANNER_RESPONSE", "content": "T90"},
          ],
      )
      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"release": {"promptOnFinish": False}}, fh)
      res_optout = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "make -f .workflow/state/Makefile finish"},
          },
      })
      self.assertEqual(res_optout["decision"], "allow", res_optout)

  def test_target90_release_gate_blocks_direct_t80_finish_system_user_input_and_denied_ask(
      self,
  ):
    """GH-402 Round 1 remediation: blocks direct T80->T90 finish, SYSTEM USER_INPUT, and denied ask_question."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import record_t90_entry

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # 1. Direct T80 -> T90 --complete without codified-scars-consolidated must STILL require release prompt
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T80",
              target_name="land",
              previous_target="T75",
              status="ACTIVE",
              ticket_id="GH-402",
          )
      )
      _write_transcript(
          transcript_path,
          [
              {"step_index": 3, "type": "USER_INPUT", "content": "Merge PR"},
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Landing.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": "make -f .workflow/state/Makefile land APPROVED=1"
                          },
                      }
                  ],
              },
              {"step_index": 5, "type": "GENERIC", "content": "SUCCESS"},
          ],
      )
      res_t80_direct = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "make -f .workflow/state/Makefile finish"},
          },
      })
      self.assertEqual(res_t80_direct["decision"], "deny", res_t80_direct)
      self.assertIn(
          "TARGET90_RELEASE_PROMPT_REQUIRED", res_t80_direct.get("reason", "")
      )

      # 2. At T90, denied ask_question ([SCAR-ID:]) + SYSTEM USER_INPUT + later unrelated GENERIC must be denied
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="codified-scars-consolidated",
              previous_target="T80",
              status="ACTIVE",
              ticket_id="GH-402",
          )
      )
      record_t90_entry(state_dir, "T80", transcript_path=transcript_path)
      _write_transcript(
          transcript_path,
          [
              {"step_index": 5, "type": "GENERIC", "content": "Entered T90"},
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Release?",
                                      "options": ["Unreleased", "patch", "minor", "major"],
                                  }
                              ]
                          },
                      }
                  ],
              },
              {
                  "step_index": 7,
                  "type": "GENERIC",
                  "content": "[SCAR-ID: HCI-0008] ASK_QUESTION_WITHOUT_CHAT_CONTEXT\nTRIGGER (THIS): Denied.",
              },
              {
                  "step_index": 8,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Reminder: check tasks.",
              },
              {
                  "step_index": 9,
                  "type": "PLANNER_RESPONSE",
                  "content": "Reading unrelated file.",
                  "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/x.py"}}],
              },
              {"step_index": 10, "type": "GENERIC", "content": "unrelated ok"},
          ],
      )
      res_spoofed = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "make -f .workflow/state/Makefile finish"},
          },
      })
      self.assertEqual(res_spoofed["decision"], "deny", res_spoofed)
      self.assertIn(
          "TARGET90_RELEASE_PROMPT_REQUIRED", res_spoofed.get("reason", "")
      )

  def test_output_limit_guard_enforces_three_modes_sql_limit_and_precedence_scar_tool_16(
      self,
  ):
    """GH-521: PreToolUse enforces approve/reason/strict SCAR-TOOL-0016 modes and deny > force_ask precedence."""
    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(cfg_path), exist_ok=True)

      # 1. Default approve mode: unapproved limits denied with exact SCAR-TOOL-0016 reflex
      _write_transcript(
          transcript_path,
          [
              {
                  "step_index": 1,
                  "type": "USER_INPUT",
                  "content": "CI failed in the last 5 minutes, check all open issues.",
              }
          ],
      )
      for tool_name, cmd in (
          ("run_command", "gh issue list --state open --limit 50"),
          ("bash", 'gh pr list | bash -c "head -n 20"'),
          ("run_command", "git log --decorate -n 10 --oneline"),
          ("run_command", 'sqlite3 app_test.db "SELECT * FROM scars LIMIT 50"'),
          ("run_command", 'sqlite3 app_test.db "SELECT id FROM scars LIMIT 1"'),
      ):
        with self.subTest(tool_name=tool_name, cmd=cmd):
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": tool_name,
                  "args": {"CommandLine": cmd},
              },
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("[SCAR-ID: TOOL-0016]", res.get("reason", ""))
          self.assertIn(
              "ARBITRARY_OUTPUT_LIMIT_BLOCKED", res.get("reason", "")
          )

      # 2. Targeted filters, standalone file reads, counts, and real Makeflow scripts allowed
      for safe_cmd in (
          'gh issue list --search "SCAR-TOOL-0016"',
          "git log --oneline HEAD..origin/main",
          "tail -n 50 multi_gigabyte_logfile.log",
          "cat data.csv | tail -n +2",
          'sqlite3 app_test.db "SELECT COUNT(*) FROM scars"',
          "python3 scripts/workflow_gates.py --repo-root . git-ancestry",
      ):
        with self.subTest(safe_cmd=safe_cmd):
          res = evaluate_tool_call({
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": safe_cmd},
              },
          })
          self.assertEqual(res["decision"], "allow", res)

      # 3. Precedence: DB deny > Git deny > SCAR-TOOL-0016 deny > force_ask
      res_db_deny = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": 'sqlite3 prod.db "SELECT * FROM users LIMIT 50"'
              },
          },
      })
      self.assertEqual(res_db_deny["decision"], "deny", res_db_deny)
      self.assertNotIn("ARBITRARY_OUTPUT_LIMIT_BLOCKED", res_db_deny.get("reason", ""))

      res_git_deny = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git reset --hard | head -n 5"},
          },
      })
      self.assertEqual(res_git_deny["decision"], "deny", res_git_deny)
      self.assertIn("git reset --hard", res_git_deny.get("reason", ""))

      res_push_pipe = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git push origin main | head -n 5"},
          },
      })
      self.assertEqual(res_push_pipe["decision"], "deny", res_push_pipe)
      self.assertIn("[SCAR-ID: TOOL-0016]", res_push_pipe.get("reason", ""))
      self.assertIn(
          "ARBITRARY_OUTPUT_LIMIT_BLOCKED", res_push_pipe.get("reason", "")
      )

      # 4. Default approve mode: valid MAKEFLOW_LIMIT_REASON escalates to force_ask; trivial stays deny
      cmd_justified = (
          'MAKEFLOW_LIMIT_REASON="4.2GB log file measured, reading last 50 errors"'
          " grep ERROR app.log | tail -n 50"
      )
      res_ask = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": cmd_justified},
          },
      })
      self.assertEqual(res_ask["decision"], "force_ask", res_ask)
      self.assertIn("SCAR-TOOL-0016", res_ask.get("reason", ""))
      self.assertIn(
          "4.2GB log file measured, reading last 50 errors",
          res_ask.get("reason", ""),
      )
      self.assertIn("M of N", res_ask.get("reason", ""))

      res_trivial = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": 'MAKEFLOW_LIMIT_REASON="because" gh issue list --limit 20'
              },
          },
      })
      self.assertEqual(res_trivial["decision"], "deny", res_trivial)
      self.assertIn("[SCAR-ID: TOOL-0016]", res_trivial.get("reason", ""))

      # 5. Unattended reason mode: requires turn-local bump or volume check before allowing
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"outputLimitMode": "reason"}}, fh)

      res_preattach = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": cmd_justified},
          },
      })
      self.assertEqual(res_preattach["decision"], "deny", res_preattach)
      self.assertIn("[SCAR-ID: TOOL-0016]", res_preattach.get("reason", ""))

      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Inspect errors."},
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "[SCAR-ID: TOOL-0016] ARBITRARY_OUTPUT_LIMIT_BLOCKED",
              },
          ],
      )
      res_reason_allow = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": cmd_justified},
          },
      })
      self.assertEqual(res_reason_allow["decision"], "allow", res_reason_allow)

      # 6. Strict mode: denies even with valid reason and prior bump
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"outputLimitMode": "strict"}}, fh)

      res_strict = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": cmd_justified},
          },
      })
      self.assertEqual(res_strict["decision"], "deny", res_strict)
      self.assertIn("[SCAR-ID: TOOL-0016]", res_strict.get("reason", ""))
      self.assertIn(
          "ARBITRARY_OUTPUT_LIMIT_BLOCKED", res_strict.get("reason", "")
      )

      # 7. NBO-2: Bundling a pause-gate advance call with a SCAR-TOOL-0016 force_ask
      # override is denied and never mutates gate_entry.json before approval.
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"outputLimitMode": "approve"}}, fh)
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      gate_entry_path = os.path.join(state_dir, "gate_entry.json")
      self.assertFalse(os.path.exists(gate_entry_path))
      cmd_bundle_gate = (
          "make -f .workflow/state/Makefile ready-to-land && "
          'MAKEFLOW_LIMIT_REASON="4.2GB log file measured, reading last 50 errors"'
          " grep ERROR app.log | tail -n 50"
      )
      res_bundle_gate = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": cmd_bundle_gate},
          },
      })
      self.assertEqual(res_bundle_gate["decision"], "deny", res_bundle_gate)
      self.assertIn("[SCAR-PROC-0102]", res_bundle_gate.get("reason", ""))
      self.assertFalse(os.path.exists(gate_entry_path))

      # Non-pause-gate advance call + SCAR-TOOL-0016 force_ask must not mutate gate_entry.json
      cmd_bundle_non_gate = (
          "make -f .workflow/state/Makefile adversarial-review && "
          'MAKEFLOW_LIMIT_REASON="4.2GB log file measured, reading last 50 errors"'
          " grep ERROR app.log | tail -n 50"
      )
      res_bundle_non_gate = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": cmd_bundle_non_gate},
          },
      })
      self.assertEqual(
          res_bundle_non_gate["decision"], "force_ask", res_bundle_non_gate
      )
      self.assertFalse(os.path.exists(gate_entry_path))


class TestSyncPlanTurnBoundaryAndMirrorArtifact(unittest.TestCase):
  """Tests sync-plan entry-card turn-boundary guards and review.mirrorArtifact: false (GH-609)."""

  def test_shell_command_writes_entry_card_detects_sync_plan_invocations(self):
    """make sync-plan and workflow_gates.py sync-plan count as 20_plan.md writers."""
    from lib.guards.turn_boundary import _shell_command_writes_entry_card

    self.assertTrue(
        _shell_command_writes_entry_card(
            "make -f .workflow/state/Makefile sync-plan SRC=/home/user/.gemini/brain/abc/plan.md",
            ("20_plan.md",),
        )
    )
    self.assertTrue(
        _shell_command_writes_entry_card(
            "gmake -C .workflow/state sync-plan SRC=/brain/plan.md",
            ("20_plan.md",),
        )
    )
    self.assertTrue(
        _shell_command_writes_entry_card(
            "python3 scripts/workflow_gates.py --repo-root . sync-plan --src /brain/plan.md",
            ("20_plan.md",),
        )
    )
    # Non-sync-plan check-plan or unrelated Makefile does not spoof entry-card write
    self.assertFalse(
        _shell_command_writes_entry_card(
            "make -f .workflow/state/Makefile check-plan",
            ("20_plan.md",),
        )
    )
    self.assertFalse(
        _shell_command_writes_entry_card(
            "make sync-plan SRC=/brain/plan.md",
            ("20_plan.md",),
        )
    )
    # Unrelated entry card list does not match sync-plan
    self.assertFalse(
        _shell_command_writes_entry_card(
            "make -f .workflow/state/Makefile sync-plan SRC=/brain/plan.md",
            ("50_commit_msg.txt",),
        )
    )

  def test_sync_plan_allowed_and_enforces_same_turn_ask_question_and_t20_exit_guards(
      self,
  ):
    """sync-plan passes PreToolUse, then blocks same-turn ask_question (SCAR-PROC-0161) and T20->T30 (SCAR-PROC-0102)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "ws")
      brain_dir = os.path.join(tmpdir, "brain")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      os.makedirs(brain_dir)
      brain_plan = os.path.join(brain_dir, "plan.md")
      transcript_path = os.path.join(brain_dir, "transcript.jsonl")

      _write_transcript(
          transcript_path,
          [{"step_index": 1, "type": "USER_INPUT", "content": "Start GH-609"}],
      )

      # 1. write_file(<brain>/plan.md) and make sync-plan are allowed cleanly
      write_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": brain_plan, "Content": "# Plan"},
          },
      })
      self.assertEqual(write_res["decision"], "allow", write_res)

      sync_cmd = (
          f"make -f .workflow/state/Makefile sync-plan SRC={brain_plan}"
      )
      sync_res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": sync_cmd},
          },
      })
      self.assertEqual(sync_res["decision"], "allow", sync_res)

      # Baseline non-vacuity check (SCAR-TEST-0050): without sync-plan entry-card write,
      # both ask_question (with fresh chat context) and T20 -> T30 exit evaluate to allow.
      ask_payload = {
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "ask_question",
              "args": {
                  "questions": [
                      {"question": "Pick option", "options": ["Option A", "Option B"]}
                  ]
              },
          },
      }
      t20_exit_payload = {
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff FROM=T20 APPROVED=1"
                  )
              },
          },
      }
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Start GH-609"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": "make -f .workflow/state/Makefile check-plan"
                      },
                  }],
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "Comparing Option A and Option B for Target 15 discovery.",
                  "tool_calls": [ask_payload["toolCall"]],
              },
          ],
      )
      self.assertEqual(evaluate_tool_call(ask_payload)["decision"], "allow")
      self.assertEqual(evaluate_tool_call(t20_exit_payload)["decision"], "allow")

      # Record sync-plan in current turn transcript (without pre-seeding gate_entry.json)
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Start GH-609"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {"CommandLine": sync_cmd},
                  }],
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "Comparing Option A and Option B while syncing plan.",
                  "tool_calls": [ask_payload["toolCall"]],
              },
          ],
      )

      # 2. Same-turn ask_question after sync-plan is denied under SCAR-PROC-0161
      ask_res = evaluate_tool_call(ask_payload)
      self.assertEqual(ask_res["decision"], "deny", ask_res)
      self.assertIn("SCAR-PROC-0161", ask_res["reason"])
      self.assertIn("ASK_QUESTION_BUNDLED_WITH_PAUSE_GATE", ask_res["reason"])

      # 3. Same-turn T20 -> T30 after sync-plan without gate_entry.json or human turn is denied
      exit_res = evaluate_tool_call(t20_exit_payload)
      self.assertEqual(exit_res["decision"], "deny", exit_res)
      self.assertIn("SCAR-PROC-0102", exit_res["reason"])
      self.assertIn("in the same autonomous turn that entered T20", exit_res["reason"])

  def test_review_mirror_artifact_false_passes_t45_exit_without_critic_artifact_write(
      self,
  ):
    """Target 45 -> Target 50 passes cleanly when review.mirrorArtifact is false and no critic_review.md mirror occurs."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"review": {"mirrorArtifact": False}}, fh)
      with open(
          os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "round": 1,
                "verdict": "APPROVED",
                "pillars": {
                    "intent": "Intent ok.",
                    "verification": "Verification ok.",
                    "architecture": "Architecture ok.",
                    "blast_radius": "Blast radius ok.",
                    "reviewer_defense": "Reviewer defense ok.",
                    "immune_defenses": "Immune defenses ok.",
                },
                "blockers": [],
                "non_blocking_observations": [],
            },
            fh,
        )

      t45_chat = (
          "Full review report: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md).\n\n"
          "### 1. Intent\nAll ticket requirements met.\n\n"
          "### 2. Verification\nHermetic tests pass.\n\n"
          "### 3. Architecture\nClean separation.\n\n"
          "### 4. Blast Radius\nMinimal scope.\n\n"
          "### 5. Reviewer Defense\nClear Simple English.\n\n"
          "### 6. Immune Defenses & Crash Antibodies\nGuards verified.\n\n"
          "Non-Blocking Observations: None.\n"
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Run critic"},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "",
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile approved-review BLOCKERS=0"
                      )
                  },
              }],
          },
          {
              "step_index": 3,
              "type": "PLANNER_RESPONSE",
              "content": t45_chat,
              "tool_calls": [],
          },
      ]
      from lib.guards.turn_boundary import record_gate_entry

      _write_transcript(transcript_path, steps)
      record_gate_entry(state_dir, "T40", "T45", transcript_path=transcript_path)
      steps.append({"step_index": 4, "type": "USER_INPUT", "content": "Approved."})
      _write_transcript(transcript_path, steps)

      res = evaluate_tool_call({
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(res["decision"], "allow", res)


class TestPreToolUseAlertNotifications(unittest.TestCase):
  """Verifies GH-641 PreToolUse audio alert triggers, suppression rules, and governance parity."""

  def _make_active_workspace(self, tmpdir: str, config_obj=None) -> str:
    ws_dir = os.path.join(tmpdir, "repo")
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    with open(
        os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
    ) as f:
      json.dump(
          {
              "target": "T15",
              "targetName": "archaeology-verified",
              "status": "ACTIVE",
              "complete": False,
              "ticketId": "GH-641",
          },
          f,
      )
    if config_obj is not None:
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(config_obj, f)
    return ws_dir

  def test_pre_tool_guard_registers_alert_sound_in_governance_and_harness_sets(
      self,
  ) -> None:
    """lib/alert_sound.py and lib/guards/alert_policy.py are registered in governance and harness sets."""
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import GOVERNANCE_FILE_RELPATHS

    self.assertIn("lib/alert_sound.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/alert_sound.py", HARNESS_INTERNAL_RELPATHS)
    self.assertIn("lib/guards/alert_policy.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/guards/alert_policy.py", HARNESS_INTERNAL_RELPATHS)

  def test_pre_tool_guard_plays_on_allowed_ask_question_only(
      self,
  ) -> None:
    """Plays detached sound on allowed ask_question only; stays silent on force_ask, deny, and readOnly (GH-839)."""
    import io
    from unittest import mock
    from lib.guards.pre_tool_guard import PreToolGuardScript

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "ding.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      ws_dir = self._make_active_workspace(
          tmpdir,
          config_obj={"notifications": {"soundFile": sound_file}},
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Choose Option A or Option B below.",
                  "tool_calls": [{"name": "ask_question", "args": {}}],
              },
          ],
      )

      spawned = []

      def _fake_popen(argv, **kwargs):
        spawned.append((argv, kwargs))
        return mock.MagicMock()

      with mock.patch("lib.alert_sound.shutil.which", side_effect=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None), \
           mock.patch("lib.alert_sound.subprocess.Popen", side_effect=_fake_popen), \
           mock.patch("lib.alert_sound.sys.platform", "linux"), \
           mock.patch("lib.alert_sound._is_wsl", return_value=False), \
           mock.patch("lib.guards.alert_policy.is_temporary_directory_name", return_value=False), \
           mock.patch.dict(
               os.environ,
               {
                   "MAKEFLOW_DISABLE_TERMINAL_TITLE": "1",
                   "MAKEFILE_WORKFLOW_NOTIFICATIONS_LOG_FILE": "",
               },
               clear=False,
           ):
        os.environ.pop("MAKEFLOW_DISABLE_ALERTS", None)

        # 1. Allowed ask_question plays detached alert and keeps stdout valid JSON
        out = io.StringIO()
        rc = PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "transcriptPath": transcript_path,
                    "toolCall": {"name": "ask_question", "args": {}},
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["decision"], "allow")
        self.assertEqual(len(spawned), 1)
        self.assertTrue(spawned[0][1].get("start_new_session"))

        # 2. force_ask decision (git rebase origin/main) stays silent (GH-839)
        spawned.clear()
        out = io.StringIO()
        rc = PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "transcriptPath": transcript_path,
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": "git rebase origin/main"},
                    },
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["decision"], "force_ask")
        self.assertEqual(spawned, [])

        # 3. Denied command stays silent
        spawned.clear()
        out = io.StringIO()
        rc = PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "transcriptPath": transcript_path,
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": "psql postgres://user@prod/db"},
                    },
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["decision"], "deny")
        self.assertEqual(spawned, [])

        # 4. readOnly=True stays silent even on allowed ask_question
        spawned.clear()
        out = io.StringIO()
        rc = PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "transcriptPath": transcript_path,
                    "readOnly": True,
                    "toolCall": {"name": "ask_question", "args": {}},
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["decision"], "allow")
        self.assertEqual(spawned, [])

  def test_pre_tool_guard_respects_active_ticket_only_and_on_ask_question_toggles(
      self,
  ) -> None:
    """Stays silent when ticket inactive under activeTicketOnly=True or onAskQuestion=False."""
    import io
    from unittest import mock
    from lib.guards.pre_tool_guard import PreToolGuardScript

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "ding.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      inactive_ws = os.path.join(tmpdir, "inactive")
      os.makedirs(os.path.join(inactive_ws, ".workflow"), exist_ok=True)
      with open(
          os.path.join(inactive_ws, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      spawned = []

      def _fake_popen(argv, **kwargs):
        spawned.append((argv, kwargs))
        return mock.MagicMock()

      with mock.patch("lib.alert_sound.shutil.which", side_effect=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None), \
           mock.patch("lib.alert_sound.subprocess.Popen", side_effect=_fake_popen), \
           mock.patch("lib.alert_sound.sys.platform", "linux"), \
           mock.patch("lib.alert_sound._is_wsl", return_value=False), \
           mock.patch("lib.guards.alert_policy.is_temporary_directory_name", return_value=False), \
           mock.patch.dict(
               os.environ,
               {
                   "MAKEFLOW_DISABLE_TERMINAL_TITLE": "1",
                   "MAKEFILE_WORKFLOW_NOTIFICATIONS_LOG_FILE": "",
               },
               clear=False,
           ):
        os.environ.pop("MAKEFLOW_DISABLE_ALERTS", None)

        # Inactive ticket with activeTicketOnly=True -> silent
        out = io.StringIO()
        PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [inactive_ws],
                    "toolCall": {"name": "ask_question", "args": {}},
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(json.loads(out.getvalue())["decision"], "allow")
        self.assertEqual(spawned, [])

        # Inactive ticket with activeTicketOnly=False -> plays
        with open(
            os.path.join(inactive_ws, ".workflow", "config.json"),
            "w",
            encoding="utf-8",
        ) as f:
          json.dump(
              {
                  "notifications": {
                      "soundFile": sound_file,
                      "activeTicketOnly": False,
                  }
              },
              f,
          )
        out = io.StringIO()
        PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [inactive_ws],
                    "toolCall": {"name": "ask_question", "args": {}},
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(json.loads(out.getvalue())["decision"], "allow")
        self.assertEqual(len(spawned), 1)

        # onAskQuestion=False -> silent
        spawned.clear()
        with open(
            os.path.join(inactive_ws, ".workflow", "config.json"),
            "w",
            encoding="utf-8",
        ) as f:
          json.dump(
              {
                  "notifications": {
                      "soundFile": sound_file,
                      "activeTicketOnly": False,
                      "onAskQuestion": False,
                  }
              },
              f,
          )
        out = io.StringIO()
        PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [inactive_ws],
                    "toolCall": {"name": "ask_question", "args": {}},
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(json.loads(out.getvalue())["decision"], "allow")
        self.assertEqual(spawned, [])

  def test_pre_tool_guard_handles_check_only_question_ask_and_alert_exception(
      self,
  ) -> None:
    """Covers checkOnly=True silence, OpenCode 'question', silent 'ask' decision, and alert fail-open (NBO-4, GH-839)."""
    import io
    from unittest import mock
    from lib.guards.pre_tool_guard import PreToolGuardScript

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "ding.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      ws_dir = self._make_active_workspace(
          tmpdir,
          config_obj={"notifications": {"soundFile": sound_file}},
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Choose Option A or Option B.",
                  "tool_calls": [{"name": "question", "args": {}}],
              },
          ],
      )

      spawned = []

      def _fake_popen(argv, **kwargs):
        spawned.append((argv, kwargs))
        return mock.MagicMock()

      with mock.patch("lib.alert_sound.shutil.which", side_effect=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None), \
           mock.patch("lib.alert_sound.subprocess.Popen", side_effect=_fake_popen), \
           mock.patch("lib.alert_sound.sys.platform", "linux"), \
           mock.patch("lib.alert_sound._is_wsl", return_value=False), \
           mock.patch("lib.guards.alert_policy.is_temporary_directory_name", return_value=False), \
           mock.patch.dict(
               os.environ,
               {
                   "MAKEFLOW_DISABLE_TERMINAL_TITLE": "1",
                   "MAKEFILE_WORKFLOW_NOTIFICATIONS_LOG_FILE": "",
               },
               clear=False,
           ):
        os.environ.pop("MAKEFLOW_DISABLE_ALERTS", None)

        # 1. checkOnly=True suppresses alert
        out = io.StringIO()
        rc = PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "transcriptPath": transcript_path,
                    "checkOnly": True,
                    "toolCall": {"name": "question", "args": {}},
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["decision"], "allow")
        self.assertEqual(spawned, [])

        # 2. Allowed OpenCode 'question' triggers alert
        out = io.StringIO()
        rc = PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "transcriptPath": transcript_path,
                    "toolCall": {"name": "question", "args": {}},
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["decision"], "allow")
        self.assertEqual(len(spawned), 1)

        # 3. 'ask' decision on non-question tool stays silent (GH-839)
        spawned.clear()
        out = io.StringIO()
        with mock.patch(
            "lib.guards.pre_tool_guard.evaluate_tool_call",
            return_value={"decision": "ask", "reason": "confirm"},
        ):
          rc = PreToolGuardScript().execute(
              args=[],
              stdin=io.StringIO(
                  json.dumps({
                      "workspacePaths": [ws_dir],
                      "toolCall": {"name": "run_command", "args": {}},
                  })
              ),
              stdout=out,
              stderr=io.StringIO(),
          )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["decision"], "ask")
        self.assertEqual(spawned, [])

      # 4. Unexpected exception in maybe_play_pre_tool_alert fails open without corrupting stdout JSON
      out = io.StringIO()
      with mock.patch(
          "lib.guards.pre_tool_guard.maybe_play_pre_tool_alert",
          side_effect=RuntimeError("unexpected audio failure"),
      ):
        rc = PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "transcriptPath": transcript_path,
                    "toolCall": {"name": "ask_question", "args": {}},
                })
            ),
            stdout=out,
            stderr=io.StringIO(),
        )
      self.assertEqual(rc, 0)
      self.assertEqual(json.loads(out.getvalue()), {"decision": "allow"})

  def test_pre_tool_alert_logs_jsonl_and_flashes_terminal_on_ring(self):
    """PreToolUse alert writes 14-field JSONL log record and flashes terminal on ring (GH-692, GH-783)."""
    from lib.guards.alert_policy import maybe_play_pre_tool_alert

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "ding.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      log_file = os.path.join(tmpdir, "alerts.log")
      ws_dir = self._make_active_workspace(
          tmpdir,
          config_obj={
              "notifications": {
                  "soundFile": sound_file,
                  "logFile": log_file,
                  "flashTerminal": True,
              }
          },
      )
      spawned = []
      flashes = []
      outcome = maybe_play_pre_tool_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "pre-cid-1",
              "toolCall": {"name": "ask_question", "args": {}},
          },
          {"decision": "allow"},
          env={},
          home_dir=tmpdir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("flash") or True,
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertTrue(outcome.played)
      self.assertTrue(outcome.flashed)
      self.assertEqual(len(spawned), 1)
      self.assertEqual(len(flashes), 1)

      with open(log_file, "r", encoding="utf-8") as fh:
        recs = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(len(recs), 1)
      self.assertEqual(recs[0]["hook"], "PreToolUse")
      self.assertEqual(recs[0]["toolName"], "ask_question")
      self.assertEqual(recs[0]["decision"], "allow")
      self.assertTrue(recs[0]["played"])
      self.assertTrue(recs[0]["flashed"])
      self.assertEqual(recs[0]["conversationId"], "pre-cid-1")

  def test_pre_tool_guard_refreshes_supervisor_conversation_id_for_human_session_only(
      self,
  ):
    """PreToolGuardScript refreshes supervisorConversationId on human USER_INPUT and ignores subagents/readOnly (GH-783)."""
    import io
    from lib.active_state import ActiveStateStore
    from lib.guards.pre_tool_guard import PreToolGuardScript

    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = self._make_active_workspace(tmpdir)
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      human_tr = os.path.join(ws_dir, "human.jsonl")
      _write_transcript(
          human_tr,
          [
              {
                  "step_index": 0,
                  "type": "USER_INPUT",
                  "source": "USER_EXPLICIT",
                  "content": "Start GH-783",
              }
          ],
      )
      sub_tr = os.path.join(ws_dir, "subagent.jsonl")
      _write_transcript(
          sub_tr,
          [
              {
                  "step_index": 0,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Run critic review",
              }
          ],
      )

      # 1. readOnly check does not mutate active_target.json
      out = io.StringIO()
      rc = PreToolGuardScript().execute(
          args=[],
          stdin=io.StringIO(
              json.dumps({
                  "workspacePaths": [ws_dir],
                  "conversationId": "conv-human-1",
                  "transcriptPath": human_tr,
                  "readOnly": True,
                  "toolCall": {"name": "read_file", "args": {"Path": "README.md"}},
              })
          ),
          stdout=out,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      st = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(st)
      assert st is not None
      self.assertEqual(st.supervisor_conversation_id, "")

      # 2. Normal human tool call records supervisorConversationId
      out = io.StringIO()
      rc = PreToolGuardScript().execute(
          args=[],
          stdin=io.StringIO(
              json.dumps({
                  "workspacePaths": [ws_dir],
                  "conversationId": "conv-human-1",
                  "transcriptPath": human_tr,
                  "toolCall": {"name": "read_file", "args": {"Path": "README.md"}},
              })
          ),
          stdout=out,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      st = ActiveStateStore(state_dir).load()
      assert st is not None
      self.assertEqual(st.supervisor_conversation_id, "conv-human-1")

      # 3. Child subagent tool call does not overwrite supervisorConversationId
      out = io.StringIO()
      rc = PreToolGuardScript().execute(
          args=[],
          stdin=io.StringIO(
              json.dumps({
                  "workspacePaths": [ws_dir],
                  "conversationId": "conv-sub-99",
                  "transcriptPath": sub_tr,
                  "toolCall": {"name": "read_file", "args": {"Path": "README.md"}},
              })
          ),
          stdout=out,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      st = ActiveStateStore(state_dir).load()
      assert st is not None
      self.assertEqual(st.supervisor_conversation_id, "conv-human-1")

  def test_pre_tool_alert_silences_temporary_workspace_without_playback_flash_or_log_writes(
      self,
  ):
    """PreToolUse alert policy skips playback, flash, and alerts.log on temp workspaces even with empty env (GH-783)."""
    from lib.guards.alert_policy import maybe_play_pre_tool_alert

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "ding.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      log_file = os.path.join(tmpdir, "alerts.log")
      ws_dir = self._make_active_workspace(
          tmpdir,
          config_obj={
              "notifications": {
                  "soundFile": sound_file,
                  "logFile": log_file,
                  "flashTerminal": True,
              }
          },
      )
      spawned = []
      flashes = []
      outcome = maybe_play_pre_tool_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "pre-cid-tmp",
              "toolCall": {"name": "ask_question", "args": {}},
          },
          {"decision": "allow"},
          env={},
          home_dir=tmpdir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("flash") or True,
      )
      self.assertFalse(outcome.played)
      self.assertFalse(outcome.flashed)
      self.assertEqual(outcome.reason, "temporary_workspace")
      self.assertEqual(spawned, [])
      self.assertEqual(flashes, [])
      self.assertFalse(os.path.exists(log_file))

  def test_pre_tool_alert_silences_non_question_tools_across_all_decisions_and_plays_question_allow(
      self,
  ) -> None:
    """Non-question tools stay silent with reason='not_prompting_user' on allow/ask/force_ask/deny; allowed ask_question/question still play (GH-839)."""
    from lib.guards.alert_policy import maybe_play_pre_tool_alert

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "ding.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      log_file = os.path.join(tmpdir, "alerts.log")
      ws_dir = self._make_active_workspace(
          tmpdir,
          config_obj={
              "notifications": {
                  "soundFile": sound_file,
                  "logFile": log_file,
                  "flashTerminal": True,
                  "onAskQuestion": True,
                  "activeTicketOnly": True,
              }
          },
      )

      spawned = []
      flashes = []

      def _run_policy(tool_name: str, tool_args: dict, decision: str):
        return maybe_play_pre_tool_alert(
            {
                "workspacePaths": [ws_dir],
                "conversationId": "pre-cid-gh839",
                "toolCall": {"name": tool_name, "args": tool_args},
            },
            {"decision": decision},
            env={},
            home_dir=tmpdir,
            which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
            popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
            flash_fn=lambda: flashes.append("flash") or True,
            is_temp_dir_fn=lambda _p: False,
        )

      # 1. Non-question run_command tools stay silent across allow, ask, force_ask, and deny
      guarded_commands = (
          "git rebase origin/main",
          "git rebase --continue",
          "git commit -F .workflow/state/50_commit_msg.txt",
          "git push -u origin fix/839-drop-force-ask-alerts",
      )
      for cmd in guarded_commands:
        for decision in ("allow", "ask", "force_ask", "deny"):
          with self.subTest(cmd=cmd, decision=decision):
            outcome = _run_policy("run_command", {"CommandLine": cmd}, decision)
            self.assertFalse(outcome.played)
            self.assertFalse(outcome.flashed)
            self.assertEqual(outcome.backend, "")
            self.assertEqual(outcome.resolved_path, "")
            self.assertEqual(outcome.reason, "not_prompting_user")
            self.assertEqual(spawned, [])
            self.assertEqual(flashes, [])
            self.assertFalse(os.path.exists(log_file))

      # 2. ask_question and question stay silent on ask and force_ask without logging
      for q_tool in ("ask_question", "question"):
        for decision in ("ask", "force_ask"):
          with self.subTest(tool=q_tool, decision=decision):
            outcome = _run_policy(q_tool, {}, decision)
            self.assertFalse(outcome.played)
            self.assertFalse(outcome.flashed)
            self.assertEqual(outcome.reason, "not_prompting_user")
            self.assertEqual(spawned, [])
            self.assertEqual(flashes, [])
            self.assertFalse(os.path.exists(log_file))

      # 3. Denied ask_question and question stay silent with reason='denied' and log audit records
      for idx, q_tool in enumerate(("ask_question", "question"), start=1):
        with self.subTest(tool=q_tool, decision="deny"):
          outcome = _run_policy(q_tool, {}, "deny")
          self.assertFalse(outcome.played)
          self.assertFalse(outcome.flashed)
          self.assertEqual(outcome.reason, "denied")
          self.assertEqual(spawned, [])
          self.assertEqual(flashes, [])
          with open(log_file, "r", encoding="utf-8") as fh:
            recs = [json.loads(line) for line in fh if line.strip()]
          self.assertEqual(len(recs), idx)
          self.assertEqual(recs[-1]["toolName"], q_tool)
          self.assertEqual(recs[-1]["decision"], "deny")
          self.assertEqual(recs[-1]["reason"], "denied")
          self.assertFalse(recs[-1]["played"])

      # 4. Allowed ask_question and question still spawn playback and flash
      for idx, q_tool in enumerate(("ask_question", "question"), start=1):
        with self.subTest(tool=q_tool, decision="allow"):
          outcome = _run_policy(q_tool, {}, "allow")
          self.assertTrue(outcome.played)
          self.assertTrue(outcome.flashed)
          self.assertEqual(len(spawned), idx)
          self.assertEqual(len(flashes), idx)
          with open(log_file, "r", encoding="utf-8") as fh:
            recs = [json.loads(line) for line in fh if line.strip()]
          self.assertEqual(recs[-1]["toolName"], q_tool)
          self.assertEqual(recs[-1]["decision"], "allow")
          self.assertTrue(recs[-1]["played"])
          self.assertTrue(recs[-1]["flashed"])

  def test_pre_tool_guard_enforces_scar_tool_0025_fanout_confirmation(self):
    """GH-658: PreToolUse gates run_workflow and swarm on turn-local ask_question confirmation."""
    from lib.guards.fanout_guard import VIOLATION_CODE
    from lib.guards.turn_boundary import record_active_subagent

    with _isolated_guard_env(), tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # 1. Missing or unreadable transcript fails closed to force_ask
      for tool_name, tool_args in (
          ("run_workflow", {"Description": "Fan out 10 workers"}),
          ("swarm", {"action": "add", "name": "worker", "n": 4}),
      ):
        res_missing_tx = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {"name": tool_name, "args": tool_args},
        })
        self.assertEqual(res_missing_tx["decision"], "force_ask", res_missing_tx)
        self.assertIn("SCAR-TOOL-0025", res_missing_tx.get("reason", ""))

      # 2. Readable transcript without confirmation denies with Vector 4 Reflex
      _write_transcript(
          transcript_path,
          [{"step_index": 1, "type": "USER_INPUT", "content": "Fix GH-586."}],
      )
      for tool_name, tool_args in (
          ("run_workflow", {"Description": "Fan out 10 workers"}),
          ("swarm", {"action": "add", "name": "worker", "n": 4}),
      ):
        res_deny = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "transcriptPath": transcript_path,
            "toolCall": {"name": tool_name, "args": tool_args},
        })
        self.assertEqual(res_deny["decision"], "deny", res_deny)
        self.assertIn("[SCAR-ID: TOOL-0025]", res_deny.get("reason", ""))
        self.assertIn(VIOLATION_CODE, res_deny.get("reason", ""))

      # 3. Declined fan-out ask_question stays denied
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Fix GH-586."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Disclosing run_workflow worker count, model tier, token cost, alternative.",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Approve run_workflow (4 flash workers)?",
                                      "options": [
                                          "Approve run_workflow",
                                          "Decline (stay in single session)",
                                      ],
                                  }
                              ]
                          },
                      }
                  ],
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "A1: Decline (stay in single session)",
              },
          ],
      )
      res_declined = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript_path,
          "toolCall": {
              "name": "run_workflow",
              "args": {"Description": "Fan out 4 workers"},
          },
      })
      self.assertEqual(res_declined["decision"], "deny", res_declined)
      self.assertIn(VIOLATION_CODE, res_declined.get("reason", ""))

      # 4. Approved fan-out ask_question allows matching tool while still denying other fan-out tool
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Fix GH-586."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Disclosing run_workflow details.",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Approve run_workflow (4 flash workers)?",
                                      "options": [
                                          "Approve run_workflow",
                                          "Decline (stay in single session)",
                                      ],
                                  }
                              ]
                          },
                      }
                  ],
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "A1: Approve run_workflow",
              },
          ],
      )
      res_allow = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript_path,
          "toolCall": {
              "name": "run_workflow",
              "args": {"Description": "Fan out 4 workers"},
          },
      })
      self.assertEqual(res_allow, {"decision": "allow"})

      res_cross = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript_path,
          "toolCall": {
              "name": "swarm",
              "args": {"action": "add", "name": "worker", "n": 4},
          },
      })
      self.assertEqual(res_cross["decision"], "deny", res_cross)
      self.assertIn(VIOLATION_CODE, res_cross.get("reason", ""))

      # 5. SCAR-PROC-0095 active phase subagent airlock still takes precedence over approved fan-out
      record_active_subagent(
          state_dir, "sup-cid", "adversarial-critic", transcript_path=transcript_path
      )
      res_airlock = evaluate_tool_call({
          "workspacePaths": [ws_dir],
          "conversationId": "sup-cid",
          "transcriptPath": transcript_path,
          "toolCall": {
              "name": "run_workflow",
              "args": {"Description": "Fan out 4 workers"},
          },
      })
      self.assertEqual(res_airlock["decision"], "deny", res_airlock)
      self.assertIn("CONCURRENT_SUPERVISOR_TOOL_CALL", res_airlock.get("reason", ""))


class TestInlineScriptGuardPreToolIntegration(unittest.TestCase):
  """Tests SCAR-SH-0001 inline_script_guard wiring in PreToolUse (GH-673)."""

  def test_evaluate_tool_call_enforces_deny_warn_allow_and_git_precedence(self):
    """PreToolUse enforces guards.inlineScriptMode without downgrading Git force_ask."""
    from lib.guards.inline_script_guard import VIOLATION_CODE

    helium_cmd = (
        """python3 -c 'c = {"scarId": "SCAR-1"}; print(f"id={c[\\"scarId\\"]}")'"""
    )
    with tempfile.TemporaryDirectory() as ws_dir:
      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"inlineScriptMode": "deny"}}, fh)

      with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE", None)
        res_deny = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": helium_cmd},
            },
        })
        self.assertEqual(res_deny["decision"], "deny", res_deny)
        self.assertIn(VIOLATION_CODE, res_deny.get("reason", ""))
        self.assertNotIn("dart", res_deny.get("reason", "").lower())

        # Short one-line probe remains allowed
        res_probe = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": 'python3 -c "import sys; print(sys.version)"'
                },
            },
        })
        self.assertEqual(res_probe["decision"], "allow", res_probe)

      # Env override to warn returns allow with SCAR-SH-0001 warning reason
      with mock.patch.dict(
          os.environ,
          {"MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE": "warn"},
          clear=False,
      ):
        res_warn = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": helium_cmd},
            },
        })
        self.assertEqual(res_warn["decision"], "allow", res_warn)
        self.assertIn("SCAR-SH-0001", res_warn.get("reason", ""))

        # warn mode must NOT downgrade a Git force_ask (git rebase) to allow
        res_git_warn = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": f"git rebase origin/main && {helium_cmd}"
                },
            },
        })
        self.assertEqual(res_git_warn["decision"], "force_ask", res_git_warn)

      # Env override to allow bypasses completely
      with mock.patch.dict(
          os.environ,
          {"MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE": "allow"},
          clear=False,
      ):
        res_allow = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": helium_cmd},
            },
        })
        self.assertEqual(res_allow, {"decision": "allow"})


class TestPreToolAlertDelegationAndMetadata(unittest.TestCase):
  """Tests opt-in delegateFlash and includeAlertMeta for OpenCode v2 (GH-925)."""

  def test_pre_tool_delegate_flash_skips_daemon_pty_and_emits_alert_event(
      self,
  ) -> None:
    """delegateFlash skips flash_fn while includeAlertMeta emits structured alertEvent (GH-925)."""
    import io
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.alert_policy import (
        build_alert_event_metadata,
        maybe_play_pre_tool_alert,
    )
    from lib.guards.pre_tool_guard import PreToolGuardScript

    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T15",
              target_name="archaeology-verified",
              previous_target="T10",
              ticket_id="GH-925",
              branch="fix/925-opencode-v2-alerts-and-titles",
              status="ACTIVE",
              supervisor_conversation_id="sup-oc-1",
          )
      )
      sound_file = os.path.join(ws_dir, "bell.mp3")
      with open(sound_file, "wb") as fh:
        fh.write(b"ID3dummy")
      log_file = os.path.join(ws_dir, "alerts.log")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "logFile": log_file,
                    "flashTerminal": True,
                    "onAskQuestion": True,
                    "activeTicketOnly": True,
                }
            },
            fh,
        )

      spawned = []
      flashes = []
      payload = {
          "workspacePaths": [ws_dir],
          "conversationId": "sup-oc-1",
          "toolCall": {"name": "question", "args": {}},
          "delegateFlash": True,
      }
      outcome = maybe_play_pre_tool_alert(
          payload,
          {"decision": "allow"},
          env={},
          home_dir=tmpdir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("daemon_flash") or True,
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertTrue(outcome.played)
      self.assertTrue(outcome.flashed)
      self.assertEqual(len(spawned), 1)
      self.assertEqual(flashes, [])

      meta = build_alert_event_metadata(
          outcome, hook="PreToolUse", payload=payload, state_dir=state_dir
      )
      self.assertEqual(meta["played"], True)
      self.assertEqual(meta["flash"], True)
      self.assertEqual(meta["pulses"], 3)
      self.assertEqual(meta["durationMs"], 250)
      self.assertEqual(meta["gapMs"], 150)
      self.assertEqual(meta["hook"], "PreToolUse")
      self.assertEqual(meta["ticketId"], "GH-925")

      # When flashTerminal is False, delegateFlash reports flashed=False
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "logFile": log_file,
                    "flashTerminal": False,
                    "onAskQuestion": True,
                    "activeTicketOnly": True,
                }
            },
            fh,
        )
      outcome_no_flash = maybe_play_pre_tool_alert(
          payload,
          {"decision": "allow"},
          env={},
          home_dir=tmpdir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("daemon_flash") or True,
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertTrue(outcome_no_flash.played)
      self.assertFalse(outcome_no_flash.flashed)
      self.assertEqual(flashes, [])

      # PreToolGuardScript omits alertEvent by default and attaches it when includeAlertMeta=True
      with mock.patch(
          "lib.guards.pre_tool_guard.maybe_play_pre_tool_alert",
          return_value=outcome,
      ):
        out_default = io.StringIO()
        rc1 = PreToolGuardScript().execute(
            args=[],
            stdout=out_default,
            stderr=io.StringIO(),
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "conversationId": "sup-oc-1",
                    "toolCall": {"name": "question", "args": {}},
                })
            ),
        )
        self.assertEqual(rc1, 0)
        parsed_default = json.loads(out_default.getvalue())
        self.assertEqual(parsed_default, {"decision": "allow"})
        self.assertNotIn("alertEvent", parsed_default)

        out_meta = io.StringIO()
        rc2 = PreToolGuardScript().execute(
            args=[],
            stdout=out_meta,
            stderr=io.StringIO(),
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "conversationId": "sup-oc-1",
                    "toolCall": {"name": "question", "args": {}},
                    "delegateFlash": True,
                    "includeAlertMeta": True,
                })
            ),
        )
        self.assertEqual(rc2, 0)
        parsed_meta = json.loads(out_meta.getvalue())
        self.assertEqual(parsed_meta["decision"], "allow")
        self.assertIn("alertEvent", parsed_meta)
        self.assertTrue(parsed_meta["alertEvent"]["played"])
        self.assertTrue(parsed_meta["alertEvent"]["flash"])
        self.assertEqual(parsed_meta["alertEvent"]["hook"], "PreToolUse")
        self.assertEqual(parsed_meta["alertEvent"]["ticketId"], "GH-925")


if __name__ == "__main__":
  unittest.main()

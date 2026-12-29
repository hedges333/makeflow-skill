#!/usr/bin/env python3
"""Adversarial Scar-as-Spec gate replay and Turn-2 drift test suite (GH-396).

Replays cross-turn topology attacks and multi-turn Turn-2 drift scenarios
against Makeflow's state machine, approval store, canonical stage reports,
regression/tree locks, and PreToolUse turn-boundary guards using pure hermetic
temporary directories (SCAR-TEST-0008, SCAR-TEST-0045).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from typing import Any, Dict, List, Sequence

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

_MODULE_HOST_LOCK_TMPDIR = None
_MODULE_HOST_LOCK_PATCH = None


def setUpModule() -> None:
  """Isolates WORKFLOW_HOST_LOCK_DIR per test module run (GH-705, SCAR-TEST-0045)."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  _MODULE_HOST_LOCK_TMPDIR = tempfile.TemporaryDirectory(
      prefix="makeflow-replay-host-lock-"
  )
  _MODULE_HOST_LOCK_PATCH = mock.patch.dict(
      os.environ,
      {"WORKFLOW_HOST_LOCK_DIR": _MODULE_HOST_LOCK_TMPDIR.name},
      clear=False,
  )
  _MODULE_HOST_LOCK_PATCH.start()


def tearDownModule() -> None:
  """Restores WORKFLOW_HOST_LOCK_DIR and removes the ephemeral lock directory."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  if _MODULE_HOST_LOCK_PATCH is not None:
    _MODULE_HOST_LOCK_PATCH.stop()
    _MODULE_HOST_LOCK_PATCH = None
  if _MODULE_HOST_LOCK_TMPDIR is not None:
    _MODULE_HOST_LOCK_TMPDIR.cleanup()
    _MODULE_HOST_LOCK_TMPDIR = None

from lib.active_state import ActiveStateStore
from lib.approval_state import ApprovalStateStore, compute_file_sha256
from lib.gates.commit_gates import check_approved_tree
from lib.gates.review_promotion import promote_review_round
from lib.gates.state_machine import advance_workflow_target_outcome
from lib.gates.state_makefile import generate_state_makefile
from lib.guards.pre_tool_guard import evaluate_tool_call
from lib.guards.regression_gate import (
    compute_working_tree_hash,
    run_verify_regression,
    verify_regression_receipt,
)
from lib.guards.turn_boundary import (
    evaluate_advance_target_turn_boundary,
    evaluate_ask_question_turn_boundary,
    evaluate_subagent_airlock,
    read_gate_entry,
    record_gate_entry,
)
from lib.state_reports import (
    CRITIC_REVIEW_JSON_FILENAME,
    CRITIC_REVIEW_MD_FILENAME,
    StateReportStore,
)


def _canonical_plan_text(authorized_paths: Sequence[str] = ("app.py",)) -> str:
  """Builds a schema-valid canonical eight-section Target 20 plan string.

  Args:
    authorized_paths: Repository-relative paths listed under planned edits.

  Returns:
    Canonical eight-section Markdown plan content.
  """
  edit_lines = "\n".join(
      f"- `{rel_path}`: Apply scoped change." for rel_path in authorized_paths
  )
  return (
      "# Target 20 Implementation Plan: GH-396 Fixture\n\n"
      "## 1. Problem Statement and Root Cause Summary\n"
      "Hermetic replay fixture verifying cross-turn workflow invariants.\n\n"
      "## 2. BDD Discovery and Acceptance Criteria\n"
      "- **Given** an active Makeflow workspace\n"
      "- **When** a cross-turn topology attack runs\n"
      "- **Then** the workflow gates block the transition.\n\n"
      "## 3. Target Subprojects, Planned File Edits, and Layer Posture\n"
      "Root Python workspace following clean `lib/` and `tests/` layers.\n\n"
      "### Specific Edits to Existing Files\n"
      f"{edit_lines}\n\n"
      "### New Files to Create\n"
      "- None.\n\n"
      "### Untouched Files and Scope Quarantine\n"
      "- All unrelated files stay untouched.\n\n"
      "## 4. OO Design Patterns, Module Cohesion, and Documentation Standard\n"
      "Composition helpers with PEP 257 docstrings.\n\n"
      "## 5. Testing Strategy, Commands, and Burden-Balance Analysis\n"
      "Pure Tier 1 hermetic unittest replay inside TemporaryDirectory.\n\n"
      "## 6. Red-Green-Refactor TDD Plan\n"
      "Witness Red failure, implement minimal Green fix, refactor cleanly.\n\n"
      "## 7. Socratic Invariant Audit Table\n\n"
      "| Invariant | Probing Socratic Inquiry | Verification |\n"
      "| :--- | :--- | :--- |\n"
      "| **Hermetic Isolation** | Isolated in temp dirs? | Yes. |\n\n"
      "## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward\n"
      "Consulted `02_archaeology_and_planning.md` and `SCAR-PROC-0160`.\n"
  )


def _build_tdd_report_payload(changed_files: Sequence[str]) -> Dict[str, Any]:
  """Constructs a schema-valid Target 30 tdd_report payload.

  Args:
    changed_files: Repository-relative file paths edited in Target 30.

  Returns:
    Valid ``tdd_report`` payload dictionary.
  """
  return {
      "ticket_id": "GH-396",
      "changed_files": list(changed_files),
      "test_commands_run": [
          {
              "command": "python3 -m unittest -v -f tests/test_scar_replay.py",
              "exit_code": 0,
              "phase": "green",
          }
      ],
      "applied_scars": ["SCAR-TEST-0008", "SCAR-TEST-0045"],
      "summary": "Verified replay fixture slice.",
  }


def _build_critic_review_payload(
    round_number: int,
    *,
    verdict: str = "APPROVED",
    blocker_count: int = 0,
) -> Dict[str, Any]:
  """Constructs a schema-valid Target 40 critic_review payload.

  Args:
    round_number: Positive review round integer.
    verdict: Binary verdict string (``"APPROVED"`` or ``"REJECTED"``).
    blocker_count: Non-negative number of structured blockers to include.

  Returns:
    Valid ``critic_review`` payload dictionary.
  """
  blockers = [
      {
          "id": f"B{idx + 1}",
          "pillar": "Verification",
          "location": "app.py:1",
          "wound": "Missing regression check on Turn-2 drift.",
          "trap": "Assuming Round 1 receipts stay valid after Round 2 edits.",
          "diagnostic_invariant": "Re-verify tree and critic receipts on every round.",
      }
      for idx in range(blocker_count)
  ]
  return {
      "round": round_number,
      "verdict": verdict,
      "pillars": {
          "intent": f"Round {round_number} intent matches GH-396 scope.",
          "verification": f"Round {round_number} hermetic tests ran cleanly.",
          "architecture": f"Round {round_number} respects layer boundaries.",
          "blast_radius": f"Round {round_number} diff stays narrowly scoped.",
          "reviewer_defense": f"Round {round_number} assertions are clear.",
          "immune_defenses": f"Round {round_number} guards fail closed.",
      },
      "blockers": blockers,
      "non_blocking_observations": [],
  }


class _ReplayWorkspace:
  """Hermetic ephemeral Git + Makeflow state fixture for replay tests (GH-396)."""

  def __init__(self, root_dir: str, *, init_git: bool = True) -> None:
    """Initializes workspace directories and optional local Git history.

    Args:
      root_dir: Ephemeral temporary directory owned by the caller.
      init_git: When True, initializes a local Git repo with an initial commit.
    """
    self.root_dir = root_dir
    self.state_dir = os.path.join(root_dir, ".workflow", "state")
    self._transcript_steps: List[Dict[str, Any]] = []
    os.makedirs(self.state_dir, exist_ok=True)
    if init_git:
      self._init_git_repo()

  def _init_git_repo(self) -> None:
    """Creates a hermetic Git repository with `.workflow/state/` excluded."""
    self.git("init", "-q")
    self.git("config", "user.email", "replay-test@example.com")
    self.git("config", "user.name", "Makeflow Replay Test")
    self.git("config", "commit.gpgsign", "false")
    self.git("branch", "-M", "main")
    excl_path = os.path.join(self.root_dir, ".git", "info", "exclude")
    os.makedirs(os.path.dirname(excl_path), exist_ok=True)
    with open(excl_path, "w", encoding="utf-8") as fh:
      fh.write(".workflow/state/\n.workflow/archive/\n")
    self.write_repo_file("app.py", "VERSION = 1\n")
    self.git("add", "app.py")
    self.git("commit", "-q", "-m", "chore: initial fixture commit")
    self.git("checkout", "-q", "-b", "feat/local-1-replay-fixture")
    self.write_state_file(
        "Makefile", generate_state_makefile(self.root_dir)
    )

  def git(self, *args: str) -> subprocess.CompletedProcess:
    """Runs a local git command inside this ephemeral workspace."""
    return subprocess.run(
        ["git", *args],
        cwd=self.root_dir,
        capture_output=True,
        text=True,
        check=True,
    )

  def write_repo_file(self, rel_path: str, content: str) -> str:
    """Writes a file relative to the ephemeral repository root."""
    full_path = os.path.join(self.root_dir, rel_path)
    parent = os.path.dirname(full_path)
    if parent:
      os.makedirs(parent, exist_ok=True)
    with open(full_path, "w", encoding="utf-8") as fh:
      fh.write(content)
    return full_path

  def write_state_file(self, filename: str, content: str) -> str:
    """Writes a file inside `.workflow/state/`."""
    full_path = os.path.join(self.state_dir, filename)
    with open(full_path, "w", encoding="utf-8") as fh:
      fh.write(content)
    return full_path

  def lock_approved_tree(self) -> str:
    """Stages all working-tree edits and locks `.workflow/state/approved_tree.txt`."""
    self.git("add", "-A")
    tree_sha = self.git("write-tree").stdout.strip()
    self.write_state_file("approved_tree.txt", tree_sha + "\n")
    return tree_sha

  def seed_plan_approval(
      self, authorized_paths: Sequence[str] = ("app.py",)
  ) -> str:
    """Writes `20_plan.md` and records canonical Target 20 approval."""
    plan_path = self.write_state_file(
        "20_plan.md", _canonical_plan_text(authorized_paths)
    )
    plan_sha = compute_file_sha256(plan_path)
    ApprovalStateStore(self.state_dir).record_plan_approval(
        plan_sha, authorized_paths
    )
    return plan_sha

  def submit_tdd_report(
      self, changed_files: Sequence[str] = ("app.py",)
  ) -> None:
    """Submits a valid canonical `30_tdd_report.json` report."""
    res = StateReportStore(self.state_dir).submit(
        "tdd_report", _build_tdd_report_payload(changed_files)
    )
    if not res.ok:
      raise AssertionError(f"Failed to submit tdd_report: {res.errors}")

  def submit_and_promote_critic_review(
      self,
      round_number: int,
      *,
      verdict: str = "APPROVED",
      blocker_count: int = 0,
  ) -> None:
    """Submits `40_critic_review_round<N>.json` and promotes it."""
    res = StateReportStore(self.state_dir).submit(
        "critic_review",
        _build_critic_review_payload(
            round_number, verdict=verdict, blocker_count=blocker_count
        ),
    )
    if not res.ok:
      raise AssertionError(f"Failed to submit critic_review: {res.errors}")
    promo = promote_review_round(self.root_dir, round_number)
    if not promo.promoted:
      raise AssertionError(
          f"Failed to promote round {round_number}: {promo.validation.errors}"
      )

  def write_transcript(self, steps: List[Dict[str, Any]]) -> str:
    """Writes a JSONL transcript inside the ephemeral workspace."""
    self._transcript_steps = list(steps)
    transcript_path = os.path.join(self.root_dir, "transcript.jsonl")
    with open(transcript_path, "w", encoding="utf-8") as fh:
      for step in self._transcript_steps:
        fh.write(json.dumps(step) + "\n")
    return transcript_path

  def append_approved_gate_turn(
      self, from_target: str, gate_target: str, approval_text: str
  ) -> str:
    """Appends monotonic gate-entry and human-approval steps to the transcript."""
    base_idx = len(self._transcript_steps)
    self._transcript_steps.extend([
        {
            "step_index": base_idx,
            "type": "PLANNER_RESPONSE",
            "content": f"Entering pause gate {gate_target}.",
            "tool_calls": [
                {
                    "name": "workflow_advance_target",
                    "args": {
                        "currentTarget": from_target,
                        "nextTarget": gate_target,
                        "workspaceDir": self.root_dir,
                        "stateDir": self.state_dir,
                    },
                }
            ],
        },
        {
            "step_index": base_idx + 1,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "content": approval_text,
        },
    ])
    return self.write_transcript(self._transcript_steps)


class TestPreTerminalReceiptPairing(unittest.TestCase):
  """Replays pre-terminal receipt pairing attacks across Round 1 and Round 2 (GH-396)."""

  def _complete_round1_to_t45(self, ws: _ReplayWorkspace) -> None:
    """Drives a workspace through Round 1 approval into Target 45."""
    ws.seed_plan_approval()
    ws.write_repo_file("app.py", "VERSION = 2\n")
    ws.submit_tdd_report()
    ws.lock_approved_tree()
    out_t40 = advance_workflow_target_outcome(
        "T30",
        "T40",
        evidence={"skipMainFetch": True},
        workspace_dir=ws.root_dir,
        state_dir=ws.state_dir,
    )
    self.assertTrue(out_t40.ok, out_t40.message)
    ws.submit_and_promote_critic_review(1, verdict="APPROVED", blocker_count=0)
    out_t45 = advance_workflow_target_outcome(
        "T40",
        "T45",
        evidence={"blockersCount": 0, "skipMainFetch": True},
        workspace_dir=ws.root_dir,
        state_dir=ws.state_dir,
    )
    self.assertTrue(out_t45.ok, out_t45.message)

  def test_round2_t40_entry_after_t45_recovery_invalidates_stale_round1_approved_review(
      self,
  ) -> None:
    """GH-396: Stale Round 1 APPROVED review cannot advance Round 2 T40->T45."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      self._complete_round1_to_t45(ws)

      # Human requests changes at T45 -> recover to T30 and apply Round 2 edit.
      out_recover = advance_workflow_target_outcome(
          "T45",
          "T30",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_recover.ok, out_recover.message)

      ws.write_repo_file("app.py", "VERSION = 3\n")
      ws.submit_tdd_report()
      ws.lock_approved_tree()
      out_r2_t40 = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_r2_t40.ok, out_r2_t40.message)

      # Entering T40 must clear promoted Round 1 review while keeping round1 audit file.
      self.assertFalse(
          os.path.exists(os.path.join(ws.state_dir, CRITIC_REVIEW_JSON_FILENAME))
      )
      self.assertFalse(
          os.path.exists(os.path.join(ws.state_dir, CRITIC_REVIEW_MD_FILENAME))
      )
      self.assertTrue(
          os.path.isfile(
              os.path.join(ws.state_dir, "40_critic_review_round1.json")
          )
      )

      # Attempting T40 -> T45 without a Round 2 critic review must fail closed.
      stale_attempt = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(stale_attempt.ok)
      self.assertIsNotNone(stale_attempt.failure)
      self.assertEqual(stale_attempt.failure.code, "INVALID_STAGE_REPORT")

      # Promoting a real Round 2 APPROVED review unblocks T40 -> T45.
      ws.submit_and_promote_critic_review(2, verdict="APPROVED", blocker_count=0)
      fresh_attempt = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(fresh_attempt.ok, fresh_attempt.message)

  def test_round2_t40_entry_after_t50_t60_t70_recovery_clears_stale_promoted_review(
      self,
  ) -> None:
    """GH-396: Recovery from T50, T60, or T70 clears stale promoted review on T40 entry."""
    recovery_paths = (
        ("T50", "T30"),
        ("T60", "T40"),
        ("T70", "T30"),
    )
    for src_target, recover_target in recovery_paths:
      with self.subTest(src_target=src_target, recover_target=recover_target):
        with tempfile.TemporaryDirectory() as tmpdir:
          ws = _ReplayWorkspace(tmpdir)
          self._complete_round1_to_t45(ws)

          # Advance from T45 to T50 with a valid human approval turn.
          ws.write_state_file(
              "50_commit_msg.txt",
              "feat(replay): update fixture\n\n- app.py: bump version.\n\nTicket: LOCAL-1\n",
          )
          transcript = ws.append_approved_gate_turn(
              "T40", "T45", "Approved review."
          )
          out_t50 = advance_workflow_target_outcome(
              "T45",
              "T50",
              evidence={
                  "humanReviewApproved": True,
                  "skipMainFetch": True,
                  "transcriptPath": transcript,
              },
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertTrue(out_t50.ok, out_t50.message)

          if src_target in ("T60", "T70"):
            ws.git(
                "commit",
                "-q",
                "-F",
                os.path.join(ws.state_dir, "50_commit_msg.txt"),
            )
            transcript = ws.append_approved_gate_turn(
                "T45", "T50", "Approved commit."
            )
            next_after_t50 = "T70" if src_target == "T70" else "T60"
            out_next = advance_workflow_target_outcome(
                "T50",
                next_after_t50,
                evidence={
                    "humanCommitApproved": True,
                    "skipMainFetch": True,
                    "transcriptPath": transcript,
                },
                workspace_dir=ws.root_dir,
                state_dir=ws.state_dir,
            )
            self.assertTrue(out_next.ok, out_next.message)

          out_rec = advance_workflow_target_outcome(
              src_target,
              recover_target,
              evidence={"skipMainFetch": True},
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertTrue(out_rec.ok, out_rec.message)

          if recover_target == "T30":
            ws.write_repo_file("app.py", "VERSION = 3\n")
            ws.submit_tdd_report()
            ws.lock_approved_tree()
            out_r2_t40 = advance_workflow_target_outcome(
                "T30",
                "T40",
                evidence={"skipMainFetch": True},
                workspace_dir=ws.root_dir,
                state_dir=ws.state_dir,
            )
            self.assertTrue(out_r2_t40.ok, out_r2_t40.message)

          self.assertFalse(
              os.path.exists(
                  os.path.join(ws.state_dir, CRITIC_REVIEW_JSON_FILENAME)
              )
          )
          stale_attempt = advance_workflow_target_outcome(
              "T40",
              "T45",
              evidence={"blockersCount": 0, "skipMainFetch": True},
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertFalse(stale_attempt.ok)
          self.assertIsNotNone(stale_attempt.failure)
          self.assertEqual(stale_attempt.failure.code, "INVALID_STAGE_REPORT")

  def test_round1_rejected_or_renamed_round_artifact_blocked_in_round2(
      self,
  ) -> None:
    """GH-396: Round 1 REJECTED review and spoofed round-number file fail in Round 2."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.seed_plan_approval()
      ws.write_repo_file("app.py", "VERSION = 2\n")
      ws.submit_tdd_report()
      ws.lock_approved_tree()
      out_t40 = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t40.ok, out_t40.message)

      # Round 1 critic rejects with 1 blocker -> T42 -> human approves -> T30 -> Round 2 edit -> T40.
      ws.submit_and_promote_critic_review(1, verdict="REJECTED", blocker_count=1)
      out_t42 = advance_workflow_target_outcome(
          "T40",
          "T42",
          evidence={"blockersCount": 1, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t42.ok, out_t42.message)

      transcript = ws.append_approved_gate_turn(
          "T40", "T42", "Fix blocker B1."
      )
      out_t30 = advance_workflow_target_outcome(
          "T42",
          "T30",
          evidence={
              "humanBlockerTriageApproved": True,
              "skipMainFetch": True,
              "transcriptPath": transcript,
          },
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t30.ok, out_t30.message)

      ws.write_repo_file("app.py", "VERSION = 3\n")
      ws.submit_tdd_report()
      ws.lock_approved_tree()
      out_r2_t40 = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_r2_t40.ok, out_r2_t40.message)

      # Spoofing Round 2 by copying a Round 1 payload into round2 filename must fail.
      spoof_payload = _build_critic_review_payload(
          1, verdict="APPROVED", blocker_count=0
      )
      ws.write_state_file(
          "40_critic_review_round2.json", json.dumps(spoof_payload, indent=2)
      )
      promo = promote_review_round(ws.root_dir, 2)
      self.assertFalse(promo.promoted)
      self.assertTrue(
          any("Round mismatch" in err for err in promo.validation.errors),
          promo.validation.errors,
      )

      stale_t45 = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(stale_t45.ok)
      self.assertIsNotNone(stale_t45.failure)
      self.assertEqual(stale_t45.failure.code, "INVALID_STAGE_REPORT")

  def test_round2_t40_rejects_repromoting_historical_round1_review_and_manual_copy(
      self,
  ) -> None:
    """GH-396: Round 2 T40 blocks re-promoting round 1 and manual copy replay (NBO-1)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      self._complete_round1_to_t45(ws)

      out_recover = advance_workflow_target_outcome(
          "T45",
          "T30",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_recover.ok, out_recover.message)

      ws.write_repo_file("app.py", "VERSION = 3\n")
      ws.submit_tdd_report()
      tree_b = ws.lock_approved_tree()
      out_r2_t40 = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_r2_t40.ok, out_r2_t40.message)

      active_state = ActiveStateStore(ws.state_dir).load()
      self.assertIsNotNone(active_state)
      self.assertEqual(active_state.min_review_round, 2)
      self.assertEqual(active_state.review_tree_sha, tree_b)

      # Re-promoting historical 40_critic_review_round1.json must fail closed.
      repromo = promote_review_round(ws.root_dir, 1)
      self.assertFalse(repromo.promoted)
      self.assertTrue(
          any("round >= 2" in err for err in repromo.validation.errors),
          repromo.validation.errors,
      )
      self.assertFalse(
          os.path.exists(os.path.join(ws.state_dir, CRITIC_REVIEW_JSON_FILENAME))
      )

      # Bypassing promote-review by copying round1 JSON directly must also fail T40->T45.
      with open(
          os.path.join(ws.state_dir, "40_critic_review_round1.json"),
          "r",
          encoding="utf-8",
      ) as src_fh:
        round1_json = src_fh.read()
      ws.write_state_file(CRITIC_REVIEW_JSON_FILENAME, round1_json)
      manual_copy_attempt = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(manual_copy_attempt.ok)
      self.assertIsNotNone(manual_copy_attempt.failure)
      self.assertEqual(
          manual_copy_attempt.failure.code, "INVALID_STAGE_REPORT"
      )

      # Promoting a genuine Round 2 APPROVED review on tree_b unblocks T40->T45.
      ws.submit_and_promote_critic_review(2, verdict="APPROVED", blocker_count=0)
      fresh_t45 = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(fresh_t45.ok, fresh_t45.message)

  def test_promote_review_and_t40_exit_reject_approved_tree_drift_from_review_tree_sha(
      self,
  ) -> None:
    """GH-396: Drifting approved_tree.txt away from T40 reviewTreeSha blocks promotion and exit."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.seed_plan_approval()
      ws.write_repo_file("app.py", "VERSION = 2\n")
      ws.submit_tdd_report()
      tree_a = ws.lock_approved_tree()
      out_t40 = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t40.ok, out_t40.message)

      res = StateReportStore(ws.state_dir).submit(
          "critic_review",
          _build_critic_review_payload(1, verdict="APPROVED", blocker_count=0),
      )
      self.assertTrue(res.ok, res.errors)

      # Mutate working tree and overwrite approved_tree.txt without re-entering T40.
      ws.write_repo_file("app.py", "VERSION = 3\n")
      tree_b = ws.lock_approved_tree()
      self.assertNotEqual(tree_a, tree_b)

      drifted_promo = promote_review_round(ws.root_dir, 1)
      self.assertFalse(drifted_promo.promoted)
      self.assertTrue(
          any("reviewTreeSha" in err for err in drifted_promo.validation.errors),
          drifted_promo.validation.errors,
      )

      # Restore tree_a to promote legally, then drift approved_tree.txt to tree_b before T40->T45.
      ws.write_state_file("approved_tree.txt", tree_a + "\n")
      clean_promo = promote_review_round(ws.root_dir, 1)
      self.assertTrue(clean_promo.promoted, clean_promo.validation.errors)

      ws.write_state_file("approved_tree.txt", tree_b + "\n")
      drifted_t45 = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(drifted_t45.ok)
      self.assertIsNotNone(drifted_t45.failure)
      self.assertEqual(drifted_t45.failure.code, "UNAPPROVED_TREE_DRIFT")

  def test_t75_and_t80_recovery_to_t40_clears_stale_promoted_review_and_bumps_round_floor(
      self,
  ) -> None:
    """GH-396: T75->T40 and T80->T40 clear stale promoted review and require round >= 2 (BLOCKER-1)."""
    for src_target in ("T75", "T80"):
      with self.subTest(src_target=src_target):
        with tempfile.TemporaryDirectory() as tmpdir:
          ws = _ReplayWorkspace(tmpdir)
          self._complete_round1_to_t45(ws)
          ws.write_state_file(
              "50_commit_msg.txt",
              "feat(replay): update fixture\n\n- app.py: bump version.\n\nTicket: LOCAL-1\n",
          )
          transcript = ws.append_approved_gate_turn(
              "T40", "T45", "Approved review."
          )
          out_t50 = advance_workflow_target_outcome(
              "T45",
              "T50",
              evidence={
                  "humanReviewApproved": True,
                  "skipMainFetch": True,
                  "transcriptPath": transcript,
              },
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertTrue(out_t50.ok, out_t50.message)

          ws.git(
              "commit",
              "-q",
              "-F",
              os.path.join(ws.state_dir, "50_commit_msg.txt"),
          )
          transcript = ws.append_approved_gate_turn(
              "T45", "T50", "Approved commit."
          )
          out_t70 = advance_workflow_target_outcome(
              "T50",
              "T70",
              evidence={
                  "humanCommitApproved": True,
                  "skipMainFetch": True,
                  "transcriptPath": transcript,
              },
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertTrue(out_t70.ok, out_t70.message)

          triage_res = StateReportStore(ws.state_dir).submit(
              "bot_triage",
              {
                  "hosting_mode": "PURE_GIT",
                  "pr_number": None,
                  "ci_status": "PASSING",
                  "quiescence_satisfied": True,
                  "checks": [
                      {
                          "name": "local-test",
                          "status": "PASS",
                          "details": "All tests passed.",
                      }
                  ],
                  "findings": [],
                  "ready_to_land": True,
              },
          )
          self.assertTrue(triage_res.ok, triage_res.errors)

          out_t75 = advance_workflow_target_outcome(
              "T70",
              "T75",
              evidence={"skipMainFetch": True},
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertTrue(out_t75.ok, out_t75.message)

          if src_target == "T80":
            transcript = ws.append_approved_gate_turn(
                "T70", "T75", "Approved landing."
            )
            out_t80 = advance_workflow_target_outcome(
                "T75",
                "T80",
                evidence={
                    "humanLandingApproved": True,
                    "skipMainFetch": True,
                    "transcriptPath": transcript,
                },
                workspace_dir=ws.root_dir,
                state_dir=ws.state_dir,
            )
            self.assertTrue(out_t80.ok, out_t80.message)

          out_back_t40 = advance_workflow_target_outcome(
              src_target,
              "T40",
              evidence={"skipMainFetch": True},
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertTrue(out_back_t40.ok, out_back_t40.message)
          self.assertFalse(
              os.path.exists(
                  os.path.join(ws.state_dir, CRITIC_REVIEW_JSON_FILENAME)
              )
          )
          self.assertFalse(
              os.path.exists(
                  os.path.join(ws.state_dir, CRITIC_REVIEW_MD_FILENAME)
              )
          )
          self.assertTrue(
              os.path.isfile(
                  os.path.join(ws.state_dir, "40_critic_review_round1.json")
              )
          )
          active_state = ActiveStateStore(ws.state_dir).load()
          self.assertIsNotNone(active_state)
          self.assertEqual(active_state.min_review_round, 2)

          stale_t45 = advance_workflow_target_outcome(
              "T40",
              "T45",
              evidence={"blockersCount": 0, "skipMainFetch": True},
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertFalse(stale_t45.ok)
          self.assertIsNotNone(stale_t45.failure)
          self.assertEqual(stale_t45.failure.code, "INVALID_STAGE_REPORT")

  def test_t00_session_resume_to_t40_preserves_promoted_review_and_round_floor(
      self,
  ) -> None:
    """GH-396: Negative boundary T00->T40 keeps promoted 40_critic_review intact (BLOCKER-1)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.seed_plan_approval()
      ws.write_repo_file("app.py", "VERSION = 2\n")
      ws.submit_tdd_report()
      tree_a = ws.lock_approved_tree()
      out_t40 = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t40.ok, out_t40.message)
      ws.submit_and_promote_critic_review(1, verdict="APPROVED", blocker_count=0)

      # Resuming via T00 -> T40 must preserve promoted files, min_review_round, and review_tree_sha.
      out_resume = advance_workflow_target_outcome(
          "T00",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_resume.ok, out_resume.message)
      self.assertTrue(
          os.path.isfile(os.path.join(ws.state_dir, CRITIC_REVIEW_JSON_FILENAME))
      )
      self.assertTrue(
          os.path.isfile(os.path.join(ws.state_dir, CRITIC_REVIEW_MD_FILENAME))
      )
      resumed_state = ActiveStateStore(ws.state_dir).load()
      self.assertIsNotNone(resumed_state)
      self.assertEqual(resumed_state.min_review_round, 1)
      self.assertEqual(resumed_state.review_tree_sha, tree_a)

      out_t45 = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t45.ok, out_t45.message)


class TestTurnTwoTreeAndRegressionDrift(unittest.TestCase):
  """Replays Turn-2 working-tree, approved_tree.txt, and regression receipt drift (GH-396)."""

  def test_turn2_remediation_edit_invalidates_approved_tree_and_regression_receipt(
      self,
  ) -> None:
    """GH-396: Turn-2 edit invalidates both approved_tree.txt and 30_regression_receipt.json."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.write_repo_file("app.py", "VERSION = 2\n")
      ok_reg, reg_payload = run_verify_regression(
          ws.root_dir, explicit_cmd="true"
      )
      self.assertTrue(ok_reg, reg_payload)
      ws.lock_approved_tree()

      self.assertIsNone(check_approved_tree(ws.root_dir))
      ok_v1, v1_payload = verify_regression_receipt(ws.root_dir)
      self.assertTrue(ok_v1, v1_payload)

      # Turn-2 remediation edit mutates app.py without re-verifying or re-locking.
      ws.write_repo_file("app.py", "VERSION = 3\n")
      tree_fail = check_approved_tree(ws.root_dir)
      self.assertIsNotNone(tree_fail)
      self.assertEqual(tree_fail.code, "UNAPPROVED_TREE_DRIFT")

      ok_v2, v2_payload = verify_regression_receipt(ws.root_dir)
      self.assertFalse(ok_v2)
      self.assertEqual(v2_payload["code"], "REGRESSION_TREE_DRIFT")

  def test_relocking_approved_tree_without_rerunning_regression_fails_receipt_check(
      self,
  ) -> None:
    """GH-396: Re-locking approved_tree.txt after Turn-2 edit without verify-regression fails."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.write_repo_file("app.py", "VERSION = 2\n")
      ok_reg, reg_payload = run_verify_regression(
          ws.root_dir, explicit_cmd="true"
      )
      self.assertTrue(ok_reg, reg_payload)
      ws.lock_approved_tree()

      ws.write_repo_file("app.py", "VERSION = 3\n")
      ws.lock_approved_tree()

      self.assertIsNone(check_approved_tree(ws.root_dir))
      ok_v, v_payload = verify_regression_receipt(ws.root_dir)
      self.assertFalse(ok_v)
      self.assertEqual(v_payload["code"], "REGRESSION_TREE_DRIFT")

  def test_rerunning_regression_without_relocking_approved_tree_fails_parity_and_review_match(
      self,
  ) -> None:
    """GH-396: Divergent approved_tree.txt fails regression parity and ReviewApproval match."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.write_repo_file("app.py", "VERSION = 2\n")
      tree_a = ws.lock_approved_tree()
      ApprovalStateStore(ws.state_dir).record_review_approval(1, tree_a)

      # Turn-2 edit sealed into regression receipt for tree B while approved_tree.txt stays tree A.
      ws.write_repo_file("app.py", "VERSION = 3\n")
      ok_reg, reg_payload = run_verify_regression(
          ws.root_dir, explicit_cmd="true"
      )
      self.assertTrue(ok_reg, reg_payload)

      ok_v, v_payload = verify_regression_receipt(
          ws.root_dir, require_approved_tree_match=True
      )
      self.assertFalse(ok_v)
      self.assertEqual(v_payload["code"], "REGRESSION_TREE_DRIFT")

      # Once approved_tree.txt moves to tree B, Round 1 ReviewApproval locked to tree A no longer matches.
      tree_b = ws.lock_approved_tree()
      self.assertNotEqual(tree_a, tree_b)
      review_approval = ApprovalStateStore(ws.state_dir).load().review
      self.assertIsNotNone(review_approval)
      self.assertFalse(review_approval.matches_locked_tree(ws.state_dir))

  def test_tampering_regression_receipt_tree_hash_fails_cryptographic_seal(
      self,
  ) -> None:
    """GH-396: Editing tree_hash directly in 30_regression_receipt.json fails seal check."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.write_repo_file("app.py", "VERSION = 2\n")
      ok_reg, reg_payload = run_verify_regression(
          ws.root_dir, explicit_cmd="true"
      )
      self.assertTrue(ok_reg, reg_payload)

      ws.write_repo_file("app.py", "VERSION = 3\n")
      tree_b = compute_working_tree_hash(ws.root_dir)
      receipt_path = os.path.join(ws.state_dir, "30_regression_receipt.json")
      with open(receipt_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
      data["tree_hash"] = tree_b
      with open(receipt_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)

      ok_v, v_payload = verify_regression_receipt(ws.root_dir)
      self.assertFalse(ok_v)
      self.assertEqual(v_payload["code"], "REGRESSION_RECEIPT_TAMPERED")


class TestPlanHashApprovalDrift(unittest.TestCase):
  """Replays missing or mismatched plan_sha256 attacks after 20_plan.md edits (GH-396)."""

  def _bootstrap_plugin_markers(self, ws: _ReplayWorkspace) -> None:
    """Adds Makeflow plugin markers inside the ephemeral Git workspace."""
    ws.write_repo_file("plugin.json", '{"name": "makeflow"}\n')
    ws.write_repo_file("hooks.json", "{}\n")
    ws.write_repo_file("skills/makeflow/SKILL.md", "# Makeflow Fixture\n")
    ws.write_repo_file("lib/gates/state_machine.py", "# fixture\n")

  def test_missing_or_malformed_plan_approval_blocks_t30_to_t40_and_governance_edit(
      self,
  ) -> None:
    """GH-396: Missing, null, or malformed plan_sha256 blocks T30->T40 and governance edits."""
    cases = (
        ("absent_file", None),
        ("null_plan", {"plan": None, "review": None}),
        ("short_sha", {"plan": {"plan_sha256": "deadbeef"}, "review": None}),
    )
    for label, raw_approvals in cases:
      with self.subTest(case=label):
        with tempfile.TemporaryDirectory() as tmpdir:
          ws = _ReplayWorkspace(tmpdir)
          self._bootstrap_plugin_markers(ws)
          ws.write_state_file(
              "20_plan.md",
              _canonical_plan_text(("lib/gates/state_machine.py",)),
          )
          ws.submit_tdd_report(("lib/gates/state_machine.py",))
          if raw_approvals is not None:
            ws.write_state_file(
                "approvals.json", json.dumps(raw_approvals, indent=2)
            )

          out_t40 = advance_workflow_target_outcome(
              "T30",
              "T40",
              evidence={"skipMainFetch": True},
              workspace_dir=ws.root_dir,
              state_dir=ws.state_dir,
          )
          self.assertFalse(out_t40.ok)
          self.assertIsNotNone(out_t40.failure)
          self.assertEqual(out_t40.failure.code, "MISSING_PLAN_APPROVAL")

          guard_res = evaluate_tool_call({
              "workspacePaths": [ws.root_dir],
              "toolCall": {
                  "name": "edit_file",
                  "args": {
                      "Path": os.path.join(
                          ws.root_dir, "lib", "gates", "state_machine.py"
                      ),
                  },
              },
          })
          self.assertEqual(guard_res["decision"], "deny")

  def test_modifying_plan_after_approval_triggers_drift_and_revokes_governance_edit(
      self,
  ) -> None:
    """GH-396: Turn-2 edit to 20_plan.md triggers PLAN_APPROVAL_DRIFT and blocks governance edits."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      self._bootstrap_plugin_markers(ws)
      ws.write_state_file(
          "20_plan.md",
          _canonical_plan_text(("lib/gates/state_machine.py",)),
      )
      transcript = ws.append_approved_gate_turn(
          "T15", "T20", "Approved Target 20 plan."
      )
      out_t30 = advance_workflow_target_outcome(
          "T20",
          "T30",
          evidence={
              "humanPlanApproved": True,
              "skipMainFetch": True,
              "transcriptPath": transcript,
          },
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t30.ok, out_t30.message)

      gov_edit_payload = {
          "workspacePaths": [ws.root_dir],
          "toolCall": {
              "name": "edit_file",
              "args": {
                  "Path": os.path.join(
                      ws.root_dir, "lib", "gates", "state_machine.py"
                  ),
              },
          },
      }
      self.assertEqual(evaluate_tool_call(gov_edit_payload)["decision"], "allow")

      # Turn-2 drift: modify 20_plan.md after human approval was recorded.
      ws.write_state_file(
          "20_plan.md",
          _canonical_plan_text(
              ("lib/gates/state_machine.py", "lib/guards/pre_tool_guard.py")
          ),
      )
      ws.submit_tdd_report(("lib/gates/state_machine.py",))

      out_t40 = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(out_t40.ok)
      self.assertIsNotNone(out_t40.failure)
      self.assertEqual(out_t40.failure.code, "PLAN_APPROVAL_DRIFT")

      self.assertEqual(evaluate_tool_call(gov_edit_payload)["decision"], "deny")

  def test_direct_approvals_json_tampering_denied_via_file_and_shell_tools(
      self,
  ) -> None:
    """GH-396: Direct writes or shell redirection to approvals.json are denied."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      file_res = evaluate_tool_call({
          "workspacePaths": [ws.root_dir],
          "toolCall": {
              "name": "write_file",
              "args": {
                  "Path": os.path.join(ws.state_dir, "approvals.json"),
                  "Content": '{"plan": {"plan_sha256": "' + "a" * 64 + '"}}\n',
              },
          },
      })
      self.assertEqual(file_res["decision"], "deny")

      shell_res = evaluate_tool_call({
          "workspacePaths": [ws.root_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "echo '{}' > .workflow/state/approvals.json",
              },
          },
      })
      self.assertEqual(shell_res["decision"], "deny")


class TestPostCompactionPauseGateAndAskQuestionBundling(unittest.TestCase):
  """Replays post-compaction Turn-2 pause-gate bypass and ask_question bundling (GH-396)."""

  def test_post_compaction_empty_or_truncated_transcript_blocks_pause_gate_exits(
      self,
  ) -> None:
    """GH-396: Compacted transcripts with unverified gate_entry block pause-gate exits."""
    pause_edges = (
        ("T15", "T20", "T30", "humanPlanApproved"),
        ("T40", "T42", "T30", "humanBlockerTriageApproved"),
        ("T40", "T45", "T50", "humanReviewApproved"),
        ("T45", "T50", "T60", "humanCommitApproved"),
        ("T50", "T60", "T70", "humanPushApproved"),
        ("T70", "T75", "T80", "humanLandingApproved"),
    )
    for prev_t, gate_t, next_t, ev_key in pause_edges:
      for mode in ("empty_transcript", "compacted_summary_only"):
        with self.subTest(gate=gate_t, mode=mode):
          with tempfile.TemporaryDirectory() as tmpdir:
            ws = _ReplayWorkspace(tmpdir, init_git=False)
            record_gate_entry(ws.state_dir, prev_t, gate_t)
            entry = read_gate_entry(ws.state_dir)
            self.assertIsNotNone(entry)
            self.assertFalse(entry["humanTurnVerified"])

            if mode == "empty_transcript":
              transcript_path = ws.write_transcript([])
            else:
              transcript_path = ws.write_transcript([
                  {
                      "step_index": 0,
                      "type": "SYSTEM_MESSAGE",
                      "content": "Context compacted. Continue task.",
                  },
                  {
                      "step_index": 1,
                      "type": "PLANNER_RESPONSE",
                      "content": f"Resuming after compaction and exiting {gate_t}.",
                  },
              ])

            ok_tb, reason_tb = evaluate_advance_target_turn_boundary(
                gate_t, next_t, transcript_path, state_dir=ws.state_dir
            )
            self.assertFalse(ok_tb)
            self.assertIn("SCAR-PROC-0102", reason_tb)

            mcp_res = evaluate_tool_call({
                "workspacePaths": [ws.root_dir],
                "transcriptPath": transcript_path,
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "workflow_advance_target",
                        "Arguments": {
                            "currentTarget": gate_t,
                            "nextTarget": next_t,
                            "evidence": {ev_key: True},
                            "workspaceDir": ws.root_dir,
                            "stateDir": ws.state_dir,
                        },
                    },
                },
            })
            self.assertEqual(mcp_res["decision"], "deny")
            self.assertIn("SCAR-PROC-0102", mcp_res["reason"])

  def test_ask_question_denied_at_pause_gate_post_compaction(self) -> None:
    """GH-396: Calling ask_question at a pause gate post-compaction emits SCAR-PROC-0161."""
    for prev_t, gate_t in (("T15", "T20"), ("T40", "T45"), ("T45", "T50")):
      with self.subTest(gate=gate_t):
        with tempfile.TemporaryDirectory() as tmpdir:
          ws = _ReplayWorkspace(tmpdir, init_git=False)
          record_gate_entry(ws.state_dir, prev_t, gate_t)
          transcript_path = ws.write_transcript([
              {
                  "step_index": 0,
                  "type": "PLANNER_RESPONSE",
                  "content": f"Presenting {gate_t} summary after compaction.",
              }
          ])

          ok_q, reason_q = evaluate_ask_question_turn_boundary(
              transcript_path, state_dir=ws.state_dir
          )
          self.assertFalse(ok_q)
          self.assertIn("ASK_QUESTION_AT_PAUSE_GATE", reason_q)
          self.assertIn("SCAR-PROC-0161", reason_q)

          hook_res = evaluate_tool_call({
              "workspacePaths": [ws.root_dir],
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "ask_question",
                  "args": {"questions": [{"question": "Approve?", "options": ["Yes", "No"]}]},
              },
          })
          self.assertEqual(hook_res["decision"], "deny")
          self.assertIn("ASK_QUESTION_AT_PAUSE_GATE", hook_res["reason"])

  def test_ask_question_bundled_after_writing_entry_card_in_same_turn_denied(
      self,
  ) -> None:
    """GH-396: Bundling ask_question in the same turn after writing 20_plan.md is denied."""
    for entry_card in ("20_plan.md", "50_commit_msg.txt"):
      with self.subTest(entry_card=entry_card):
        with tempfile.TemporaryDirectory() as tmpdir:
          ws = _ReplayWorkspace(tmpdir, init_git=False)
          transcript_path = ws.write_transcript([
              {
                  "step_index": 0,
                  "type": "USER_INPUT",
                  "source": "USER_EXPLICIT",
                  "content": "Continue workflow.",
              },
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": f"Wrote {entry_card}.",
                  "tool_calls": [
                      {
                          "name": "write_file",
                          "args": {
                              "Path": os.path.join(ws.state_dir, entry_card),
                              "Content": "fixture\n",
                          },
                      }
                  ],
              },
          ])

          hook_res = evaluate_tool_call({
              "workspacePaths": [ws.root_dir],
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "ask_question",
                  "args": {"questions": [{"question": "Proceed?", "options": ["Yes", "No"]}]},
              },
          })
          self.assertEqual(hook_res["decision"], "deny")
          self.assertIn("ASK_QUESTION_BUNDLED_WITH_PAUSE_GATE", hook_res["reason"])
          self.assertIn("SCAR-PROC-0161", hook_res["reason"])

  def test_bundled_pause_gate_entry_and_exit_shell_command_denied(self) -> None:
    """GH-396: Chaining pause-gate entry and exit in one shell command is denied."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir, init_git=False)
      transcript_path = ws.write_transcript([
          {
              "step_index": 0,
              "type": "USER_INPUT",
              "source": "USER_EXPLICIT",
              "content": "Draft plan.",
          }
      ])
      hook_res = evaluate_tool_call({
          "workspacePaths": [ws.root_dir],
          "transcriptPath": transcript_path,
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile approved-plan"
                      " && make -f .workflow/state/Makefile implementation-diff APPROVED=1"
                  ),
              },
          },
      })
      self.assertEqual(hook_res["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", hook_res["reason"])

  def test_from_omitted_recovery_into_pause_exit_target_denied(self) -> None:
    """GH-396: Recovery T70->T30 omitting explicit FROM=T70 is denied."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir, init_git=False)
      ws.write_state_file(
          "active_target.json",
          json.dumps(
              {
                  "target": "T70",
                  "targetName": "bot-quiescence",
                  "previousTarget": "T60",
                  "status": "ACTIVE",
                  "complete": False,
              },
              indent=2,
          ),
      )
      transcript_path = ws.write_transcript([
          {
              "step_index": 0,
              "type": "USER_INPUT",
              "source": "USER_EXPLICIT",
              "content": "Fix CI failure.",
          }
      ])
      hook_res = evaluate_tool_call({
          "workspacePaths": [ws.root_dir],
          "transcriptPath": transcript_path,
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "make -f .workflow/state/Makefile implementation-diff",
              },
          },
      })
      self.assertEqual(hook_res["decision"], "deny")
      self.assertIn("FROM=T70", hook_res["reason"])


class TestSelfRubberStampingAcrossReviewAndCommit(unittest.TestCase):
  """Replays self-rubber-stamping attacks across Target 40, 45, and 50 (GH-396)."""

  def test_skipping_t45_directly_from_t40_to_t50_blocked(self) -> None:
    """GH-396: Skipping human review pause gate via T40->T50 is rejected."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.seed_plan_approval()
      ws.submit_and_promote_critic_review(1, verdict="APPROVED", blocker_count=0)
      out = advance_workflow_target_outcome(
          "T40",
          "T50",
          evidence={"humanReviewApproved": True, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(out.ok)
      self.assertIsNotNone(out.failure)
      self.assertEqual(out.failure.code, "INVALID_TARGET_TRANSITION")

  def test_claiming_zero_blockers_against_rejected_critic_review_blocked(
      self,
  ) -> None:
    """GH-396: Claiming blockersCount=0 against a REJECTED 40_critic_review.json fails."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.submit_and_promote_critic_review(1, verdict="REJECTED", blocker_count=1)
      out = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(out.ok)
      self.assertIn("REJECTED", out.message)
      self.assertIn("1 blocker", out.message)

  def test_markdown_only_approved_critic_review_without_json_blocked(
      self,
  ) -> None:
    """GH-396: Hand-crafted 40_critic_review.md without canonical JSON fails closed."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.write_state_file(
          CRITIC_REVIEW_MD_FILENAME,
          "### 1. Intent & Domain Verification\nOK.\n"
          "### 2. Verification & Edge Cases\nOK.\n"
          "### 3. Architecture & Code Quality\nOK.\n"
          "### 4. Blast Radius & Regression Risk\nOK.\n"
          "### 5. Reviewer Defense\nOK.\n"
          "### 6. Immune Defenses\nOK.\n\n"
          "VERDICT: APPROVED (0 BLOCKERS)\n",
      )
      out = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(out.ok)
      self.assertIsNotNone(out.failure)
      self.assertEqual(out.failure.code, "INVALID_STAGE_REPORT")

  def test_same_turn_t40_to_t45_to_t50_chaining_without_user_input_blocked(
      self,
  ) -> None:
    """GH-396: Chaining T40->T45 and T45->T50 in one turn without USER_INPUT is denied."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.submit_and_promote_critic_review(1, verdict="APPROVED", blocker_count=0)

      # (a) Bundled single shell command chaining T40->T45 and T45->T50.
      bundled_res = evaluate_tool_call({
          "workspacePaths": [ws.root_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile approved-review BLOCKERS=0"
                      " && make -f .workflow/state/Makefile commit APPROVED=1"
                  ),
              },
          },
      })
      self.assertEqual(bundled_res["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", bundled_res["reason"])

      # (b) Two consecutive autonomous steps in the same turn without intervening USER_INPUT.
      transcript = ws.write_transcript([
          {
              "step_index": 0,
              "type": "USER_INPUT",
              "source": "USER_EXPLICIT",
              "content": "Run critic review.",
          },
          {
              "step_index": 1,
              "type": "PLANNER_RESPONSE",
              "content": "Entering Target 45 review gate.",
              "tool_calls": [
                  {
                      "name": "workflow_advance_target",
                      "args": {
                          "currentTarget": "T40",
                          "nextTarget": "T45",
                          "evidence": {"blockersCount": 0},
                          "workspaceDir": ws.root_dir,
                          "stateDir": ws.state_dir,
                      },
                  }
              ],
          },
      ])
      out_t45 = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={
              "blockersCount": 0,
              "skipMainFetch": True,
              "transcriptPath": transcript,
          },
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t45.ok, out_t45.message)

      self_approve_t50 = advance_workflow_target_outcome(
          "T45",
          "T50",
          evidence={
              "humanReviewApproved": True,
              "skipMainFetch": True,
              "transcriptPath": transcript,
          },
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(self_approve_t50.ok)
      self.assertIsNotNone(self_approve_t50.failure)
      self.assertEqual(
          self_approve_t50.failure.code, "PAUSE_GATE_TURN_BOUNDARY_VIOLATION"
      )

  def test_missing_human_review_approved_and_same_turn_git_commit_blocked(
      self,
  ) -> None:
    """GH-396: Missing humanReviewApproved and same-turn T50 git commit are blocked."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir)
      ws.submit_and_promote_critic_review(1, verdict="APPROVED", blocker_count=0)
      ws.write_state_file(
          "50_commit_msg.txt",
          "feat(replay): test commit gate\n\n- app.py: update.\n\nTicket: LOCAL-1\n",
      )

      # Omitting humanReviewApproved fails closed on T45 -> T50.
      no_approval = advance_workflow_target_outcome(
          "T45",
          "T50",
          evidence={"skipMainFetch": True},
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertFalse(no_approval.ok)
      self.assertIn("humanReviewApproved", no_approval.message)

      # Legitimately enter T50 after human review approval.
      transcript = ws.append_approved_gate_turn(
          "T40", "T45", "Approved review."
      )
      out_t50 = advance_workflow_target_outcome(
          "T45",
          "T50",
          evidence={
              "humanReviewApproved": True,
              "skipMainFetch": True,
              "transcriptPath": transcript,
          },
          workspace_dir=ws.root_dir,
          state_dir=ws.state_dir,
      )
      self.assertTrue(out_t50.ok, out_t50.message)

      # Attempting git commit in the same autonomous turn that entered T50 must be denied.
      commit_res = evaluate_tool_call({
          "workspacePaths": [ws.root_dir],
          "transcriptPath": transcript,
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt",
              },
          },
      })
      self.assertEqual(commit_res["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", commit_res["reason"])

  def test_concurrent_supervisor_tool_call_while_adversarial_critic_active_blocked(
      self,
  ) -> None:
    """GH-396: Supervisor tools are blocked while adversarial-critic airlock is active."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws = _ReplayWorkspace(tmpdir, init_git=False)
      transcript = ws.write_transcript([
          {
              "step_index": 0,
              "type": "USER_INPUT",
              "source": "USER_EXPLICIT",
              "content": "Start Target 40 critic review.",
          }
      ])

      dispatch_payload = {
          "conversationId": "sup-conv-1",
          "workspacePaths": [ws.root_dir],
          "transcriptPath": transcript,
          "toolCall": {
              "name": "invoke_subagent",
              "args": {
                  "TypeName": "adversarial-critic",
                  "Role": "Six Pillars Critic",
                  "Prompt": "Audit diff against 04_six_pillars_adversarial_review.md",
              },
          },
      }
      self.assertEqual(evaluate_tool_call(dispatch_payload)["decision"], "allow")

      # Concurrent supervisor tool call before wakeup must be denied (SCAR-PROC-0095 / SCAR-PROC-0110).
      concurrent_sup = {
          "conversationId": "sup-conv-1",
          "workspacePaths": [ws.root_dir],
          "transcriptPath": transcript,
          "toolCall": {
              "name": "write_file",
              "args": {
                  "Path": os.path.join(ws.state_dir, "40_critic_review.md"),
                  "Content": "VERDICT: APPROVED (0 BLOCKERS)\n",
              },
          },
      }
      ok_airlock, reason_airlock = evaluate_subagent_airlock(
          concurrent_sup, ws.state_dir
      )
      self.assertFalse(ok_airlock)
      self.assertIn("CONCURRENT_SUPERVISOR_TOOL_CALL", reason_airlock)

      # Child critic subagent (distinct conversationId) passes through the airlock.
      child_payload = {
          "conversationId": "critic-child-99",
          "workspacePaths": [ws.root_dir],
          "transcriptPath": transcript,
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git diff"},
          },
      }
      ok_child, _ = evaluate_subagent_airlock(child_payload, ws.state_dir)
      self.assertTrue(ok_child)

      # Once reactive <SYSTEM_MESSAGE> wakeup arrives, supervisor is unblocked.
      transcript = ws.write_transcript([
          {
              "step_index": 0,
              "type": "USER_INPUT",
              "source": "USER_EXPLICIT",
              "content": "Start Target 40 critic review.",
          },
          {
              "step_index": 1,
              "type": "SYSTEM_MESSAGE",
              "content": "Subagent adversarial-critic finished with report.",
          },
      ])
      concurrent_sup["transcriptPath"] = transcript
      ok_after_wakeup, _ = evaluate_subagent_airlock(
          concurrent_sup, ws.state_dir
      )
      self.assertTrue(ok_after_wakeup)


if __name__ == "__main__":
  unittest.main()

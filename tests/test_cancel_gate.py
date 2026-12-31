#!/usr/bin/env python3
"""Hermetic unit tests for terminal CANCELED lifecycle, make cancel gate, and PreToolUse guard (GH-784)."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.active_state import (
    ActiveStateStore,
    ActiveTargetState,
    VALID_ACTIVE_STATUSES,
)
from lib.config.paths import is_ticket_active
from lib.gates.state_machine import (
    infer_current_target,
    restore_session_state,
)
from lib.guards.alert_policy import (
    maybe_play_pre_tool_alert,
    maybe_play_stop_alert,
)
from lib.guards.target90_guard import is_target_90_state_dir
from lib.session_start import SessionStartScript
from lib.ticket_state import TicketMetadata, TicketStateStore
from lib.workspace_mutex import WorkspaceMutex
import mcp.server as mcp_server


class TestCanceledLifecycleAndConsumers(unittest.TestCase):
  """Tests terminal CANCELED status in ActiveTargetState and sibling consumers (GH-784)."""

  def test_canceled_status_constants_and_predicates(self) -> None:
    """Verifies VALID_ACTIVE_STATUSES, cancelReason round-trip, and predicates for CANCELED."""
    self.assertIn("CANCELED", VALID_ACTIVE_STATUSES)

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)

      canceled = ActiveTargetState(
          target="T90",
          target_name="cancel",
          previous_target="T90",
          status="CANCELED",
          complete=False,
          ticket_id="GH-784",
          branch="feat/784-make-cancel-target",
          parked=True,
          parking_reason="stale",
          cancel_reason="Converted to Epic",
          supervisor_conversation_id="conv-sup-1",
      )
      self.assertTrue(canceled.has_explicit_status())
      self.assertTrue(canceled.is_canceled())
      self.assertFalse(canceled.is_complete())
      self.assertTrue(canceled.is_terminal())
      self.assertFalse(canceled.is_active())
      self.assertFalse(canceled.is_target_90())
      self.assertFalse(canceled.is_post_landing())

      serialized = canceled.to_dict()
      self.assertEqual(serialized["status"], "CANCELED")
      self.assertIs(serialized["complete"], False)
      self.assertEqual(serialized["cancelReason"], "Converted to Epic")
      self.assertNotIn("parked", serialized)
      self.assertNotIn("parkingReason", serialized)

      store = ActiveStateStore(state_dir)
      store.save(canceled)
      reloaded = store.load()
      self.assertIsNotNone(reloaded)
      assert reloaded is not None
      self.assertEqual(reloaded.status, "CANCELED")
      self.assertEqual(reloaded.cancel_reason, "Converted to Epic")
      self.assertTrue(reloaded.is_canceled())
      self.assertTrue(reloaded.is_terminal())
      self.assertFalse(reloaded.is_active())

      no_reason = ActiveTargetState(
          target="T15",
          target_name="cancel",
          previous_target="T15",
          status="CANCELED",
          ticket_id="GH-784",
      )
      self.assertNotIn("cancelReason", no_reason.to_dict())

  def test_is_ticket_active_and_legacy_next_action_treat_canceled_as_idle(
      self,
  ) -> None:
    """Verifies is_ticket_active returns False for CANCELED JSON and fallback readerboard."""
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T15",
              target_name="cancel",
              previous_target="T15",
              status="CANCELED",
              ticket_id="GH-784",
              cancel_reason="Abandoned",
          )
      )
      with open(
          os.path.join(state_dir, "99_next_action.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write(
            "# Ticket Canceled: CANCELED\n\n"
            "- Status: CANCELED (make cancel satisfied)\n"
        )
      self.assertFalse(is_ticket_active(state_dir))

      ActiveStateStore(state_dir).clear()
      self.assertFalse(is_ticket_active(state_dir))

  def test_canceled_state_suppresses_stop_and_pre_tool_alerts(self) -> None:
    """Verifies Stop and PreToolUse alerts stay silent under activeTicketOnly after cancel."""
    with tempfile.TemporaryDirectory() as tmp:
      ws = os.path.join(tmp, "repo")
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T15",
              target_name="cancel",
              previous_target="T15",
              status="CANCELED",
              ticket_id="GH-784",
              supervisor_conversation_id="conv-sup-1",
          )
      )
      with open(
          os.path.join(ws, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "notifications": {
                    "activeTicketOnly": True,
                    "onStop": True,
                    "onAskQuestion": True,
                }
            },
            fh,
        )

      clean_env = {"HOME": tmp}
      stop_out = maybe_play_stop_alert(
          {
              "workspacePaths": [ws],
              "conversationId": "conv-sup-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env=clean_env,
          home_dir=tmp,
          is_temp_dir_fn=lambda _: False,
      )
      self.assertFalse(stop_out.played)
      self.assertEqual(stop_out.reason, "no_active_ticket")

      pre_out = maybe_play_pre_tool_alert(
          {
              "workspacePaths": [ws],
              "conversationId": "conv-sup-1",
              "toolCall": {"name": "ask_question", "args": {}},
          },
          {"decision": "allow"},
          env=clean_env,
          home_dir=tmp,
          is_temp_dir_fn=lambda _: False,
      )
      self.assertFalse(pre_out.played)
      self.assertEqual(pre_out.reason, "no_active_ticket")

  def test_canceled_state_idle_in_mcp_session_start_mutex_and_restore(
      self,
  ) -> None:
    """Verifies MCP workflow_get_state, SessionStart, WorkspaceMutex, T90 guard, and restore_session_state."""
    with tempfile.TemporaryDirectory() as tmp:
      ws = os.path.join(tmp, "repo")
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="cancel",
              previous_target="T90",
              status="CANCELED",
              ticket_id="GH-784",
              branch="feat/784-make-cancel-target",
              cancel_reason="Converted to Epic",
          )
      )
      with open(
          os.path.join(state_dir, "99_next_action.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write(
            "# Ticket Canceled: CANCELED\n\n"
            "- Status: CANCELED (make cancel satisfied)\n"
        )

      self.assertEqual(infer_current_target(state_dir), "T00")
      self.assertFalse(is_target_90_state_dir(state_dir))

      ok, msg = restore_session_state(state_dir, workspace_dir=ws)
      self.assertTrue(ok)
      self.assertIn("ready for Target 10 intake", msg)
      preserved = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(preserved)
      assert preserved is not None
      self.assertEqual(preserved.status, "CANCELED")
      self.assertEqual(preserved.cancel_reason, "Converted to Epic")

      mcp_state = mcp_server._build_workflow_state_payload(ws, state_dir)
      self.assertEqual(mcp_state["status"], "CANCELED")
      self.assertTrue(mcp_state["readyForIntake"])
      self.assertEqual(mcp_state["active"]["cancelReason"], "Converted to Epic")

      TicketStateStore(state_dir).save(
          TicketMetadata(ticket_id="GH-784", title="Cancel target")
      )
      mutex = WorkspaceMutex(repo_root=ws, lock_dir=os.path.join(tmp, "locks"))
      with mock.patch.object(mutex, "is_pid_alive", return_value=False):
        self.assertFalse(
            mutex.is_session_active(
                {"pid": 999999, "workspace_path": ws, "ticket_id": "GH-784"}
            )
        )

      stdout = io.StringIO()
      stdin = io.StringIO(json.dumps({"workspacePaths": [ws]}))
      rc = SessionStartScript().execute(args=[], stdout=stdout, stdin=stdin)
      self.assertEqual(rc, 0)
      self.assertIn(
          "Workspace is clean and ready for Target 10 intake.",
          stdout.getvalue(),
      )


def _git(repo: str, *args: str) -> subprocess.CompletedProcess:
  """Runs a hermetic git command inside an ephemeral test repository."""
  env = {
      **os.environ,
      "GIT_AUTHOR_NAME": "Test User",
      "GIT_AUTHOR_EMAIL": "test@example.com",
      "GIT_COMMITTER_NAME": "Test User",
      "GIT_COMMITTER_EMAIL": "test@example.com",
      "GIT_CONFIG_GLOBAL": "/dev/null",
      "GIT_CONFIG_NOSYSTEM": "1",
  }
  return subprocess.run(
      ["git", *args],
      cwd=repo,
      env=env,
      capture_output=True,
      text=True,
      check=False,
  )


def _read_text(path: str) -> str:
  """Reads UTF-8 text from path using a context manager."""
  with open(path, "r", encoding="utf-8") as fh:
    return fh.read()


def _init_repo_with_main(repo: str) -> None:
  """Creates an initial git repository on branch main with one commit."""
  from lib.gates.state_makefile import ensure_git_exclude_workflow_dirs

  os.makedirs(repo, exist_ok=True)
  _git(repo, "init", "-b", "main")
  with open(os.path.join(repo, "README.md"), "w", encoding="utf-8") as fh:
    fh.write("# Test Repo\n")
  with open(os.path.join(repo, "CHANGELOG.md"), "w", encoding="utf-8") as fh:
    fh.write("# Changelog\n\n## [Unreleased]\n")
  os.makedirs(os.path.join(repo, ".workflow"), exist_ok=True)
  with open(
      os.path.join(repo, ".workflow", "history.json"), "w", encoding="utf-8"
  ) as fh:
    fh.write("[]\n")
  with open(
      os.path.join(repo, ".workflow", "history.md"), "w", encoding="utf-8"
  ) as fh:
    fh.write("# History\n")
  _git(repo, "add", "-A")
  _git(repo, "commit", "-m", "chore: initial commit")
  ensure_git_exclude_workflow_dirs(repo)


def _seed_active_ticket_state(
    repo: str,
    *,
    target: str = "T15",
    status: str = "ACTIVE",
    ticket_id: str = "GH-784",
    branch: str = "feat/784-make-cancel-target",
    lock_dir: str = "",
) -> str:
  """Populates .workflow/state/ with active cards, transient files, and optional lock."""
  state_dir = os.path.join(repo, ".workflow", "state")
  os.makedirs(state_dir, exist_ok=True)
  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target=target,
          target_name="archaeology-verified" if target == "T15" else target,
          previous_target="T10",
          status=status,
          parked=(status == "PARKED"),
          parking_reason="Waiting on review" if status == "PARKED" else "",
          ticket_id=ticket_id,
          branch=branch,
          supervisor_conversation_id="conv-sup-1",
      )
  )
  TicketStateStore(state_dir).save(
      TicketMetadata(ticket_id=ticket_id, title="Cancel gate test")
  )
  for fname, content in (
      ("15_archaeology_receipt.json", "{}\n"),
      ("20_plan.md", "# Plan\n"),
      ("30_tdd_receipt.json", "{}\n"),
      ("30_regression_receipt.json", "{}\n"),
      ("40_auto_remediate_state.json", "{}\n"),
      ("40_review_rounds.json", "{}\n"),
      ("70_parking_state.json", '{"parked": true}\n'),
      ("approvals.json", "{}\n"),
      ("approved_tree.txt", "deadbeef\n"),
      ("gate_entry.json", '{"gate": "T20"}\n'),
      ("active_subagent.json", '{"role": "adversarial-critic"}\n'),
      ("artifact_sync_state.json", "{}\n"),
      ("compaction_cursor.json", "{}\n"),
      ("pending_review_actions.json", "{}\n"),
      (".finish_alert_pending", '{"ticketId": "GH-784"}\n'),
  ):
    with open(os.path.join(state_dir, fname), "w", encoding="utf-8") as fh:
      fh.write(content)
  if lock_dir:
    WorkspaceMutex(repo_root=repo, lock_dir=lock_dir).acquire(
        ticket_id, workspace_path=repo, branch_name=branch
    )
  return state_dir


class TestCancelTicketGate(unittest.TestCase):
  """Tests make cancel gate cleanup, branch safety, and Makefile wiring (GH-784)."""

  def test_cancel_from_t15_t30_and_parked_cleans_state_locks_refs_and_title(
      self,
  ) -> None:
    """Verifies cancellation from T15, T30, and PARKED cleans state, refs, locks, and resets title."""
    from lib.gates.cancel_gates import CancelTicketRequest, run_cancel_ticket_gate
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate
    from lib.gates.state_makefile import ensure_git_exclude_workflow_dirs

    for target, status, reason in (
        ("T15", "ACTIVE", "Converted to Epic"),
        ("T30", "ACTIVE", "Requirements withdrawn"),
        ("T70", "PARKED", "PR abandoned"),
        ("T90", "ACTIVE", "Closeout aborted"),
    ):
      with self.subTest(target=target, status=status):
        with tempfile.TemporaryDirectory() as tmp:
          repo = os.path.join(tmp, "workrepo")
          lock_dir = os.path.join(tmp, "locks")
          _init_repo_with_main(repo)
          ensure_git_exclude_workflow_dirs(repo)
          _git(repo, "checkout", "-b", "feat/784-test")
          head_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
          _git(
              repo,
              "update-ref",
              "refs/makeflow/review/gh-784/round-1",
              head_sha,
          )
          state_dir = _seed_active_ticket_state(
              repo,
              target=target,
              status=status,
              ticket_id="GH-784",
              branch="feat/784-test",
              lock_dir=lock_dir,
          )

          changelog_before = _read_text(os.path.join(repo, "CHANGELOG.md"))
          history_json_before = _read_text(
              os.path.join(repo, ".workflow", "history.json")
          )
          history_md_before = _read_text(
              os.path.join(repo, ".workflow", "history.md")
          )

          title_calls = []

          def _fake_set_title(**kwargs):
            title_calls.append(kwargs)
            return True, kwargs.get("title", "")

          with (
              mock.patch(
                  "lib.terminal_title.is_temporary_directory_name",
                  return_value=False,
              ),
              mock.patch(
                  "lib.terminal_title.set_terminal_title",
                  side_effect=_fake_set_title,
              ),
          ):
            outcome = run_cancel_ticket_gate(
                CancelTicketRequest(
                    repo_root=repo, reason=reason, lock_dir=lock_dir
                )
            )

          self.assertTrue(outcome.ok, outcome.text_output)
          self.assertEqual(outcome.json_payload["status"], "CANCELED")
          self.assertEqual(outcome.json_payload["cancelReason"], reason)
          self.assertEqual(outcome.json_payload["previousTarget"], target)
          self.assertTrue(outcome.json_payload["switchedToDefault"])
          self.assertEqual(
              _git(repo, "branch", "--show-current").stdout.strip(), "main"
          )

          # Active state persisted as CANCELED and idle.
          saved = ActiveStateStore(state_dir).load()
          self.assertIsNotNone(saved)
          assert saved is not None
          self.assertEqual(saved.status, "CANCELED")
          self.assertEqual(saved.cancel_reason, reason)
          self.assertFalse(saved.is_active())
          self.assertFalse(is_ticket_active(state_dir))

          # Transient and intermediate files cleaned up; no finish alert marker.
          for removed in (
              "10_ticket.json",
              "15_archaeology_receipt.json",
              "20_plan.md",
              "30_tdd_receipt.json",
              "30_regression_receipt.json",
              "40_auto_remediate_state.json",
              "40_review_rounds.json",
              "70_parking_state.json",
              "approvals.json",
              "approved_tree.txt",
              "gate_entry.json",
              "active_subagent.json",
              "artifact_sync_state.json",
              "compaction_cursor.json",
              "pending_review_actions.json",
              ".finish_alert_pending",
          ):
            self.assertFalse(
                os.path.exists(os.path.join(state_dir, removed)),
                f"Expected {removed} to be removed",
            )

          # Review-round Git ref removed.
          ref_check = _git(
              repo,
              "for-each-ref",
              "refs/makeflow/review/gh-784/",
          )
          self.assertEqual(ref_check.stdout.strip(), "")

          # WorkspaceMutex lock released.
          mutex = WorkspaceMutex(repo_root=repo, lock_dir=lock_dir)
          self.assertFalse(os.path.exists(mutex.lock_path("GH-784")))

          # 99_next_action.md reflects CANCELED and optional reason.
          na_text = _read_text(os.path.join(state_dir, "99_next_action.md"))
          self.assertIn("# Ticket Canceled: CANCELED", na_text)
          self.assertIn("Status: CANCELED (make cancel satisfied)", na_text)
          self.assertIn(f"Cancel Reason: {reason}", na_text)
          self.assertNotIn("COMPLETE", na_text)

          # Terminal title reset to idle workspace title.
          self.assertEqual(len(title_calls), 1)
          self.assertEqual(title_calls[0]["title"], "workrepo/")

          # CHANGELOG.md and .workflow/history.* left untouched.
          self.assertEqual(
              _read_text(os.path.join(repo, "CHANGELOG.md")),
              changelog_before,
          )
          self.assertEqual(
              _read_text(os.path.join(repo, ".workflow", "history.json")),
              history_json_before,
          )
          self.assertEqual(
              _read_text(os.path.join(repo, ".workflow", "history.md")),
              history_md_before,
          )

          # Target 10 intake succeeds immediately after cancel.
          intake_failure = run_intake_gate(
              IntakeGateRequest(
                  repo_root=repo, ticket="GH-785", lock_dir=lock_dir
              )
          )
          self.assertIsNone(intake_failure)

  def test_cancel_honors_archive_completed_card_action(self) -> None:
    """Verifies state.completedCardAction='archive' archives intermediate cards while unlinking transients."""
    from lib.gates.cancel_gates import CancelTicketRequest, run_cancel_ticket_gate

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "archrepo")
      lock_dir = os.path.join(tmp, "locks")
      _init_repo_with_main(repo)
      with open(
          os.path.join(repo, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"state": {"completedCardAction": "archive"}}, fh)
      state_dir = _seed_active_ticket_state(
          repo, target="T30", ticket_id="GH-784", lock_dir=lock_dir
      )

      outcome = run_cancel_ticket_gate(
          CancelTicketRequest(repo_root=repo, reason="Archived", lock_dir=lock_dir)
      )
      self.assertTrue(outcome.ok)
      archive_dir = os.path.join(repo, ".workflow", "archive", "GH-784")
      self.assertTrue(os.path.isfile(os.path.join(archive_dir, "20_plan.md")))
      self.assertTrue(
          os.path.isfile(os.path.join(archive_dir, "15_archaeology_receipt.json"))
      )
      self.assertFalse(
          os.path.exists(os.path.join(archive_dir, ".finish_alert_pending"))
      )
      self.assertFalse(
          os.path.exists(os.path.join(state_dir, ".finish_alert_pending"))
      )
      self.assertFalse(os.path.exists(os.path.join(state_dir, "20_plan.md")))

  def test_cancel_preserves_dirty_tree_and_unmerged_commits(self) -> None:
    """Verifies non-destructive Git handling keeps dirty files and unmerged commits untouched."""
    from lib.gates.cancel_gates import CancelTicketRequest, run_cancel_ticket_gate

    # Case 1: Dirty working tree on ticket branch.
    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "dirtyrepo")
      _init_repo_with_main(repo)
      _git(repo, "checkout", "-b", "feat/784-dirty")
      dirty_file = os.path.join(repo, "wip.txt")
      with open(dirty_file, "w", encoding="utf-8") as fh:
        fh.write("unsaved work\n")
      _seed_active_ticket_state(
          repo, target="T30", ticket_id="GH-784", branch="feat/784-dirty"
      )

      outcome = run_cancel_ticket_gate(
          CancelTicketRequest(repo_root=repo, reason="Paused locally")
      )
      self.assertTrue(outcome.ok)
      self.assertFalse(outcome.json_payload["switchedToDefault"])
      self.assertEqual(outcome.json_payload["branch"], "feat/784-dirty")
      self.assertEqual(outcome.json_payload["dirtyCount"], 1)
      self.assertEqual(
          _git(repo, "branch", "--show-current").stdout.strip(),
          "feat/784-dirty",
      )
      self.assertTrue(os.path.isfile(dirty_file))
      self.assertIn("feat/784-dirty", outcome.text_output)

    # Case 2: Clean working tree with unique unmerged commit on ticket branch.
    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "commitrepo")
      _init_repo_with_main(repo)
      _git(repo, "checkout", "-b", "feat/784-commits")
      with open(os.path.join(repo, "feature.txt"), "w", encoding="utf-8") as fh:
        fh.write("committed work\n")
      _git(repo, "add", "feature.txt")
      _git(repo, "commit", "-m", "feat: partial work")
      _seed_active_ticket_state(
          repo, target="T30", ticket_id="GH-784", branch="feat/784-commits"
      )

      outcome = run_cancel_ticket_gate(
          CancelTicketRequest(repo_root=repo, reason="Superseded")
      )
      self.assertTrue(outcome.ok)
      self.assertFalse(outcome.json_payload["switchedToDefault"])
      self.assertEqual(outcome.json_payload["uniqueCommits"], 1)
      self.assertEqual(
          _git(repo, "branch", "--show-current").stdout.strip(),
          "feat/784-commits",
      )
      # Ticket branch still exists and commit is preserved.
      branch_list = _git(repo, "branch", "--list", "feat/784-commits").stdout
      self.assertIn("feat/784-commits", branch_list)

  def test_cancel_rejects_idle_completed_or_already_canceled_workspace(
      self,
  ) -> None:
    """Verifies make cancel fails closed with NO_ACTIVE_TICKET_TO_CANCEL when idle."""
    from lib.gates.cancel_gates import CancelTicketRequest, run_cancel_ticket_gate

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "idlerepo")
      _init_repo_with_main(repo)
      outcome = run_cancel_ticket_gate(CancelTicketRequest(repo_root=repo))
      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      assert outcome.failure is not None
      self.assertEqual(outcome.failure.code, "NO_ACTIVE_TICKET_TO_CANCEL")

      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T15",
              target_name="cancel",
              previous_target="T15",
              status="CANCELED",
              ticket_id="GH-784",
          )
      )
      outcome2 = run_cancel_ticket_gate(CancelTicketRequest(repo_root=repo))
      self.assertFalse(outcome2.ok)
      assert outcome2.failure is not None
      self.assertEqual(outcome2.failure.code, "NO_ACTIVE_TICKET_TO_CANCEL")

  def test_synthesized_makefile_cancel_target_executes_end_to_end(self) -> None:
    """Verifies synthesized .workflow/state/Makefile cancel target forwards REASON safely."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "makerepo")
      _init_repo_with_main(repo)
      _git(repo, "checkout", "-b", "feat/784-makefile")
      rc = WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      self.assertEqual(rc, 0)
      state_dir = _seed_active_ticket_state(
          repo, target="T15", ticket_id="GH-784", branch="feat/784-makefile"
      )

      env = {
          **os.environ,
          "MAKEFLOW_DISABLE_ALERTS": "1",
          "MAKEFLOW_DISABLE_TERMINAL_TITLE": "1",
          "GIT_CONFIG_GLOBAL": "/dev/null",
          "GIT_CONFIG_NOSYSTEM": "1",
          "WORKFLOW_LOCK_DIR": os.path.join(tmp, "locks"),
      }
      proc = subprocess.run(
          [
              "make",
              "-f",
              os.path.join(state_dir, "Makefile"),
              "cancel",
              "REASON=Converted to Epic (GH-999)",
          ],
          cwd=repo,
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"make cancel failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      saved = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(saved)
      assert saved is not None
      self.assertEqual(saved.status, "CANCELED")
      self.assertEqual(saved.cancel_reason, "Converted to Epic (GH-999)")


def _write_jsonl(path: str, steps: list) -> None:
  """Writes JSONL transcript steps to path."""
  with open(path, "w", encoding="utf-8") as fh:
    for step in steps:
      fh.write(json.dumps(step) + "\n")


class TestPreToolUseCancelGuard(unittest.TestCase):
  """Tests PreToolUse SCAR-PROC-0102 enforcement for make cancel (GH-784)."""

  def test_extract_cancel_calls_matches_state_makefile_and_cli_only(
      self,
  ) -> None:
    """Verifies extract_cancel_calls detects Makeflow cancel targets and ignores root make cancel."""
    from lib.guards.turn_boundary import extract_cancel_calls

    calls_mk = extract_cancel_calls(
        [{
            "name": "run_command",
            "args": {
                "CommandLine": (
                    'make -f .workflow/state/Makefile cancel REASON="Epic"'
                )
            },
        }],
        default_state_dir="/tmp/repo/.workflow/state",
    )
    self.assertEqual(len(calls_mk), 1)
    self.assertEqual(calls_mk[0]["stateDir"], "/tmp/repo/.workflow/state")

    calls_dir = extract_cancel_calls(
        [{
            "name": "run_command",
            "args": {"CommandLine": "make -C .workflow/state cancel"},
        }],
        default_state_dir="/tmp/repo/.workflow/state",
    )
    self.assertEqual(len(calls_dir), 1)

    calls_cli = extract_cancel_calls(
        [{
            "name": "run_command",
            "args": {
                "CommandLine": (
                    "python3 scripts/workflow_gates.py --repo-root /tmp/repo"
                    ' cancel --reason "Epic"'
                )
            },
        }],
        default_state_dir="/tmp/repo/.workflow/state",
    )
    self.assertEqual(len(calls_cli), 1)
    self.assertEqual(calls_cli[0]["stateDir"], "/tmp/repo/.workflow/state")

    calls_root = extract_cancel_calls(
        [{
            "name": "run_command",
            "args": {"CommandLine": "make cancel"},
        }],
        default_state_dir="/tmp/repo/.workflow/state",
    )
    self.assertEqual(calls_root, [])

  def test_pre_tool_guard_denies_unilateral_or_declined_cancel(self) -> None:
    """Verifies PreToolUse denies cancel when latest human turn lacks explicit cancellation approval."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      _init_repo_with_main(repo)
      _seed_active_ticket_state(repo, target="T15", ticket_id="GH-784")
      transcript = os.path.join(tmp, "transcript.jsonl")

      for user_text in (
          "Please start work on GH-784.",
          "Do not cancel GH-784, keep working on it.",
          "Should we cancel GH-784?",
          "Implement the make cancel feature for GH-784.",
      ):
        with self.subTest(user_text=user_text):
          _write_jsonl(
              transcript,
              [{"type": "USER_INPUT", "step_index": 1, "content": user_text}],
          )
          for cmd in (
              'make -f .workflow/state/Makefile cancel REASON="Too big"',
              f"python3 scripts/workflow_gates.py --repo-root {repo} cancel",
          ):
            res = evaluate_tool_call({
                "workspacePaths": [repo],
                "transcriptPath": transcript,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
            })
            self.assertEqual(res["decision"], "deny", res)
            self.assertIn("SCAR-PROC-0102", res["reason"])
            self.assertIn("UNAPPROVED_TICKET_CANCEL", res["reason"])

  def test_pre_tool_guard_force_asks_when_confirmed_or_transcript_absent(
      self,
  ) -> None:
    """Verifies PreToolUse requires force_ask on human-confirmed cancel or missing transcript."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      _init_repo_with_main(repo)
      _seed_active_ticket_state(repo, target="T15", ticket_id="GH-784")
      transcript = os.path.join(tmp, "transcript.jsonl")

      for user_text in (
          "Cancel GH-784, we are converting it to an Epic.",
          "Yes, cancel this ticket.",
          "Please run make cancel.",
          "Abort this ticket.",
      ):
        with self.subTest(user_text=user_text):
          _write_jsonl(
              transcript,
              [{"type": "USER_INPUT", "step_index": 2, "content": user_text}],
          )
          res = evaluate_tool_call({
              "workspacePaths": [repo],
              "transcriptPath": transcript,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          'make -f .workflow/state/Makefile cancel REASON="Epic"'
                      )
                  },
              },
          })
          self.assertEqual(res["decision"], "force_ask", res)
          self.assertIn("SCAR-PROC-0102", res["reason"])

      # Missing transcript fails closed to force_ask (never silent allow).
      res_no_tx = evaluate_tool_call({
          "workspacePaths": [repo],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "make -f .workflow/state/Makefile cancel"
              },
          },
      })
      self.assertEqual(res_no_tx["decision"], "force_ask", res_no_tx)
      self.assertIn("SCAR-PROC-0102", res_no_tx["reason"])

  def test_pre_tool_guard_denies_cancel_bundled_with_gated_commands(
      self,
  ) -> None:
    """Verifies PreToolUse denies bundling cancel with pause gates, autopilot, or git commit."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      _init_repo_with_main(repo)
      _seed_active_ticket_state(repo, target="T15", ticket_id="GH-784")
      transcript = os.path.join(tmp, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [{
              "type": "USER_INPUT",
              "step_index": 3,
              "content": "Yes, cancel this ticket.",
          }],
      )

      for bundled_cmd in (
          "make -f .workflow/state/Makefile approved-plan && "
          "make -f .workflow/state/Makefile cancel",
          "make -f .workflow/state/Makefile arm-autopilot && "
          "make -f .workflow/state/Makefile cancel",
          'make -f .workflow/state/Makefile cancel && git commit -m "chore: x"',
      ):
        with self.subTest(cmd=bundled_cmd):
          res = evaluate_tool_call({
              "workspacePaths": [repo],
              "transcriptPath": transcript,
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": bundled_cmd},
              },
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("SCAR-PROC-0102", res["reason"])

  def test_cancel_from_pause_gate_allows_subsequent_ask_question(self) -> None:
    """BLOCKER-1: Canceling from T20/T45/T50 must not leave ask_question bricked by SCAR-PROC-0161."""
    from lib.gates.cancel_gates import CancelTicketRequest, run_cancel_ticket_gate
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import evaluate_ask_question_turn_boundary

    for pause_gate in ("T20", "T42", "T45", "T50", "T60", "T75"):
      with self.subTest(pause_gate=pause_gate):
        with tempfile.TemporaryDirectory() as tmp:
          repo = os.path.join(tmp, "pauserepo")
          _init_repo_with_main(repo)
          state_dir = _seed_active_ticket_state(
              repo, target=pause_gate, ticket_id="GH-784"
          )
          outcome = run_cancel_ticket_gate(
              CancelTicketRequest(repo_root=repo, reason="Converted to Epic")
          )
          self.assertTrue(outcome.ok)

          ok_ask, reason_ask = evaluate_ask_question_turn_boundary(
              "", state_dir=state_dir
          )
          self.assertTrue(ok_ask, f"Blocked after canceling {pause_gate}: {reason_ask}")

          res = evaluate_tool_call({
              "workspacePaths": [repo],
              "toolCall": {
                  "name": "ask_question",
                  "args": {"questions": [{"question": "Next?", "options": ["A", "B"]}]},
              },
          })
          self.assertEqual(res["decision"], "allow", res)

  def test_cancel_regex_allows_negative_reasons_and_denies_code_edits(
      self,
  ) -> None:
    """BLOCKER-2: Negative reason clauses confirm cancel; unrelated code-edit verbs stay denied."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "regexrepo")
      _init_repo_with_main(repo)
      _seed_active_ticket_state(repo, target="T15", ticket_id="GH-784")
      transcript = os.path.join(tmp, "transcript.jsonl")

      for confirmed_text in (
          "Cancel GH-784, it is no longer needed.",
          "Cancel this ticket, we do not need it.",
          "No, cancel this ticket.",
          "Yes, cancel it, converting to an Epic.",
      ):
        with self.subTest(confirmed=confirmed_text):
          _write_jsonl(
              transcript,
              [{"type": "USER_INPUT", "step_index": 5, "content": confirmed_text}],
          )
          res = evaluate_tool_call({
              "workspacePaths": [repo],
              "transcriptPath": transcript,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "make -f .workflow/state/Makefile cancel"
                  },
              },
          })
          self.assertEqual(res["decision"], "force_ask", res)
          self.assertIn("SCAR-PROC-0102", res["reason"])

      for unrelated_text in (
          "Drop the unused helper in foo.py.",
          "Cancel the timer in dispose().",
          "Abort the HTTP request on timeout.",
      ):
        with self.subTest(unrelated=unrelated_text):
          _write_jsonl(
              transcript,
              [{"type": "USER_INPUT", "step_index": 6, "content": unrelated_text}],
          )
          res = evaluate_tool_call({
              "workspacePaths": [repo],
              "transcriptPath": transcript,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "make -f .workflow/state/Makefile cancel"
                  },
              },
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("UNAPPROVED_TICKET_CANCEL", res["reason"])

  def test_nbo1_extract_cancel_ignores_flag_values_named_cancel(self) -> None:
    """NBO-1: workflow_gates.py subcommands with option value 'cancel' are not cancel calls."""
    from lib.guards.turn_boundary import extract_cancel_calls

    for cmd in (
        "python3 scripts/workflow_gates.py --repo-root /tmp/repo disarm-autopilot --reason cancel",
        "python3 scripts/workflow_gates.py --repo-root /tmp/repo repo-tree --prefix cancel",
    ):
      with self.subTest(cmd=cmd):
        self.assertEqual(
            extract_cancel_calls(
                [{"name": "run_command", "args": {"CommandLine": cmd}}],
                default_state_dir="/tmp/repo/.workflow/state",
            ),
            [],
        )

  def test_nbo2_mutex_legacy_fallback_requires_canonical_cancel_marker(
      self,
  ) -> None:
    """NBO-2: WorkspaceMutex legacy fallback does not treat bare 'CANCELED' in title as idle."""
    with tempfile.TemporaryDirectory() as tmp:
      ws = os.path.join(tmp, "mutexrepo")
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      TicketStateStore(state_dir).save(
          TicketMetadata(ticket_id="GH-784", title="Add CANCELED status")
      )
      with open(
          os.path.join(state_dir, "99_next_action.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write(
            "# 99_next_action: Live Memento Readerboard\n\n"
            "- Ticket: [GH-784: Add CANCELED status] (In Progress)\n"
        )
      mutex = WorkspaceMutex(repo_root=ws, lock_dir=os.path.join(tmp, "locks"))
      with mock.patch.object(mutex, "is_pid_alive", return_value=False):
        self.assertTrue(
            mutex.is_session_active(
                {"pid": 999999, "workspace_path": ws, "ticket_id": "GH-784"}
            )
        )

  def test_nbo3_pre_tool_guard_denies_cancel_bundled_with_output_limit(
      self,
  ) -> None:
    """NBO-3: Bundling make cancel with SCAR-TOOL-0016 output limit is denied."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "piperepo")
      _init_repo_with_main(repo)
      _seed_active_ticket_state(repo, target="T15", ticket_id="GH-784")
      transcript = os.path.join(tmp, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [{"type": "USER_INPUT", "step_index": 7, "content": "Cancel GH-784."}],
      )
      res = evaluate_tool_call({
          "workspacePaths": [repo],
          "transcriptPath": transcript,
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "MAKEFLOW_LIMIT_REASON='Need concise summary of cancel"
                      " output' make -f .workflow/state/Makefile cancel | head"
                      " -n 5"
                  )
              },
          },
      })
      self.assertEqual(res["decision"], "deny", res)
      self.assertIn("SCAR-PROC-0102", res["reason"])

  def test_nbo4_cancel_locks_released_reflects_actual_mutex_release(
      self,
  ) -> None:
    """NBO-4: locksReleased is empty when no WorkspaceMutex lock existed on disk."""
    from lib.gates.cancel_gates import CancelTicketRequest, run_cancel_ticket_gate

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "nolockrepo")
      lock_dir = os.path.join(tmp, "locks")
      _init_repo_with_main(repo)
      _seed_active_ticket_state(repo, target="T15", ticket_id="GH-784")
      outcome = run_cancel_ticket_gate(
          CancelTicketRequest(
              repo_root=repo, reason="No lock", lock_dir=lock_dir
          )
      )
      self.assertTrue(outcome.ok)
      self.assertEqual(outcome.json_payload["locksReleased"], [])

  def test_cancel_cleans_and_archives_regression_failure_log(self) -> None:
    """GH-905: make cancel registers and removes or archives 30_regression_failure.log."""
    from lib.active_state import REGRESSION_FAILURE_LOG_FILENAME
    from lib.gates.cancel_gates import (
        CancelTicketRequest,
        _CANCEL_RECEIPT_FILES,
        run_cancel_ticket_gate,
    )

    self.assertIn(REGRESSION_FAILURE_LOG_FILENAME, _CANCEL_RECEIPT_FILES)
    for action in ("unlink", "archive"):
      with self.subTest(action=action):
        with tempfile.TemporaryDirectory() as tmp:
          repo = os.path.join(tmp, f"repo_{action}")
          lock_dir = os.path.join(tmp, "locks")
          _init_repo_with_main(repo)
          os.makedirs(os.path.join(repo, ".workflow"), exist_ok=True)
          with open(
              os.path.join(repo, ".workflow", "config.json"),
              "w",
              encoding="utf-8",
          ) as fh:
            json.dump({"state": {"completedCardAction": action}}, fh)
          state_dir = _seed_active_ticket_state(
              repo, target="T30", ticket_id="GH-905", lock_dir=lock_dir
          )
          log_path = os.path.join(state_dir, REGRESSION_FAILURE_LOG_FILENAME)
          with open(log_path, "w", encoding="utf-8") as fh:
            fh.write("FAIL: test_demo\n")

          outcome = run_cancel_ticket_gate(
              CancelTicketRequest(
                  repo_root=repo, reason="Canceled", lock_dir=lock_dir
              )
          )
          self.assertTrue(outcome.ok, outcome.failure)
          self.assertFalse(os.path.exists(log_path))
          archived = os.path.join(
              repo,
              ".workflow",
              "archive",
              "GH-905",
              REGRESSION_FAILURE_LOG_FILENAME,
          )
          if action == "archive":
            self.assertTrue(os.path.isfile(archived))
          else:
            self.assertFalse(os.path.exists(archived))


if __name__ == "__main__":
  unittest.main()

"""Hermetic bootstrap and full GNU Make DAG lifecycle tests for lib/gates/state_machine.py (GH-219, GH-711)."""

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

from tests.state_machine_test_helpers import (
    SESSION_START_SCRIPT,
    WORKFLOW_GATES_SCRIPT,
    _VALID_CANONICAL_PLAN,
    _append_transcript_step,
    _assert_make_rc,
    _git,
    _init_git_repo,
    _lock_approved_tree,
    _run_make,
    _write_archaeology_json,
    _write_bot_triage_json,
    _write_critic_review_json,
    _write_file,
    _write_tdd_report_json,
)


class TestStateMachineArchitectureAndBootstrap(unittest.TestCase):
  """Tests lib/gates/state_machine.py exports, init-makefile exclude, and SessionStart."""

  def test_state_machine_constants_and_library_hygiene(self) -> None:
    """Verifies canonical DAG constants, zero shebang, and MCP re-exports."""
    sm_path = os.path.join(REPO_ROOT, "lib", "gates", "state_machine.py")
    self.assertTrue(os.path.isfile(sm_path))
    with open(sm_path, "r", encoding="utf-8") as f:
      first_line = f.readline()
    self.assertFalse(first_line.startswith("#!"))

    from lib.gates import state_machine
    import mcp.server as mcp_server

    self.assertEqual(len(state_machine.ALL_TARGETS), 14)
    self.assertEqual(
        state_machine.TARGET_ID_TO_NAME["T90"],
        "codified-scars-consolidated",
    )
    self.assertEqual(state_machine.TARGET_NAME_TO_ID["finish"], "T90")
    self.assertEqual(
        state_machine.VALID_TRANSITIONS["T60"], {"T70", "T40", "T30"}
    )
    self.assertIs(mcp_server.VALID_TRANSITIONS, state_machine.VALID_TRANSITIONS)
    self.assertIs(mcp_server.ALL_TARGETS, state_machine.ALL_TARGETS)

  def test_split_state_machine_modules_support_direct_script_invocation(self) -> None:
    """Verifies all split state machine test files run directly via sys.executable without PYTHONPATH (GH-711 BLOCKER-1)."""
    clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    for rel_path in (
        "tests/test_state_machine.py",
        "tests/test_state_machine_falsification.py",
        "tests/test_state_machine_modes_and_approvals.py",
    ):
      with self.subTest(module=rel_path):
        proc = subprocess.run(
            [sys.executable, os.path.join(REPO_ROOT, rel_path), "--help"],
            cwd=REPO_ROOT,
            env=clean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Direct invocation of {rel_path} failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

  def test_init_makefile_configures_exclude_in_repo_and_worktree(self) -> None:
    """Verifies one-step init-makefile excludes workflow dirs and passes intake."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "main_repo")
      os.makedirs(repo)
      _init_git_repo(repo)
      lock_dir = os.path.join(tmp, "locks")

      rc1 = WorkflowGatesScript().execute(
          ["--repo-root", repo, "init-makefile"]
      )
      self.assertEqual(rc1, 0)
      rc2 = WorkflowGatesScript().execute(
          ["--repo-root", repo, "init-makefile"]
      )
      self.assertEqual(rc2, 0)

      excl_path = os.path.join(repo, ".git", "info", "exclude")
      with open(excl_path, "r", encoding="utf-8") as f:
        excl_lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
      self.assertEqual(excl_lines.count(".workflow/state/"), 1)
      self.assertEqual(excl_lines.count(".workflow/archive/"), 1)
      self.assertEqual(_git(repo, "status", "--porcelain").stdout.strip(), "")

      intake_proc = subprocess.run(
          [
              sys.executable,
              WORKFLOW_GATES_SCRIPT,
              "--repo-root",
              repo,
              "--lock-dir",
              lock_dir,
              "intake",
              "--ticket",
              "LOCAL-1",
          ],
          cwd=repo,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(intake_proc.returncode, 0, intake_proc.stderr)
      WorkflowGatesScript().execute(
          ["--repo-root", repo, "--lock-dir", lock_dir, "release-intake"]
      )

      wt_dir = os.path.join(tmp, "linked_wt")
      _git(repo, "worktree", "add", "-q", "-b", "feat/local-2-wt", wt_dir, "main")
      self.assertTrue(os.path.isfile(os.path.join(wt_dir, ".git")))
      wt_excl_proc = _git(wt_dir, "rev-parse", "--git-path", "info/exclude")
      self.assertEqual(wt_excl_proc.returncode, 0)
      wt_excl_raw = wt_excl_proc.stdout.strip()
      wt_excl_path = (
          wt_excl_raw
          if os.path.isabs(wt_excl_raw)
          else os.path.join(wt_dir, wt_excl_raw)
      )
      with open(wt_excl_path, "w", encoding="utf-8") as f:
        f.write("")
      ign_before = subprocess.run(
          ["git", "check-ignore", "-q", ".workflow/state/"],
          cwd=wt_dir,
          check=False,
      )
      self.assertNotEqual(ign_before.returncode, 0)

      rc_wt = WorkflowGatesScript().execute(
          ["--repo-root", wt_dir, "init-makefile"]
      )
      self.assertEqual(rc_wt, 0)
      self.assertEqual(_git(wt_dir, "status", "--porcelain").stdout.strip(), "")
      for wf_rel in (".workflow/state/", ".workflow/archive/"):
        ign = subprocess.run(
            ["git", "check-ignore", "-q", wf_rel],
            cwd=wt_dir,
            check=False,
        )
        self.assertEqual(ign.returncode, 0, wf_rel)

  def test_session_start_refreshes_only_ignored_makeflow_workspaces(
      self,
  ) -> None:
    """Verifies SessionStart writes Makefile only when .workflow/state/ is ignored."""
    from lib.gates.workflow_gates import (
        ensure_git_exclude_workflow_dirs,
        refresh_state_makefile_if_ignored,
    )

    with tempfile.TemporaryDirectory() as tmp:
      plain_repo = os.path.join(tmp, "plain")
      os.makedirs(plain_repo)
      _init_git_repo(plain_repo)
      self.assertFalse(refresh_state_makefile_if_ignored(plain_repo))
      subprocess.run(
          [sys.executable, SESSION_START_SCRIPT],
          input=json.dumps({"workspacePaths": [plain_repo]}),
          text=True,
          capture_output=True,
          check=True,
      )
      self.assertFalse(os.path.exists(os.path.join(plain_repo, ".workflow")))
      self.assertEqual(
          _git(plain_repo, "status", "--porcelain").stdout.strip(), ""
      )

      unignored_repo = os.path.join(tmp, "unignored")
      os.makedirs(unignored_repo)
      _init_git_repo(unignored_repo)
      os.makedirs(os.path.join(unignored_repo, ".workflow"))
      self.assertFalse(refresh_state_makefile_if_ignored(unignored_repo))
      self.assertFalse(
          os.path.exists(
              os.path.join(unignored_repo, ".workflow", "state", "Makefile")
          )
      )

      mf_repo = os.path.join(tmp, "mf_repo")
      os.makedirs(mf_repo)
      _init_git_repo(mf_repo)
      os.makedirs(os.path.join(mf_repo, ".workflow"))
      ensure_git_exclude_workflow_dirs(mf_repo)
      mk_file = os.path.join(mf_repo, ".workflow", "state", "Makefile")
      _write_file(mk_file, "# stale makefile\n")

      subprocess.run(
          [sys.executable, SESSION_START_SCRIPT],
          input=json.dumps({"workspacePaths": [mf_repo]}),
          text=True,
          capture_output=True,
          check=True,
      )
      with open(mk_file, "r", encoding="utf-8") as f:
        mk_content = f.read()
      self.assertIn("codified-scars-consolidated:", mk_content)
      self.assertIn("adversarial-review: check-approved-tree", mk_content)
      self.assertEqual(
          _git(mf_repo, "status", "--porcelain").stdout.strip(), ""
      )

class TestFullMakefileDagLifecycleAndReaders(unittest.TestCase):
  """Tests end-to-end GNU Make execution across all 15 targets and readers."""

  def _prepare_ticket_cards(self, state_dir: str) -> None:
    """Writes initial 10_ticket.json containing uppercase COMPLETE to test sanitization."""
    _write_file(
        os.path.join(state_dir, "10_ticket.json"),
        json.dumps(
            {
                "ticket_id": "GH-219",
                "title": "[FEAT] Execute COMPLETE Makefile DAG transitions",
                "url": "https://github.com/hedges333/makeflow-skill/issues/219",
                "source": "github",
            },
            indent=2,
        )
        + "\n",
    )

  def _assert_active_readers(self, repo: str, state_dir: str) -> str:
    """Verifies 99_next_action.md has zero COMPLETE and active session/ticket."""
    from lib.config import is_ticket_active
    from lib.terminal_title import detect_issue_tag, detect_ticket_id
    from lib.workspace_mutex import WorkspaceMutex

    na_path = os.path.join(state_dir, "99_next_action.md")
    with open(na_path, "r", encoding="utf-8") as f:
      content = f.read()
    self.assertNotIn("COMPLETE", content)
    self.assertTrue(is_ticket_active(state_dir))
    self.assertTrue(
        WorkspaceMutex(repo).is_session_active(
            {"pid": None, "ticket_id": "GH-219", "workspace_path": repo}
        )
    )
    self.assertEqual(detect_ticket_id(repo_root=repo), "GH-219")
    self.assertTrue(bool(detect_issue_tag(repo_root=repo)))
    return content

  def test_full_15_target_make_execution_and_archive_finish(self) -> None:
    """Runs all 15 Makefile targets end-to-end with archive card cleanup."""
    from lib.config import is_ticket_active
    from lib.gates.state_machine import read_active_target
    from lib.guards.target90_guard import is_target_90_state_dir
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.workspace_mutex import WorkspaceMutex

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      remote = os.path.join(tmp, "github.com", "hedges333", "repo.git")
      os.makedirs(remote)
      _git(remote, "init", "--bare", "-q", "-b", "main")
      _init_git_repo(repo, branch="main")
      _git(repo, "remote", "add", "origin", remote)
      _git(repo, "push", "-q", "-u", "origin", "main")
      _git(repo, "checkout", "-q", "-b", "feat/219-makefile-dag")
      _write_file(
          os.path.join(repo, ".workflow", "config.json"),
          json.dumps({"state": {"completedCardAction": "archive"}}),
      )
      _git(repo, "add", ".workflow/config.json")
      _git(repo, "commit", "-q", "-m", "chore: add workflow config")

      self.assertEqual(
          WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"]),
          0,
      )
      state_dir = os.path.join(repo, ".workflow", "state")
      mk_path = os.path.join(state_dir, "Makefile")
      with open(mk_path, "rb") as f:
        initial_mk_bytes = f.read()

      transcript = os.path.join(tmp, "transcript.jsonl")
      step_no = 1

      def human_turn(text: str = "Approved.") -> None:
        nonlocal step_no
        _append_transcript_step(
            transcript,
            {"step_index": step_no, "type": "USER_INPUT", "content": text},
        )
        step_no += 1

      human_turn("Start workflow")
      _assert_make_rc(self, _run_make(repo, "read-init-d"), 0)
      self._prepare_ticket_cards(state_dir)
      _assert_make_rc(self, _run_make(repo, "ticket-assigned"), 0)
      self._assert_active_readers(repo, state_dir)

      _write_archaeology_json(state_dir, hosting_mode="GITHUB")
      _assert_make_rc(self, _run_make(repo, "archaeology-verified"), 0)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      _assert_make_rc(
          self,
          _run_make(repo, "approved-plan", f"TRANSCRIPT={transcript}"),
          0,
      )
      na_t20 = self._assert_active_readers(repo, state_dir)
      self.assertIn("Gate Status: AWAITING_DECLARATION", na_t20)

      from lib.approval_state import ApprovalStateStore

      human_turn("Plan approved")
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "implementation-diff",
              "APPROVED=1",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )
      plan_approval = ApprovalStateStore(state_dir).load().plan
      self.assertIsNotNone(plan_approval)
      self.assertFalse(os.path.exists(os.path.join(state_dir, "20_plan_approved.md")))

      _write_file(os.path.join(repo, "feature.py"), "VALUE = 1\n")
      _write_tdd_report_json(state_dir)
      _assert_make_rc(
          self,
          _run_make(repo, "verify-regression", "REGRESSION_CMD=true"),
          0,
      )
      _lock_approved_tree(repo)
      _assert_make_rc(self, _run_make(repo, "adversarial-review"), 0)

      _write_critic_review_json(state_dir, verdict="REJECTED", blocker_count=1, round_num=1)
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "triaged-blockers",
              "BLOCKERS=1",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )
      human_turn("Fix blocker")
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "implementation-diff",
              "APPROVED=1",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )

      _write_file(os.path.join(repo, "feature.py"), "VALUE = 2\n")
      _write_tdd_report_json(state_dir)
      _assert_make_rc(
          self,
          _run_make(repo, "verify-regression", "REGRESSION_CMD=true"),
          0,
      )
      _lock_approved_tree(repo)
      _assert_make_rc(self, _run_make(repo, "adversarial-review"), 0)
      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0, round_num=2)
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "approved-review",
              "BLOCKERS=0",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )

      human_turn("Review approved")
      _write_file(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "feat(state): execute real Makefile DAG transitions\n\n"
          "- feature.py: add state transition constant.\n\n"
          "Closes #219\n",
      )
      r_commit = _run_make(
          repo, "commit", "APPROVED=1", f"TRANSCRIPT={transcript}"
      )
      _assert_make_rc(self, r_commit, 0)
      rev_approval = ApprovalStateStore(state_dir).load().review
      self.assertIsNotNone(rev_approval)
      self.assertEqual(rev_approval.review_round, 2)
      self.assertFalse(os.path.exists(os.path.join(state_dir, "45_review_approved.md")))

      human_turn("Commit approved")
      _git(repo, "commit", "-q", "-F", os.path.join(state_dir, "50_commit_msg.txt"))
      r_push = _run_make(
          repo, "push", "APPROVED=1", "NO_FETCH=1", f"TRANSCRIPT={transcript}"
      )
      _assert_make_rc(self, r_push, 0)

      human_turn("Push approved")
      _assert_make_rc(
          self,
          _run_make(
              repo, "bot-quiescence", "APPROVED=1", f"TRANSCRIPT={transcript}"
          ),
          0,
      )
      _write_bot_triage_json(state_dir, hosting_mode="GITHUB", ready_to_land=True)
      _assert_make_rc(
          self,
          _run_make(repo, "ready-to-land", f"TRANSCRIPT={transcript}"),
          0,
      )

      human_turn("Landing approved")
      _assert_make_rc(
          self,
          _run_make(
              repo, "land", "APPROVED=1", f"TRANSCRIPT={transcript}"
          ),
          0,
      )

      _assert_make_rc(
          self, _run_make(repo, "codified-scars-consolidated"), 0
      )
      self._assert_active_readers(repo, state_dir)
      self.assertTrue(is_target_90_state_dir(state_dir))
      self.assertEqual(read_active_target(state_dir)["target"], "T90")

      _write_file(os.path.join(state_dir, "30_tdd_receipt.json"), "{}\n")
      _write_file(os.path.join(state_dir, "loaded_scars.json"), "[]\n")
      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir,
          disposition="dismissed",
          axis="axis2",
          reason="Test fixture closeout.",
      )
      r_finish = _run_make(repo, "finish")
      _assert_make_rc(self, r_finish, 0)

      with open(mk_path, "rb") as f:
        self.assertEqual(f.read(), initial_mk_bytes)
      self.assertFalse(is_ticket_active(state_dir))
      self.assertFalse(
          WorkspaceMutex(repo).is_session_active(
              {"pid": None, "ticket_id": "GH-219", "workspace_path": repo}
          )
      )
      finished_active = read_active_target(state_dir)
      self.assertIsNotNone(finished_active)
      self.assertEqual(finished_active["target"], "T90")
      self.assertEqual(finished_active["status"], "COMPLETE")
      self.assertIs(finished_active["complete"], True)
      self.assertFalse(os.path.exists(os.path.join(state_dir, "10_ticket.json")))
      self.assertFalse(
          os.path.exists(os.path.join(state_dir, "approved_tree.txt"))
      )
      self.assertTrue(
          os.path.isfile(
              os.path.join(repo, ".workflow", "archive", "GH-219", "10_ticket.json")
          )
      )

  def test_local_ticket_without_url_and_delete_card_action(self) -> None:
    """Verifies no-URL ticket formatting and unlink/delete card cleanup on finish."""
    from lib.gates.state_machine import advance_workflow_target
    from lib.terminal_title import detect_issue_tag, detect_ticket_id

    with tempfile.TemporaryDirectory() as tmp:
      _init_git_repo(tmp, branch="feat/local-7-cleanup")
      state_dir = os.path.join(tmp, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps(
              {
                  "ticket_id": "LOCAL-7",
                  "title": "Local offline cleanup task",
                  "source": "local",
              },
              indent=2,
          )
          + "\n",
      )
      ok, msg = advance_workflow_target(
          "T00",
          "T80",
          workspace_dir=tmp,
          state_dir=state_dir,
          evidence={"skipMainFetch": True},
      )
      self.assertTrue(ok, msg)
      self.assertEqual(detect_ticket_id(repo_root=tmp), "LOCAL-7")
      self.assertIn("Local", detect_issue_tag(repo_root=tmp))

      ok_t90, _ = advance_workflow_target(
          "T80",
          "T90",
          workspace_dir=tmp,
          state_dir=state_dir,
          evidence={"skipMainFetch": True},
      )
      self.assertTrue(ok_t90)
      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir, disposition="no_scars", reason="Test fixture closeout."
      )
      ok_fin, _ = advance_workflow_target(
          "T90",
          "T90",
          workspace_dir=tmp,
          state_dir=state_dir,
          evidence={"complete": True, "skipMainFetch": True},
      )
      self.assertTrue(ok_fin)
      self.assertFalse(os.path.exists(os.path.join(state_dir, "10_ticket.json")))
      self.assertFalse(os.path.exists(os.path.join(tmp, ".workflow", "archive")))

  def test_finalize_completed_ticket_gh235_resets_terminal_title(self) -> None:
    """GH-235: _finalize_completed_ticket resets terminal title for non-temp workspaces."""
    from lib.gates.state_machine import _finalize_completed_ticket

    with tempfile.TemporaryDirectory(prefix="makeflow_sm_finish_") as parent:
      ws = os.path.join(parent, "my-app")
      state_dir = os.path.join(ws, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: GH-235\n\n- **Ticket ID**: `GH-235`\n",
      )

      with mock.patch(
          "lib.terminal_title.set_terminal_title", return_value=(True, "my-app/")
      ) as mock_set:
        _finalize_completed_ticket(state_dir, ws, "T80")

      mock_set.assert_called_once_with(title="my-app/", repo_root=ws)
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn("Status: COMPLETE", f.read())

  def test_finalize_completed_ticket_gh235_skips_temporary_workspace(
      self,
  ) -> None:
    """GH-235: _finalize_completed_ticket never updates terminal title for temp workspaces."""
    from lib.gates.state_machine import _finalize_completed_ticket

    with tempfile.TemporaryDirectory() as tmp:
      ws = os.path.join(tmp, "repo")
      state_dir = os.path.join(ws, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: GH-235\n\n- **Ticket ID**: `GH-235`\n",
      )

      with mock.patch(
          "lib.terminal_title.set_terminal_title"
      ) as mock_set:
        _finalize_completed_ticket(state_dir, ws, "T80")

      mock_set.assert_not_called()

  def test_finalize_completed_ticket_gh235_error_boundaries(self) -> None:
    """GH-235 / SCAR-TEST-0024 / SCAR-AST-0001: tolerates ImportError/OSError; propagates fatal bugs."""
    from lib.gates.state_machine import _finalize_completed_ticket

    with tempfile.TemporaryDirectory(prefix="makeflow_sm_err_") as parent:
      ws = os.path.join(parent, "my-app")
      state_dir = os.path.join(ws, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: GH-235\n\n- **Ticket ID**: `GH-235`\n",
      )

      # 1. Tolerates ImportError
      with mock.patch.dict(sys.modules, {"lib.terminal_title": None}):
        _finalize_completed_ticket(state_dir, ws, "T80")

      # 2. Tolerates OSError
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          side_effect=OSError("TTY unavailable"),
      ):
        _finalize_completed_ticket(state_dir, ws, "T80")

      # 3. Propagates TypeError and RuntimeError
      for fatal_exc in (
          TypeError("Synthetic TypeError"),
          RuntimeError("Synthetic RuntimeError"),
      ):
        with mock.patch(
            "lib.terminal_title.set_terminal_title",
            side_effect=fatal_exc,
        ):
          with self.assertRaises(type(fatal_exc)):
            _finalize_completed_ticket(state_dir, ws, "T80")

  def test_finalize_completed_ticket_sets_done_terminal_title(self) -> None:
    """GH-325: _finalize_completed_ticket sets '{dir}/: {ticket_id} DONE' or falls back cleanly."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.state_machine import _finalize_completed_ticket

    # 1. Canonical ticket IDs from 10_ticket.json (GitHub, local, and external keys)
    for raw_ticket_id, expected_title in (
        ("GH-325", "my-app/: GH-325 DONE"),
        ("local-1", "my-app/: LOCAL-1 DONE"),
        ("PROJ-42", "my-app/: PROJ-42 DONE"),
    ):
      with self.subTest(ticket_id=raw_ticket_id):
        with tempfile.TemporaryDirectory(prefix="makeflow_sm_done_") as parent:
          ws = os.path.join(parent, "my-app")
          state_dir = os.path.join(ws, ".workflow", "state")
          _write_file(
              os.path.join(state_dir, "10_ticket.json"),
              json.dumps({"ticket_id": raw_ticket_id, "title": "Fix title"})
              + "\n",
          )
          with mock.patch(
              "lib.terminal_title.set_terminal_title",
              return_value=(True, expected_title),
          ) as mock_set:
            _finalize_completed_ticket(state_dir, ws, "T80")
          mock_set.assert_called_once_with(title=expected_title, repo_root=ws)

    # 2. Fallback to prior active_target.json ticket_id when 10_ticket.json is absent
    with tempfile.TemporaryDirectory(prefix="makeflow_sm_done_active_") as parent:
      ws = os.path.join(parent, "my-app")
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="codified-scars-consolidated",
              previous_target="T80",
              status="ACTIVE",
              complete=False,
              ticket_id="gh-325",
          )
      )
      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir, disposition="no_scars", reason="Test fixture closeout."
      )
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "my-app/: GH-325 DONE"),
      ) as mock_set:
        _finalize_completed_ticket(state_dir, ws, "T90")
      mock_set.assert_called_once_with(
          title="my-app/: GH-325 DONE", repo_root=ws
      )
      saved_state = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(saved_state)
      self.assertTrue(saved_state.is_complete())
      self.assertEqual(saved_state.ticket_id, "GH-325")

    # 3. Fallback to '{dir}/' when 10_ticket.json, branch, and prior active_target.json lack ticket_id
    with tempfile.TemporaryDirectory(prefix="makeflow_sm_done_empty_") as parent:
      ws = os.path.join(parent, "my-app")
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T80",
              target_name="land",
              previous_target="T75",
              status="ACTIVE",
              complete=False,
              ticket_id="",
          )
      )
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "my-app/"),
      ) as mock_set:
        _finalize_completed_ticket(state_dir, ws, "T80")
      mock_set.assert_called_once_with(title="my-app/", repo_root=ws)

  def test_advance_to_finish_sets_done_terminal_title(self) -> None:
    """GH-325: advance_workflow_target T80 -> T90 complete=True sets '{dir}/: {ticket_id} DONE'."""
    from lib.active_state import ActiveStateStore
    from lib.gates.state_machine import advance_workflow_target

    with tempfile.TemporaryDirectory(prefix="makeflow_sm_adv_done_") as parent:
      ws = os.path.join(parent, "my-app")
      state_dir = os.path.join(ws, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticket_id": "GH-325", "title": "Fix finish title"})
          + "\n",
      )
      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir, disposition="no_scars", reason="Test fixture closeout."
      )
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "my-app/: GH-325 DONE"),
      ) as mock_set:
        ok, msg = advance_workflow_target(
            "T80",
            "T90",
            workspace_dir=ws,
            state_dir=state_dir,
            evidence={"complete": True, "skipMainFetch": True},
        )
      self.assertTrue(ok, msg)
      mock_set.assert_called_once_with(
          title="my-app/: GH-325 DONE", repo_root=ws
      )
      saved_state = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(saved_state)
      self.assertTrue(saved_state.is_complete())
      self.assertEqual(saved_state.ticket_id, "GH-325")

  def test_backtick_ticket_id_bracket_title_roundtrip_and_release_intake(
      self,
  ) -> None:
    """Verifies backticked IDs, bracketed titles, URL round-trip, and NBO-1."""
    from lib.gates.state_machine import advance_workflow_target, read_active_target
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="feat/219-roundtrip")
      state_dir = os.path.join(repo, ".workflow", "state")
      lock_dir = os.path.join(tmp, "locks")
      url = "https://github.com/hedges333/makeflow-skill/issues/219"
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps(
              {
                  "ticket_id": "GH-219",
                  "title": "[FEAT] Execute [DAG] transitions",
                  "url": url,
              },
              indent=2,
          )
          + "\n",
      )
      ok1, msg1 = advance_workflow_target(
          "T00",
          "T10",
          workspace_dir=repo,
          state_dir=state_dir,
          evidence={"skipMainFetch": True},
      )
      self.assertTrue(ok1, msg1)
      expected_bullet = (
          f"- Ticket: [GH-219: [FEAT] Execute [DAG] transitions]({url})"
          " (In Progress)"
      )
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn(expected_bullet, f.read())

      # Keep 10_ticket.json across T15 -> T20 and confirm full structured metadata persists
      _write_archaeology_json(state_dir)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      ok2, msg2 = advance_workflow_target(
          "T15",
          "T20",
          workspace_dir=repo,
          state_dir=state_dir,
          evidence={"skipMainFetch": True},
      )
      self.assertTrue(ok2, msg2)
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn(expected_bullet, f.read())

      # NBO-1: release-intake preserves active_target.json while ticket is active
      self.assertEqual(
          WorkflowGatesScript().execute(
              ["--repo-root", repo, "--lock-dir", lock_dir, "release-intake"]
          ),
          0,
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T20")

  def test_gh240_ticket_json_prereqs_non_duplicate_bullets_and_t10_title_refresh(
      self,
  ) -> None:
    """GH-240: 10_ticket.json satisfies T10->T15, suppresses duplicate ID bullets, refreshes title."""
    from lib.gates.state_machine import (
        _format_ticket_bullet,
        advance_workflow_target,
        infer_current_target,
    )

    # 1. _format_ticket_bullet never duplicates ticket_id as title
    self.assertEqual(
        _format_ticket_bullet(
            {"ticket_id": "GH-233", "title": "", "url": "https://example.com/233"},
            complete=False,
        ),
        "- Ticket: [GH-233](https://example.com/233) (In Progress)",
    )
    self.assertEqual(
        _format_ticket_bullet(
            {"ticket_id": "GH-233", "title": "gh-233", "url": ""},
            complete=False,
        ),
        "- Ticket: [GH-233] (In Progress)",
    )
    self.assertEqual(
        _format_ticket_bullet(
            {"ticket_id": "GH-233", "title": "GH-233", "url": "https://example.com/233"},
            complete=True,
        ),
        "- Completed Ticket: [GH-233](https://example.com/233) (Completed)",
    )
    self.assertEqual(
        _format_ticket_bullet(
            {"ticket_id": "GH-233", "title": "", "url": ""},
            complete=True,
        ),
        "- Completed Ticket: [GH-233] (Completed)",
    )

    # 2. 10_ticket.json alone satisfies T10 -> T15 and refreshes title on T10 for non-temp workspace
    with tempfile.TemporaryDirectory(prefix="makeflow_gh240_sm_") as parent:
      repo = os.path.join(parent, "makeflow-skill-dir3")
      os.makedirs(repo)
      _init_git_repo(repo, branch="fix/240-terminal-title-formatting")
      state_dir = os.path.join(repo, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps(
              {
                  "ticket_id": "GH-240",
                  "title": "[BUG] terminal title formatting",
                  "url": "https://github.com/hedges333/makeflow-skill/issues/240",
              }
          )
          + "\n",
      )
      self.assertEqual(infer_current_target(state_dir), "T10")
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "makeflow-skill-dir3/: GH-240 terminal title formatting"),
      ) as mock_set_title:
        ok_t10, msg_t10 = advance_workflow_target(
            "T00",
            "T10",
            workspace_dir=repo,
            state_dir=state_dir,
            evidence={"skipMainFetch": True},
        )
      self.assertTrue(ok_t10, msg_t10)
      mock_set_title.assert_called_once_with(repo_root=repo)

      ok_t15, msg_t15 = advance_workflow_target(
          "T10",
          "T15",
          workspace_dir=repo,
          state_dir=state_dir,
          evidence={"skipMainFetch": True},
      )
      self.assertTrue(ok_t15, msg_t15)

  def test_gh240_check_intake_auto_saves_ticket_json_for_github_local_and_offline(
      self,
  ) -> None:
    """GH-240: check-intake persists 10_ticket.json from GitHub, LocalTicketStore, or fallback."""
    from lib.local_tickets import LocalTicketStore
    from lib.ticket_state import TicketStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    # 1. GitHub issue mode: check_remote fetches full metadata and saves 10_ticket.json before title refresh
    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo-gh")
      os.makedirs(repo)
      _init_git_repo(repo, branch="main")
      _git(
          repo,
          "remote",
          "add",
          "origin",
          "https://github.com/hedges333/makeflow-skill.git",
      )
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      lock_dir = os.path.join(tmp, "locks")

      gh_issue = {
          "number": 240,
          "title": "[BUG] terminal title formatting",
          "url": "https://github.com/hedges333/makeflow-skill/issues/240",
          "assignees": [],
          "labels": [{"name": "bug"}],
      }
      title_saw_json = []

      def _fake_set_title(repo_root=None, **_kwargs):
        loaded = TicketStateStore.from_repo_root(repo_root).load()
        title_saw_json.append(loaded)
        return True, "ok"

      def _fake_subprocess_run(cmd, *args, **kwargs):
        if cmd[:3] == ["gh", "issue", "view"]:
          self.assertIn("number,title,url,assignees,labels", cmd)
          return subprocess.CompletedProcess(
              args=cmd, returncode=0, stdout=json.dumps(gh_issue), stderr=""
          )
        if cmd[:3] == ["gh", "api", "graphql"]:
          return subprocess.CompletedProcess(
              args=cmd, returncode=0, stdout=json.dumps({}), stderr=""
          )
        if cmd[:3] == ["gh", "issue", "edit"]:
          return subprocess.CompletedProcess(
              args=cmd, returncode=0, stdout="", stderr=""
          )
        return real_run(cmd, *args, **kwargs)

      real_run = subprocess.run
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          side_effect=_fake_set_title,
      ):
        with mock.patch("subprocess.run", side_effect=_fake_subprocess_run):
          rc = WorkflowGatesScript().execute(
              [
                  "--repo-root",
                  repo,
                  "--lock-dir",
                  lock_dir,
                  "intake",
                  "--ticket",
                  "GH-240",
              ]
          )
        self.assertEqual(rc, 0)
        saved = TicketStateStore.from_repo_root(repo).load()
        self.assertIsNotNone(saved)
        assert saved is not None
        self.assertEqual(saved.ticket_id, "GH-240")
        self.assertEqual(saved.title, "[BUG] terminal title formatting")
        self.assertEqual(
            saved.url, "https://github.com/hedges333/makeflow-skill/issues/240"
        )
        self.assertEqual(saved.labels, ("bug",))
        self.assertEqual(saved.source, "github")
        self.assertEqual(len(title_saw_json), 1)
        self.assertEqual(title_saw_json[0], saved)

        # Reentrant check-intake for the SAME ticket succeeds and preserves rich metadata
        rc_reentrant = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "GH-240",
            ]
        )
        self.assertEqual(rc_reentrant, 0)
        self.assertEqual(TicketStateStore.from_repo_root(repo).load(), saved)
        self.assertEqual(len(title_saw_json), 2)
        self.assertEqual(title_saw_json[1], saved)

        # Leftover 10_ticket.json for a DIFFERENT ticket or omitted --ticket is still blocked
        err_diff = io.StringIO()
        rc_diff = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "GH-241",
            ],
            stdout=io.StringIO(),
            stderr=err_diff,
        )
        self.assertEqual(rc_diff, 2)
        self.assertIn("UNCLEAN_INTAKE_STATE", err_diff.getvalue())

        err_omitted = io.StringIO()
        rc_omitted = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo,
                "--lock-dir",
                lock_dir,
                "intake",
            ],
            stdout=io.StringIO(),
            stderr=err_omitted,
        )
        self.assertEqual(rc_omitted, 2)
        self.assertIn("UNCLEAN_INTAKE_STATE", err_omitted.getvalue())
        self.assertEqual(len(title_saw_json), 2)

        # 2. LocalTicketStore mode: check-intake saves 10_ticket.json from .workflow/tickets/LOCAL-5.json
        repo_local = os.path.join(tmp, "repo-local")
        os.makedirs(repo_local)
        _init_git_repo(repo_local, branch="main")
        WorkflowGatesScript().execute(["--repo-root", repo_local, "init-makefile"])
        LocalTicketStore(repo_root=repo_local, lock_dir=lock_dir).create_ticket(
            title="Offline JSON intake test",
            priority="P1",
            labels=["offline"],
            ticket_id="LOCAL-5",
        )
        _git(repo_local, "add", ".workflow/tickets/LOCAL-5.json")
        _git(repo_local, "commit", "-q", "-m", "chore: seed local ticket")
        rc_local = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo_local,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "LOCAL-5",
            ]
        )
        self.assertEqual(rc_local, 0)
        saved_local = TicketStateStore.from_repo_root(repo_local).load()
        self.assertIsNotNone(saved_local)
        assert saved_local is not None
        self.assertEqual(saved_local.ticket_id, "LOCAL-5")
        self.assertEqual(saved_local.title, "Offline JSON intake test")
        self.assertEqual(saved_local.labels, ("offline",))
        self.assertEqual(saved_local.source, "local")
        self.assertEqual(len(title_saw_json), 3)
        self.assertEqual(title_saw_json[2], saved_local)

        # 3. Offline fallback when gh fails: saves minimal TicketMetadata
        repo_off = os.path.join(tmp, "repo-offline")
        os.makedirs(repo_off)
        _init_git_repo(repo_off, branch="main")
        WorkflowGatesScript().execute(["--repo-root", repo_off, "init-makefile"])
        rc_off = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo_off,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "GH-999",
            ]
        )
        self.assertEqual(rc_off, 0)
        saved_off = TicketStateStore.from_repo_root(repo_off).load()
        self.assertIsNotNone(saved_off)
        assert saved_off is not None
        self.assertEqual(saved_off.ticket_id, "GH-999")
        self.assertEqual(saved_off.title, "")
        self.assertEqual(saved_off.source, "fallback")
        self.assertEqual(len(title_saw_json), 4)
        self.assertEqual(title_saw_json[3], saved_off)

  def test_intake_canonicalizes_bare_github_and_prefix_variants(self) -> None:
    """GH-271: Online GitHub intake canonicalizes 100, #100, and gh-100 to GH-100."""
    from lib.ticket_state import TicketStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.workspace_mutex import WorkspaceMutex

    real_run = subprocess.run
    gh_issue = {
        "number": 100,
        "title": "Fix bare numeric intake",
        "url": "https://github.com/hedges333/makeflow-skill/issues/100",
        "assignees": [],
        "labels": [{"name": "bug"}],
    }

    def _fake_run(cmd, *args, **kwargs):
      if cmd[:3] == ["gh", "issue", "view"]:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(gh_issue), stderr=""
        )
      if cmd[:3] == ["gh", "api", "graphql"]:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps({}), stderr=""
        )
      if cmd[:3] == ["gh", "issue", "edit"]:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout="", stderr=""
        )
      return real_run(cmd, *args, **kwargs)

    for raw_ticket in ("100", "#100", "gh-100"):
      with self.subTest(raw_ticket=raw_ticket):
        with tempfile.TemporaryDirectory(prefix="makeflow_gh271_online_") as tmp:
          repo = os.path.join(tmp, "repo")
          os.makedirs(repo)
          _init_git_repo(repo, branch="main")
          _git(
              repo,
              "remote",
              "add",
              "origin",
              "https://github.com/hedges333/makeflow-skill.git",
          )
          WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
          lock_dir = os.path.join(tmp, "locks")

          with (
              mock.patch(
                  "lib.terminal_title.set_terminal_title",
                  return_value=(True, "ok"),
              ),
              mock.patch("subprocess.run", side_effect=_fake_run),
          ):
            rc = WorkflowGatesScript().execute(
                [
                    "--repo-root",
                    repo,
                    "--lock-dir",
                    lock_dir,
                    "intake",
                    "--ticket",
                    raw_ticket,
                ],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
          self.assertEqual(rc, 0)
          store = TicketStateStore.from_repo_root(repo)
          with open(store.path, "r", encoding="utf-8") as f:
            raw_json = json.load(f)
          self.assertEqual(raw_json["ticket_id"], "GH-100")
          self.assertEqual(raw_json["title"], "Fix bare numeric intake")
          self.assertEqual(
              raw_json["url"],
              "https://github.com/hedges333/makeflow-skill/issues/100",
          )
          self.assertEqual(raw_json["labels"], ["bug"])
          self.assertEqual(raw_json["source"], "github")

          mutex = WorkspaceMutex(repo_root=repo, lock_dir=lock_dir)
          canonical_lock = mutex.lock_path("GH-100")
          self.assertTrue(os.path.isdir(canonical_lock))
          self.assertEqual(os.listdir(lock_dir), [os.path.basename(canonical_lock)])
          with open(
              os.path.join(canonical_lock, "session.json"), "r", encoding="utf-8"
          ) as f:
            session_data = json.load(f)
          self.assertEqual(session_data["ticket_id"], "GH-100")

  def test_intake_offline_fallback_canonicalizes_bare_ticket_id(self) -> None:
    """GH-271: Offline fallback intake with bare 100 persists GH-100 and canonical lock."""
    from lib.ticket_state import TicketStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.workspace_mutex import WorkspaceMutex

    with tempfile.TemporaryDirectory(prefix="makeflow_gh271_offline_") as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="main")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      lock_dir = os.path.join(tmp, "locks")

      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "ok"),
      ):
        rc = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "100",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
      self.assertEqual(rc, 0)
      store = TicketStateStore.from_repo_root(repo)
      with open(store.path, "r", encoding="utf-8") as f:
        raw_json = json.load(f)
      self.assertEqual(raw_json["ticket_id"], "GH-100")
      self.assertEqual(raw_json["source"], "fallback")
      mutex = WorkspaceMutex(repo_root=repo, lock_dir=lock_dir)
      self.assertTrue(os.path.isdir(mutex.lock_path("GH-100")))
      self.assertFalse(os.path.isdir(mutex.lock_path("100")))

  def test_intake_reentrant_bare_and_canonical_preserves_github_metadata(self) -> None:
    """GH-271: Reentrant intake with 100 or GH-100 succeeds and preserves GitHub metadata."""
    from lib.ticket_state import TicketStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    real_run = subprocess.run
    gh_issue = {
        "number": 100,
        "title": "Preserve rich metadata on retry",
        "url": "https://github.com/hedges333/makeflow-skill/issues/100",
        "assignees": [],
        "labels": [{"name": "bug"}],
    }

    def _fake_run(cmd, *args, **kwargs):
      if cmd[:3] == ["gh", "issue", "view"]:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(gh_issue), stderr=""
        )
      if cmd[:3] == ["gh", "api", "graphql"]:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps({}), stderr=""
        )
      if cmd[:3] == ["gh", "issue", "edit"]:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout="", stderr=""
        )
      return real_run(cmd, *args, **kwargs)

    with tempfile.TemporaryDirectory(prefix="makeflow_gh271_reentrant_") as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="main")
      _git(
          repo,
          "remote",
          "add",
          "origin",
          "https://github.com/hedges333/makeflow-skill.git",
      )
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      lock_dir = os.path.join(tmp, "locks")

      with (
          mock.patch(
              "lib.terminal_title.set_terminal_title",
              return_value=(True, "ok"),
          ),
          mock.patch("subprocess.run", side_effect=_fake_run),
      ):
        rc_first = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "100",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        self.assertEqual(rc_first, 0)
        initial = TicketStateStore.from_repo_root(repo).load()
        self.assertIsNotNone(initial)
        assert initial is not None
        self.assertEqual(initial.ticket_id, "GH-100")
        self.assertEqual(initial.source, "github")

        for retry_ticket in ("100", "GH-100", "#100"):
          err_buf = io.StringIO()
          rc_retry = WorkflowGatesScript().execute(
              [
                  "--repo-root",
                  repo,
                  "--lock-dir",
                  lock_dir,
                  "intake",
                  "--ticket",
                  retry_ticket,
              ],
              stdout=io.StringIO(),
              stderr=err_buf,
          )
          self.assertEqual(rc_retry, 0, f"retry {retry_ticket!r} failed: {err_buf.getvalue()}")
          after = TicketStateStore.from_repo_root(repo).load()
          self.assertEqual(after, initial)

        err_other = io.StringIO()
        rc_other = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "101",
            ],
            stdout=io.StringIO(),
            stderr=err_other,
        )
        self.assertEqual(rc_other, 2)
        self.assertIn("UNCLEAN_INTAKE_STATE", err_other.getvalue())

  def test_intake_cross_workspace_collision_and_local_store_non_collision(self) -> None:
    """GH-271: Workspace A --ticket 100 collides with Workspace B --ticket GH-100 and avoids LOCAL-100."""
    from lib.local_tickets import LocalTicketStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory(prefix="makeflow_gh271_collision_") as tmp:
      ws_a = os.path.join(tmp, "ws-a")
      ws_b = os.path.join(tmp, "ws-b")
      os.makedirs(ws_a)
      _init_git_repo(ws_a, branch="main")
      _git(tmp, "clone", "-q", ws_a, ws_b)
      WorkflowGatesScript().execute(["--repo-root", ws_a, "init-makefile"])
      WorkflowGatesScript().execute(["--repo-root", ws_b, "init-makefile"])
      lock_dir = os.path.join(tmp, "locks")

      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "ok"),
      ):
        rc_a = WorkflowGatesScript().execute(
            [
                "--repo-root",
                ws_a,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "100",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        self.assertEqual(rc_a, 0)

        err_b = io.StringIO()
        rc_b = WorkflowGatesScript().execute(
            [
                "--repo-root",
                ws_b,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "GH-100",
            ],
            stdout=io.StringIO(),
            stderr=err_b,
        )
        self.assertEqual(rc_b, 2)
        self.assertIn("TICKET_COLLISION_DETECTED", err_b.getvalue())

      local_store = LocalTicketStore(repo_root=ws_a, lock_dir=lock_dir)
      self.assertEqual(local_store.next_ticket_id(), "LOCAL-1")

  def test_intake_lowercase_local_stays_pure_git_and_preserves_jira_keys(self) -> None:
    """GH-271: Lowercase local-5 stays in PURE_GIT mode without gh calls; PROJ-123 stays verbatim."""
    from lib.local_tickets import LocalTicketStore
    from lib.ticket_state import TicketStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.workspace_mutex import WorkspaceMutex

    real_run = subprocess.run
    gh_calls = []

    def _guard_gh_run(cmd, *args, **kwargs):
      if cmd and cmd[0] == "gh":
        gh_calls.append(list(cmd))
        return subprocess.CompletedProcess(
            args=cmd, returncode=1, stdout="", stderr="unexpected gh call"
        )
      return real_run(cmd, *args, **kwargs)

    with tempfile.TemporaryDirectory(prefix="makeflow_gh271_local_jira_") as tmp:
      repo_local = os.path.join(tmp, "repo-local")
      os.makedirs(repo_local)
      _init_git_repo(repo_local, branch="main")
      _git(
          repo_local,
          "remote",
          "add",
          "origin",
          "https://github.com/hedges333/makeflow-skill.git",
      )
      WorkflowGatesScript().execute(["--repo-root", repo_local, "init-makefile"])
      lock_dir = os.path.join(tmp, "locks")
      LocalTicketStore(repo_root=repo_local, lock_dir=lock_dir).create_ticket(
          title="Lowercase local intake test",
          priority="P1",
          labels=["offline"],
          ticket_id="LOCAL-5",
      )
      _git(repo_local, "add", ".workflow/tickets/LOCAL-5.json")
      _git(repo_local, "commit", "-q", "-m", "chore: seed local ticket 5")

      with (
          mock.patch(
              "lib.terminal_title.set_terminal_title",
              return_value=(True, "ok"),
          ),
          mock.patch("subprocess.run", side_effect=_guard_gh_run),
      ):
        rc_local = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo_local,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "local-5",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
      self.assertEqual(rc_local, 0)
      self.assertEqual(gh_calls, [])
      saved_local = TicketStateStore.from_repo_root(repo_local).load()
      self.assertIsNotNone(saved_local)
      assert saved_local is not None
      self.assertEqual(saved_local.ticket_id, "LOCAL-5")
      self.assertEqual(saved_local.title, "Lowercase local intake test")
      self.assertEqual(saved_local.source, "local")
      mutex_local = WorkspaceMutex(repo_root=repo_local, lock_dir=lock_dir)
      self.assertTrue(os.path.isdir(mutex_local.lock_path("LOCAL-5")))

      # Jira-style ticket key PROJ-123 persists verbatim
      repo_jira = os.path.join(tmp, "repo-jira")
      os.makedirs(repo_jira)
      _init_git_repo(repo_jira, branch="main")
      WorkflowGatesScript().execute(["--repo-root", repo_jira, "init-makefile"])
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "ok"),
      ):
        rc_jira = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo_jira,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "PROJ-123",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
      self.assertEqual(rc_jira, 0)
      saved_jira = TicketStateStore.from_repo_root(repo_jira).load()
      self.assertIsNotNone(saved_jira)
      assert saved_jira is not None
      self.assertEqual(saved_jira.ticket_id, "PROJ-123")
      mutex_jira = WorkspaceMutex(repo_root=repo_jira, lock_dir=lock_dir)
      self.assertTrue(os.path.isdir(mutex_jira.lock_path("PROJ-123")))

  def test_release_intake_bare_ticket_removes_canonical_lock_and_archives_under_gh_dir(
      self,
  ) -> None:
    """GH-271: release-intake --ticket 100 removes GH-100 lock and archives receipts under GH-100."""
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.workspace_mutex import WorkspaceMutex

    with tempfile.TemporaryDirectory(prefix="makeflow_gh271_release_") as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="main")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      lock_dir = os.path.join(tmp, "locks")

      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "ok"),
      ):
        rc_intake = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "100",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        self.assertEqual(rc_intake, 0)

        mutex = WorkspaceMutex(repo_root=repo, lock_dir=lock_dir)
        canonical_lock = mutex.lock_path("GH-100")
        self.assertTrue(os.path.isdir(canonical_lock))

        _write_file(
            os.path.join(repo, ".workflow", "config.json"),
            json.dumps({"state": {"completedCardAction": "archive"}}) + "\n",
        )
        state_dir = os.path.join(repo, ".workflow", "state")
        _write_file(
            os.path.join(state_dir, "30_tdd_receipt.json"),
            json.dumps({"verified_green": True}) + "\n",
        )
        _write_file(
            os.path.join(state_dir, "30_regression_receipt.json"),
            json.dumps({"verified": True}) + "\n",
        )

        rc_release = WorkflowGatesScript().execute(
            [
                "--repo-root",
                repo,
                "--lock-dir",
                lock_dir,
                "release-intake",
                "--ticket",
                "100",
            ],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        self.assertEqual(rc_release, 0)

      self.assertFalse(os.path.isdir(canonical_lock))
      archive_dir = os.path.join(repo, ".workflow", "archive", "GH-100")
      self.assertTrue(
          os.path.isfile(os.path.join(archive_dir, "30_tdd_receipt.json"))
      )
      self.assertTrue(
          os.path.isfile(
              os.path.join(archive_dir, "30_regression_receipt.json")
          )
      )
      self.assertFalse(
          os.path.exists(os.path.join(repo, ".workflow", "archive", "100"))
      )

  def test_finish_and_release_intake_clean_and_archive_regression_failure_log(
      self,
  ) -> None:
    """GH-905: finish and release-intake remove or archive 30_regression_failure.log."""
    from lib.active_state import REGRESSION_FAILURE_LOG_FILENAME
    from lib.gates.intake_gates import cleanup_tdd_receipt
    from lib.gates.state_machine import _finalize_completed_ticket

    for action in ("unlink", "archive"):
      with self.subTest(phase="finish", action=action):
        with tempfile.TemporaryDirectory() as tmp:
          repo = os.path.join(tmp, "repo_finish")
          state_dir = os.path.join(repo, ".workflow", "state")
          os.makedirs(state_dir, exist_ok=True)
          _write_file(
              os.path.join(repo, ".workflow", "config.json"),
              json.dumps({"state": {"completedCardAction": action}}) + "\n",
          )
          _write_file(
              os.path.join(state_dir, "10_ticket.json"),
              json.dumps({"ticket_id": "GH-905", "title": "Failure log"}) + "\n",
          )
          log_path = os.path.join(state_dir, REGRESSION_FAILURE_LOG_FILENAME)
          _write_file(log_path, "FAIL: test_finish_cleanup\n")

          _finalize_completed_ticket(state_dir, repo, "T90")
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

      with self.subTest(phase="release-intake", action=action):
        with tempfile.TemporaryDirectory() as tmp:
          repo = os.path.join(tmp, "repo_release")
          state_dir = os.path.join(repo, ".workflow", "state")
          os.makedirs(state_dir, exist_ok=True)
          _write_file(
              os.path.join(repo, ".workflow", "config.json"),
              json.dumps({"state": {"completedCardAction": action}}) + "\n",
          )
          log_path = os.path.join(state_dir, REGRESSION_FAILURE_LOG_FILENAME)
          _write_file(log_path, "FAIL: test_release_cleanup\n")

          cleanup_tdd_receipt(repo, "GH-905")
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

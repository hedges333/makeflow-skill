"""Hermetic pure-Git, env sanitization, recovery edge, parking, outcome, and approval lifecycle tests (GH-219, GH-711)."""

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


class TestPureGitModeStateMachineAndCleanup(unittest.TestCase):
  """Tests Pure Git Mode T50 -> T70 bypass, skipped T60 rendering, and T80 cleanup (GH-248)."""

  def _setup_pure_git_repo_at_t50(
      self,
      tmp: str,
      name: str = "pure_repo",
      branch: str = "fix/local-1-pure-git",
      receipt_mode: str = "PURE_GIT",
      remote_spec: tuple = (),
  ) -> tuple:
    """Initializes a temp repo advanced through T45 -> T50 for transition tests."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    repo = os.path.join(tmp, name)
    os.makedirs(repo)
    _init_git_repo(repo, branch="main")
    if remote_spec:
      remote_name, bare_path = remote_spec
      os.makedirs(bare_path)
      _git(bare_path, "init", "--bare", "-q", "-b", "main")
      _git(repo, "remote", "add", remote_name, bare_path)
      if remote_name == "origin":
        _git(repo, "push", "-q", "-u", "origin", "main")
    _git(repo, "checkout", "-q", "-b", branch)
    self.assertEqual(
        WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"]),
        0,
    )
    state_dir = os.path.join(repo, ".workflow", "state")
    transcript = os.path.join(tmp, f"{name}_transcript.jsonl")
    step_no = 1

    def human_turn(text: str = "Approved.") -> None:
      nonlocal step_no
      _append_transcript_step(
          transcript,
          {"step_index": step_no, "type": "USER_INPUT", "content": text},
      )
      step_no += 1

    human_turn("Start local ticket")
    _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
    _write_file(
        os.path.join(state_dir, "10_ticket.md"),
        "# 10_ticket: LOCAL-1\n\n"
        "- **Ticket ID**: LOCAL-1\n"
        "- **Title**: Pure Git Mode T60 bypass and T80 cleanup\n",
    )
    _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
    _write_archaeology_json(
        state_dir, hosting_mode=receipt_mode, ticket_id="LOCAL-1"
    )
    _assert_make_rc(
        self, _run_make(repo, "archaeology-verified", "NO_FETCH=1"), 0
    )
    _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
    _assert_make_rc(
        self,
        _run_make(
            repo, "approved-plan", "NO_FETCH=1", f"TRANSCRIPT={transcript}"
        ),
        0,
    )
    human_turn("Plan approved")
    _assert_make_rc(
        self,
        _run_make(
            repo,
            "implementation-diff",
            "APPROVED=1",
            "NO_FETCH=1",
            f"TRANSCRIPT={transcript}",
        ),
        0,
    )
    _write_file(os.path.join(repo, "app.py"), "PURE_GIT = True\n")
    _write_tdd_report_json(state_dir, ticket_id="LOCAL-1")
    _assert_make_rc(
        self,
        _run_make(repo, "verify-regression", "REGRESSION_CMD=true"),
        0,
    )
    _lock_approved_tree(repo)
    _assert_make_rc(
        self, _run_make(repo, "adversarial-review", "NO_FETCH=1"), 0
    )
    _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
    _assert_make_rc(
        self,
        _run_make(
            repo,
            "approved-review",
            "BLOCKERS=0",
            "NO_FETCH=1",
            f"TRANSCRIPT={transcript}",
        ),
        0,
    )
    human_turn("Review approved")
    local_num = "1"
    if "local-" in branch:
      tail = branch.split("local-", 1)[1].split("-", 1)[0]
      if tail.isdigit():
        local_num = tail
    _write_file(
        os.path.join(state_dir, "50_commit_msg.txt"),
        "fix(git): bypass target 60 without remote\n\n"
        "- app.py: add Pure Git demo constant.\n\n"
        f"Ticket: LOCAL-{local_num}\n",
    )
    _assert_make_rc(
        self,
        _run_make(
            repo, "commit", "APPROVED=1", "NO_FETCH=1", f"TRANSCRIPT={transcript}"
        ),
        0,
    )
    return repo, state_dir, transcript, human_turn

  def test_pure_git_no_remote_end_to_end_bypasses_t60_and_squash_merges(
      self,
  ) -> None:
    """GH-248: Verifies remote-less T50->T70->T75->T80->T90, turn boundary, and squash cleanup."""
    from lib.gates.state_machine import read_active_target

    with tempfile.TemporaryDirectory() as tmp:
      repo, state_dir, transcript, human_turn = self._setup_pure_git_repo_at_t50(
          tmp, name="no_remote_e2e"
      )
      self.assertEqual(_git(repo, "remote").stdout.strip(), "")

      # Same-turn T50 -> T70 without USER_INPUT after T50 entry is blocked (SCAR-PROC-0102)
      same_turn_t70 = _assert_make_rc(
          self,
          _run_make(
              repo,
              "bot-quiescence",
              "APPROVED=1",
              f"TRANSCRIPT={transcript}",
          ),
          2,
      )
      self.assertIn("SCAR-PROC-0102", same_turn_t70.stderr)

      human_turn("Commit approved")
      _git(
          repo,
          "commit",
          "-q",
          "-F",
          os.path.join(state_dir, "50_commit_msg.txt"),
      )

      # T50 -> T70 succeeds cleanly bypassing T60 without humanPushApproved
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "bot-quiescence",
              "APPROVED=1",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )
      active_t70 = read_active_target(state_dir)
      self.assertEqual(active_t70["target"], "T70")
      self.assertEqual(active_t70["previousTarget"], "T50")
      self.assertEqual(active_t70.get("skippedTargets"), ["T60"])
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        na_t70 = f.read()
      self.assertIn("- [-] T60: push (Skipped in Pure Git Mode)", na_t70)
      self.assertIn(
          "Run local verification suite (make all) and submit canonical"
          " 70_bot_triage.json via workflow_submit_report",
          na_t70,
      )

      # T70 -> T75 persists skippedTargets and skipped T60 marker
      _write_bot_triage_json(state_dir, hosting_mode="PURE_GIT", ready_to_land=True)
      _assert_make_rc(
          self, _run_make(repo, "ready-to-land", f"TRANSCRIPT={transcript}"), 0
      )
      self.assertEqual(read_active_target(state_dir).get("skippedTargets"), ["T60"])
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn("- [-] T60: push (Skipped in Pure Git Mode)", f.read())

      # T75 -> T80 persists skippedTargets
      human_turn("Landing approved")
      _assert_make_rc(
          self,
          _run_make(repo, "land", "APPROVED=1", f"TRANSCRIPT={transcript}"),
          0,
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T80")
      self.assertEqual(read_active_target(state_dir).get("skippedTargets"), ["T60"])
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn("- [-] T60: push (Skipped in Pure Git Mode)", f.read())

      # Real Target 80 local squash merge: git branch -d fails, git branch -D succeeds
      _git(repo, "checkout", "-q", "main")
      _git(repo, "merge", "--squash", "-q", "fix/local-1-pure-git")
      sq_env = dict(os.environ)
      sq_env["GIT_AUTHOR_DATE"] = "2026-01-01T00:01:00Z"
      sq_env["GIT_COMMITTER_DATE"] = "2026-01-01T00:01:00Z"
      subprocess.run(
          [
              "git",
              "commit",
              "-q",
              "-F",
              os.path.join(state_dir, "50_commit_msg.txt"),
          ],
          cwd=repo,
          env=sq_env,
          check=True,
      )
      d_small = subprocess.run(
          ["git", "branch", "-d", "fix/local-1-pure-git"],
          cwd=repo,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertNotEqual(d_small.returncode, 0)
      self.assertIn("not fully merged", d_small.stderr.lower())

      d_force = subprocess.run(
          ["git", "branch", "-D", "fix/local-1-pure-git"],
          cwd=repo,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(d_force.returncode, 0, d_force.stderr)
      self.assertNotIn("fix/local-1-pure-git", _git(repo, "branch").stdout)
      self.assertTrue(os.path.isfile(os.path.join(repo, "app.py")))

      # T80 -> T90 -> finish preserves skipped T60 marker in readerboard
      _assert_make_rc(
          self, _run_make(repo, "codified-scars-consolidated"), 0
      )
      self.assertEqual(read_active_target(state_dir).get("skippedTargets"), ["T60"])
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn("- [-] T60: push (Skipped in Pure Git Mode)", f.read())

      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir,
          disposition="dismissed",
          axis="axis2",
          reason="Test fixture closeout.",
      )
      _assert_make_rc(self, _run_make(repo, "finish"), 0)
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        na_fin = f.read()
      self.assertIn("# Target 90 Finished: COMPLETE", na_fin)
      self.assertIn("- [-] T60: push (Skipped in Pure Git Mode)", na_fin)

  def test_pure_git_skipped_targets_cleared_on_recovery_and_preserved_on_restore(
      self,
  ) -> None:
    """GH-248: Verifies read-init-d preserves skippedTargets and T70->T30 recovery clears it."""
    from lib.gates.state_machine import read_active_target

    with tempfile.TemporaryDirectory() as tmp:
      repo, state_dir, transcript, human_turn = self._setup_pure_git_repo_at_t50(
          tmp, name="recovery_repo"
      )
      human_turn("Commit approved")
      _git(
          repo,
          "commit",
          "-q",
          "-F",
          os.path.join(state_dir, "50_commit_msg.txt"),
      )
      _assert_make_rc(
          self,
          _run_make(
              repo, "bot-quiescence", "APPROVED=1", f"TRANSCRIPT={transcript}"
          ),
          0,
      )
      self.assertEqual(read_active_target(state_dir).get("skippedTargets"), ["T60"])

      # read-init-d preserves skippedTargets and skipped T60 marker
      _assert_make_rc(self, _run_make(repo, "read-init-d"), 0)
      self.assertEqual(read_active_target(state_dir).get("skippedTargets"), ["T60"])
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn("- [-] T60: push (Skipped in Pure Git Mode)", f.read())

      # Recovery T70 -> T30 clears skippedTargets
      _assert_make_rc(
          self, _run_make(repo, "implementation-diff", "FROM=T70"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T30")
      self.assertFalse(read_active_target(state_dir).get("skippedTargets"))
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertNotIn("Skipped in Pure Git Mode", f.read())

  def test_configured_git_remote_or_github_receipt_blocks_t50_to_t70(
      self,
  ) -> None:
    """GH-248: Blocks T50->T70 whenever any Git remote exists or receipt declares GITHUB."""
    from lib.gates.state_machine import advance_workflow_target, read_active_target

    with tempfile.TemporaryDirectory() as tmp:
      # 1. Repo with bare origin remote blocks T50 -> T70 and enforces T50 -> T60
      repo_origin, st_origin, tr_origin, human_origin = (
          self._setup_pure_git_repo_at_t50(
              tmp,
              name="with_origin",
              branch="fix/248-origin",
              receipt_mode="GITHUB",
              remote_spec=("origin", os.path.join(tmp, "origin.git")),
          )
      )
      human_origin("Commit approved")
      _git(
          repo_origin,
          "commit",
          "-q",
          "-F",
          os.path.join(st_origin, "50_commit_msg.txt"),
      )
      blk_origin = _assert_make_rc(
          self,
          _run_make(
              repo_origin,
              "bot-quiescence",
              "FROM=T50",
              "APPROVED=1",
              f"TRANSCRIPT={tr_origin}",
          ),
          2,
      )
      self.assertIn("SCAR-GIT-0030", blk_origin.stderr)
      self.assertIn("T60", blk_origin.stderr)
      _assert_make_rc(
          self,
          _run_make(
              repo_origin,
              "push",
              "APPROVED=1",
              "NO_FETCH=1",
              f"TRANSCRIPT={tr_origin}",
          ),
          0,
      )
      self.assertEqual(read_active_target(st_origin)["target"], "T60")

      # 2. Repo with non-origin remote (upstream) + PURE_GIT receipt blocks T50 -> T70
      repo_up, st_up, tr_up, human_up = self._setup_pure_git_repo_at_t50(
          tmp,
          name="with_upstream",
          branch="fix/local-2-upstream",
          receipt_mode="PURE_GIT",
          remote_spec=("upstream", os.path.join(tmp, "upstream.git")),
      )
      human_up("Commit approved")
      _git(
          repo_up,
          "commit",
          "-q",
          "-F",
          os.path.join(st_up, "50_commit_msg.txt"),
      )
      blk_up = _assert_make_rc(
          self,
          _run_make(
              repo_up,
              "bot-quiescence",
              "FROM=T50",
              "APPROVED=1",
              f"TRANSCRIPT={tr_up}",
          ),
          2,
      )
      self.assertIn("SCAR-GIT-0030", blk_up.stderr)
      self.assertIn("T60", blk_up.stderr)
      _assert_make_rc(
          self,
          _run_make(
              repo_up,
              "push",
              "APPROVED=1",
              "NO_FETCH=1",
              f"TRANSCRIPT={tr_up}",
          ),
          0,
      )
      self.assertEqual(read_active_target(st_up)["target"], "T60")

      # 3. Remote-less repo whose 15_archaeology_receipt.md explicitly declares GITHUB blocks T50 -> T70
      repo_gh_rec, st_gh_rec, tr_gh_rec, human_gh_rec = (
          self._setup_pure_git_repo_at_t50(
              tmp,
              name="github_receipt_no_remote",
              branch="fix/248-gh-receipt",
              receipt_mode="GITHUB",
          )
      )
      human_gh_rec("Commit approved")
      ok_rec, msg_rec = advance_workflow_target(
          "T50",
          "T70",
          evidence={
              "humanCommitApproved": True,
              "transcriptPath": tr_gh_rec,
          },
          workspace_dir=repo_gh_rec,
          state_dir=st_gh_rec,
      )
      self.assertFalse(ok_rec)
      self.assertIn("BLOCKED: [SCAR-GIT-0030]", msg_rec)
      self.assertIn("T60", msg_rec)

class TestMakeAdvanceEnvSanitization(unittest.TestCase):
  """Tests GNU Make and Makeflow environment sanitization in lib/gates/state_machine.py (GH-258)."""

  _MAKE_RECURSION_VARS = (
      "MAKEFLAGS",
      "MFLAGS",
      "MAKEOVERRIDES",
      "MAKELEVEL",
      "GNUMAKEFLAGS",
  )
  _MAKEFLOW_EXPORTS = (
      "TICKET",
      "ALLOW_BLOCKED",
      "FROM",
      "TO",
      "APPROVED",
      "BLOCKERS",
      "ALLOW_MAIN_CONFLICT",
      "NO_FETCH",
      "TRANSCRIPT",
      "FILE",
      "TEST_DIR",
      "TEST_CMD",
      "ALLOW_HEAD_MOVE",
      "CITE",
      "REGRESSION_CMD",
      "SUBPROJECT",
      "PATH_PREFIX",
      "TREE_LIMIT",
      "COUNT_ONLY",
  )

  def test_build_make_advance_env_strips_make_and_makeflow_vars(self) -> None:
    """_build_make_advance_env strips all 5 Make recursion and 20 Makeflow vars before setting transition vars (GH-258)."""
    from lib.gates.state_machine import _build_make_advance_env

    polluted = {k: f"stale_{k}" for k in self._MAKE_RECURSION_VARS}
    for k in self._MAKEFLOW_EXPORTS:
      polluted[k] = f"stale_{k}"
    polluted["MAKEFLAGS"] = " -- REGRESSION_CMD=make\\ broken APPROVED=1"
    polluted["MAKELEVEL"] = "4"
    polluted["USER_APP_VAR"] = "preserved"

    with mock.patch.dict(os.environ, polluted, clear=False):
      env = _build_make_advance_env("T10", "T15", {"skipMainFetch": True})
      for var in self._MAKE_RECURSION_VARS:
        self.assertNotIn(var, env, f"{var} leaked into Make advance env")
      expected_set = {"FROM", "TO", "APPROVED", "NO_FETCH"}
      for var in self._MAKEFLOW_EXPORTS:
        if var not in expected_set:
          self.assertNotIn(var, env, f"{var} leaked into Make advance env")
      self.assertEqual(env["FROM"], "T10")
      self.assertEqual(env["TO"], "T15")
      self.assertEqual(env["APPROVED"], "0")
      self.assertEqual(env["NO_FETCH"], "1")
      self.assertEqual(env["PYTHON"], sys.executable)
      self.assertEqual(env["USER_APP_VAR"], "preserved")

      env_reg = _build_make_advance_env(
          "T30",
          "T40",
          {"regressionCmd": "make unit", "subproject": "."},
      )
      for var in self._MAKE_RECURSION_VARS:
        self.assertNotIn(var, env_reg)
      self.assertEqual(env_reg["FROM"], "T30")
      self.assertEqual(env_reg["TO"], "T40")
      self.assertEqual(env_reg["REGRESSION_CMD"], "make unit")
      self.assertEqual(env_reg["SUBPROJECT"], ".")
      for var in ("TEST_DIR", "TEST_CMD", "ALLOW_HEAD_MOVE", "CITE", "TICKET"):
        self.assertNotIn(var, env_reg)

  def test_run_makefile_advance_ignores_inherited_makeflags_and_makelevel(
      self,
  ) -> None:
    """run_makefile_advance('T30', 'T40', ...) ignores inherited MAKEFLAGS, MFLAGS, and MAKELEVEL (GH-258)."""
    from lib.gates.state_machine import read_active_target, run_makefile_advance
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as repo:
      _init_git_repo(repo, branch="feat/258-make-advance")
      _write_file(
          os.path.join(repo, "app.py"),
          "def add(a, b):\n  return a + b\n",
      )
      _write_file(
          os.path.join(repo, "tests", "test_app.py"),
          "import unittest\n"
          "from app import add\n\n"
          "class TestApp(unittest.TestCase):\n"
          "  def test_add(self):\n"
          "    self.assertEqual(add(2, 3), 5)\n",
      )
      WorkflowGatesScript().execute(
          ["--repo-root", repo, "init-makefile"]
      )
      from lib.approval_state import ApprovalStateStore

      state_dir = os.path.join(repo, ".workflow", "state")
      ApprovalStateStore(state_dir).record_plan_approval("a" * 64, ())
      _write_tdd_report_json(state_dir, ticket_id="GH-258")
      _write_file(
          os.path.join(state_dir, "active_target.json"),
          json.dumps({
              "previousTarget": "T20",
              "target": "T30",
              "targetName": "implementation-diff",
          }),
      )
      _lock_approved_tree(repo)

      unittest_cmd = (
          f"{sys.executable} -m unittest discover -s tests -p 'test_*.py'"
      )
      polluted = {
          "MAKEFLAGS": " -- REGRESSION_CMD=make\\ broken APPROVED=1",
          "MFLAGS": "-s",
          "MAKEOVERRIDES": "REGRESSION_CMD=make\\ broken",
          "MAKELEVEL": "4",
          "GNUMAKEFLAGS": "--no-print-directory",
          "TEST_CMD": "false",
          "APPROVED": "1",
      }
      with mock.patch.dict(os.environ, polluted, clear=False):
        ok, msg = run_makefile_advance(
            "T30",
            "T40",
            evidence={
                "skipMainFetch": True,
                "regressionCmd": unittest_cmd,
                "subproject": ".",
            },
            workspace_dir=repo,
            state_dir=state_dir,
        )

      self.assertTrue(ok, msg)
      self.assertIn("SUCCESS:", msg)
      self.assertEqual(read_active_target(state_dir)["target"], "T40")
      receipt_path = os.path.join(state_dir, "30_regression_receipt.json")
      self.assertTrue(os.path.isfile(receipt_path))
      with open(receipt_path, "r", encoding="utf-8") as f:
        receipt = json.load(f)
      self.assertTrue(receipt["verified"])
      self.assertEqual(receipt["regression_cmd"], unittest_cmd)

class TestExplicitFromOnOverloadedRecoveryEdges(unittest.TestCase):
  """Tests explicit FROM= enforcement on overloaded recovery loop-backs (GH-341)."""

  _OVERLOADED_EDGES = (
      ("T45", "T30", "implementation-diff"),
      ("T50", "T30", "implementation-diff"),
      ("T60", "T30", "implementation-diff"),
      ("T70", "T30", "implementation-diff"),
      ("T75", "T30", "implementation-diff"),
      ("T80", "T30", "implementation-diff"),
      ("T80", "T60", "push"),
      ("T75", "T70", "bot-quiescence"),
      ("T80", "T70", "bot-quiescence"),
  )
  _REFUSAL = "requires explicit FROM="

  def _make_repo(self, repo: str, source: str) -> str:
    """Creates a hermetic repo whose active_target.json sits at source."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    _init_git_repo(repo, branch="feat/341-explicit-from")
    WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
    state_dir = os.path.join(repo, ".workflow", "state")
    _write_file(
        os.path.join(state_dir, "active_target.json"),
        json.dumps({"target": source, "status": "ACTIVE"}),
    )
    return state_dir

  def _run_cli(self, repo: str, goal: str, *extra: str):
    """Runs scripts/workflow_gates.py advance as a subprocess."""
    return subprocess.run(
        [
            sys.executable, WORKFLOW_GATES_SCRIPT, "--repo-root", repo,
            "advance", "--to", goal, *extra,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )

  def test_cli_rejects_from_omitted_overloaded_recovery_edges(self) -> None:
    """GH-341: FROM-omitted overloaded recovery edges exit 2 naming FROM=<current>."""
    for src, dst, goal in self._OVERLOADED_EDGES:
      with self.subTest(edge=(src, dst)), tempfile.TemporaryDirectory() as repo:
        state_dir = self._make_repo(repo, src)
        with open(os.path.join(state_dir, "active_target.json"), "rb") as f:
          before = f.read()
        proc = self._run_cli(repo, goal)
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        out = proc.stderr + proc.stdout
        self.assertIn(
            f"make -f .workflow/state/Makefile {goal} FROM={src}", out
        )
        with open(os.path.join(state_dir, "active_target.json"), "rb") as f:
          self.assertEqual(f.read(), before)

  def test_cli_explicit_from_is_not_refused_as_missing_from(self) -> None:
    """GH-341: explicit --from on an overloaded edge never hits the FROM refusal."""
    for src, dst, goal in self._OVERLOADED_EDGES:
      with self.subTest(edge=(src, dst)), tempfile.TemporaryDirectory() as repo:
        self._make_repo(repo, src)
        proc = self._run_cli(repo, goal, "--from", src)
        self.assertNotIn(self._REFUSAL, proc.stderr + proc.stdout)

  def test_cli_non_ambiguous_rewinds_and_forward_exits_not_refused(self) -> None:
    """GH-341: -> T15/T20/T40 rewinds and forward exits omit FROM= freely."""
    for src, goal in (
        ("T20", "archaeology-verified"),
        ("T30", "approved-plan"),
        ("T60", "adversarial-review"),
        ("T20", "implementation-diff"),
        ("T75", "land"),
    ):
      with self.subTest(edge=(src, goal)), tempfile.TemporaryDirectory() as repo:
        self._make_repo(repo, src)
        proc = self._run_cli(repo, goal)
        self.assertNotIn(self._REFUSAL, proc.stderr + proc.stdout)

  def test_make_rejects_from_omitted_recovery_to_t30(self) -> None:
    """GH-341: real GNU Make implementation-diff without FROM= exits 2 with the hint."""
    for src in ("T45", "T50", "T60", "T70", "T75", "T80"):
      with self.subTest(source=src), tempfile.TemporaryDirectory() as repo:
        self._make_repo(repo, src)
        proc = _assert_make_rc(self, _run_make(repo, "implementation-diff"), 2)
        self.assertIn(
            f"make -f .workflow/state/Makefile implementation-diff FROM={src}",
            proc.stderr + proc.stdout,
        )
        explicit = _run_make(repo, "implementation-diff", f"FROM={src}")
        self.assertNotIn(self._REFUSAL, explicit.stderr + explicit.stdout)

class TestPostCommitTarget50ExitGate(unittest.TestCase):
  """Tests post-commit HEAD validation on T50 -> T60/T70 and check-post-commit (GH-292)."""

  def _setup_t50_repo(
      self,
      repo_dir: str,
      branch: str = "feat/292-post-commit",
      with_github_origin: bool = True,
  ) -> tuple:
    """Initializes a repo ready for Target 50 commit and exit transitions."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    _init_git_repo(repo_dir, branch="main")
    if with_github_origin:
      _git(
          repo_dir,
          "remote",
          "add",
          "origin",
          "git@github.com:owner/repo.git",
      )
    _git(repo_dir, "checkout", "-q", "-b", branch)
    self.assertEqual(
        WorkflowGatesScript().execute(
            ["--repo-root", repo_dir, "init-makefile"]
        ),
        0,
    )
    state_dir = os.path.join(repo_dir, ".workflow", "state")
    _write_file(os.path.join(repo_dir, "feature.py"), "ENABLED = True\n")
    _git(repo_dir, "add", "feature.py")
    tree_hash = _lock_approved_tree(repo_dir)
    if with_github_origin:
      approved_msg = (
          "feat(gates): add post-commit validation (closes #292)\n\n"
          "Revalidates HEAD message and tree on Target 50 exit.\n\n"
          "Issue: #292\n"
      )
    else:
      approved_msg = (
          "feat(gates): add local post-commit validation\n\n"
          "Revalidates HEAD message and tree in Pure Git Mode.\n\n"
          "Ticket: LOCAL-5\n"
      )
    msg_file = os.path.join(state_dir, "50_commit_msg.txt")
    _write_file(msg_file, approved_msg)
    _write_file(
        os.path.join(state_dir, "active_target.json"),
        json.dumps({
            "previousTarget": "T45",
            "target": "T50",
            "targetName": "commit",
        }),
    )
    return state_dir, msg_file, approved_msg, tree_hash

  def test_t50_to_t60_blocks_invalid_head_message_drift_and_tree_drift(self):
    """T50 -> T60 rejects bad HEAD msg, 50_commit_msg drift, and HEAD^{tree} drift, then passes when clean."""
    from lib.gates.state_machine import advance_workflow_target, read_active_target

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      state_dir, msg_file, approved_msg, _ = self._setup_t50_repo(
          repo, branch="feat/292-t50-t60", with_github_origin=True
      )

      # 1. Invalid HEAD commit message blocks T50 -> T60 (SCAR-GIT-0020)
      _git(repo, "commit", "-q", "-m", "bad commit without cc prefix")
      ok_bad, msg_bad = advance_workflow_target(
          "T50",
          "T60",
          evidence={"humanCommitApproved": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(ok_bad, msg_bad)
      self.assertIn("SCAR-GIT-0020", msg_bad)
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", msg_bad)
      self.assertEqual(read_active_target(state_dir)["target"], "T50")

      # 2. Valid CC message differing from 50_commit_msg.txt blocks with COMMIT_MESSAGE_DRIFT
      _git(
          repo,
          "commit",
          "--amend",
          "-q",
          "-m",
          "feat(gates): unapproved alternate text (closes #292)\n\nIssue: #292\n",
      )
      ok_drift, msg_drift = advance_workflow_target(
          "T50",
          "T60",
          evidence={"humanCommitApproved": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(ok_drift, msg_drift)
      self.assertIn("SCAR-GIT-0020", msg_drift)
      self.assertIn("COMMIT_MESSAGE_DRIFT", msg_drift)

      # 3. Matching message (with CRLF in 50_commit_msg.txt) but drifted HEAD^{tree} blocks (SCAR-GIT-0025)
      with open(msg_file, "wb") as f:
        f.write(approved_msg.replace("\n", "\r\n").encode("utf-8"))
      _write_file(os.path.join(repo, "extra_unapproved.py"), "SNEAK = 1\n")
      _git(repo, "add", "extra_unapproved.py")
      _git(repo, "commit", "--amend", "-q", "-m", approved_msg)
      ok_tree, msg_tree = advance_workflow_target(
          "T50",
          "T60",
          evidence={"humanCommitApproved": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(ok_tree, msg_tree)
      self.assertIn("SCAR-GIT-0025", msg_tree)
      self.assertIn("UNAPPROVED_TREE_DRIFT", msg_tree)

      # 4. Restore approved tree and matching commit -> make push succeeds and advances to T60
      _git(repo, "rm", "-q", "extra_unapproved.py")
      _git(repo, "commit", "--amend", "-q", "-m", approved_msg)
      _assert_make_rc(
          self,
          _run_make(repo, "push", "FROM=T50", "APPROVED=1", "NO_FETCH=1"),
          0,
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T60")

  def test_t50_to_t70_pure_git_post_commit_validation_and_scar_git_30_precedence(
      self,
  ):
    """Preserves SCAR-GIT-0030 precedence on T50 -> T70 and enforces post-commit HEAD checks."""
    from lib.gates.state_machine import advance_workflow_target, read_active_target

    with tempfile.TemporaryDirectory() as tmp:
      # 1. Repo with remote AND invalid HEAD -> SCAR-GIT-0030 fires FIRST
      repo_rem = os.path.join(tmp, "with_remote")
      os.makedirs(repo_rem)
      st_rem, _, _, _ = self._setup_t50_repo(
          repo_rem, branch="feat/292-rem", with_github_origin=True
      )
      _git(repo_rem, "commit", "-q", "-m", "bad message")
      ok_rem, msg_rem = advance_workflow_target(
          "T50",
          "T70",
          evidence={"humanCommitApproved": True},
          workspace_dir=repo_rem,
          state_dir=st_rem,
      )
      self.assertFalse(ok_rem)
      self.assertIn("SCAR-GIT-0030", msg_rem)

      # 2. Remote-less Pure Git repo enforces post-commit HEAD check on T50 -> T70
      repo_local = os.path.join(tmp, "no_remote")
      os.makedirs(repo_local)
      st_local, _, approved_msg, _ = self._setup_t50_repo(
          repo_local, branch="fix/local-5-pure", with_github_origin=False
      )
      _write_file(
          os.path.join(st_local, "15_archaeology_receipt.md"),
          "# Receipt\nHOSTING_MODE: PURE_GIT\n",
      )
      _git(repo_local, "commit", "-q", "-m", "bad local message")
      blk_t70 = _assert_make_rc(
          self,
          _run_make(repo_local, "bot-quiescence", "FROM=T50", "APPROVED=1"),
          2,
      )
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", blk_t70.stderr)

      # Amend to approved message and tree -> T50 -> T70 succeeds
      _git(repo_local, "commit", "--amend", "-q", "-m", approved_msg)
      _assert_make_rc(
          self,
          _run_make(repo_local, "bot-quiescence", "FROM=T50", "APPROVED=1"),
          0,
      )
      self.assertEqual(read_active_target(st_local)["target"], "T70")

  def test_post_commit_gate_subcommand_and_makefile_check_post_commit_target(
      self,
  ):
    """Tests scripts/workflow_gates.py post-commit and make check-post-commit target."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _, _, approved_msg, tree_hash = self._setup_t50_repo(
          repo, branch="feat/292-check-target", with_github_origin=True
      )
      _git(repo, "commit", "-q", "-m", "invalid head")

      fail_proc = _assert_make_rc(
          self, _run_make(repo, "check-post-commit"), 2
      )
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", fail_proc.stderr)

      _git(repo, "commit", "--amend", "-q", "-m", approved_msg)
      _assert_make_rc(self, _run_make(repo, "check-post-commit"), 0)

      out = io.StringIO()
      err = io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=["--repo-root", repo, "post-commit", "--json"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      payload = json.loads(out.getvalue().strip())
      self.assertTrue(payload["valid"])
      self.assertEqual(payload["head_tree"], tree_hash)

class TestParkedSessionStateMachine(unittest.TestCase):
  """Tests PARKED sub-state rendering in 99_next_action.md, active_target.json, and Target 00 restore (GH-47)."""

  def test_parked_t70_renders_status_preserves_milestones_and_clears_on_t75(
      self,
  ) -> None:
    """Renders PARKED in 99_next_action.md without COMPLETE, restores at T00, and clears on T75."""
    from lib.parking_state import ParkingState, ParkingStateStore
    from lib.gates.state_machine import (
        ALL_TARGETS,
        advance_workflow_target,
        read_active_target,
        restore_session_state,
        write_active_target,
    )

    self.assertEqual(len(ALL_TARGETS), 14)

    with tempfile.TemporaryDirectory() as repo:
      _init_git_repo(repo, branch="feat/47-parked-sm")
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticket_id": "GH-47", "title": "Session parking"}),
      )
      _write_file(
          os.path.join(state_dir, "70_bot_triage.md"),
          "# Target 70\n- Status: PARKED\n",
      )
      write_active_target(
          state_dir,
          {
              "previousTarget": "T60",
              "target": "T70",
              "targetName": "bot-quiescence",
          },
      )
      store = ParkingStateStore(state_dir)
      store.save(
          ParkingState(
              parked=True,
              pr_number=47,
              head_branch="feat/47-parked-sm",
              reason="Awaiting peer review approvals: 1/2",
              ci_status="SUCCESS",
              approvals_count=1,
              required_approvals=2,
          )
      )

      ok, msg = restore_session_state(state_dir, workspace_dir=repo)
      self.assertTrue(ok, msg)
      self.assertIn("PARKED", msg)
      self.assertIn("resume-parked", msg)

      active = read_active_target(state_dir)
      self.assertEqual(active["target"], "T70")
      self.assertTrue(active.get("parked"))
      self.assertIn("1/2", active.get("parkingReason", ""))

      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        na_text = f.read()
      self.assertIn(
          "- Session Status: PARKED (Awaiting peer review approvals: 1/2)",
          na_text,
      )
      self.assertIn("- [>] T70: bot-quiescence", na_text)
      self.assertNotIn("COMPLETE", na_text)
      # NBO-8: Verify every canonical milestone checklist line remains rendered while parked (SCAR-PROC-0158)
      expected_milestones = (
          "- [x] T00: read-init-d",
          "- [x] T10: ticket-assigned",
          "- [x] T15: archaeology-verified",
          "- [x] T20: approved-plan (Human Pause Gate)",
          "- [x] T30: implementation-diff (Red-Green TDD)",
          "- [x] T40: adversarial-review (Six Pillars)",
          "- [x] T45: approved-review (Human Pause Gate)",
          "- [x] T50: commit (Human Pause Gate)",
          "- [x] T60: push (Human Pause Gate)",
          "- [>] T70: bot-quiescence (CI and Bot Poll)",
          "- [ ] T75: ready-to-land (Human Pause Gate)",
          "- [ ] T80: land (Merge and Cleanup)",
          "- [ ] T90: finish (History Ledger)",
      )
      milestone_lines = [
          ln for ln in na_text.splitlines() if ln.startswith("- [")
      ]
      self.assertEqual(tuple(milestone_lines), expected_milestones)

      # Advancing T70 -> T75 clears parking state automatically
      _write_bot_triage_json(state_dir, hosting_mode="GITHUB", ready_to_land=True)
      ok_adv, msg_adv = advance_workflow_target(
          "T70",
          "T75",
          evidence={},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(ok_adv, msg_adv)
      self.assertFalse(store.exists())
      self.assertFalse(read_active_target(state_dir).get("parked", False))

  def test_approved_plan_and_t20_transition_reject_stub_or_invalid_plan(
      self,
  ) -> None:
    """GH-270 / SCAR-PROC-0160: stub or non-canonical plans fail closed on T15->T20."""
    from lib.gates.state_machine import advance_workflow_target
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      _init_git_repo(tmp, branch="feat/270-invalid-plan")
      rc = WorkflowGatesScript().execute(
          args=["--repo-root", tmp, "init-makefile"],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      state_dir = os.path.join(tmp, ".workflow", "state")
      _write_archaeology_json(state_dir, ticket_id="GH-270")

      for bad_plan in ("# Plan\n", "Plan\n", "## 1. Only One Heading\nText\n"):
        _write_file(os.path.join(state_dir, "20_plan.md"), bad_plan)
        ok, err = advance_workflow_target(
            "T15",
            "T20",
            evidence={"skipMainFetch": True},
            state_dir=state_dir,
            workspace_dir=tmp,
        )
        self.assertFalse(ok)
        self.assertIn("SCAR-PROC-0160", err)
        self.assertIn("INVALID_PLAN_SPEC", err)

        proc = _assert_make_rc(
            self, _run_make(tmp, "approved-plan", "FROM=T15", "NO_FETCH=1"), 2
        )
        self.assertIn("[SCAR-ID: PROC-0160]", proc.stderr)
        self.assertIn("INVALID_PLAN_SPEC", proc.stderr)

      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      ok_valid, err_valid = advance_workflow_target(
          "T15",
          "T20",
          evidence={"skipMainFetch": True},
          state_dir=state_dir,
          workspace_dir=tmp,
      )
      self.assertTrue(ok_valid, err_valid)
      _assert_make_rc(
          self, _run_make(tmp, "approved-plan", "FROM=T15", "NO_FETCH=1"), 0
      )

  def test_target90_finish_emits_non_blocking_git_stash_notice_when_non_empty(
      self,
  ):
    """Verifies Target 90 finish emits a non-blocking notice only when git stash list is non-empty (GH-379)."""
    from lib.gates.state_machine import advance_workflow_target
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      _init_git_repo(tmp, branch="main")
      rc = WorkflowGatesScript().execute(
          args=["--repo-root", tmp, "init-makefile"],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      state_dir = os.path.join(tmp, ".workflow", "state")

      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir, disposition="no_scars", reason="Test fixture closeout."
      )
      ok_clean, msg_clean = advance_workflow_target(
          "T90",
          "T90",
          evidence={"complete": True},
          state_dir=state_dir,
          workspace_dir=tmp,
      )
      self.assertTrue(ok_clean, msg_clean)
      self.assertTrue(msg_clean.startswith("SUCCESS:"))
      self.assertNotIn("git stash list", msg_clean)

      # Seed one stash entry in the ephemeral test repository
      readme = os.path.join(tmp, "README.md")
      with open(readme, "a", encoding="utf-8") as fh:
        fh.write("\norphaned wip line\n")
      _git(tmp, "stash", "push", "-m", "orphaned-wip")

      seal_scar_mining_receipt(
          state_dir, disposition="no_scars", reason="Test fixture closeout."
      )
      ok_stash, msg_stash = advance_workflow_target(
          "T90",
          "T90",
          evidence={"complete": True},
          state_dir=state_dir,
          workspace_dir=tmp,
      )
      self.assertTrue(ok_stash, msg_stash)
      self.assertTrue(msg_stash.startswith("SUCCESS:"))
      self.assertIn("git stash list", msg_stash)
      self.assertIn("1 entry", msg_stash)

      # Seed a second stash entry to verify plural formatting
      with open(readme, "a", encoding="utf-8") as fh:
        fh.write("\nsecond orphaned wip line\n")
      _git(tmp, "stash", "push", "-m", "orphaned-wip-2")

      seal_scar_mining_receipt(
          state_dir, disposition="no_scars", reason="Test fixture closeout."
      )
      ok_two, msg_two = advance_workflow_target(
          "T90",
          "T90",
          evidence={"complete": True},
          state_dir=state_dir,
          workspace_dir=tmp,
      )
      self.assertTrue(ok_two, msg_two)
      self.assertTrue(msg_two.startswith("SUCCESS:"))
      self.assertIn("2 entries", msg_two)

    # Non-Git directory gracefully omits stash notice without failing finish
    with tempfile.TemporaryDirectory() as non_git_tmp:
      non_git_state = os.path.join(non_git_tmp, ".workflow", "state")
      os.makedirs(non_git_state)
      seal_scar_mining_receipt(
          non_git_state, disposition="no_scars", reason="Test fixture closeout."
      )
      ok_ng, msg_ng = advance_workflow_target(
          "T90",
          "T90",
          evidence={"complete": True},
          state_dir=non_git_state,
          workspace_dir=non_git_tmp,
      )
      self.assertTrue(ok_ng, msg_ng)
      self.assertTrue(msg_ng.startswith("SUCCESS:"))
      self.assertNotIn("git stash list", msg_ng)

class TestStructuredTransitionOutcome(unittest.TestCase):
  """Verifies structured GateFailure propagation via TransitionOutcome (GH-349)."""

  def test_invalid_dag_edge_returns_structured_gate_failure(self) -> None:
    """Blocked DAG transitions populate TransitionOutcome.failure and match tuple API."""
    from lib.reflex import GateFailure
    from lib.gates.state_machine import (
        TransitionOutcome,
        advance_workflow_target,
        advance_workflow_target_outcome,
    )

    outcome = advance_workflow_target_outcome("T10", "T40")

    self.assertIsInstance(outcome, TransitionOutcome)
    self.assertFalse(outcome.ok)
    self.assertIsInstance(outcome.failure, GateFailure)
    self.assertEqual(outcome.failure.scar_id, "ARCH-0006")
    self.assertEqual(outcome.failure.code, "INVALID_TARGET_TRANSITION")
    self.assertIn("T10 -> T40", outcome.message)
    self.assertEqual(advance_workflow_target("T10", "T40"), (False, outcome.message))

  def test_missing_required_state_card_returns_structured_gate_failure(self) -> None:
    """Missing prerequisite state card emits MISSING_REQUIRED_STATE_CARD GateFailure."""
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir)

      outcome = advance_workflow_target_outcome(
          "T20",
          "T30",
          evidence={"humanPlanApproved": True},
          state_dir=state_dir,
      )

      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      self.assertEqual(outcome.failure.scar_id, "ARCH-0006")
      self.assertEqual(outcome.failure.code, "MISSING_REQUIRED_STATE_CARD")
      self.assertIn("20_plan.md", outcome.failure.trigger)

  def test_invalid_stage_report_returns_structured_gate_failure(self) -> None:
    """Missing canonical JSON report on T15->T20 emits SCAR-PROC-0162 GateFailure."""
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir)

      outcome = advance_workflow_target_outcome(
          "T15", "T20", evidence={}, state_dir=state_dir
      )

      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      self.assertEqual(outcome.failure.scar_id, "PROC-0162")
      self.assertEqual(outcome.failure.code, "INVALID_STAGE_REPORT")
      self.assertIn("archaeology", outcome.failure.reflex)

  def test_invalid_plan_spec_returns_structured_gate_failure(self) -> None:
    """Malformed 20_plan.md on T15->T20 emits SCAR-PROC-0160 INVALID_PLAN_SPEC."""
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.state_reports import StateReportStore

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir)
      StateReportStore(state_dir).submit(
          "archaeology",
          {
              "ticket_id": "GH-349",
              "hosting_mode": "GITHUB",
              "subprojects": ["."],
              "belnap_facts": [
                  {
                      "claim": "State machine exists.",
                      "truth_state": "ESTABLISHED",
                      "evidence": "lib/gates/state_machine.py",
                  }
              ],
              "testing_strategy": {
                  "failure_mechanism": "Lossy flattening",
                  "burden_balance": "Hermetic unittest",
                  "scenarios": ["Structured failure preserved"],
              },
              "consulted_references": [
                  "skills/makeflow/references/02_archaeology_and_planning.md"
              ],
              "applicable_scars": [],
          },
      )
      with open(os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8") as fh:
        fh.write("# Incomplete plan stub\n")

      outcome = advance_workflow_target_outcome(
          "T15", "T20", evidence={}, state_dir=state_dir
      )

      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      self.assertEqual(outcome.failure.scar_id, "PROC-0160")
      self.assertEqual(outcome.failure.code, "INVALID_PLAN_SPEC")

  def test_pause_gate_turn_boundary_violation_returns_structured_gate_failure(
      self,
  ) -> None:
    """Same-turn pause-gate exit populates SCAR-PROC-0102 structured GateFailure."""
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write(_VALID_CANONICAL_PLAN)

      with mock.patch(
          "lib.gates.state_machine.verify_mcp_gate_exit",
          return_value=(
              False,
              "BLOCKED: [SCAR-PROC-0102] Same-turn pause gate exit denied.",
          ),
      ):
        outcome = advance_workflow_target_outcome(
            "T20",
            "T30",
            evidence={"humanPlanApproved": True},
            state_dir=state_dir,
        )

      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      self.assertEqual(outcome.failure.scar_id, "PROC-0102")
      self.assertEqual(outcome.failure.code, "PAUSE_GATE_TURN_BOUNDARY_VIOLATION")
      self.assertIn("Same-turn pause gate exit denied", outcome.failure.trigger)

  def test_post_commit_drift_returns_structured_gate_failure(self) -> None:
    """T50->T60 post-commit drift codes map to matching structured GateFailures."""
    from lib.commit_msg import HeadCommitCheckResult
    from lib.gates.state_machine import advance_workflow_target_outcome

    cases = [
        ("GIT-0025", "UNAPPROVED_TREE_DRIFT", "approved_tree.txt"),
        ("GIT-0020", "COMMIT_MESSAGE_DRIFT", "git commit --amend -F"),
        ("GIT-0020", "INVALID_COMMIT_MESSAGE_CONTRACT", "05_pre_commit_hygiene.md"),
    ]
    for expected_scar, expected_code, expected_reflex_substr in cases:
      with self.subTest(code=expected_code):
        with tempfile.TemporaryDirectory() as tmp:
          os.makedirs(os.path.join(tmp, ".git"))
          state_dir = os.path.join(tmp, ".workflow", "state")
          os.makedirs(state_dir)
          fake_head = HeadCommitCheckResult(
              ok=False,
              reason=f"Simulated {expected_code}",
              violation_code=expected_code,
              scar_id=expected_scar,
          )
          with (
              mock.patch(
                  "lib.gates.state_machine.inspect_main_sync",
                  return_value={"status": "UP_TO_DATE", "behind_count": 0},
              ),
              mock.patch(
                  "lib.gates.state_machine.verify_mcp_gate_exit",
                  return_value=(True, "OK"),
              ),
              mock.patch(
                  "lib.gates.state_machine.validate_head_commit",
                  return_value=fake_head,
              ),
          ):
            outcome = advance_workflow_target_outcome(
                "T50",
                "T60",
                evidence={"humanCommitApproved": True, "skipMainFetch": True},
                workspace_dir=tmp,
                state_dir=state_dir,
            )
          self.assertFalse(outcome.ok)
          self.assertIsNotNone(outcome.failure)
          self.assertEqual(outcome.failure.scar_id, expected_scar)
          self.assertEqual(outcome.failure.code, expected_code)
          self.assertIn(expected_reflex_substr, outcome.failure.reflex)

  def test_upstream_main_conflict_returns_structured_gate_failure(self) -> None:
    """3-way upstream conflict emits UPSTREAM_MAIN_CONFLICT with target-aware reflex."""
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as tmp:
      sync_payload = {
          "status": "CONFLICT",
          "upstream_ref": "origin/main",
          "behind_count": 2,
          "conflicting_files": ["lib/a.py"],
      }
      with mock.patch(
          "lib.gates.state_machine.inspect_main_sync", return_value=sync_payload
      ):
        outcome = advance_workflow_target_outcome(
            "T70",
            "T75",
            evidence={"skipMainFetch": True},
            workspace_dir=tmp,
        )

      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      self.assertEqual(outcome.failure.scar_id, "GIT-0020")
      self.assertEqual(outcome.failure.code, "UPSTREAM_MAIN_CONFLICT")
      self.assertIn("lib/a.py", outcome.failure.trigger)
      self.assertIn("git merge origin/main", outcome.failure.reflex)

  def test_trial_merge_failure_is_preserved_verbatim_in_outcome(self) -> None:
    """T70->T75 preserves the exact upstream TrialMergeDecision.failure object."""
    from lib.reflex import GateFailure
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.gates.trial_merge import TrialMergeDecision

    upstream_failure = GateFailure(
        scar_id="GIT-0018",
        code="MISSING_REGRESSION_COMMAND",
        trigger="No regression command configured.",
        rejected="Landing without combined-tree regression tests.",
        reflex="Configure testing.regressionCommand in .workflow/config.json.",
    )
    fake_decision = TrialMergeDecision(
        ok=False,
        status="MISSING_REGRESSION_COMMAND",
        failure=upstream_failure,
    )

    with tempfile.TemporaryDirectory() as tmp:
      with (
          mock.patch(
              "lib.gates.state_machine.inspect_main_sync",
              return_value={
                  "status": "BEHIND_CLEAN",
                  "upstream_ref": "origin/main",
                  "behind_count": 1,
                  "conflicting_files": [],
              },
          ),
          mock.patch(
              "lib.gates.state_machine.ensure_trial_merge_verified",
              return_value=fake_decision,
          ),
      ):
        outcome = advance_workflow_target_outcome(
            "T70",
            "T75",
            evidence={"skipMainFetch": True},
            workspace_dir=tmp,
        )

      self.assertFalse(outcome.ok)
      self.assertEqual(outcome.failure, upstream_failure)
      self.assertIn("MISSING_REGRESSION_COMMAND", outcome.message)

  def test_passing_transition_returns_none_failure(self) -> None:
    """Successful transitions return TransitionOutcome(ok=True, failure=None)."""
    from lib.gates.state_machine import (
        advance_workflow_target,
        advance_workflow_target_outcome,
    )

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir)

      outcome = advance_workflow_target_outcome(
          "T00", "T10", evidence={}, state_dir=state_dir
      )

      self.assertTrue(outcome.ok)
      self.assertIsNone(outcome.failure)
      self.assertTrue(outcome.message.startswith("SUCCESS:"))
      ok_tuple, msg_tuple = advance_workflow_target(
          "T00", "T10", evidence={}, state_dir=state_dir
      )
      self.assertTrue(ok_tuple)
      self.assertEqual(msg_tuple, outcome.message)

class TestCanonicalJsonApprovalLifecycle(unittest.TestCase):
  """Tests canonical JSON approval persistence, drift, rollback clearing, and cleanup (GH-388)."""

  def test_plan_and_review_approval_lifecycle_drift_and_rollbacks(self) -> None:
    """Verifies T20->T30, T30->T40 drift, T45->T50, rollback clearing, and finish cleanup."""
    from lib.approval_state import (
        APPROVAL_STATE_FILENAME,
        ApprovalStateStore,
        compute_file_sha256,
    )
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="feat/388-approvals")
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _write_file(
          os.path.join(repo, ".git", "info", "exclude"),
          ".workflow/state/\n.workflow/archive/\n",
      )

      plan_path = os.path.join(state_dir, "20_plan.md")
      plan_body = _VALID_CANONICAL_PLAN.replace(
          "- `lib/example.py`: Apply minimal scoped change.",
          "- `lib/gates/plan_validation.py`: Keep canonical validation active.\n- `lib/gates/state_machine.py`: Record approvals.",
      )
      _write_file(plan_path, plan_body)

      # 1. T20 -> T30 succeeds without 20_plan_approved.md and writes approvals.json
      out_t30 = advance_workflow_target_outcome(
          "T20",
          "T30",
          evidence={"humanPlanApproved": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_t30.ok, out_t30.message)
      store = ApprovalStateStore(state_dir)
      loaded = store.load()
      self.assertIsNotNone(loaded.plan)
      self.assertEqual(loaded.plan.plan_sha256, compute_file_sha256(plan_path))
      self.assertIn("lib/gates/plan_validation.py", loaded.plan.authorized_governance_files)
      self.assertIn("lib/gates/state_machine.py", loaded.plan.authorized_governance_files)
      self.assertIsNone(loaded.review)

      # 2. T30 -> T40 blocks when 20_plan.md drifted after approval
      _write_tdd_report_json(state_dir)
      _write_file(plan_path, plan_body + "\n- `lib/config/__init__.py`\n")
      out_drift = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(out_drift.ok)
      self.assertIsNotNone(out_drift.failure)
      self.assertEqual(out_drift.failure.code, "PLAN_APPROVAL_DRIFT")

      # Restore plan -> T30 -> T40 passes
      _write_file(plan_path, plan_body)
      out_t40 = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_t40.ok, out_t40.message)

      # 3. T45 -> T50 requires canonical APPROVED 40_critic_review.json and writes ReviewApproval
      tree_sha = _lock_approved_tree(repo)
      out_no_rev = advance_workflow_target_outcome(
          "T45",
          "T50",
          evidence={"humanReviewApproved": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(out_no_rev.ok)
      self.assertIsNotNone(out_no_rev.failure)
      self.assertEqual(out_no_rev.failure.scar_id, "PROC-0162")

      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0, round_num=3)
      out_t50 = advance_workflow_target_outcome(
          "T45",
          "T50",
          evidence={"humanReviewApproved": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_t50.ok, out_t50.message)
      loaded_t50 = store.load()
      self.assertIsNotNone(loaded_t50.plan)
      self.assertIsNotNone(loaded_t50.review)
      self.assertEqual(loaded_t50.review.review_round, 3)
      self.assertEqual(loaded_t50.review.locked_tree_sha, tree_sha)

      # 4. Rollback T50 -> T30 clears review approval while keeping plan approval
      out_rb_t30 = advance_workflow_target_outcome(
          "T50",
          "T30",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_rb_t30.ok, out_rb_t30.message)
      loaded_rb_t30 = store.load()
      self.assertIsNotNone(loaded_rb_t30.plan)
      self.assertIsNone(loaded_rb_t30.review)

      # 5. Rollback T30 -> T20 clears plan approval too
      out_rb_t20 = advance_workflow_target_outcome(
          "T30",
          "T20",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_rb_t20.ok, out_rb_t20.message)
      self.assertFalse(store.exists())

      # 6. T30 -> T40 rejects legacy 20_plan_approved.md when approvals.json is absent
      _write_file(os.path.join(state_dir, "20_plan_approved.md"), "APPROVED\n")
      out_legacy = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(out_legacy.ok)
      self.assertIsNotNone(out_legacy.failure)
      self.assertEqual(out_legacy.failure.code, "MISSING_PLAN_APPROVAL")

      # 7. Leftover approvals.json blocks Target 10 intake until T90 finish cleans it up
      store.record_plan_approval(compute_file_sha256(plan_path), ("lib/gates/state_machine.py",))
      os.unlink(os.path.join(state_dir, "20_plan_approved.md"))
      for stale in ("20_plan.md", "30_tdd_report.json", "30_tdd_report.md", "40_critic_review.json", "40_critic_review.md", "approved_tree.txt"):
        p = os.path.join(state_dir, stale)
        if os.path.exists(p):
          os.unlink(p)
      intake_fail = run_intake_gate(IntakeGateRequest(repo_root=repo))
      self.assertIsNotNone(intake_fail)
      self.assertEqual(intake_fail.code, "UNCLEAN_INTAKE_STATE")
      self.assertIn(APPROVAL_STATE_FILENAME, intake_fail.trigger)

      # 8. T90 finish cleans up approvals.json (unlink)
      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir,
          disposition="dismissed",
          axis="axis2",
          reason="Test fixture closeout.",
      )
      out_fin = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_fin.ok, out_fin.message)
      self.assertFalse(store.exists())

      # 9. T90 finish archives approvals.json when completedCardAction == "archive"
      _write_file(
          os.path.join(repo, ".workflow", "config.json"),
          json.dumps({"state": {"completedCardAction": "archive"}}) + "\n",
      )
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticket_id": "GH-388"}) + "\n",
      )
      store.record_plan_approval("e" * 64, ("lib/gates/state_machine.py",))
      seal_scar_mining_receipt(
          state_dir, disposition="no_scars", reason="Test fixture closeout."
      )
      out_fin_archive = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_fin_archive.ok, out_fin_archive.message)
      self.assertFalse(store.exists())
      archived_approvals = os.path.join(
          repo, ".workflow", "archive", "GH-388", APPROVAL_STATE_FILENAME
      )
      self.assertTrue(os.path.isfile(archived_approvals))

  def test_target90_finish_receipt_gate_bounce_counter_and_cleanup(self) -> None:
    """GH-402: Enforces 90_scar_mining_receipt.json on finish, tracks bounces, and cleans up."""
    from lib.active_state import (
        INTERNAL_STATE_JSON_FILES,
        ActiveStateStore,
        ActiveTargetState,
        list_state_card_files,
    )
    from lib.gates.intake_gates import cleanup_tdd_receipt
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.guards.turn_boundary import read_gate_entry
    from lib.scars.closeout import (
        SCAR_MINING_RECEIPT_FILENAME,
        seal_scar_mining_receipt,
    )

    self.assertIn(SCAR_MINING_RECEIPT_FILENAME, INTERNAL_STATE_JSON_FILES)

    with (
        tempfile.TemporaryDirectory(prefix="makeflow_t90_gate_") as repo,
        mock.patch("lib.terminal_title.set_terminal_title"),
    ):
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir)
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticketId": "GH-402"}) + "\n",
      )
      _write_file(
          os.path.join(state_dir, "20_plan.md"),
          _VALID_CANONICAL_PLAN,
      )
      _write_file(
          os.path.join(state_dir, "15_archaeology_receipt.json"),
          json.dumps({
              "ticket_id": "GH-402",
              "hosting_mode": "PURE_GIT",
              "subprojects": ["."],
              "belnap_facts": [
                  {"claim": "c", "truth_state": "ESTABLISHED", "evidence": "e"}
              ],
              "testing_strategy": {
                  "failure_mechanism": "fm",
                  "burden_balance": "bb",
                  "scenarios": ["s1"],
              },
              "consulted_references": ["skills/makeflow/references/02_archaeology_and_planning.md"],
              "applicable_scars": [],
          }),
      )

      # 1. T30 -> T20 RETRACTED_PREMISE bounce increments retractedPremiseBounces
      out_bounce = advance_workflow_target_outcome(
          "T30",
          "T20",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_bounce.ok, out_bounce.message)
      st_after_bounce = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(st_after_bounce)
      self.assertEqual(st_after_bounce.retracted_premise_bounces, 1)

      # 2. Bounce count persists through T80 -> T90 entry, which records gate_entry T90
      out_t90 = advance_workflow_target_outcome(
          "T80",
          "T90",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_t90.ok, out_t90.message)
      st_t90 = ActiveStateStore(state_dir).load()
      self.assertEqual(st_t90.retracted_premise_bounces, 1)
      t90_entry = read_gate_entry(state_dir)
      self.assertIsNotNone(t90_entry)
      self.assertEqual(t90_entry.get("gate"), "T90")

      # 3. make finish without 90_scar_mining_receipt.json is blocked
      out_missing = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(out_missing.ok)
      self.assertIsNotNone(out_missing.failure)
      self.assertEqual(out_missing.failure.code, "SCAR_MINING_RECEIPT_REQUIRED")

      # 4. Seal valid receipt (with bounce present -> saved or dismissed)
      seal_scar_mining_receipt(
          state_dir,
          disposition="saved",
          saved_scar_ids=("SCAR-LOCAL-PROC-0001",),
          axis="axis1",
          reason="Saved scar for bounce.",
      )
      self.assertNotIn(
          SCAR_MINING_RECEIPT_FILENAME, list_state_card_files(state_dir)
      )

      # 5. If .workflow/history.json exists without ticket_id, finish blocks until recorded
      history_path = os.path.join(repo, ".workflow", "history.json")
      _write_file(history_path, json.dumps([{"id": "GH-1"}]) + "\n")
      out_hist_miss = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(out_hist_miss.ok)
      self.assertEqual(out_hist_miss.failure.code, "TARGET90_LEDGER_INCOMPLETE")

      _write_file(
          history_path, json.dumps([{"id": "GH-1"}, {"id": "GH-402"}]) + "\n"
      )

      # 6. Once receipt and ledger match, finish succeeds and unlinks receipt
      out_ok = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_ok.ok, out_ok.message)
      self.assertFalse(
          os.path.isfile(os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME))
      )

      # 7. cleanup_tdd_receipt preserves active T90 receipt & gate_entry, removes when idle
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="codified-scars-consolidated",
              previous_target="T80",
              status="ACTIVE",
              ticket_id="GH-402",
              retracted_premise_bounces=2,
          )
      )
      _write_file(
          os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME), "{}\n"
      )
      _write_file(
          os.path.join(state_dir, "gate_entry.json"),
          json.dumps({"gate": "T90", "entryStepIndex": 12}) + "\n",
      )
      cleanup_tdd_receipt(repo, "GH-402")
      self.assertTrue(
          os.path.isfile(os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME))
      )
      self.assertTrue(
          os.path.isfile(os.path.join(state_dir, "gate_entry.json"))
      )

      # 8. read-init-d preserves retracted_premise_bounces across resume (BLOCKER-4)
      from lib.gates.state_machine import restore_session_state

      ok_res, msg_res = restore_session_state(state_dir, workspace_dir=repo)
      self.assertTrue(ok_res, msg_res)
      st_restored = ActiveStateStore(state_dir).load()
      self.assertEqual(st_restored.retracted_premise_bounces, 2)

      # 9. T42 -> T20 bounce increments retractedPremiseBounces (NBO-2)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      out_t42_bounce = advance_workflow_target_outcome(
          "T42",
          "T20",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_t42_bounce.ok, out_t42_bounce.message)
      self.assertEqual(
          ActiveStateStore(state_dir).load().retracted_premise_bounces, 3
      )

      # 10. CHANGELOG.md missing ticket blocks finish with TARGET90_LEDGER_INCOMPLETE (NBO-2)
      seal_scar_mining_receipt(
          state_dir,
          disposition="saved",
          saved_scar_ids=("SCAR-LOCAL-PROC-0001",),
          axis="axis1",
          reason="Saved scar.",
          ticket_id="GH-402",
      )
      changelog_path = os.path.join(repo, "CHANGELOG.md")
      _write_file(changelog_path, "# Changelog\n\n## [Unreleased]\n- GH-1: Old\n")
      out_cl_miss = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertFalse(out_cl_miss.ok)
      self.assertEqual(out_cl_miss.failure.code, "TARGET90_LEDGER_INCOMPLETE")

      _write_file(
          changelog_path,
          "# Changelog\n\n## [Unreleased]\n- GH-402: Closeout gates\n",
      )
      out_cl_ok = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out_cl_ok.ok, out_cl_ok.message)

      # 11. When idle (COMPLETE), cleanup_tdd_receipt removes leftover receipt
      _write_file(
          os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME), "{}\n"
      )
      cleanup_tdd_receipt(repo, "GH-402")
      self.assertFalse(
          os.path.isfile(os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME))
      )

  def test_target90_finish_custom_prefix_tempdir_never_writes_ancestor_pty_gh411(
      self,
  ) -> None:
    """GH-411: T90 finish test and custom-prefix tempdirs never leak OSC sequences to ancestor PTY."""
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.scars.closeout import seal_scar_mining_receipt

    # 1. test_target90_finish_receipt_gate_bounce_counter_and_cleanup is hermetic even when
    # MAKEFLOW_DISABLE_TERMINAL_TITLE is unset in the environment.
    env_without_disable = dict(os.environ)
    env_without_disable.pop("MAKEFLOW_DISABLE_TERMINAL_TITLE", None)
    env_without_disable["TERM"] = "xterm-256color"
    with (
        mock.patch.dict(os.environ, env_without_disable, clear=True),
        mock.patch(
            "lib.terminal_title.find_ancestor_pty", return_value="/dev/pts/999"
        ) as mock_find_pty,
        mock.patch("lib.terminal_title._write_escape_to_pty") as mock_write_pty,
    ):
      self.test_target90_finish_receipt_gate_bounce_counter_and_cleanup()
    mock_find_pty.assert_not_called()
    mock_write_pty.assert_not_called()

    # 2. Under MAKEFLOW_DISABLE_TERMINAL_TITLE=1, even an unmocked set_terminal_title call
    # on a custom-prefix TemporaryDirectory never writes OSC sequences to an ancestor PTY.
    with tempfile.TemporaryDirectory(prefix="makeflow_t90_gate_") as repo:
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir)
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticketId": "GH-411"}) + "\n",
      )
      seal_scar_mining_receipt(
          state_dir,
          disposition="no_scars",
          saved_scar_ids=(),
          reason="Hermetic GH-411 test.",
          ticket_id="GH-411",
      )
      with (
          mock.patch.dict(
              os.environ,
              {"TERM": "xterm-256color", "MAKEFLOW_DISABLE_TERMINAL_TITLE": "1"},
          ),
          mock.patch(
              "lib.terminal_title.find_ancestor_pty",
              return_value="/dev/pts/999",
          ) as mock_find_disabled,
          mock.patch(
              "lib.terminal_title._write_escape_to_pty"
          ) as mock_write_disabled,
      ):
        out = advance_workflow_target_outcome(
            "T90",
            "T90",
            evidence={"complete": True, "skipMainFetch": True},
            workspace_dir=repo,
            state_dir=state_dir,
        )
      self.assertTrue(out.ok, out.message)
      mock_find_disabled.assert_not_called()
      mock_write_disabled.assert_not_called()

  def test_target90_finish_runs_scoped_session_audit_before_state_cleanup(
      self,
  ) -> None:
    """GH-419: make finish runs scoped session audit before deleting 20_plan.md and 40_critic_review.md."""
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.scars.closeout import seal_scar_mining_receipt

    with tempfile.TemporaryDirectory() as repo:
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir)
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticketId": "GH-419"}) + "\n",
      )
      _write_file(
          os.path.join(state_dir, "20_plan.md"),
          "# Plan\nEnforce `SCAR-WIRE-0001` and `SCAR-ARCH-0008`.\n",
      )
      _write_file(
          os.path.join(state_dir, "40_critic_review.md"),
          "# Review\nVerified `SCAR-WIRE-0001`.\n",
      )
      transcript_path = os.path.join(repo, "active_session.jsonl")
      _write_file(
          transcript_path,
          "\n".join(
              json.dumps(rec)
              for rec in (
                  {
                      "step_index": 1,
                      "type": "PLANNER_RESPONSE",
                      "tool_calls": [
                          {
                              "name": "workflow_query_scars",
                              "args": {"language": "universal"},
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
                          {
                              "name": "run_command",
                              "args": {"CommandLine": "git push"},
                          }
                      ],
                  },
                  {
                      "step_index": 4,
                      "type": "GENERIC",
                      "content": "tool call denied by pre-tool hook: BLOCKED: T60",
                  },
              )
          )
          + "\n",
      )
      _write_file(
          os.path.join(state_dir, "gate_entry.json"),
          json.dumps({"gate": "T90", "transcriptPath": transcript_path}) + "\n",
      )

      seal_scar_mining_receipt(
          state_dir,
          disposition="no_scars",
          reason="Clean session.",
          ticket_id="GH-419",
      )

      history_path = os.path.join(repo, ".workflow", "history.json")
      original_history = json.dumps([{"id": "GH-419"}]) + "\n"
      _write_file(history_path, original_history)
      _write_file(
          os.path.join(repo, "CHANGELOG.md"),
          "# Changelog\n\n## [Unreleased]\n- GH-419: Scoped audit\n",
      )

      out = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out.ok, out.message)
      self.assertIn(
          "Session audit: calls=1 (hit=100.0%), "
          "citations(both=1, returned_only=1, cited_only=1), "
          "flight_recorder(denials=1, retries=0, compactions=0).",
          out.message,
      )
      # State cards cleaned up AFTER audit ran
      self.assertFalse(os.path.isfile(os.path.join(state_dir, "20_plan.md")))
      self.assertFalse(
          os.path.isfile(os.path.join(state_dir, "40_critic_review.md"))
      )
      # Git-tracked history.json stays unmodified by make finish
      with open(history_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), original_history)

  def test_nbo2_target90_finish_receipt_fallback_and_malformed_session_audit_safety(
      self,
  ) -> None:
    """GH-419 NBO-2: make finish falls back to receipt.session_audit and isolates TypeError on malformed fields."""
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.scars.closeout import SCAR_MINING_RECEIPT_FILENAME

    # 1. No active transcript path -> falls back to receipt.session_audit
    with tempfile.TemporaryDirectory() as repo:
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir)
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticketId": "GH-419"}) + "\n",
      )
      _write_file(
          os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME),
          json.dumps({
              "schemaVersion": 1,
              "ticketId": "GH-419",
              "disposition": "no_scars",
              "reason": "Clean run.",
              "regretSignalCount": 0,
              "sessionAudit": {
                  "total_calls": 2,
                  "hit_calls": 1,
                  "zero_hit_calls": 1,
                  "hit_rate": 0.5,
                  "zero_hit_rate": 0.5,
                  "citation_comparison": {
                      "returned_and_cited": ["SCAR-WIRE-0001"],
                      "returned_not_cited": [],
                      "cited_not_returned": ["SCAR-ARCH-0008"],
                  },
                  "flight_recorder": {
                      "pre_tool_denials": 1,
                      "repeated_tool_retries": 0,
                      "compaction_events": 0,
                  },
              },
          })
          + "\n",
      )
      _write_file(
          os.path.join(repo, ".workflow", "history.json"),
          json.dumps([{"id": "GH-419"}]) + "\n",
      )
      _write_file(
          os.path.join(repo, "CHANGELOG.md"),
          "# Changelog\n\n## [Unreleased]\n- GH-419: Scoped audit\n",
      )

      out = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(out.ok, out.message)
      self.assertIn(
          "Session audit: calls=2 (hit=50.0%), "
          "citations(both=1, returned_only=0, cited_only=1), "
          "flight_recorder(denials=1, retries=0, compactions=0).",
          out.message,
      )

    # 2. Malformed receipt sessionAudit with None numeric fields (TypeError) does not break finish
    with tempfile.TemporaryDirectory() as repo2:
      state_dir2 = os.path.join(repo2, ".workflow", "state")
      os.makedirs(state_dir2)
      _write_file(
          os.path.join(state_dir2, "10_ticket.json"),
          json.dumps({"ticketId": "GH-419"}) + "\n",
      )
      _write_file(
          os.path.join(state_dir2, SCAR_MINING_RECEIPT_FILENAME),
          json.dumps({
              "schemaVersion": 1,
              "ticketId": "GH-419",
              "disposition": "no_scars",
              "reason": "Clean run.",
              "regretSignalCount": 0,
              "sessionAudit": {
                  "total_calls": None,
                  "hit_rate": None,
              },
          })
          + "\n",
      )
      _write_file(
          os.path.join(repo2, ".workflow", "history.json"),
          json.dumps([{"id": "GH-419"}]) + "\n",
      )
      _write_file(
          os.path.join(repo2, "CHANGELOG.md"),
          "# Changelog\n\n## [Unreleased]\n- GH-419: Scoped audit\n",
      )

      out2 = advance_workflow_target_outcome(
          "T90",
          "T90",
          evidence={"complete": True, "skipMainFetch": True},
          workspace_dir=repo2,
          state_dir=state_dir2,
      )
      self.assertTrue(out2.ok, out2.message)
      self.assertNotIn("Session audit:", out2.message)

  def test_finalize_completed_ticket_writes_finish_alert_marker_excluded_from_state_cards(
      self,
  ) -> None:
    """_finalize_completed_ticket writes .finish_alert_pending outside state card enumeration (GH-692)."""
    from lib.active_state import (
        FINISH_ALERT_PENDING_FILENAME,
        list_state_card_files,
    )
    from lib.gates.state_machine import _finalize_completed_ticket

    with tempfile.TemporaryDirectory() as repo:
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir)
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticket_id": "GH-692", "title": "Alert alerts"}) + "\n",
      )
      _finalize_completed_ticket(state_dir, repo, "T90")
      marker = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
      self.assertTrue(os.path.isfile(marker))
      with open(marker, "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertEqual(data.get("ticketId"), "GH-692")
      self.assertNotIn(
          FINISH_ALERT_PENDING_FILENAME, list_state_card_files(state_dir)
      )

  def test_run_intake_gate_unlinks_stale_finish_alert_marker(self) -> None:
    """run_intake_gate removes any stale .finish_alert_pending marker on new ticket intake (GH-692 Round 1 NBO-1)."""
    from lib.active_state import FINISH_ALERT_PENDING_FILENAME
    from lib.guards.alert_policy import write_finish_alert_marker
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as lock_dir,
    ):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      self.assertTrue(write_finish_alert_marker(state_dir, ticket_id="GH-691"))
      marker_path = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
      self.assertTrue(os.path.isfile(marker_path))

      def _fake_git(*args):
        if args[:2] == ("status", "--porcelain"):
          return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if args[:2] == ("check-ignore", "-q"):
          return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if args[:2] == ("rev-parse", "--abbrev-ref"):
          return subprocess.CompletedProcess(args, 0, stdout="main\n", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

      fake_mutex = mock.MagicMock()
      fake_mutex.acquire.return_value = {"acquired": True, "reentrant": False}
      fake_mutex.check_remote.return_value = {"conflict": False}
      fake_mutex.check_dependencies.return_value = {"blocked": False}
      fake_mutex.last_remote_issue = None

      with mock.patch(
          "lib.workspace_mutex.WorkspaceMutex", return_value=fake_mutex
      ):
        failure = run_intake_gate(
            IntakeGateRequest(
                repo_root=ws_dir,
                ticket="LOCAL-99",
                lock_dir=lock_dir,
            ),
            git_runner=_fake_git,
        )
      self.assertIsNone(failure)
      self.assertFalse(os.path.exists(marker_path))

  def test_supervisor_conversation_id_persists_across_transitions_restore_and_finish(
      self,
  ) -> None:
    """ActiveTargetState persists supervisorConversationId across transitions, restore, and make finish while resetting on T10 (GH-783)."""
    from lib.active_state import (
        ActiveStateStore,
        ActiveTargetState,
        FINISH_ALERT_PENDING_FILENAME,
    )
    from lib.gates.state_machine import (
        RenderCardSpec,
        _finalize_completed_ticket,
        _persist_active_transition,
        _restore_active_session_state,
    )

    with tempfile.TemporaryDirectory() as repo:
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir)
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps({"ticket_id": "GH-783", "title": "Alert policy"}) + "\n",
      )

      # 1. Round-trip ActiveTargetState with and without supervisorConversationId
      empty_state = ActiveTargetState(
          target="T10",
          target_name="ticket-assigned",
          status="ACTIVE",
          ticket_id="GH-783",
      )
      self.assertNotIn("supervisorConversationId", empty_state.to_dict())

      store = ActiveStateStore(state_dir)
      store.save(
          ActiveTargetState(
              target="T15",
              target_name="archaeology-verified",
              previous_target="T10",
              status="ACTIVE",
              ticket_id="GH-783",
              branch="feat/783-alerts",
              supervisor_conversation_id="conv-sup-1",
          )
      )
      loaded = store.load()
      self.assertIsNotNone(loaded)
      assert loaded is not None
      self.assertEqual(loaded.supervisor_conversation_id, "conv-sup-1")
      self.assertEqual(
          loaded.to_dict().get("supervisorConversationId"), "conv-sup-1"
      )

      # 2. _persist_active_transition preserves supervisorConversationId across T15 -> T20
      _persist_active_transition(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T20",
              previous_target="T15",
              workspace_dir=repo,
          ),
          gate_key=None,
          transcript_path="",
      )
      after_t20 = store.load()
      self.assertIsNotNone(after_t20)
      assert after_t20 is not None
      self.assertEqual(after_t20.supervisor_conversation_id, "conv-sup-1")

      # 3. _restore_active_session_state preserves supervisorConversationId
      _restore_active_session_state(state_dir, "T20", repo)
      after_restore = store.load()
      self.assertIsNotNone(after_restore)
      assert after_restore is not None
      self.assertEqual(after_restore.supervisor_conversation_id, "conv-sup-1")

      # 4. _finalize_completed_ticket preserves supervisorConversationId in active_target.json and finish marker
      _finalize_completed_ticket(state_dir, repo, "T90")
      after_finish = store.load()
      self.assertIsNotNone(after_finish)
      assert after_finish is not None
      self.assertTrue(after_finish.is_complete())
      self.assertEqual(after_finish.supervisor_conversation_id, "conv-sup-1")
      with open(
          os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME),
          "r",
          encoding="utf-8",
      ) as fh:
        marker_data = json.load(fh)
      self.assertEqual(
          marker_data.get("supervisorConversationId"), "conv-sup-1"
      )

      # 5. Fresh T10 transition resets supervisorConversationId so old ticket ownership never leaks
      _persist_active_transition(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T10",
              previous_target="T00",
              workspace_dir=repo,
          ),
          gate_key=None,
          transcript_path="",
      )
      after_t10 = store.load()
      self.assertIsNotNone(after_t10)
      assert after_t10 is not None
      self.assertEqual(after_t10.supervisor_conversation_id, "")


if __name__ == "__main__":
  unittest.main()

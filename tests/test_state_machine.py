#!/usr/bin/env python3
"""Hermetic unit and GNU Make integration tests for lib/gates/state_machine.py (GH-219)."""

import importlib.util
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

SESSION_START_SCRIPT = os.path.join(REPO_ROOT, "scripts", "session_start.py")
PRE_TOOL_SCRIPT = os.path.join(REPO_ROOT, "scripts", "pre_tool_guard.py")
WORKFLOW_GATES_SCRIPT = os.path.join(REPO_ROOT, "scripts", "workflow_gates.py")

_VALID_CANONICAL_PLAN = """# Target 20 Implementation Plan: Test Fixture

## 1. Problem Statement and Root Cause Summary
Deterministic workflow fixture satisfying the canonical eight-section plan contract.

## 2. BDD Discovery and Acceptance Criteria
- **Given** a repository with valid Target 15 archaeology state
- **When** the workflow runs `approved-plan`
- **Then** the gate validates the plan and enters Target 20.

## 3. Target Subprojects, Planned File Edits, and Layer Posture
Root Python 3 workspace adapting to the clean existing `lib/`, `scripts/`, and `tests/` layout.

### Specific Edits to Existing Files
- `lib/example.py`: Apply minimal scoped change.

### New Files to Create
- None required for this test fixture.

### Untouched Files and Scope Quarantine
- All unrelated workspace modules remain untouched.

## 4. OO Design Patterns, Module Cohesion, and Documentation Standard
Favor object composition, Google-style PEP 257 docstrings, and Simple English prose.

## 5. Testing Strategy, Commands, and Burden-Balance Analysis
Run targeted fail-fast unit tests in ephemeral temporary directories before full regression.

## 6. Red-Green-Refactor TDD Plan
Write failing Red tests first, implement minimal Green production code, and refactor cleanly.

## 7. Socratic Invariant Audit Table

| Invariant | Probing Socratic Inquiry | Pre-Implementation Verification |
| :--- | :--- | :--- |
| **Hermetic Isolation** | Do tests run inside temporary directories? | Yes, via `tempfile.TemporaryDirectory()`. |

## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward
Consulted `02_archaeology_and_planning.md`, `03_tdd_and_code_quality.md`, and `SCAR-PROC-0160`.
"""


def _load_script_module(name: str, path: str):
  """Loads a script file as an isolated Python module."""
  spec = importlib.util.spec_from_file_location(name, path)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


def _git(cwd: str, *args: str) -> subprocess.CompletedProcess:
  """Runs a local git command inside cwd."""
  return subprocess.run(
      ["git", *args],
      cwd=cwd,
      capture_output=True,
      text=True,
      check=True,
  )


def _init_git_repo(repo_dir: str, branch: str = "feat/219-test") -> None:
  """Initializes a hermetic local Git repository with one initial commit."""
  _git(repo_dir, "init", "-q")
  _git(repo_dir, "config", "user.email", "test@example.com")
  _git(repo_dir, "config", "user.name", "Makeflow Test")
  _git(repo_dir, "config", "commit.gpgsign", "false")
  _git(repo_dir, "branch", "-M", "main")
  readme = os.path.join(repo_dir, "README.md")
  with open(readme, "w", encoding="utf-8") as f:
    f.write("# Test Repo\n")
  _git(repo_dir, "add", "README.md")
  _git(repo_dir, "commit", "-q", "-m", "chore: initial commit")
  if branch != "main":
    _git(repo_dir, "checkout", "-q", "-b", branch)


def _run_make(
    repo_dir: str, *make_args: str
) -> subprocess.CompletedProcess:
  """Executes GNU Make against .workflow/state/Makefile in repo_dir."""
  mk_path = os.path.join(repo_dir, ".workflow", "state", "Makefile")
  return subprocess.run(
      ["make", "-s", "-f", mk_path, f"PYTHON={sys.executable}", *make_args],
      cwd=repo_dir,
      capture_output=True,
      text=True,
      check=False,
  )


def _assert_make_rc(
    test_case: unittest.TestCase,
    proc: subprocess.CompletedProcess,
    expected_rc: int = 0,
) -> subprocess.CompletedProcess:
  """Asserts a _run_make exit code with stderr and stdout diagnostics (GH-249)."""
  test_case.assertEqual(
      proc.returncode,
      expected_rc,
      f"make {proc.args!r} exited {proc.returncode} (expected {expected_rc})\n"
      f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}",
  )
  return proc


def _write_file(path: str, content: str) -> None:
  """Writes UTF-8 text to path, creating parent directories if needed."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as f:
    f.write(content)


def _write_archaeology_json(
    state_dir: str,
    hosting_mode: str = "GITHUB",
    ticket_id: str = "GH-219",
) -> None:
  """Writes a valid canonical 15_archaeology_receipt.json and rendered .md view."""
  from lib.state_reports import StateReportStore

  res = StateReportStore(state_dir).submit(
      "archaeology",
      {
          "ticket_id": ticket_id,
          "hosting_mode": hosting_mode,
          "subprojects": ["."],
          "belnap_facts": [
              {
                  "claim": "Repository uses Python unittest.",
                  "truth_state": "ESTABLISHED",
                  "evidence": "README.md:1",
              }
          ],
          "testing_strategy": {
              "failure_mechanism": "Workflow state transition defect.",
              "burden_balance": "Hermetic unittest runs in under 100ms.",
              "scenarios": ["Valid transition advances DAG cleanly."],
          },
          "consulted_references": [
              "skills/makeflow/references/02_archaeology_and_planning.md"
          ],
          "applicable_scars": [],
          "notes": "",
      },
  )
  if not res.ok:
    raise AssertionError(f"Failed to seed archaeology fixture: {res.errors}")


def _write_tdd_report_json(
    state_dir: str,
    ticket_id: str = "GH-219",
) -> None:
  """Writes a valid canonical 30_tdd_report.json and rendered .md view."""
  from lib.state_reports import StateReportStore

  res = StateReportStore(state_dir).submit(
      "tdd_report",
      {
          "ticket_id": ticket_id,
          "changed_files": ["feature.py"],
          "test_commands_run": [
              {"command": "python3 -m unittest", "exit_code": 0, "phase": "green"}
          ],
          "applied_scars": [],
          "summary": "Implemented fixture change with green tests.",
      },
  )
  if not res.ok:
    raise AssertionError(f"Failed to seed tdd_report fixture: {res.errors}")


def _write_critic_review_json(
    state_dir: str,
    verdict: str = "APPROVED",
    blocker_count: int = 0,
    round_num: int = 1,
) -> None:
  """Writes a valid promoted canonical 40_critic_review.json and rendered .md view."""
  from lib.report_renderers import render_critic_review_markdown

  blockers = [
      {
          "id": f"BLOCKER-{idx}",
          "pillar": "Verification",
          "location": "feature.py:1",
          "wound": f"Defect {idx}.",
          "trap": "Missed check.",
          "diagnostic_invariant": "Enforce invariant.",
      }
      for idx in range(1, blocker_count + 1)
  ]
  payload = {
      "round": round_num,
      "verdict": verdict,
      "pillars": {
          "intent": "Scoped diff matches ticket intent cleanly.",
          "verification": "Hermetic unit tests verify behavior cleanly.",
          "architecture": "Changes follow existing module boundaries.",
          "blast_radius": "Sibling callers remain unaffected.",
          "reviewer_defense": "Documentation and error paths stay clear.",
          "immune_defenses": "Defensive validation and clean teardown hold.",
      },
      "blockers": blockers,
      "non_blocking_observations": [],
  }
  _write_file(
      os.path.join(state_dir, "40_critic_review.json"),
      json.dumps(payload, indent=2) + "\n",
  )
  _write_file(
      os.path.join(state_dir, "40_critic_review.md"),
      render_critic_review_markdown(payload),
  )


def _write_bot_triage_json(
    state_dir: str,
    hosting_mode: str = "GITHUB",
    ready_to_land: bool = True,
) -> None:
  """Writes a valid canonical 70_bot_triage.json and rendered .md view."""
  from lib.state_reports import StateReportStore

  res = StateReportStore(state_dir).submit(
      "bot_triage",
      {
          "hosting_mode": hosting_mode,
          "pr_number": 219 if hosting_mode == "GITHUB" else None,
          "ci_status": "PASSING" if ready_to_land else "PENDING",
          "quiescence_satisfied": ready_to_land,
          "checks": [{"name": "local-tests", "status": "PASS", "details": "ok"}],
          "findings": [],
          "ready_to_land": ready_to_land,
      },
  )
  if not res.ok:
    raise AssertionError(f"Failed to seed bot_triage fixture: {res.errors}")


def _lock_approved_tree(repo_dir: str) -> str:
  """Stages tracked files and writes git write-tree to approved_tree.txt."""
  _git(repo_dir, "add", "-A")
  wt = _git(repo_dir, "write-tree").stdout.strip()
  _write_file(
      os.path.join(repo_dir, ".workflow", "state", "approved_tree.txt"),
      wt + "\n",
  )
  return wt


def _append_transcript_step(transcript_path: str, step: dict) -> None:
  """Appends one JSONL step to transcript_path."""
  os.makedirs(os.path.dirname(transcript_path), exist_ok=True)
  with open(transcript_path, "a", encoding="utf-8") as f:
    f.write(json.dumps(step) + "\n")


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


class TestFalsificationPrerequisitesMcpAndHooks(unittest.TestCase):
  """Falsification tests for Make prerequisites, MCP delegation, and PreToolUse."""

  def test_makefile_and_generic_advance_prerequisite_reflexes(self) -> None:
    """Verifies exit code 2 and Vector 4 Reflex probes on gate violations."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      _init_git_repo(tmp)
      WorkflowGatesScript().execute(["--repo-root", tmp, "init-makefile"])
      state_dir = os.path.join(tmp, ".workflow", "state")

      bad_jump = _assert_make_rc(
          self, _run_make(tmp, "advance", "FROM=T10", "TO=T50"), 2
      )
      self.assertIn("?", bad_jump.stderr)

      no_card = _assert_make_rc(
          self, _run_make(tmp, "archaeology-verified", "FROM=T10"), 2
      )
      self.assertIn("10_ticket.md", no_card.stderr)

      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_plan_approval("a" * 64, ())
      no_tree_named = _assert_make_rc(
          self, _run_make(tmp, "adversarial-review", "FROM=T30"), 2
      )
      self.assertIn("UNAPPROVED_TREE_DRIFT", no_tree_named.stderr)

      no_tree_generic = _assert_make_rc(
          self, _run_make(tmp, "advance", "FROM=T30", "TO=T40"), 2
      )
      self.assertIn("UNAPPROVED_TREE_DRIFT", no_tree_generic.stderr)

      _lock_approved_tree(tmp)
      _write_file(os.path.join(state_dir, "40_critic_review.md"), "Blockers\n")
      _assert_make_rc(
          self, _run_make(tmp, "approved-review", "FROM=T40", "BLOCKERS=2"), 2
      )
      _assert_make_rc(
          self, _run_make(tmp, "advance", "FROM=T40", "TO=T45"), 2
      )
      _assert_make_rc(
          self, _run_make(tmp, "triaged-blockers", "FROM=T40", "BLOCKERS=0"), 2
      )

      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
      _lock_approved_tree(tmp)
      no_msg = _assert_make_rc(
          self, _run_make(tmp, "commit", "FROM=T45", "APPROVED=1"), 2
      )
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", no_msg.stderr)

      no_msg_generic = _assert_make_rc(
          self,
          _run_make(tmp, "advance", "FROM=T45", "TO=T50", "APPROVED=1"),
          2,
      )
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", no_msg_generic.stderr)

      _write_archaeology_json(state_dir)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      _assert_make_rc(self, _run_make(tmp, "approved-plan", "FROM=T15"), 0)
      same_turn = _assert_make_rc(
          self,
          _run_make(tmp, "implementation-diff", "FROM=T20", "APPROVED=1"),
          2,
      )
      self.assertIn("SCAR-PROC-0102", same_turn.stderr)

  def test_push_upstream_conflict_and_allow_main_conflict_override(
      self,
  ) -> None:
    """Verifies push blocks on upstream main conflict unless ALLOW_MAIN_CONFLICT=1."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      bare = os.path.join(tmp, "origin.git")
      clone1 = os.path.join(tmp, "clone1")
      clone2 = os.path.join(tmp, "clone2")
      os.makedirs(bare)
      os.makedirs(clone1)
      _git(bare, "init", "--bare", "-q")
      _init_git_repo(clone1, branch="main")
      _git(clone1, "remote", "add", "origin", bare)
      _git(clone1, "push", "-q", "-u", "origin", "main")
      _git(clone1, "checkout", "-q", "-b", "feat/219-conflict")

      _git(tmp, "clone", "-q", "-b", "main", bare, clone2)
      _git(clone2, "config", "user.email", "c2@example.com")
      _git(clone2, "config", "user.name", "Clone Two")
      _git(clone2, "config", "commit.gpgsign", "false")
      _write_file(os.path.join(clone2, "README.md"), "# Upstream Conflict\n")
      _git(clone2, "add", "README.md")
      _git(clone2, "commit", "-q", "-m", "feat: upstream edit")
      _git(clone2, "push", "-q", "origin", "main")

      _write_file(os.path.join(clone1, "README.md"), "# Local Conflict\n")
      _git(clone1, "add", "README.md")
      WorkflowGatesScript().execute(["--repo-root", clone1, "init-makefile"])
      _lock_approved_tree(clone1)
      msg_file = os.path.join(
          clone1, ".workflow", "state", "50_commit_msg.txt"
      )
      _write_file(
          msg_file,
          "feat(sync): local edit\n\nTicket: LOCAL-1\n",
      )
      _git(clone1, "commit", "-q", "-F", msg_file)
      _git(clone1, "fetch", "-q", "origin", "main")

      blocked_push = _assert_make_rc(
          self,
          _run_make(clone1, "push", "FROM=T50", "APPROVED=1", "NO_FETCH=1"),
          2,
      )
      self.assertIn("UPSTREAM_MAIN_CONFLICT", blocked_push.stderr)

      _assert_make_rc(
          self,
          _run_make(
              clone1,
              "push",
              "FROM=T50",
              "APPROVED=1",
              "NO_FETCH=1",
              "ALLOW_MAIN_CONFLICT=1",
          ),
          0,
      )

  def test_mcp_workflow_advance_target_executes_real_make_when_present(
      self,
  ) -> None:
    """Verifies MCP workflow_advance_target runs GNU Make prerequisites on disk."""
    from lib.gates.state_machine import read_active_target
    from lib.gates.workflow_gates import WorkflowGatesScript
    import mcp.server as mcp_server

    with tempfile.TemporaryDirectory() as tmp:
      _init_git_repo(tmp, branch="feat/219-mcp-make")
      WorkflowGatesScript().execute(["--repo-root", tmp, "init-makefile"])
      from lib.approval_state import ApprovalStateStore

      state_dir = os.path.join(tmp, ".workflow", "state")
      ApprovalStateStore(state_dir).record_plan_approval("a" * 64, ())
      _write_tdd_report_json(state_dir)

      blocked_t40 = mcp_server.handle_tools_call(
          1,
          "workflow_advance_target",
          {
              "currentTarget": "T30",
              "nextTarget": "T40",
              "workspaceDir": tmp,
          },
      )
      self.assertTrue(blocked_t40["result"].get("isError"))
      self.assertIn(
          "UNAPPROVED_TREE_DRIFT", blocked_t40["result"]["content"][0]["text"]
      )

      _lock_approved_tree(tmp)
      blocked_t40_reg = mcp_server.handle_tools_call(
          2,
          "workflow_advance_target",
          {
              "currentTarget": "T30",
              "nextTarget": "T40",
              "workspaceDir": tmp,
          },
      )
      self.assertTrue(blocked_t40_reg["result"].get("isError"))
      self.assertIn(
          "MISSING_REGRESSION_RECEIPT",
          blocked_t40_reg["result"]["content"][0]["text"],
      )

      _assert_make_rc(
          self, _run_make(tmp, "verify-regression", "REGRESSION_CMD=true"), 0
      )

      ok_t40 = mcp_server.handle_tools_call(
          2,
          "workflow_advance_target",
          {
              "currentTarget": "T30",
              "nextTarget": "T40",
              "workspaceDir": tmp,
          },
      )
      self.assertFalse(ok_t40["result"].get("isError"), ok_t40)
      self.assertEqual(read_active_target(state_dir)["target"], "T40")
      self.assertTrue(
          os.path.isfile(os.path.join(state_dir, "99_next_action.md"))
      )

      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
      _lock_approved_tree(tmp)
      blocked_t50 = mcp_server.handle_tools_call(
          3,
          "workflow_advance_target",
          {
              "currentTarget": "T45",
              "nextTarget": "T50",
              "workspaceDir": tmp,
              "evidence": {"humanReviewApproved": True},
          },
      )
      self.assertTrue(blocked_t50["result"].get("isError"))
      self.assertIn(
          "INVALID_COMMIT_MESSAGE_CONTRACT",
          blocked_t50["result"]["content"][0]["text"],
      )

      _write_file(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "feat(mcp): delegate advance to Makefile\n\n"
          "- mcp/server.py: invoke GNU Make when Makefile exists.\n\n"
          "Ticket: LOCAL-9\n",
      )
      _lock_approved_tree(tmp)
      ok_t50 = mcp_server.handle_tools_call(
          4,
          "workflow_advance_target",
          {
              "currentTarget": "T45",
              "nextTarget": "T50",
              "workspaceDir": tmp,
              "evidence": {"humanReviewApproved": True},
          },
      )
      self.assertFalse(ok_t50["result"].get("isError"), ok_t50)
      self.assertEqual(read_active_target(state_dir)["target"], "T50")

  def test_pre_tool_guard_shell_pause_gates_and_governance_protection(
      self,
  ) -> None:
    """Verifies PreToolUse guards Make advance commands and governance files."""
    from lib.guards.turn_boundary import read_gate_entry, record_gate_entry
    guard = _load_script_module("pre_tool_guard_sm", PRE_TOOL_SCRIPT)

    self.assertIn("lib/gates/state_machine.py", guard.GOVERNANCE_FILE_RELPATHS)
    self.assertIn(
        ".workflow/state/active_target.json", guard.GOVERNANCE_FILE_RELPATHS
    )

    for bad_shell in (
        "echo '{}' > .workflow/state/active_target.json",
        "rm -f lib/gates/state_machine.py",
    ):
      safe, _ = guard.evaluate_self_modification_safety(bad_shell)
      self.assertFalse(safe, bad_shell)

    with tempfile.TemporaryDirectory() as ws:
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir)
      for gov_rel in (
          ".workflow/state/active_target.json",
          ".workflow/state/Makefile",
      ):
        wf_res = guard.evaluate_tool_call({
            "workspacePaths": [ws],
            "toolCall": {
                "name": "write_file",
                "args": {
                    "Path": os.path.join(ws, gov_rel),
                    "Content": "{}",
                },
            },
        })
        self.assertEqual(wf_res["decision"], "deny", gov_rel)

      transcript = os.path.join(ws, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Plan this"},
      )

      bundled = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile approved-plan && "
                      "make -f .workflow/state/Makefile implementation-diff APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(bundled["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", bundled["reason"])

      bundled_git = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1 && "
                      "git commit -F .workflow/state/50_commit_msg.txt"
                  )
              },
          },
      })
      self.assertEqual(bundled_git["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", bundled_git["reason"])

      enter_res = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile approved-plan FROM=T15"
                  )
              },
          },
      })
      self.assertEqual(enter_res["decision"], "allow")
      entry_before = read_gate_entry(state_dir)
      self.assertEqual(entry_before["gate"], "T20")
      self.assertEqual(entry_before["transcriptPath"], transcript)

      record_gate_entry(state_dir, "T15", "T20", transcript_path="")
      entry_after_child = read_gate_entry(state_dir)
      self.assertEqual(entry_after_child["transcriptPath"], transcript)
      self.assertEqual(
          entry_after_child["userInputCountAtEntry"],
          entry_before["userInputCountAtEntry"],
      )

      same_turn_exit = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(same_turn_exit["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", same_turn_exit["reason"])

      _append_transcript_step(
          transcript,
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Presenting plan",
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile approved-plan FROM=T15"
                      )
                  },
              }],
          },
      )
      _append_transcript_step(
          transcript,
          {"step_index": 3, "type": "USER_INPUT", "content": "Approved"},
      )
      next_turn_exit = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(next_turn_exit["decision"], "allow", next_turn_exit)

  def test_direct_file_governance_across_checkout_cache_and_consumer(
      self,
  ) -> None:
    """Verifies BLOCKER-1 write_file governance across clone, cache, and consumer."""
    guard = _load_script_module("pre_tool_guard_b1", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as tmp:
      # 1. Standard .git-directory makeflow clone: deny inactive, allow active
      clone_dir = os.path.join(tmp, "makeflow_clone")
      os.makedirs(clone_dir)
      _init_git_repo(clone_dir)
      _write_file(
          os.path.join(clone_dir, "plugin.json"),
          json.dumps({"name": "makeflow", "version": "1.0.0"}),
      )
      inactive_res = guard.evaluate_tool_call({
          "workspacePaths": [clone_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": "lib/gates/state_machine.py", "Content": "# x\n"},
          },
      })
      self.assertEqual(inactive_res["decision"], "deny")

      _write_file(
          os.path.join(clone_dir, ".workflow", "state", "10_ticket.md"),
          "# 10_ticket: GH-219\n",
      )
      # GH-331: 10_ticket.md alone without approved 20_plan.md stays denied
      ticket_only_res = guard.evaluate_tool_call({
          "workspacePaths": [clone_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": "lib/gates/state_machine.py", "Content": "# x\n"},
          },
      })
      self.assertEqual(ticket_only_res["decision"], "deny", ticket_only_res)

      from lib.approval_state import ApprovalStateStore, compute_file_sha256
      from lib.gates.plan_validation import extract_planned_edit_paths

      clone_plan_path = os.path.join(clone_dir, ".workflow", "state", "20_plan.md")
      clone_plan_text = "### Specific Edits to Existing Files\n\n- `lib/gates/state_machine.py`\n"
      _write_file(clone_plan_path, clone_plan_text)
      ApprovalStateStore(os.path.join(clone_dir, ".workflow", "state")).record_plan_approval(
          compute_file_sha256(clone_plan_path),
          extract_planned_edit_paths(clone_plan_text, plugin_root=clone_dir),
      )
      active_res = guard.evaluate_tool_call({
          "workspacePaths": [clone_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": "lib/gates/state_machine.py", "Content": "# x\n"},
          },
      })
      self.assertEqual(active_res["decision"], "allow", active_res)
      active_mk = guard.evaluate_tool_call({
          "workspacePaths": [clone_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": ".workflow/state/Makefile", "Content": "all:\n"},
          },
      })
      self.assertEqual(active_mk["decision"], "deny")

      # 2. Installed read-only plugin cache (no .git): always deny even if plan approved
      cache_dir = os.path.join(tmp, "plugin_cache")
      _write_file(
          os.path.join(cache_dir, "plugin.json"),
          json.dumps({"name": "makeflow", "version": "1.0.0"}),
      )
      _write_file(
          os.path.join(cache_dir, ".workflow", "state", "10_ticket.md"),
          "# 10_ticket: GH-219\n",
      )
      cache_plan_path = os.path.join(cache_dir, ".workflow", "state", "20_plan.md")
      cache_plan_text = "### Specific Edits to Existing Files\n\n- `lib/gates/state_machine.py`\n"
      _write_file(cache_plan_path, cache_plan_text)
      ApprovalStateStore(os.path.join(cache_dir, ".workflow", "state")).record_plan_approval(
          compute_file_sha256(cache_plan_path),
          extract_planned_edit_paths(cache_plan_text, plugin_root=cache_dir),
      )
      cache_res = guard.evaluate_tool_call({
          "workspacePaths": [cache_dir],
          "toolCall": {
              "name": "edit_file",
              "args": {
                  "Path": os.path.join(cache_dir, "lib", "gates", "state_machine.py")
              },
          },
      })
      self.assertEqual(cache_res["decision"], "deny")

      # 3. External consumer repo with .git/ directory: allow its own lib/config/__init__.py etc.
      consumer = os.path.join(tmp, "consumer_app")
      os.makedirs(consumer)
      _init_git_repo(consumer)
      for rel in ("lib/config/__init__.py", "lib/gates/state_machine.py", "hooks.json"):
        cons_res = guard.evaluate_tool_call({
            "workspacePaths": [consumer],
            "toolCall": {
                "name": "write_file",
                "args": {"Path": rel, "Content": "# app\n"},
            },
        })
        self.assertEqual(cons_res["decision"], "allow", (rel, cons_res))

  def test_transcript_spaces_and_shell_metacharacters_not_executed(
      self,
  ) -> None:
    """Verifies BLOCKER-2 passes transcript paths safely via environment."""
    from lib.gates.workflow_gates import WorkflowGatesScript, generate_state_makefile
    from mcp.server import handle_tools_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="feat/219-env")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      mk_text = generate_state_makefile(repo)
      self.assertNotIn("--transcript $(TRANSCRIPT)", mk_text)
      self.assertNotIn("--ticket $(TICKET)", mk_text)

      state_dir = os.path.join(repo, ".workflow", "state")
      _write_archaeology_json(state_dir)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)

      pwned = os.path.join(tmp, "pwned_marker")
      evil_dir = os.path.join(
          tmp, f"dir with spaces $(touch {pwned}); echo hi"
      )
      transcript = os.path.join(evil_dir, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
      )
      r_t20 = handle_tools_call(
          1,
          "workflow_advance_target",
          {
              "currentTarget": "T15",
              "nextTarget": "T20",
              "workspaceDir": repo,
              "transcriptPath": transcript,
              "evidence": {"skipMainFetch": True},
          },
      )
      self.assertFalse(r_t20["result"].get("isError"), r_t20)
      self.assertFalse(os.path.exists(pwned))

      _append_transcript_step(
          transcript,
          {"step_index": 2, "type": "USER_INPUT", "content": "Approved"},
      )
      r_t30 = handle_tools_call(
          2,
          "workflow_advance_target",
          {
              "currentTarget": "T20",
              "nextTarget": "T30",
              "workspaceDir": repo,
              "transcriptPath": transcript,
              "evidence": {"humanPlanApproved": True, "skipMainFetch": True},
          },
      )
      self.assertFalse(r_t30["result"].get("isError"), r_t30)
      self.assertFalse(os.path.exists(pwned))

  def test_strict_blockers_count_and_invalid_targets_never_raise(self) -> None:
    """Verifies BLOCKER-3 strict blockersCount and target validation without raising."""
    from lib.gates.state_machine import advance_workflow_target, run_makefile_advance
    from lib.gates.workflow_gates import WorkflowGatesScript
    from mcp.server import handle_tools_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="feat/219-strict")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      state_dir = os.path.join(repo, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "40_critic_review.md"), "1 blocker\n"
      )
      _write_file(os.path.join(repo, "app.py"), "X = 1\n")
      _lock_approved_tree(repo)

      for bad_val in (-1, False, True, None, "0", 1.5):
        for next_t in ("T45", "T42"):
          ok_adv, msg_adv = advance_workflow_target(
              "T40",
              next_t,
              evidence={"blockersCount": bad_val, "skipMainFetch": True},
              workspace_dir=repo,
              state_dir=state_dir,
          )
          self.assertFalse(ok_adv, (bad_val, next_t, msg_adv))
          self.assertIn("BLOCKED:", msg_adv)

          ok_mk, msg_mk = run_makefile_advance(
              "T40",
              next_t,
              evidence={"blockersCount": bad_val, "skipMainFetch": True},
              workspace_dir=repo,
              state_dir=state_dir,
          )
          self.assertFalse(ok_mk, (bad_val, next_t, msg_mk))
          self.assertIn("BLOCKED:", msg_mk)

      for bad_curr, bad_next in (("T99", "T10"), ("T10", "T99")):
        ok_bad, msg_bad = run_makefile_advance(
            bad_curr,
            bad_next,
            workspace_dir=repo,
            state_dir=state_dir,
        )
        self.assertFalse(ok_bad)
        self.assertIn("BLOCKED:", msg_bad)
        mcp_bad = handle_tools_call(
            3,
            "workflow_advance_target",
            {
                "currentTarget": bad_curr,
                "nextTarget": bad_next,
                "workspaceDir": repo,
            },
        )
        self.assertTrue(mcp_bad["result"].get("isError"))

      for cli_val in ("-1", "abc"):
        cli_proc = _assert_make_rc(
            self,
            _run_make(
                repo, "approved-review", "FROM=T40", f"BLOCKERS={cli_val}"
            ),
            2,
        )
        self.assertIn("[SCAR-ID:", cli_proc.stderr)

  def test_prefix_env_make_pause_gate_bundling_and_turn_boundary(self) -> None:
    """Verifies BLOCKER-4 prefix KEY=VALUE make detection and override precedence."""
    from lib.guards.turn_boundary import read_gate_entry
    guard = _load_script_module("pre_tool_guard_b4", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as ws:
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir)
      transcript = os.path.join(ws, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Plan"},
      )

      for bundled_cmd in (
          "TO=T20 make -f .workflow/state/Makefile advance && "
          "TO=T30 APPROVED=1 make -f .workflow/state/Makefile advance",
          "TO=T50 FROM=T45 APPROVED=1 make -f .workflow/state/Makefile advance"
          ' && git commit -m "x"',
      ):
        res = guard.evaluate_tool_call({
            "transcriptPath": transcript,
            "workspacePaths": [ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": bundled_cmd},
            },
        })
        self.assertEqual(res["decision"], "deny", bundled_cmd)
        self.assertIn("SCAR-PROC-0102", res["reason"])

      # Trailing Make argument overrides prefix env variable
      enter_cmd = "TO=T15 FROM=T15 make -f .workflow/state/Makefile advance TO=T20"
      enter_res = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {"name": "run_command", "args": {"CommandLine": enter_cmd}},
      })
      self.assertEqual(enter_res["decision"], "allow")
      self.assertEqual(read_gate_entry(state_dir)["gate"], "T20")
      self.assertEqual(read_gate_entry(state_dir)["transcriptPath"], transcript)

      same_turn = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "TO=T30 APPROVED=1 make -f .workflow/state/Makefile advance"
                  )
              },
          },
      })
      self.assertEqual(same_turn["decision"], "deny")

      _append_transcript_step(
          transcript,
          {"step_index": 2, "type": "USER_INPUT", "content": "Approved"},
      )
      next_turn = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "TO=T30 APPROVED=1 make -f .workflow/state/Makefile advance"
                  )
              },
          },
      })
      self.assertEqual(next_turn["decision"], "allow", next_turn)

  def test_brand_new_repo_intake_and_card_only_transitions_without_read_init_d(
      self,
  ) -> None:
    """Verifies Round 2 BLOCKER-1 card-only transitions without self-collision."""
    from lib.gates.state_machine import infer_current_target, read_active_target
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "fresh_repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="main")
      remote = os.path.join(tmp, "github.com", "hedges333", "fresh.git")
      os.makedirs(remote)
      _git(remote, "init", "--bare", "-q", "-b", "main")
      _git(repo, "remote", "add", "origin", remote)
      _git(repo, "push", "-q", "-u", "origin", "main")

      self.assertEqual(
          WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"]),
          0,
      )
      _git(repo, "checkout", "-q", "-b", "feat/219-first-intake")
      state_dir = os.path.join(repo, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: `GH-219`\n\n"
          "- **Ticket ID**: `GH-219`\n"
          "- **Title**: First intake without read-init-d\n",
      )
      self.assertEqual(infer_current_target(state_dir), "T10")
      _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
      self.assertEqual(read_active_target(state_dir)["target"], "T10")

      def strip_state_tracking() -> None:
        for fname in (
            "active_target.json",
            "99_next_action.md",
            "gate_entry.json",
        ):
          fpath = os.path.join(state_dir, fname)
          if os.path.exists(fpath):
            os.unlink(fpath)

      # T15 -> T20 with 20_plan.md already written on disk
      strip_state_tracking()
      _write_archaeology_json(state_dir)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      self.assertEqual(infer_current_target(state_dir), "T20")
      _assert_make_rc(self, _run_make(repo, "approved-plan", "NO_FETCH=1"), 0)
      self.assertEqual(read_active_target(state_dir)["target"], "T20")

      # T20 -> T30 with 20_plan.md on disk (records approvals.json automatically)
      strip_state_tracking()
      self.assertEqual(infer_current_target(state_dir), "T20")
      _assert_make_rc(
          self,
          _run_make(repo, "implementation-diff", "APPROVED=1", "NO_FETCH=1"),
          0,
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T30")

      # T30 -> T40 even when prior round 40_critic_review.md exists
      strip_state_tracking()
      _write_file(
          os.path.join(state_dir, "40_critic_review.md"), "Round 1\n"
      )
      _write_tdd_report_json(state_dir)
      _write_file(os.path.join(repo, "mod.py"), "VAL = 1\n")
      _assert_make_rc(
          self,
          _run_make(repo, "verify-regression", "REGRESSION_CMD=true"),
          0,
      )
      _lock_approved_tree(repo)
      _assert_make_rc(
          self, _run_make(repo, "adversarial-review", "NO_FETCH=1"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T40")

      # T45 -> T50 with promoted 40_critic_review.json (APPROVED) and 50_commit_msg.txt on disk
      strip_state_tracking()
      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
      _write_file(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "feat(state): support card-only inference\n\n"
          "- mod.py: add module constant.\n\n"
          "Closes #219\n",
      )
      self.assertEqual(infer_current_target(state_dir, next_target="T50"), "T45")
      _assert_make_rc(
          self, _run_make(repo, "commit", "APPROVED=1", "NO_FETCH=1"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T50")

  def test_denied_pre_tool_guard_never_mutates_gate_entry_on_disk(
      self,
  ) -> None:
    """Verifies Round 2 BLOCKER-2 Part A zero disk mutation on denied commands."""
    from lib.guards.turn_boundary import record_gate_entry
    guard = _load_script_module("pre_tool_guard_r2a", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as ws:
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir)
      transcript = os.path.join(ws, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
      )

      # 1. Denied command when gate_entry.json does not exist must not create it
      res_reset = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile approved-plan FROM=T15"
                      " && git reset --hard"
                  )
              },
          },
      })
      self.assertEqual(res_reset["decision"], "deny")
      gate_file = os.path.join(state_dir, "gate_entry.json")
      self.assertFalse(os.path.exists(gate_file))

      # 2. Denied bundled git commit after T45 approval must leave gate_entry.json intact
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      record_gate_entry(state_dir, "T40", "T45", transcript_path=transcript)
      _append_transcript_step(
          transcript,
          {"step_index": 2, "type": "USER_INPUT", "content": "Review approved"},
      )
      with open(gate_file, "rb") as f:
        before_bytes = f.read()

      for bad_cmd in (
          "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1 && "
          "git commit -F .workflow/state/50_commit_msg.txt",
          "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1 && "
          "git reset --hard",
      ):
        denied = guard.evaluate_tool_call({
            "transcriptPath": transcript,
            "workspacePaths": [ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": bad_cmd},
            },
        })
        self.assertEqual(denied["decision"], "deny", bad_cmd)
        with open(gate_file, "rb") as f:
          self.assertEqual(f.read(), before_bytes, bad_cmd)

  def test_consecutive_pause_gates_pre_tool_guard_then_real_make_without_active_target(
      self,
  ) -> None:
    """Verifies Round 2 BLOCKER-2 Part B T45 -> T50 -> T60 PreToolUse + make."""
    from lib.gates.state_machine import (
        RenderCardSpec,
        read_active_target,
        render_next_action_card,
    )
    from lib.guards.turn_boundary import record_gate_entry
    from lib.gates.workflow_gates import WorkflowGatesScript

    guard = _load_script_module("pre_tool_guard_r2b", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      remote = os.path.join(tmp, "github.com", "hedges333", "r2.git")
      os.makedirs(remote)
      _git(remote, "init", "--bare", "-q", "-b", "main")
      _init_git_repo(repo, branch="main")
      _git(repo, "remote", "add", "origin", remote)
      _git(repo, "push", "-q", "-u", "origin", "main")
      _git(repo, "checkout", "-q", "-b", "feat/219-r2-gates")

      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      state_dir = os.path.join(repo, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: `GH-219`\n\n- **Ticket ID**: `GH-219`\n",
      )
      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
      _write_file(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "feat(state): consecutive pause gate verification\n\n"
          "- app.py: add application constant.\n\n"
          "Closes #219\n",
      )
      _write_file(os.path.join(repo, "app.py"), "READY = True\n")
      _assert_make_rc(
          self,
          _run_make(repo, "verify-regression", "REGRESSION_CMD=true"),
          0,
      )
      _lock_approved_tree(repo)

      # Simulate upgraded in-flight workspace at T45 without active_target.json
      render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T45",
              previous_target="T40",
              workspace_dir=repo,
          )
      )
      self.assertIsNone(read_active_target(state_dir))

      transcript = os.path.join(tmp, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
      )
      _append_transcript_step(
          transcript,
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": (
                  "Target 45 review summary. Full report: `.workflow/state/40_critic_review.md`.\n\n"
                  "### 1. Intent\nScoped change matches ticket requirements.\n\n"
                  "### 2. Verification\nHermetic tests pass.\n\n"
                  "### 3. Architecture\nClean boundaries preserved.\n\n"
                  "### 4. Blast Radius\nNo sibling regressions.\n\n"
                  "### 5. Reviewer Defense\nDocumentation synced.\n\n"
                  "### 6. Immune Defenses & Crash Antibodies\nDefensive checks hold.\n"
              ),
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile approved-review"
                          " BLOCKERS=0"
                      )
                  },
              }],
          },
      )
      record_gate_entry(state_dir, "T40", "T45", transcript_path=transcript)

      # Human approves T45, model emits T45 -> T50 command without FROM=
      _append_transcript_step(
          transcript,
          {"step_index": 3, "type": "USER_INPUT", "content": "Review approved"},
      )
      cmd_t50 = "make -f .workflow/state/Makefile commit APPROVED=1"
      _append_transcript_step(
          transcript,
          {
              "step_index": 4,
              "type": "PLANNER_RESPONSE",
              "tool_calls": [
                  {"name": "run_command", "args": {"CommandLine": cmd_t50}}
              ],
          },
      )
      g_t50 = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [repo],
          "toolCall": {"name": "run_command", "args": {"CommandLine": cmd_t50}},
      })
      self.assertEqual(g_t50["decision"], "allow", g_t50)
      _assert_make_rc(
          self, _run_make(repo, "commit", "APPROVED=1", "NO_FETCH=1"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T50")

      # Human approves T50, commit runs, then T50 -> T60 runs without FROM=
      _append_transcript_step(
          transcript,
          {"step_index": 5, "type": "USER_INPUT", "content": "Commit approved"},
      )
      _git(repo, "commit", "-q", "-F", os.path.join(state_dir, "50_commit_msg.txt"))
      cmd_t60 = "make -f .workflow/state/Makefile push APPROVED=1 NO_FETCH=1"
      _append_transcript_step(
          transcript,
          {
              "step_index": 6,
              "type": "PLANNER_RESPONSE",
              "tool_calls": [
                  {"name": "run_command", "args": {"CommandLine": cmd_t60}}
              ],
          },
      )
      g_t60 = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [repo],
          "toolCall": {"name": "run_command", "args": {"CommandLine": cmd_t60}},
      })
      self.assertEqual(g_t60["decision"], "allow", g_t60)
      _assert_make_rc(
          self, _run_make(repo, "push", "APPROVED=1", "NO_FETCH=1"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T60")

  def test_read_init_d_restores_active_session_and_rejects_explicit_from_reset(
      self,
  ) -> None:
    """Verifies Round 3 BLOCKER-1 non-destructive read-init-d on active state."""
    from lib.gates.state_machine import read_active_target
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="feat/219-restore")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      state_dir = os.path.join(repo, ".workflow", "state")
      self._prepare_ticket_cards_standalone(state_dir)

      _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
      _write_archaeology_json(state_dir)
      _assert_make_rc(
          self, _run_make(repo, "archaeology-verified", "NO_FETCH=1"), 0
      )
      os.unlink(os.path.join(state_dir, "active_target.json"))

      _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
      self.assertEqual(read_active_target(state_dir)["target"], "T15")
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn("Active Target: Target 15", f.read())

      transcript = os.path.join(tmp, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Plan"},
      )
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      _assert_make_rc(
          self,
          _run_make(
              repo, "approved-plan", "NO_FETCH=1", f"TRANSCRIPT={transcript}"
          ),
          0,
      )
      gate_path = os.path.join(state_dir, "gate_entry.json")
      with open(gate_path, "rb") as f:
        gate_bytes = f.read()
      os.unlink(os.path.join(state_dir, "active_target.json"))

      _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
      self.assertEqual(read_active_target(state_dir)["target"], "T20")
      with open(gate_path, "rb") as f:
        self.assertEqual(f.read(), gate_bytes)

      _assert_make_rc(
          self,
          _run_make(
              repo,
              "implementation-diff",
              "APPROVED=1",
              "NO_FETCH=1",
              f"TRANSCRIPT={transcript}",
          ),
          2,
      )

      _assert_make_rc(
          self, _run_make(repo, "read-init-d", "FROM=T20", "NO_FETCH=1"), 2
      )

  @staticmethod
  def _prepare_ticket_cards_standalone(state_dir: str) -> None:
    """Writes a minimal 10_ticket.md card into state_dir."""
    _write_file(
        os.path.join(state_dir, "10_ticket.md"),
        "# 10_ticket: `GH-219`\n\n"
        "- **Ticket ID**: `GH-219`\n"
        "- **Title**: Active restore verification\n",
    )

  def test_pre_tool_guard_invalid_edges_cli_variants_and_unwitnessed_entry(
      self,
  ) -> None:
    """Verifies Round 3 BLOCKER-2 gate_entry protection and CLI extraction."""
    from lib.guards.turn_boundary import read_gate_entry, record_gate_entry
    guard = _load_script_module("pre_tool_guard_r3b2", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as tmp:
      # 1. Invalid edges and unapproved exits must not mutate gate_entry.json
      ws1 = os.path.join(tmp, "ws1")
      st1 = os.path.join(ws1, ".workflow", "state")
      os.makedirs(st1)
      tr1 = os.path.join(ws1, "transcript.jsonl")
      _append_transcript_step(
          tr1, {"step_index": 1, "type": "USER_INPUT", "content": "Go"}
      )
      record_gate_entry(st1, "T15", "T20", transcript_path=tr1)
      gate_file1 = os.path.join(st1, "gate_entry.json")
      with open(gate_file1, "rb") as f:
        t20_bytes = f.read()

      for noop_cmd in (
          "make -f .workflow/state/Makefile ticket-assigned",
          "make -f .workflow/state/Makefile approved-review",
          "make -f .workflow/state/Makefile read-init-d",
      ):
        guard.evaluate_tool_call({
            "transcriptPath": tr1,
            "workspacePaths": [ws1],
            "toolCall": {"name": "run_command", "args": {"CommandLine": noop_cmd}},
        })
        with open(gate_file1, "rb") as f:
          self.assertEqual(f.read(), t20_bytes, noop_cmd)

      record_gate_entry(st1, "T40", "T45", transcript_path=tr1)
      _append_transcript_step(
          tr1, {"step_index": 2, "type": "USER_INPUT", "content": "Approved"}
      )
      with open(gate_file1, "rb") as f:
        t45_bytes = f.read()
      guard.evaluate_tool_call({
          "transcriptPath": tr1,
          "workspacePaths": [ws1],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "make -f .workflow/state/Makefile commit"},
          },
      })
      with open(gate_file1, "rb") as f:
        self.assertEqual(f.read(), t45_bytes)

      # 2. --flag=value, -m scripts.workflow_gates --make-env, and .workflow/./state/Makefile
      for idx, enter_t60_cmd in enumerate((
          f"{sys.executable} scripts/workflow_gates.py --repo-root=. advance"
          " --from=T50 --to=T60 --approved=1",
          f"TO=T60 FROM=T50 APPROVED=1 {sys.executable} -m"
          " scripts.workflow_gates advance --make-env",
          "make -f .workflow/./state/Makefile push FROM=T50 APPROVED=1",
      )):
        ws_v = os.path.join(tmp, f"ws_var_{idx}")
        st_v = os.path.join(ws_v, ".workflow", "state")
        os.makedirs(st_v)
        tr_v = os.path.join(ws_v, "transcript.jsonl")
        _append_transcript_step(
            tr_v, {"step_index": 1, "type": "USER_INPUT", "content": "Commit ok"}
        )
        res_enter = guard.evaluate_tool_call({
            "transcriptPath": tr_v,
            "workspacePaths": [ws_v],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": enter_t60_cmd},
            },
        })
        self.assertEqual(res_enter["decision"], "allow", enter_t60_cmd)
        entry_v = read_gate_entry(st_v)
        self.assertIsNotNone(entry_v, enter_t60_cmd)
        self.assertEqual(entry_v["gate"], "T60")
        self.assertEqual(entry_v["transcriptPath"], tr_v)
        self.assertGreaterEqual(entry_v["entryStepIndex"], 0)

        for blocked_next in (
            "make -f .workflow/state/Makefile bot-quiescence APPROVED=1",
            "git push -u origin feat/219",
        ):
          res_blk = guard.evaluate_tool_call({
              "transcriptPath": tr_v,
              "workspacePaths": [ws_v],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": blocked_next},
              },
          })
          self.assertEqual(
              res_blk["decision"], "deny", (enter_t60_cmd, blocked_next)
          )

      # 3. Unwitnessed gate_entry.json (entryStepIndex == -1) must block same-turn exit
      ws_unw = os.path.join(tmp, "ws_unw")
      st_unw = os.path.join(ws_unw, ".workflow", "state")
      os.makedirs(st_unw)
      tr_unw = os.path.join(ws_unw, "transcript.jsonl")
      _append_transcript_step(
          tr_unw, {"step_index": 5, "type": "USER_INPUT", "content": "Earlier"}
      )
      record_gate_entry(st_unw, "T15", "T20", transcript_path="")
      unw_exit = guard.evaluate_tool_call({
          "transcriptPath": tr_unw,
          "workspacePaths": [ws_unw],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff"
                      " APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(unw_exit["decision"], "deny", unw_exit)

  def test_ambient_cmd_and_scars_env_do_not_leak_into_verify_green(
      self,
  ) -> None:
    """Verifies Round 3 BLOCKER-3 Chesterton's Fence against CMD/SCARS leakage."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "tdd_repo")
      os.makedirs(repo)
      _init_git_repo(repo)
      _write_file(
          os.path.join(repo, "tests", "test_add.py"),
          "import unittest\nimport calc\n\n"
          "class T(unittest.TestCase):\n"
          "  def test_a(self):\n"
          "    self.assertEqual(calc.add(2, 3), 5)\n\n"
          "if __name__ == '__main__':\n  unittest.main()\n",
      )
      _git(repo, "add", "tests/test_add.py")
      _git(repo, "commit", "-q", "-m", "test: add failing calc test")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])

      test_cmd = f"{sys.executable} -m unittest tests/test_add.py"
      _assert_make_rc(
          self,
          _run_make(
              repo, "witness-red", "TEST_DIR=tests", f"TEST_CMD={test_cmd}"
          ),
          0,
      )

      _write_file(
          os.path.join(repo, "calc.py"), "def add(a, b):\n  return a + b\n"
      )
      polluted_env = dict(os.environ)
      polluted_env["CMD"] = "/bin/false"
      polluted_env["SCARS"] = "SCAR-BOGUS-99"
      r_green = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              ".workflow/state/Makefile",
              "verify-green",
              f"PYTHON={sys.executable}",
          ],
          cwd=repo,
          env=polluted_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(r_green.returncode, 0, r_green.stderr)

  def _assert_seven_consumers(
      self,
      repo: str,
      state_dir: str,
      lock_dir: str,
      expected: dict,
  ) -> None:
    """Asserts all 7 state consumers match expected lifecycle contract."""
    from lib.config import is_ticket_active
    from lib.guards.target90_guard import is_target_90_state_dir
    from lib.terminal_title import detect_issue_tag, detect_ticket_id
    from lib.workspace_mutex import WorkspaceMutex
    from mcp.server import handle_tools_call

    guard = _load_script_module("pre_tool_guard_matrix", PRE_TOOL_SCRIPT)
    self.assertEqual(is_ticket_active(state_dir), expected["active"])
    self.assertEqual(
        WorkspaceMutex(repo, lock_dir=lock_dir).is_session_active(
            {"pid": None, "ticket_id": "GH-219", "workspace_path": repo}
        ),
        expected["session_active"],
    )
    self.assertEqual(is_target_90_state_dir(state_dir), expected["t90"])
    self.assertEqual(detect_ticket_id(repo_root=repo), expected["ticket_id"])
    self.assertEqual(
        bool(detect_issue_tag(repo_root=repo)), expected["has_tag"]
    )

    ss_proc = subprocess.run(
        [sys.executable, SESSION_START_SCRIPT],
        input=json.dumps({"workspacePaths": [repo]}),
        text=True,
        capture_output=True,
        check=False,
    )
    self.assertIn(expected["session_substr"], ss_proc.stdout)

    mcp_state = handle_tools_call(
        99, "workflow_get_state", {"workspaceDir": repo}
    )
    mcp_payload = json.loads(mcp_state["result"]["content"][0]["text"])
    self.assertEqual(mcp_payload["status"], expected["mcp_status"])
    self.assertIs(mcp_payload["readyForIntake"], expected["mcp_ready"])
    self.assertEqual(
        len(mcp_payload["stateFiles"]), expected["mcp_cards_count"]
    )
    if "mcp_plan_approved" in expected:
      self.assertIs(
          mcp_payload["approvals"]["planApproved"],
          expected["mcp_plan_approved"],
      )

    gov_res = guard.evaluate_tool_call({
        "workspacePaths": [repo],
        "toolCall": {
            "name": "write_file",
            "args": {"Path": "lib/gates/state_machine.py", "Content": "# edit\n"},
        },
    })
    self.assertEqual(gov_res["decision"], expected["gov_decision"], gov_res)

  def test_two_ticket_lifecycle_matrix_across_all_readers_and_gates(
      self,
  ) -> None:
    """Verifies Round 4 2-ticket x 4-state x 7-consumer lifecycle matrix."""
    from lib.config import is_ticket_active
    from lib.gates.workflow_gates import WorkflowGatesScript
    from mcp.server import handle_tools_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "makeflow_repo")
      os.makedirs(repo)
      remote = os.path.join(tmp, "github.com", "hedges333", "matrix.git")
      os.makedirs(remote)
      _git(remote, "init", "--bare", "-q", "-b", "main")
      _init_git_repo(repo, branch="main")
      _write_file(
          os.path.join(repo, "plugin.json"),
          json.dumps({"name": "makeflow", "version": "1.0.0"}),
      )
      _git(repo, "add", "plugin.json")
      _git(repo, "commit", "-q", "-m", "chore: add makeflow plugin manifest")
      _git(repo, "remote", "add", "origin", remote)
      _git(repo, "push", "-q", "-u", "origin", "main")

      lock_dir = os.path.join(tmp, "locks")
      bin_dir = os.path.join(tmp, "bin")
      os.makedirs(bin_dir)
      fake_gh = os.path.join(bin_dir, "gh")
      _write_file(
          fake_gh,
          "#!/bin/sh\n"
          'if echo "$*" | grep -q "219"; then\n'
          '  echo \'{"assignees":[{"login":"alice"}],"labels":[{"name":"in-progress"}]}\'\n'
          "  exit 0\n"
          "fi\n"
          "exit 0\n",
      )
      os.chmod(fake_gh, 0o755)

      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      state_dir = os.path.join(repo, ".workflow", "state")

      # State 1: UNINITIALIZED (0-card clean workspace)
      _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
      self.assertEqual(
          [f for f in os.listdir(state_dir) if f.endswith(".md")], []
      )
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": False,
              "session_active": False,
              "t90": False,
              "ticket_id": "",
              "has_tag": False,
              "session_substr": "Workspace is clean and ready for Target 10 intake.",
              "mcp_status": "CLEAN",
              "mcp_ready": True,
              "mcp_cards_count": 0,
              "gov_decision": "deny",
          },
      )
      _assert_make_rc(self, _run_make(repo, "read-init-d", "FROM=T20"), 2)
      for src_t in ("T00", "T20"):
        bad_mcp = handle_tools_call(
            101,
            "workflow_advance_target",
            {
                "currentTarget": src_t,
                "nextTarget": "T00",
                "workspaceDir": repo,
                "evidence": {"allowInit": True, "explicitFrom": False},
            },
        )
        self.assertTrue(bad_mcp["result"].get("isError"), (src_t, bad_mcp))

      # Defensive check: unassigned Target 00 99_next_action.md is inactive
      unassigned_na = os.path.join(state_dir, "99_next_action.md")
      _write_file(
          unassigned_na,
          "# 99_next_action\n\n- Ticket: Unassigned (Ready for Intake)\n"
          "- Active Target: Target 00 (`read-init-d`)\n",
      )
      self.assertFalse(is_ticket_active(state_dir))
      os.unlink(unassigned_na)

      # State 2: ACTIVE_T10_T80 (Ticket #1 GH-219)
      _assert_make_rc(self, _run_make(repo, "check-intake"), 0)
      _git(repo, "checkout", "-q", "-b", "feat/219-first")
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps(
              {
                  "ticket_id": "GH-219",
                  "title": "[FEAT] Lifecycle matrix verification",
                  "url": "https://github.com/hedges333/makeflow-skill/issues/219",
              },
              indent=2,
          )
          + "\n",
      )
      _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": True,
              "session_active": True,
              "t90": False,
              "ticket_id": "GH-219",
              "has_tag": True,
              "session_substr": "2 state card(s)",
              "mcp_status": "ACTIVE",
              "mcp_ready": False,
              "mcp_cards_count": 2,
              "mcp_plan_approved": False,
              # GH-331: active ticket without approved 20_plan.md stays denied
              "gov_decision": "deny",
          },
      )

      # Approving a plan naming lib/gates/state_machine.py unlocks planned governance writes
      from lib.approval_state import ApprovalStateStore, compute_file_sha256
      from lib.gates.plan_validation import extract_planned_edit_paths

      matrix_plan = os.path.join(state_dir, "20_plan.md")
      matrix_plan_text = "### Specific Edits to Existing Files\n\n- `lib/gates/state_machine.py`\n"
      _write_file(matrix_plan, matrix_plan_text)
      ApprovalStateStore(state_dir).record_plan_approval(
          compute_file_sha256(matrix_plan),
          extract_planned_edit_paths(matrix_plan_text, plugin_root=repo),
      )
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": True,
              "session_active": True,
              "t90": False,
              "ticket_id": "GH-219",
              "has_tag": True,
              "session_substr": "3 state card(s)",
              "mcp_status": "ACTIVE",
              "mcp_ready": False,
              "mcp_cards_count": 3,
              "mcp_plan_approved": True,
              "gov_decision": "allow",
          },
      )

      transcript = os.path.join(tmp, "matrix_transcript.jsonl")
      _append_transcript_step(
          transcript, {"step_index": 1, "type": "USER_INPUT", "content": "Go"}
      )
      _write_bot_triage_json(state_dir, hosting_mode="GITHUB", ready_to_land=True)
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "ready-to-land",
              "FROM=T70",
              "NO_FETCH=1",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )
      _append_transcript_step(
          transcript,
          {"step_index": 2, "type": "USER_INPUT", "content": "Land"},
      )
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "land",
              "APPROVED=1",
              "NO_FETCH=1",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )

      # State 3: ACTIVE_T90 on main (merged, before finish)
      _git(repo, "checkout", "-q", "main")
      _git(repo, "branch", "-D", "-q", "feat/219-first")
      _assert_make_rc(
          self, _run_make(repo, "codified-scars-consolidated", "NO_FETCH=1"), 0
      )
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": True,
              "session_active": True,
              "t90": True,
              "ticket_id": "GH-219",
              "has_tag": True,
              "session_substr": "5 state card(s)",
              "mcp_status": "ACTIVE",
              "mcp_ready": False,
              "mcp_cards_count": 5,
              "mcp_plan_approved": True,
              "gov_decision": "allow",
          },
      )

      # State 4: COMPLETED -> read-init-d -> Ticket #2 check-intake -> Ticket #2 ACTIVE
      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir,
          disposition="dismissed",
          axis="axis2",
          reason="Test fixture closeout.",
      )
      _assert_make_rc(self, _run_make(repo, "finish", "NO_FETCH=1"), 0)
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": False,
              "session_active": False,
              "t90": False,
              "ticket_id": "",
              "has_tag": False,
              "session_substr": "Workspace is clean and ready for Target 10 intake.",
              "mcp_status": "COMPLETE",
              "mcp_ready": True,
              "mcp_cards_count": 1,
              "gov_decision": "deny",
          },
      )

      _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        fin_na = f.read()
      self.assertIn("# Target 90 Finished: COMPLETE", fin_na)
      self.assertNotIn("(In Progress)", fin_na)
      self.assertFalse(is_ticket_active(state_dir))
      _assert_make_rc(self, _run_make(repo, "read-init-d", "FROM=T20"), 2)

      # Next ticket check-intake on main with fake gh that would reject GH-219
      gh_env = dict(os.environ)
      gh_env["PATH"] = f"{bin_dir}:{gh_env.get('PATH', '')}"
      intake2 = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              ".workflow/state/Makefile",
              "check-intake",
              f"PYTHON={sys.executable}",
          ],
          cwd=repo,
          env=gh_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(intake2.returncode, 0, intake2.stderr)

      # Ticket #2 starts cleanly
      _git(repo, "checkout", "-q", "-b", "feat/local-2-second")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: `LOCAL-2`\n\n"
          "- **Ticket ID**: `LOCAL-2`\n"
          "- **Title**: Second ticket after finish\n",
      )
      _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
      self.assertTrue(is_ticket_active(state_dir))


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

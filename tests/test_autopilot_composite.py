"""Hermetic behavioral tests for composite Post-Commit Autopilot targets (GH-914)."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock
from typing import Any, Dict, List, Optional, Tuple


def _git_env() -> Dict[str, str]:
  """Returns an isolated Git environment that avoids host global config."""
  env = dict(os.environ)
  env["GIT_CONFIG_GLOBAL"] = "/dev/null"
  env["GIT_CONFIG_NOSYSTEM"] = "1"
  env["GIT_AUTHOR_NAME"] = "Test User"
  env["GIT_AUTHOR_EMAIL"] = "test@example.com"
  env["GIT_COMMITTER_NAME"] = "Test User"
  env["GIT_COMMITTER_EMAIL"] = "test@example.com"
  env["GIT_TERMINAL_PROMPT"] = "0"
  return env


def _run_git(cwd: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
  """Executes git inside ``cwd`` with isolated config."""
  return subprocess.run(
      ["git", *args],
      cwd=cwd,
      env=_git_env(),
      capture_output=True,
      text=True,
      check=check,
  )


def _write_text(path: str, content: str) -> None:
  """Writes UTF-8 text creating parent directories as needed."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    fh.write(content)


def _write_t50_autopilot_transcript(
    path: str, state_dir: str, *, authorize_autopilot: bool = True
) -> None:
  """Writes a minimal transcript JSONL covering T50 gate entry and human reply."""
  reply_text = (
      "Commit approved with autopilot to make finish."
      if authorize_autopilot
      else "Commit approved."
  )
  steps = [
      {
          "step_index": 0,
          "type": "PLANNER_RESPONSE",
          "content": "Target 50 commit proposal ready.",
          "tool_calls": [
              {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "make -f .workflow/state/Makefile commit APPROVED=1"
                  },
              }
          ],
      },
      {
          "step_index": 1,
          "type": "USER_INPUT",
          "content": reply_text,
      },
  ]
  _write_text(
      path,
      "\n".join(json.dumps(step) for step in steps) + "\n",
  )
  _write_text(
      os.path.join(state_dir, "gate_entry.json"),
      json.dumps({
          "gate": "T50",
          "previousTarget": "T45",
          "entryStepIndex": 0,
          "transcriptPath": path,
          "humanTurnVerified": False,
      }),
  )


def _init_git_repo(
    repo_dir: str,
    *,
    branch: str = "feat/914-composite-autopilot",
    with_bare_remote: bool = False,
    remote_dir: Optional[str] = None,
) -> Tuple[str, str]:
  """Initializes a hermetic Git repository with main and optional bare origin."""
  os.makedirs(repo_dir, exist_ok=True)
  _run_git(repo_dir, "init", "-b", "main")
  _run_git(repo_dir, "config", "commit.gpgsign", "false")
  _run_git(repo_dir, "config", "user.name", "Test User")
  _run_git(repo_dir, "config", "user.email", "test@example.com")
  _write_text(os.path.join(repo_dir, "README.md"), "# Demo\n")
  _write_text(os.path.join(repo_dir, ".git", "info", "exclude"), ".workflow/state/\n.workflow/archive/\n")
  _run_git(repo_dir, "add", "-A")
  _run_git(repo_dir, "commit", "-m", "chore: initial commit")
  origin_path = ""
  if with_bare_remote:
    origin_path = remote_dir or os.path.join(os.path.dirname(repo_dir), "origin.git")
    os.makedirs(origin_path, exist_ok=True)
    _run_git(origin_path, "init", "--bare", "-b", "main")
    _run_git(repo_dir, "remote", "add", "origin", origin_path)
    _run_git(repo_dir, "push", "--no-progress", "-u", "origin", "main")
  if branch and branch != "main":
    _run_git(repo_dir, "checkout", "-b", branch)
  return repo_dir, origin_path


def _seed_t50_state(
    repo_dir: str,
    *,
    ticket_id: str = "GH-914",
    branch: str = "feat/914-composite-autopilot",
    arm_autopilot: bool = False,
    authorize_autopilot: bool = True,
) -> Tuple[str, str]:
  """Seeds valid Target 50 state, approved_tree.txt, and 50_commit_msg.txt."""
  from lib.active_state import ActiveStateStore, ActiveTargetState
  from lib.approval_state import ApprovalStateStore
  from lib.ticket_state import TicketMetadata, TicketStateStore

  state_dir = os.path.join(repo_dir, ".workflow", "state")
  os.makedirs(state_dir, exist_ok=True)
  if ticket_id.startswith("GH-"):
    _write_text(
        os.path.join(repo_dir, ".workflow", "config.json"),
        json.dumps({"forge": {"provider": "github"}}),
    )

  _write_text(os.path.join(repo_dir, "feature.txt"), "composite autopilot\n")
  _run_git(repo_dir, "add", "-A")
  tree_sha = _run_git(repo_dir, "write-tree").stdout.strip()
  _write_text(os.path.join(state_dir, "approved_tree.txt"), tree_sha + "\n")

  if ticket_id.startswith("LOCAL-"):
    msg = (
        "feat(autopilot): add composite targets\n\n"
        "Add composite Post-Commit Autopilot targets.\n\n"
        f"Ticket: {ticket_id}\n"
        "Reviewed-by: adversarial-critic\n"
    )
  else:
    num = ticket_id.split("-", 1)[1]
    msg = (
        f"feat(autopilot): add composite targets (closes #{num})\n\n"
        "Add composite Post-Commit Autopilot targets.\n\n"
        f"Issue: #{num}\n"
        "Reviewed-by: adversarial-critic\n"
    )
  _write_text(os.path.join(state_dir, "50_commit_msg.txt"), msg)

  TicketStateStore(state_dir).save(
      TicketMetadata(ticket_id=ticket_id, branch=branch, source="github")
  )
  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target="T50",
          target_name="commit",
          previous_target="T45",
          status="ACTIVE",
          complete=False,
          ticket_id=ticket_id,
          branch=branch,
      )
  )
  tr_path = os.path.join(os.path.dirname(repo_dir), "transcript.jsonl")
  _write_t50_autopilot_transcript(
      tr_path, state_dir, authorize_autopilot=authorize_autopilot
  )
  store = ApprovalStateStore(state_dir)
  store.record_review_approval(review_round=1, locked_tree_sha=tree_sha)
  if arm_autopilot:
    store.arm_autopilot(
        ticket_id=ticket_id,
        human_turn_step_index=1,
        transcript_path=tr_path,
    )
  return state_dir, tr_path


class TestAutopilotRunbookAndWiring(unittest.TestCase):
  """Slice 1: arm-autopilot runbook, Makefile recipes, and disarmed rejection (GH-914)."""

  def test_arm_autopilot_prints_compact_runbook_with_required_commands(self) -> None:
    """arm-autopilot prints a 12-18 line runbook covering composite targets, ledger flags, and closure comments."""
    from lib.gates.autopilot_gates import (
        ArmAutopilotRequest,
        format_autopilot_runbook,
        run_arm_autopilot_gate,
    )
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo_dir, _ = _init_git_repo(os.path.join(tmp, "repo"))
      _, tr_path = _seed_t50_state(repo_dir, arm_autopilot=False)

      outcome = run_arm_autopilot_gate(
          ArmAutopilotRequest(repo_root=repo_dir, transcript_path=tr_path)
      )
      self.assertTrue(outcome.ok, outcome.failure)
      self.assertIn("runbook", outcome.json_payload)
      runbook_text = outcome.json_payload["runbook"]
      runbook_lines = [ln for ln in runbook_text.splitlines() if ln.strip()]
      self.assertGreaterEqual(len(runbook_lines), 12, runbook_text)
      self.assertLessEqual(len(runbook_lines), 18, runbook_text)

      for token in (
          "autopilot-commit-push",
          "autopilot-land",
          "autopilot-finalize",
          "history_ledger.py add",
          "--commit-sha",
          "--tests-added",
          "changelog.py add",
          "--file CHANGELOG.md",
          "scar_miner.py closeout --workspace . --autopilot --update-history",
          "gh issue comment",
          "local_tickets.py close",
      ):
        self.assertIn(token, outcome.text_output, f"Missing token {token!r} in arm-autopilot output")
        self.assertIn(token, runbook_text, f"Missing token {token!r} in json runbook")

      # Closure comment instruction must appear before autopilot-finalize.
      comment_pos = runbook_text.index("gh issue comment")
      finalize_pos = runbook_text.index("autopilot-finalize")
      self.assertLess(
          comment_pos,
          finalize_pos,
          "Issue closure comment must precede autopilot-finalize in runbook.",
      )

      # External plugin_root must prefix all Makeflow scripts (BLOCKER-3).
      ext_rb = format_autopilot_runbook(
          ticket_id="GH-914", plugin_root="/opt/makeflow"
      )
      for script_name in (
          "wait_ci.py",
          "history_ledger.py",
          "changelog.py",
          "scar_miner.py",
          "local_tickets.py",
      ):
        self.assertIn(
            f"/opt/makeflow/scripts/{script_name}",
            ext_rb,
            f"Missing plugin_root prefix for {script_name}",
        )
      self.assertNotIn("python3 scripts/", ext_rb)

      # Verify CLI --json output emits runbook cleanly.
      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_dir,
              "arm-autopilot",
              "--transcript",
              tr_path,
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      parsed = json.loads(out.getvalue())
      self.assertTrue(parsed["autopilotArmed"])
      self.assertEqual(parsed["runbook"], runbook_text)

  def test_generate_state_makefile_declares_composite_targets_without_new_exports(self) -> None:
    """State Makefile declares all three composite targets while keeping exported env vars unchanged."""
    from lib.config import MAKEFLOW_EXPORTED_ENV_VARS
    from lib.gates.state_makefile import generate_state_makefile

    with tempfile.TemporaryDirectory() as tmp:
      mk_text = generate_state_makefile(tmp)
      for target in (
          "autopilot-commit-push",
          "autopilot-land",
          "autopilot-finalize",
      ):
        self.assertIn(f"{target}:", mk_text)
        self.assertIn(target, mk_text.split(".PHONY:", 1)[1].splitlines()[0])

      exported = set()
      for line in mk_text.splitlines():
        if line.startswith("export "):
          exported.update(line[len("export "):].split())
      self.assertEqual(exported, set(MAKEFLOW_EXPORTED_ENV_VARS))

  def test_composite_targets_fail_closed_when_disarmed(self) -> None:
    """All three composite CLI targets reject execution immediately when autopilot is not armed."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo_dir, _ = _init_git_repo(os.path.join(tmp, "repo"))
      _, tr_path = _seed_t50_state(repo_dir, arm_autopilot=False)
      head_before = _run_git(repo_dir, "rev-parse", "HEAD").stdout.strip()

      for gate in (
          "autopilot-commit-push",
          "autopilot-land",
          "autopilot-finalize",
      ):
        out, err = io.StringIO(), io.StringIO()
        rc = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                repo_dir,
                gate,
                "--transcript",
                tr_path,
            ],
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 2, f"{gate} should fail closed with exit 2 when disarmed")
        self.assertIn("PROC-0102", err.getvalue(), err.getvalue())
        self.assertIn("AUTOPILOT_NOT_ARMED", err.getvalue(), err.getvalue())

      head_after = _run_git(repo_dir, "rev-parse", "HEAD").stdout.strip()
      self.assertEqual(head_before, head_after)


class TestAutopilotCommitPush(unittest.TestCase):
  """Slice 2: autopilot-commit-push armed execution, PURE_GIT skip, and failure disarming (GH-914)."""

  def test_autopilot_commit_push_remote_commits_advances_t60_and_pushes_no_progress(self) -> None:
    """Armed autopilot-commit-push commits, checks post-commit, enters T60, and pushes cleanly."""
    from lib.active_state import ActiveStateStore
    from lib.approval_state import ApprovalStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo_dir, origin_dir = _init_git_repo(
          os.path.join(tmp, "repo"),
          branch="feat/914-composite-autopilot",
          with_bare_remote=True,
      )
      state_dir, tr_path = _seed_t50_state(
          repo_dir,
          ticket_id="GH-914",
          branch="feat/914-composite-autopilot",
          arm_autopilot=True,
      )
      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_dir,
              "autopilot-commit-push",
              "--transcript",
              tr_path,
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertNotIn("\r", out.getvalue())
      self.assertNotIn("\r", err.getvalue())
      payload = json.loads(out.getvalue())
      head_sha = _run_git(repo_dir, "rev-parse", "HEAD").stdout.strip()
      self.assertTrue(payload["ok"])
      self.assertEqual(payload["commitSha"], head_sha)
      self.assertEqual(payload["branch"], "feat/914-composite-autopilot")
      self.assertEqual(payload["pushStatus"], "pushed")
      self.assertEqual(payload["activeTarget"], "T60")

      remote_sha = _run_git(
          origin_dir, "rev-parse", "refs/heads/feat/914-composite-autopilot"
      ).stdout.strip()
      self.assertEqual(remote_sha, head_sha)
      active = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(active)
      self.assertEqual(active.target, "T60")
      self.assertTrue(ApprovalStateStore(state_dir).load().has_armed_autopilot())

  def test_autopilot_commit_push_local_only_pure_git_skips_t60_to_t70(self) -> None:
    """Local-only PURE_GIT repo with zero remotes advances T50 -> T70 and skips push."""
    from lib.active_state import ActiveStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo_dir, _ = _init_git_repo(
          os.path.join(tmp, "repo"),
          branch="feat/local-7-composite",
          with_bare_remote=False,
      )
      state_dir, tr_path = _seed_t50_state(
          repo_dir,
          ticket_id="LOCAL-7",
          branch="feat/local-7-composite",
          arm_autopilot=True,
      )
      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_dir,
              "autopilot-commit-push",
              "--transcript",
              tr_path,
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      payload = json.loads(out.getvalue())
      self.assertTrue(payload["ok"])
      self.assertEqual(payload["pushStatus"], "skipped_no_remote")
      self.assertEqual(payload["activeTarget"], "T70")
      active = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(active)
      self.assertEqual(active.target, "T70")
      self.assertIn("T60", active.skipped_targets)

  def test_autopilot_commit_push_disarms_on_hook_error_and_push_rejection(self) -> None:
    """Pre-commit hook error and remote push rejection both disarm autopilot fail-closed."""
    from lib.approval_state import ApprovalStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      # Case A: failing pre-commit hook disarms autopilot.
      repo_a, _ = _init_git_repo(
          os.path.join(tmp, "repo_a"),
          branch="feat/914-hook-fail",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_a.git"),
      )
      state_a, tr_a = _seed_t50_state(
          repo_a, branch="feat/914-hook-fail", arm_autopilot=True
      )
      hook_a = os.path.join(repo_a, ".git", "hooks", "pre-commit")
      _write_text(hook_a, "#!/bin/sh\necho 'hook blocked' >&2\nexit 1\n")
      os.chmod(hook_a, 0o755)

      out_a, err_a = io.StringIO(), io.StringIO()
      rc_a = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_a,
              "autopilot-commit-push",
              "--transcript",
              tr_a,
          ],
          stdout=out_a,
          stderr=err_a,
      )
      self.assertEqual(rc_a, 2, err_a.getvalue())
      self.assertIn("git_commit", err_a.getvalue())
      self.assertFalse(ApprovalStateStore(state_a).load().has_armed_autopilot())

      # Case B: remote pre-receive rejects push -> disarms autopilot.
      repo_b, origin_b = _init_git_repo(
          os.path.join(tmp, "repo_b"),
          branch="feat/914-push-fail",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_b.git"),
      )
      state_b, tr_b = _seed_t50_state(
          repo_b, branch="feat/914-push-fail", arm_autopilot=True
      )
      pre_rec = os.path.join(origin_b, "hooks", "pre-receive")
      _write_text(pre_rec, "#!/bin/sh\necho 'remote rejected push' >&2\nexit 1\n")
      os.chmod(pre_rec, 0o755)

      out_b, err_b = io.StringIO(), io.StringIO()
      rc_b = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_b,
              "autopilot-commit-push",
              "--transcript",
              tr_b,
          ],
          stdout=out_b,
          stderr=err_b,
      )
      self.assertEqual(rc_b, 2, err_b.getvalue())
      self.assertIn("git_push", err_b.getvalue())
      self.assertIn("git push", err_b.getvalue())
      self.assertFalse(ApprovalStateStore(state_b).load().has_armed_autopilot())

  def test_scrub_progress_output_removes_carriage_return_progress_bars(self) -> None:
    """Progress scrubber strips carriage-return object-counting frames while preserving summary lines."""
    from lib.gates.autopilot_composite import scrub_progress_text

    raw = (
        "Enumerating objects: 12, done.\n"
        "Counting objects:  10% (1/12)\r"
        "Counting objects: 100% (12/12), done.\n"
        "Writing objects:  50% (6/12)\rWriting objects: 100% (12/12), done.\n"
        "To origin.git\n"
    )
    cleaned = scrub_progress_text(raw)
    self.assertNotIn("\r", cleaned)
    self.assertNotIn("10%", cleaned)
    self.assertIn("Counting objects: 100% (12/12), done.", cleaned)
    self.assertIn("To origin.git", cleaned)

  def test_autopilot_commit_push_preserves_armed_state_on_mechanical_conflict_only(self) -> None:
    """BLOCKER-4: mechanical CHANGELOG.md conflict keeps autopilot armed; complex conflict disarms."""
    from lib.approval_state import ApprovalStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      # Case A: mechanical conflict in CHANGELOG.md preserves armed autopilot.
      repo_m, origin_m = _init_git_repo(
          os.path.join(tmp, "repo_mech"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_mech.git"),
      )
      _write_text(os.path.join(repo_m, "CHANGELOG.md"), "# Changelog\n\n## [Unreleased]\n- base\n")
      _run_git(repo_m, "add", "CHANGELOG.md")
      _run_git(repo_m, "commit", "-m", "chore: seed changelog")
      _run_git(repo_m, "push", "--no-progress", "origin", "main")
      _run_git(repo_m, "checkout", "-b", "feat/914-mech")

      # Advance origin/main with a conflicting CHANGELOG.md edit via sibling clone.
      sib_m = os.path.join(tmp, "sib_mech")
      _run_git(tmp, "clone", origin_m, sib_m)
      _write_text(os.path.join(sib_m, "CHANGELOG.md"), "# Changelog\n\n## [Unreleased]\n- upstream change\n")
      _run_git(sib_m, "add", "CHANGELOG.md")
      _run_git(sib_m, "commit", "-m", "docs(changelog): upstream entry")
      _run_git(sib_m, "push", "--no-progress", "origin", "main")

      # Local feature branch edits CHANGELOG.md conflictingly.
      _write_text(os.path.join(repo_m, "CHANGELOG.md"), "# Changelog\n\n## [Unreleased]\n- local change\n")
      state_m, tr_m = _seed_t50_state(
          repo_m, branch="feat/914-mech", arm_autopilot=True
      )
      out_m, err_m = io.StringIO(), io.StringIO()
      rc_m = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_m,
              "autopilot-commit-push",
              "--transcript",
              tr_m,
          ],
          stdout=out_m,
          stderr=err_m,
      )
      self.assertEqual(rc_m, 2, err_m.getvalue())
      self.assertIn("UPSTREAM_MAIN_CONFLICT", err_m.getvalue())
      self.assertTrue(
          ApprovalStateStore(state_m).load().has_armed_autopilot(),
          "Mechanical CHANGELOG.md conflict must keep autopilot armed.",
      )

      # Case B: complex conflict in README.md disarms autopilot fail-closed.
      repo_c, origin_c = _init_git_repo(
          os.path.join(tmp, "repo_complex"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_complex.git"),
      )
      _run_git(repo_c, "checkout", "-b", "feat/914-complex")
      sib_c = os.path.join(tmp, "sib_complex")
      _run_git(tmp, "clone", origin_c, sib_c)
      _write_text(os.path.join(sib_c, "README.md"), "# Upstream Conflict\n")
      _run_git(sib_c, "add", "README.md")
      _run_git(sib_c, "commit", "-m", "docs: upstream readme")
      _run_git(sib_c, "push", "--no-progress", "origin", "main")

      _write_text(os.path.join(repo_c, "README.md"), "# Local Conflict\n")
      state_c, tr_c = _seed_t50_state(
          repo_c, branch="feat/914-complex", arm_autopilot=True
      )
      out_c, err_c = io.StringIO(), io.StringIO()
      rc_c = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_c,
              "autopilot-commit-push",
              "--transcript",
              tr_c,
          ],
          stdout=out_c,
          stderr=err_c,
      )
      self.assertEqual(rc_c, 2, err_c.getvalue())
      self.assertFalse(
          ApprovalStateStore(state_c).load().has_armed_autopilot(),
          "Complex README.md conflict must disarm autopilot fail-closed.",
      )


def _write_bot_triage_report(
    state_dir: str,
    *,
    hosting_mode: str = "GITHUB",
    pr_number: Optional[int] = 914,
    ci_status: str = "PASSING",
    quiescence_satisfied: bool = True,
    ready_to_land: bool = True,
    findings: Optional[List[Dict[str, Any]]] = None,
) -> None:
  """Writes canonical 70_bot_triage.json directly inside ``state_dir``."""
  payload = {
      "hosting_mode": hosting_mode,
      "pr_number": pr_number,
      "ci_status": ci_status,
      "quiescence_satisfied": quiescence_satisfied,
      "checks": [
          {"name": "unit-tests", "status": "PASS", "details": "All checks passed."}
      ],
      "findings": findings if findings is not None else [],
      "ready_to_land": ready_to_land,
      "session_status": "READY_TO_LAND" if ready_to_land else "REMEDIATION_REQUIRED",
      "summary": "CI passed cleanly." if ready_to_land else "Remediation needed.",
  }
  _write_text(
      os.path.join(state_dir, "70_bot_triage.json"),
      json.dumps(payload, indent=2) + "\n",
  )


def _write_fake_cli_shim(
    bin_dir: str,
    name: str,
    *,
    origin_dir: str = "",
    feature_branch: str = "",
    fail_merge: bool = False,
    emit_cr_progress: bool = True,
    issue_state: str = "CLOSED",
) -> str:
  """Creates an executable fake gh or glab shim in ``bin_dir``."""
  os.makedirs(bin_dir, exist_ok=True)
  shim_path = os.path.join(bin_dir, name)
  log_path = os.path.join(bin_dir, f"{name}.log")
  script = f"""#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
with open({log_path!r}, "a", encoding="utf-8") as fh:
  fh.write(json.dumps(args) + "\\n")
if len(args) >= 2 and args[0] in ("pr", "mr") and args[1] == "merge":
  if "--delete-branch" in args:
    sys.stderr.write("fatal: --delete-branch must not be passed to gh pr merge\\n")
    sys.exit(9)
  if {emit_cr_progress!r}:
    sys.stderr.write("Counting objects: 20%\\rCounting objects: 100%, done.\\n")
  if {fail_merge!r}:
    sys.stderr.write("merge failed: branch protection blocked\\n")
    sys.exit(1)
  origin = {origin_dir!r}
  feat = {feature_branch!r}
  if origin and feat:
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    feat_sha = subprocess.check_output(
        ["git", "rev-parse", f"refs/heads/{{feat}}"], cwd=origin, env=env, text=True
    ).strip()
    subprocess.check_call(
        ["git", "update-ref", "refs/heads/main", feat_sha], cwd=origin, env=env
    )
  print("Merged successfully.")
  sys.exit(0)
if len(args) >= 2 and args[0] == "issue" and args[1] == "view":
  print(json.dumps({{"state": {issue_state!r}, "closedAt": "2026-12-30T19:00:00Z"}}))
  sys.exit(0)
sys.exit(0)
"""
  _write_text(shim_path, script)
  os.chmod(shim_path, 0o755)
  return log_path


def _seed_t70_workspace(
    repo_dir: str,
    *,
    ticket_id: str = "GH-914",
    branch: str = "feat/914-composite-autopilot",
    hosting_mode: str = "GITHUB",
    pr_number: Optional[int] = 914,
    with_remote_push: bool = True,
    arm_autopilot: bool = True,
    ready_to_land: bool = True,
    findings: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, str]:
  """Seeds a committed T70 workspace ready for autopilot-land."""
  from lib.active_state import ActiveStateStore, ActiveTargetState

  state_dir, tr_path = _seed_t50_state(
      repo_dir,
      ticket_id=ticket_id,
      branch=branch,
      arm_autopilot=arm_autopilot,
  )
  if hosting_mode == "GITLAB":
    _write_text(
        os.path.join(repo_dir, ".workflow", "config.json"),
        json.dumps({"forge": {"provider": "gitlab"}}),
    )
  elif hosting_mode == "PURE_GIT":
    _write_text(
        os.path.join(repo_dir, ".workflow", "config.json"),
        json.dumps({"forge": {"provider": "pure_git"}}),
    )
  _run_git(
      repo_dir,
      "commit",
      "-F",
      os.path.join(state_dir, "50_commit_msg.txt"),
  )
  if with_remote_push:
    _run_git(repo_dir, "push", "--no-progress", "-u", "origin", branch)
  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target="T70",
          target_name="bot-quiescence",
          previous_target="T60" if with_remote_push else "T50",
          status="ACTIVE",
          complete=False,
          ticket_id=ticket_id,
          branch=branch,
      )
  )
  _write_bot_triage_report(
      state_dir,
      hosting_mode=hosting_mode,
      pr_number=pr_number,
      ready_to_land=ready_to_land,
      findings=findings,
  )
  return state_dir, tr_path


class TestAutopilotLand(unittest.TestCase):
  """Slice 3: autopilot-land across hosting modes, multi-worktree detached HEAD, and disarming (GH-914)."""

  def test_autopilot_land_github_single_worktree_merges_syncs_main_and_enters_t90(self) -> None:
    """GitHub mode merges without --delete-branch, syncs main, deletes branch, and enters T90."""
    from lib.active_state import ActiveStateStore

    with tempfile.TemporaryDirectory() as tmp:
      repo_dir, origin_dir = _init_git_repo(
          os.path.join(tmp, "repo"),
          branch="feat/914-single-wt",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin.git"),
      )
      state_dir, tr_path = _seed_t70_workspace(
          repo_dir,
          ticket_id="GH-914",
          branch="feat/914-single-wt",
          hosting_mode="GITHUB",
          pr_number=914,
      )
      expected_sha = _run_git(repo_dir, "rev-parse", "HEAD").stdout.strip()
      fake_bin = os.path.join(tmp, "bin")
      log_path = _write_fake_cli_shim(
          fake_bin,
          "gh",
          origin_dir=origin_dir,
          feature_branch="feat/914-single-wt",
      )
      env = _git_env()
      env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
      proc = subprocess.run(
          [
              "python3",
              "scripts/workflow_gates.py",
              "--repo-root",
              repo_dir,
              "autopilot-land",
              "--pr",
              "914",
              "--no-fetch",
              "--transcript",
              tr_path,
              "--json",
          ],
          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertNotIn("\r", proc.stdout)
      self.assertNotIn("\r", proc.stderr)
      payload = json.loads(proc.stdout)
      self.assertTrue(payload["ok"])
      self.assertEqual(payload["headSha"], expected_sha)
      self.assertEqual(payload["defaultBranch"], "main")
      self.assertFalse(payload["detachedHead"])
      self.assertTrue(payload["deletedLocalBranch"])
      self.assertTrue(payload["deletedRemoteBranch"])
      self.assertEqual(payload["issueState"], "CLOSED")
      self.assertTrue(payload["issueClosed"])
      self.assertEqual(payload["activeTarget"], "T90")
      self.assertEqual(
          _run_git(repo_dir, "branch", "--show-current").stdout.strip(), "main"
      )
      self.assertEqual(
          _run_git(repo_dir, "rev-parse", "HEAD").stdout.strip(), expected_sha
      )
      self.assertEqual(
          _run_git(repo_dir, "branch", "--list", "feat/914-single-wt").stdout.strip(),
          "",
      )
      self.assertEqual(
          _run_git(
              origin_dir, "branch", "--list", "feat/914-single-wt"
          ).stdout.strip(),
          "",
      )
      active = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(active)
      self.assertEqual(active.target, "T90")
      with open(log_path, "r", encoding="utf-8") as fh:
        logged_calls = [json.loads(ln) for ln in fh if ln.strip()]
      self.assertTrue(
          any(call[:4] == ["pr", "merge", "914", "--squash"] for call in logged_calls),
          logged_calls,
      )

  def test_autopilot_land_github_multi_worktree_checks_out_detached_origin_main(self) -> None:
    """Linked worktree checks out detached origin/main when sibling worktree holds main."""
    from lib.active_state import ActiveStateStore

    with tempfile.TemporaryDirectory() as tmp:
      primary_dir, origin_dir = _init_git_repo(
          os.path.join(tmp, "primary"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin.git"),
      )
      wt_dir = os.path.join(tmp, "wt_feature")
      _run_git(primary_dir, "worktree", "add", "-b", "feat/914-wt", wt_dir, "main")
      state_dir, tr_path = _seed_t70_workspace(
          wt_dir,
          ticket_id="GH-914",
          branch="feat/914-wt",
          hosting_mode="GITHUB",
          pr_number=914,
      )
      expected_sha = _run_git(wt_dir, "rev-parse", "HEAD").stdout.strip()
      fake_bin = os.path.join(tmp, "bin")
      _write_fake_cli_shim(
          fake_bin,
          "gh",
          origin_dir=origin_dir,
          feature_branch="feat/914-wt",
      )
      env = _git_env()
      env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
      proc = subprocess.run(
          [
              "python3",
              "scripts/workflow_gates.py",
              "--repo-root",
              wt_dir,
              "autopilot-land",
              "--pr",
              "914",
              "--no-fetch",
              "--transcript",
              tr_path,
              "--json",
          ],
          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      payload = json.loads(proc.stdout)
      self.assertTrue(payload["ok"])
      self.assertTrue(payload["detachedHead"])
      self.assertEqual(payload["headSha"], expected_sha)
      self.assertTrue(payload["deletedLocalBranch"])
      self.assertTrue(payload["deletedRemoteBranch"])
      self.assertEqual(payload["activeTarget"], "T90")
      self.assertEqual(_run_git(wt_dir, "branch", "--show-current").stdout.strip(), "")
      self.assertEqual(_run_git(wt_dir, "rev-parse", "HEAD").stdout.strip(), expected_sha)
      self.assertEqual(
          _run_git(wt_dir, "branch", "--list", "feat/914-wt").stdout.strip(), ""
      )
      active = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(active)
      self.assertEqual(active.target, "T90")

  def test_autopilot_land_gitlab_and_pure_git_hosting_modes(self) -> None:
    """autopilot-land handles GitLab MR merge and local Pure Git squash-merge cleanly."""
    from lib.active_state import ActiveStateStore

    with tempfile.TemporaryDirectory() as tmp:
      # Sub-case A: GitLab MR merge
      gl_repo, gl_origin = _init_git_repo(
          os.path.join(tmp, "gl_repo"),
          branch="feat/gl-42-land",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "gl_origin.git"),
      )
      gl_state, gl_tr = _seed_t70_workspace(
          gl_repo,
          ticket_id="GL-42",
          branch="feat/gl-42-land",
          hosting_mode="GITLAB",
          pr_number=42,
      )
      fake_bin = os.path.join(tmp, "bin")
      _write_fake_cli_shim(
          fake_bin,
          "glab",
          origin_dir=gl_origin,
          feature_branch="feat/gl-42-land",
      )
      env = _git_env()
      env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
      proc_gl = subprocess.run(
          [
              "python3",
              "scripts/workflow_gates.py",
              "--repo-root",
              gl_repo,
              "autopilot-land",
              "--pr",
              "42",
              "--no-fetch",
              "--transcript",
              gl_tr,
              "--json",
          ],
          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_gl.returncode, 0, proc_gl.stderr)
      gl_payload = json.loads(proc_gl.stdout)
      self.assertEqual(gl_payload["hostingMode"], "GITLAB")
      self.assertEqual(gl_payload["activeTarget"], "T90")
      self.assertEqual(ActiveStateStore(gl_state).load().target, "T90")

      # Sub-case B: Local-only Pure Git squash-merge
      pg_repo, _ = _init_git_repo(
          os.path.join(tmp, "pg_repo"),
          branch="feat/local-9-land",
          with_bare_remote=False,
      )
      pg_state, pg_tr = _seed_t70_workspace(
          pg_repo,
          ticket_id="LOCAL-9",
          branch="feat/local-9-land",
          hosting_mode="PURE_GIT",
          pr_number=None,
          with_remote_push=False,
      )
      proc_pg = subprocess.run(
          [
              "python3",
              "scripts/workflow_gates.py",
              "--repo-root",
              pg_repo,
              "autopilot-land",
              "--no-fetch",
              "--transcript",
              pg_tr,
              "--json",
          ],
          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
          env=_git_env(),
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_pg.returncode, 0, proc_pg.stderr)
      pg_payload = json.loads(proc_pg.stdout)
      self.assertEqual(pg_payload["hostingMode"], "PURE_GIT")
      self.assertEqual(pg_payload["activeTarget"], "T90")
      self.assertEqual(
          _run_git(pg_repo, "branch", "--show-current").stdout.strip(), "main"
      )
      self.assertTrue(os.path.isfile(os.path.join(pg_repo, "feature.txt")))
      self.assertEqual(
          _run_git(pg_repo, "branch", "--list", "feat/local-9-land").stdout.strip(),
          "",
      )
      self.assertEqual(ActiveStateStore(pg_state).load().target, "T90")

  def test_autopilot_land_disarms_on_blocking_triage_or_merge_failure(self) -> None:
    """Blocking bot_triage findings or forge merge errors disarm autopilot fail-closed."""
    from lib.approval_state import ApprovalStateStore

    with tempfile.TemporaryDirectory() as tmp:
      # Case A: unresolved Accept finding disarms autopilot before merge.
      repo_a, origin_a = _init_git_repo(
          os.path.join(tmp, "repo_a"),
          branch="feat/914-blocked-triage",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_a.git"),
      )
      state_a, tr_a = _seed_t70_workspace(
          repo_a,
          branch="feat/914-blocked-triage",
          ready_to_land=False,
          findings=[{
              "source": "bot",
              "location": "a.py:1",
              "summary": "Real bug found.",
              "action": "Accept",
              "rationale": "Must fix.",
              "resolved": False,
          }],
      )
      proc_a = subprocess.run(
          [
              "python3",
              "scripts/workflow_gates.py",
              "--repo-root",
              repo_a,
              "autopilot-land",
              "--pr",
              "914",
              "--no-fetch",
              "--transcript",
              tr_a,
          ],
          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
          env=_git_env(),
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_a.returncode, 2, proc_a.stderr)
      self.assertFalse(ApprovalStateStore(state_a).load().has_armed_autopilot())

      # Case B: gh pr merge exits 1 -> disarms autopilot at forge_merge step.
      repo_b, origin_b = _init_git_repo(
          os.path.join(tmp, "repo_b"),
          branch="feat/914-merge-err",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_b.git"),
      )
      state_b, tr_b = _seed_t70_workspace(
          repo_b,
          branch="feat/914-merge-err",
          ready_to_land=True,
      )
      fake_bin = os.path.join(tmp, "bin_fail")
      _write_fake_cli_shim(
          fake_bin,
          "gh",
          origin_dir=origin_b,
          feature_branch="feat/914-merge-err",
          fail_merge=True,
      )
      env = _git_env()
      env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
      proc_b = subprocess.run(
          [
              "python3",
              "scripts/workflow_gates.py",
              "--repo-root",
              repo_b,
              "autopilot-land",
              "--pr",
              "914",
              "--no-fetch",
              "--transcript",
              tr_b,
          ],
          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_b.returncode, 2, proc_b.stderr)
      self.assertIn("forge_merge", proc_b.stderr)
      self.assertFalse(ApprovalStateStore(state_b).load().has_armed_autopilot())

  def test_autopilot_land_fails_closed_on_unknown_hosting_mode_and_ls_remote_error(self) -> None:
    """NBO-1 & NBO-2: unknown hosting_mode fails closed; failed ls-remote reports deletedRemoteBranch=False."""
    from lib.approval_state import ApprovalStateStore
    from lib.gates.autopilot_composite import run_autopilot_land
    from lib.gates.autopilot_gates import AutopilotLandRequest

    with tempfile.TemporaryDirectory() as tmp:
      # NBO-2: unknown hosting_mode (BITBUCKET) must reach UNSUPPORTED_HOSTING_MODE and disarm fail-closed.
      from unittest import mock
      import lib.state_reports as sr_mod

      repo_u, _ = _init_git_repo(
          os.path.join(tmp, "repo_unknown"),
          branch="feat/914-unknown",
          with_bare_remote=False,
      )
      state_u, tr_u = _seed_t70_workspace(
          repo_u,
          ticket_id="LOCAL-11",
          branch="feat/914-unknown",
          hosting_mode="PURE_GIT",
          pr_number=None,
          with_remote_push=False,
      )
      triage_path = os.path.join(state_u, "70_bot_triage.json")
      with open(triage_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
      data["hosting_mode"] = "BITBUCKET"
      _write_text(triage_path, json.dumps(data, indent=2) + "\n")

      with mock.patch.object(
          sr_mod,
          "get_valid_hosting_modes",
          return_value=frozenset({"GITHUB", "GITLAB", "PURE_GIT", "BITBUCKET"}),
      ):
        res_u = run_autopilot_land(
            AutopilotLandRequest(
                repo_root=repo_u, no_fetch=True, transcript_path=tr_u
            )
        )
      self.assertFalse(res_u.ok)
      self.assertIsNotNone(res_u.failure)
      self.assertEqual(res_u.failure.code, "UNSUPPORTED_HOSTING_MODE")
      self.assertFalse(ApprovalStateStore(state_u).load().has_armed_autopilot())
      self.assertEqual(
          _run_git(repo_u, "branch", "--show-current").stdout.strip(),
          "feat/914-unknown",
      )

      # NBO-1: if git ls-remote fails after merge, deletedRemoteBranch must be False.
      repo_l, origin_l = _init_git_repo(
          os.path.join(tmp, "repo_ls"),
          branch="feat/914-ls-fail",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_ls.git"),
      )
      _, tr_l = _seed_t70_workspace(
          repo_l,
          ticket_id="GH-914",
          branch="feat/914-ls-fail",
          hosting_mode="GITHUB",
          pr_number=914,
      )
      fake_bin = os.path.join(tmp, "bin_ls")
      _write_fake_cli_shim(
          fake_bin, "gh", origin_dir=origin_l, feature_branch="feat/914-ls-fail"
      )
      import lib.gates.autopilot_composite as ac_mod

      orig_run = ac_mod._run_non_tty

      def _patched_run(cmd, cwd, **kwargs):
        if list(cmd)[:2] == ["git", "ls-remote"]:
          return subprocess.CompletedProcess(
              args=list(cmd), returncode=128, stdout="", stderr="network error"
          )
        extra_env = dict(kwargs.get("env") or os.environ)
        extra_env["PATH"] = f"{fake_bin}:{extra_env.get('PATH', '')}"
        kwargs["env"] = extra_env
        return orig_run(cmd, cwd, **kwargs)

      with mock.patch.object(ac_mod, "_run_non_tty", side_effect=_patched_run):
        res_l = run_autopilot_land(
            AutopilotLandRequest(
                repo_root=repo_l,
                pr_number=914,
                no_fetch=True,
                transcript_path=tr_l,
            )
        )
      self.assertTrue(res_l.ok, res_l.failure)
      self.assertFalse(res_l.json_payload["deletedRemoteBranch"])


def _seed_t90_finalize_workspace(
    repo_dir: str,
    *,
    ticket_id: str = "GH-914",
    branch: str = "feat/914-finalize",
    arm_autopilot: bool = True,
    commit_ledger_already: bool = False,
    docs_check_exit: Optional[int] = 0,
    lock_dir: Optional[str] = None,
) -> Tuple[str, str]:
  """Seeds a Target 90 workspace with scar receipt, ledger, changelog, and optional Makefile."""
  from lib.active_state import ActiveStateStore, ActiveTargetState
  from lib.approval_state import ApprovalStateStore
  from lib.changelog import ChangelogScript
  from lib.history_ledger import HistoryLedgerScript
  from lib.ticket_state import TicketMetadata, TicketStateStore

  state_dir = os.path.join(repo_dir, ".workflow", "state")
  os.makedirs(state_dir, exist_ok=True)
  if docs_check_exit is not None:
    _write_text(
        os.path.join(repo_dir, "Makefile"),
        f".PHONY: docs-check\ndocs-check:\n\t@echo docs-check-ran\n\t@exit {docs_check_exit}\n",
    )
    _run_git(repo_dir, "add", "Makefile")
    _run_git(repo_dir, "commit", "-m", "chore: add docs-check makefile")

  head_sha = _run_git(repo_dir, "rev-parse", "HEAD").stdout.strip()
  hist_json = os.path.join(repo_dir, ".workflow", "history.json")
  hist_md = os.path.join(repo_dir, ".workflow", "history.md")
  rec_file = os.path.join(os.path.dirname(repo_dir), "history_rec.json")
  record = {
      "id": ticket_id,
      "issue_url": f"https://github.com/hedges333/makeflow-skill/issues/{ticket_id.split('-', 1)[1]}"
      if ticket_id.startswith("GH-")
      else None,
      "title": "Add composite autopilot targets",
      "request": "Add composite Post-Commit Autopilot targets.",
      "branch": branch,
      "subprojects": ["makeflow-skill"],
      "started_at": "2026-12-30T18:00:00Z",
      "completed_at": "2026-12-30T19:00:00Z",
      "commit_sha": head_sha,
      "pr_number": 915 if ticket_id.startswith("GH-") else None,
      "pr_url": "https://github.com/hedges333/makeflow-skill/pull/915"
      if ticket_id.startswith("GH-")
      else None,
      "closes_issue": ticket_id.startswith("GH-"),
      "tests_added": 12,
      "scars_earned": [],
  }
  _write_text(rec_file, json.dumps(record))
  h_out, h_err = io.StringIO(), io.StringIO()
  h_rc = HistoryLedgerScript().execute(
      args=[
          "add",
          "--history-json",
          hist_json,
          "--history-md",
          hist_md,
          "--record-file",
          rec_file,
      ],
      stdout=h_out,
      stderr=h_err,
  )
  assert h_rc == 0, h_err.getvalue()

  changelog_path = os.path.join(repo_dir, "CHANGELOG.md")
  _write_text(
      changelog_path,
      "# Changelog\n\n## [Unreleased]\n\n### Added\n",
  )
  c_out, c_err = io.StringIO(), io.StringIO()
  c_rc = ChangelogScript().execute(
      args=[
          "add",
          "--file",
          changelog_path,
          "--ticket",
          ticket_id,
          "--section",
          "Added",
          "--summary",
          "Added composite Post-Commit Autopilot targets.",
      ],
      stdout=c_out,
      stderr=c_err,
  )
  assert c_rc == 0, c_err.getvalue()

  if commit_ledger_already:
    _run_git(repo_dir, "add", "--", ".workflow/history.json", ".workflow/history.md", "CHANGELOG.md")
    _run_git(repo_dir, "commit", "-m", f"docs(history): record {ticket_id}")

  TicketStateStore(state_dir).save(
      TicketMetadata(ticket_id=ticket_id, branch=branch, source="github")
  )
  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target="T90",
          target_name="codified-scars-consolidated",
          previous_target="T80",
          status="ACTIVE",
          complete=False,
          ticket_id=ticket_id,
          branch=branch,
      )
  )
  _write_text(
      os.path.join(state_dir, "90_scar_mining_receipt.json"),
      json.dumps({
          "schemaVersion": 1,
          "ticketId": ticket_id,
          "disposition": "no_scars",
          "regretSignalCount": 0,
          "savedScarIds": [],
          "axis": "",
          "reason": "Autopilot closeout completed.",
          "sealedAt": "2026-12-30T19:00:00Z",
      }, indent=2) + "\n",
  )
  tr_path = os.path.join(os.path.dirname(repo_dir), "transcript.jsonl")
  _write_t50_autopilot_transcript(tr_path, state_dir, authorize_autopilot=True)
  if arm_autopilot:
    ApprovalStateStore(state_dir).arm_autopilot(
        ticket_id=ticket_id,
        human_turn_step_index=1,
        transcript_path=tr_path,
    )
  if lock_dir:
    from lib.workspace_mutex import WorkspaceMutex
    WorkspaceMutex(repo_root=repo_dir, lock_dir=lock_dir).acquire(
        ticket_id=ticket_id, workspace_path=repo_dir, branch_name=branch
    )
  return state_dir, tr_path


class TestAutopilotFinalize(unittest.TestCase):
  """Slice 4: autopilot-finalize validation, detached push, Mode 1 no-op, and disarming (GH-914)."""

  def test_autopilot_finalize_validates_commits_pushes_dirty_ledger_and_finishes(self) -> None:
    """autopilot-finalize runs validators and docs-check, commits/pushes dirty ledgers, releases locks, and finishes."""
    from lib.active_state import ActiveStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo_dir, origin_dir = _init_git_repo(
          os.path.join(tmp, "repo"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin.git"),
      )
      lock_dir = os.path.join(tmp, "locks")
      state_dir, tr_path = _seed_t90_finalize_workspace(
          repo_dir,
          ticket_id="GH-914",
          commit_ledger_already=False,
          docs_check_exit=0,
          lock_dir=lock_dir,
      )
      _run_git(repo_dir, "push", "--no-progress", "origin", "main")
      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_dir,
              "autopilot-finalize",
              "--lock-dir",
              lock_dir,
              "--transcript",
              tr_path,
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertNotIn("\r", out.getvalue())
      payload = json.loads(out.getvalue())
      self.assertTrue(payload["ok"])
      self.assertEqual(payload["docsCheckStatus"], "passed")
      self.assertEqual(payload["ledgerCommitStatus"], "committed")
      self.assertEqual(payload["ledgerPushStatus"], "pushed")
      self.assertTrue(payload["finished"])

      local_head = _run_git(repo_dir, "rev-parse", "HEAD").stdout.strip()
      remote_head = _run_git(origin_dir, "rev-parse", "refs/heads/main").stdout.strip()
      self.assertEqual(local_head, remote_head)
      active = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(active)
      self.assertTrue(active.is_complete())

  def test_autopilot_finalize_pushes_from_detached_head_in_multi_worktree(self) -> None:
    """Detached multi-worktree HEAD pushes dirty ledger with HEAD:main cleanly."""
    from lib.active_state import ActiveStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      primary_dir, origin_dir = _init_git_repo(
          os.path.join(tmp, "primary"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin.git"),
      )
      wt_dir = os.path.join(tmp, "wt_detached")
      _run_git(primary_dir, "worktree", "add", "--detach", wt_dir, "origin/main")
      state_dir, tr_path = _seed_t90_finalize_workspace(
          wt_dir,
          ticket_id="GH-914",
          commit_ledger_already=False,
          docs_check_exit=None,
      )
      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              wt_dir,
              "autopilot-finalize",
              "--transcript",
              tr_path,
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      payload = json.loads(out.getvalue())
      self.assertTrue(payload["ok"])
      self.assertTrue(payload["detachedHead"])
      self.assertEqual(payload["ledgerCommitStatus"], "committed")
      self.assertEqual(payload["ledgerPushStatus"], "pushed")
      self.assertEqual(
          _run_git(wt_dir, "rev-parse", "HEAD").stdout.strip(),
          _run_git(origin_dir, "rev-parse", "refs/heads/main").stdout.strip(),
      )
      self.assertTrue(ActiveStateStore(state_dir).load().is_complete())

  def test_autopilot_finalize_mode1_clean_ledger_skips_commit_and_push(self) -> None:
    """Mode 1 clean ledger already merged on branch skips commit and push cleanly."""
    from lib.active_state import ActiveStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo_dir, origin_dir = _init_git_repo(
          os.path.join(tmp, "repo"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin.git"),
      )
      state_dir, tr_path = _seed_t90_finalize_workspace(
          repo_dir,
          ticket_id="GH-914",
          commit_ledger_already=True,
          docs_check_exit=0,
      )
      _run_git(repo_dir, "push", "--no-progress", "origin", "main")
      # Install branch-protection hook rejecting any direct push; Mode 1 must not push.
      pre_rec = os.path.join(origin_dir, "hooks", "pre-receive")
      _write_text(pre_rec, "#!/bin/sh\necho 'protected branch' >&2\nexit 1\n")
      os.chmod(pre_rec, 0o755)

      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_dir,
              "autopilot-finalize",
              "--transcript",
              tr_path,
              "--json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      payload = json.loads(out.getvalue())
      self.assertTrue(payload["ok"])
      self.assertEqual(payload["ledgerCommitStatus"], "skipped_clean")
      self.assertEqual(payload["ledgerPushStatus"], "skipped_clean")
      self.assertTrue(ActiveStateStore(state_dir).load().is_complete())

  def test_autopilot_finalize_disarms_on_docs_check_failure_or_push_rejection(self) -> None:
    """make docs-check failure and direct-push branch-protection rejection disarm fail-closed."""
    from lib.active_state import ActiveStateStore
    from lib.approval_state import ApprovalStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      # Sub-case A: failing make docs-check disarms before commit/finish.
      repo_a, _ = _init_git_repo(
          os.path.join(tmp, "repo_a"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_a.git"),
      )
      state_a, tr_a = _seed_t90_finalize_workspace(
          repo_a,
          ticket_id="GH-914",
          commit_ledger_already=False,
          docs_check_exit=2,
      )
      out_a, err_a = io.StringIO(), io.StringIO()
      rc_a = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_a,
              "autopilot-finalize",
              "--transcript",
              tr_a,
          ],
          stdout=out_a,
          stderr=err_a,
      )
      self.assertEqual(rc_a, 2, err_a.getvalue())
      self.assertIn("make_docs_check", err_a.getvalue())
      self.assertFalse(ApprovalStateStore(state_a).load().has_armed_autopilot())
      self.assertFalse(ActiveStateStore(state_a).load().is_complete())

      # Sub-case B: branch-protection rejection on dirty ledger push disarms before finish.
      repo_b, origin_b = _init_git_repo(
          os.path.join(tmp, "repo_b"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_b.git"),
      )
      state_b, tr_b = _seed_t90_finalize_workspace(
          repo_b,
          ticket_id="GH-914",
          commit_ledger_already=False,
          docs_check_exit=0,
      )
      _run_git(repo_b, "push", "--no-progress", "origin", "main")
      pre_rec = os.path.join(origin_b, "hooks", "pre-receive")
      _write_text(pre_rec, "#!/bin/sh\necho 'GH006 Protected branch update failed' >&2\nexit 1\n")
      os.chmod(pre_rec, 0o755)

      out_b, err_b = io.StringIO(), io.StringIO()
      rc_b = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_b,
              "autopilot-finalize",
              "--transcript",
              tr_b,
          ],
          stdout=out_b,
          stderr=err_b,
      )
      self.assertEqual(rc_b, 2, err_b.getvalue())
      self.assertIn("git_push_ledger", err_b.getvalue())
      self.assertFalse(ApprovalStateStore(state_b).load().has_armed_autopilot())
      self.assertFalse(ActiveStateStore(state_b).load().is_complete())

  def test_autopilot_finalize_sanitizes_make_env_blocks_staged_non_ledger_and_preserves_locks_on_finish_error(self) -> None:
    """BLOCKER-1, BLOCKER-2, BLOCKER-5: strips MAKEFLAGS, rejects unrelated staged files, keeps locks on failed finish."""
    from lib.approval_state import ApprovalStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      # BLOCKER-2: MAKEFLAGS, MFLAGS, and TICKET must NOT leak into nested make docs-check.
      repo_env, _ = _init_git_repo(
          os.path.join(tmp, "repo_env"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_env.git"),
      )
      _, tr_env = _seed_t90_finalize_workspace(
          repo_env,
          ticket_id="GH-914",
          commit_ledger_already=True,
          docs_check_exit=None,
      )
      _write_text(
          os.path.join(repo_env, "Makefile"),
          ".PHONY: docs-check\ndocs-check:\n"
          "\t@test -z \"$$MAKEFLAGS\" || (echo 'LEAKED MAKEFLAGS' >&2; exit 7)\n"
          "\t@test -z \"$$TICKET\" || (echo 'LEAKED TICKET' >&2; exit 8)\n",
      )
      _run_git(repo_env, "add", "Makefile")
      _run_git(repo_env, "commit", "-m", "chore: strict env docs-check")
      _run_git(repo_env, "push", "--no-progress", "origin", "main")

      env = _git_env()
      env["MAKEFLAGS"] = "-j4"
      env["TICKET"] = "GH-914"
      proc_env = subprocess.run(
          [
              "python3",
              "scripts/workflow_gates.py",
              "--repo-root",
              repo_env,
              "autopilot-finalize",
              "--transcript",
              tr_env,
              "--json",
          ],
          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_env.returncode, 0, proc_env.stderr)

      # BLOCKER-5: unrelated staged file must fail closed without committing or pushing it.
      repo_stg, origin_stg = _init_git_repo(
          os.path.join(tmp, "repo_stg"),
          branch="main",
          with_bare_remote=True,
          remote_dir=os.path.join(tmp, "origin_stg.git"),
      )
      state_stg, tr_stg = _seed_t90_finalize_workspace(
          repo_stg,
          ticket_id="GH-914",
          commit_ledger_already=False,
          docs_check_exit=0,
      )
      _run_git(repo_stg, "push", "--no-progress", "origin", "main")
      head_before = _run_git(origin_stg, "rev-parse", "refs/heads/main").stdout.strip()
      _write_text(os.path.join(repo_stg, "stray.txt"), "do not push to main\n")
      _run_git(repo_stg, "add", "stray.txt")

      out_s, err_s = io.StringIO(), io.StringIO()
      rc_s = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_stg,
              "autopilot-finalize",
              "--transcript",
              tr_stg,
          ],
          stdout=out_s,
          stderr=err_s,
      )
      self.assertEqual(rc_s, 2, err_s.getvalue())
      self.assertIn("UNEXPECTED_STAGED_FILES", err_s.getvalue())
      self.assertFalse(ApprovalStateStore(state_stg).load().has_armed_autopilot())
      self.assertEqual(
          _run_git(origin_stg, "rev-parse", "refs/heads/main").stdout.strip(),
          head_before,
      )

      # BLOCKER-1: failed make finish must preserve WorkspaceMutex lock and compaction_cursor.json.
      repo_lk, _ = _init_git_repo(
          os.path.join(tmp, "repo_lk"),
          branch="main",
          with_bare_remote=False,
      )
      lock_dir = os.path.join(tmp, "locks_preserve")
      state_lk, tr_lk = _seed_t90_finalize_workspace(
          repo_lk,
          ticket_id="GH-914",
          commit_ledger_already=True,
          docs_check_exit=None,
          lock_dir=lock_dir,
      )
      cursor_path = os.path.join(state_lk, "compaction_cursor.json")
      _write_text(cursor_path, json.dumps({"transcriptPath": tr_lk}))
      # Remove GH-914 from CHANGELOG.md so make finish fails TARGET90_LEDGER_INCOMPLETE.
      _write_text(os.path.join(repo_lk, "CHANGELOG.md"), "# Changelog\n\n## [Unreleased]\n")
      _run_git(repo_lk, "add", "CHANGELOG.md")
      _run_git(repo_lk, "commit", "-m", "chore: drop ticket from changelog")

      out_lk, err_lk = io.StringIO(), io.StringIO()
      rc_lk = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              repo_lk,
              "autopilot-finalize",
              "--lock-dir",
              lock_dir,
              "--transcript",
              tr_lk,
          ],
          stdout=out_lk,
          stderr=err_lk,
      )
      self.assertEqual(rc_lk, 2, err_lk.getvalue())
      self.assertTrue(
          os.path.isfile(cursor_path),
          "Failed make finish must preserve compaction_cursor.json.",
      )
      lock_entries = [
          name for name in os.listdir(lock_dir) if name.endswith(".lock")
      ]
      self.assertTrue(
          bool(lock_entries),
          f"Failed make finish must preserve WorkspaceMutex lock directory in {lock_dir}",
      )


class TestAutopilotCompositePreToolGuard(unittest.TestCase):
  """Slice 5: PreToolUse composite recognition, anti-bundling, and docs/harness parity (GH-914)."""

  def test_pre_tool_guard_allows_single_armed_composite_target_and_denies_disarmed(self) -> None:
    """PreToolUse allows single armed composite targets and denies disarmed calls fail-closed."""
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import extract_autopilot_composite_calls

    with tempfile.TemporaryDirectory() as tmp:
      # Armed workspace allows each single composite call.
      repo_armed, _ = _init_git_repo(os.path.join(tmp, "repo_armed"))
      _, tr_armed = _seed_t50_state(repo_armed, arm_autopilot=True)
      for cmd in (
          "make -f .workflow/state/Makefile autopilot-commit-push",
          "make -f .workflow/state/Makefile autopilot-land PR=914",
          "make -f .workflow/state/Makefile autopilot-finalize",
          "python3 scripts/workflow_gates.py --repo-root . autopilot-commit-push",
      ):
        extracted = extract_autopilot_composite_calls([
            {"name": "run_command", "args": {"CommandLine": cmd}}
        ])
        self.assertEqual(len(extracted), 1, f"Expected 1 extracted composite call for {cmd}")
        res = evaluate_tool_call({
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            "workspacePaths": [repo_armed],
            "transcriptPath": tr_armed,
        })
        self.assertEqual(res["decision"], "allow", f"Expected allow for armed '{cmd}', got {res}")

      # Disarmed workspace denies each composite call fail-closed.
      repo_dis, _ = _init_git_repo(os.path.join(tmp, "repo_dis"))
      _, tr_dis = _seed_t50_state(repo_dis, arm_autopilot=False)
      for cmd in (
          "make -f .workflow/state/Makefile autopilot-commit-push",
          "make -f .workflow/state/Makefile autopilot-land PR=914",
          "make -f .workflow/state/Makefile autopilot-finalize",
      ):
        res = evaluate_tool_call({
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            "workspacePaths": [repo_dis],
            "transcriptPath": tr_dis,
        })
        self.assertEqual(res["decision"], "deny", f"Expected deny for disarmed '{cmd}', got {res}")
        self.assertIn("SCAR-PROC-0102", res["reason"])

  def test_pre_tool_guard_blocks_arm_autopilot_bundling_and_transition_chaining(self) -> None:
    """PreToolUse denies arm-autopilot bundling, multi-composite chaining, manual chaining, and git bundling."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as tmp:
      repo_dir, _ = _init_git_repo(os.path.join(tmp, "repo"))
      _, tr_path = _seed_t50_state(repo_dir, arm_autopilot=True)
      # NBO-4 (SCAR-TEST-0050): prove unbundled feature-branch push is allowed before testing bundled denial.
      unbundled_push = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git push -u origin feat/914-composite-autopilot"
              },
          },
          "workspacePaths": [repo_dir],
          "transcriptPath": tr_path,
      })
      self.assertEqual(unbundled_push["decision"], "allow", unbundled_push)

      blocked_cmds = [
          "make -f .workflow/state/Makefile arm-autopilot && make -f .workflow/state/Makefile autopilot-commit-push",
          "make -f .workflow/state/Makefile arm-autopilot autopilot-commit-push",
          "make -f .workflow/state/Makefile autopilot-commit-push && make -f .workflow/state/Makefile bot-quiescence APPROVED=1",
          "make -f .workflow/state/Makefile autopilot-land && make -f .workflow/state/Makefile autopilot-finalize",
          "make -f .workflow/state/Makefile autopilot-commit-push && git push -u origin feat/914-composite-autopilot",
          "make -f .workflow/state/Makefile cancel && make -f .workflow/state/Makefile autopilot-finalize",
      ]
      for cmd in blocked_cmds:
        res = evaluate_tool_call({
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            "workspacePaths": [repo_dir],
            "transcriptPath": tr_path,
        })
        self.assertEqual(res["decision"], "deny", f"Expected deny for '{cmd}', got {res}")
        self.assertIn("SCAR-PROC-0102", res["reason"], res)

      # NBO-3: option values matching a composite gate name must not trigger false extraction.
      from lib.guards.turn_boundary import extract_autopilot_composite_calls

      false_pos = extract_autopilot_composite_calls([{
          "name": "run_command",
          "args": {
              "CommandLine": (
                  "python3 scripts/workflow_gates.py --repo-root . "
                  "disarm-autopilot --reason autopilot-land"
              )
          },
      }])
      self.assertEqual(false_pos, [])

      # Disarmed manual transition chaining remains blocked with SCAR-PROC-0102.
      repo_dis, _ = _init_git_repo(os.path.join(tmp, "repo_dis"))
      _, tr_dis = _seed_t50_state(
          repo_dis, arm_autopilot=False, authorize_autopilot=False
      )
      res_chain = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile push APPROVED=1 && "
                      "make -f .workflow/state/Makefile bot-quiescence APPROVED=1"
                  )
              },
          },
          "workspacePaths": [repo_dis],
          "transcriptPath": tr_dis,
      })
      self.assertEqual(res_chain["decision"], "deny", res_chain)
      self.assertIn("SCAR-PROC-0102", res_chain["reason"], res_chain)

  def test_autopilot_composite_registered_in_harness_boundary_and_docs_updated(self) -> None:
    """Harness boundary registers autopilot_composite.py and post-commit manuals document composite targets."""
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS

    self.assertIn("lib/gates/autopilot_composite.py", HARNESS_INTERNAL_RELPATHS)
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    doc_expectations = [
        ("skills/makeflow/references/05_pre_commit_hygiene.md", "autopilot-commit-push"),
        ("skills/makeflow/references/06_clean_commit_and_pr.md", "autopilot-commit-push"),
        ("skills/makeflow/references/07_ci_and_bot_triage.md", "autopilot-land"),
        ("skills/makeflow/references/12_request_history_ledger.md", "autopilot-finalize"),
    ]
    for rel_path, token in doc_expectations:
      with open(os.path.join(repo_root, rel_path), "r", encoding="utf-8") as fh:
        content = fh.read()
      self.assertIn(token, content, f"Missing '{token}' in {rel_path}")

  def test_resolve_git_push_timeout_seconds_scales_with_regression_timeout_and_floor(self) -> None:
    """resolve_git_push_timeout_seconds enforces 600s floor, scales with regressionTimeoutSeconds, and adds testLockWaitSeconds (GH-924)."""
    from lib.gates.autopilot_composite import (
        DEFAULT_GIT_PUSH_TIMEOUT_SECONDS,
        resolve_git_push_timeout_seconds,
    )

    self.assertEqual(DEFAULT_GIT_PUSH_TIMEOUT_SECONDS, 600.0)
    with tempfile.TemporaryDirectory() as tmp:
      ws_dir = os.path.join(tmp, "ws")
      fake_home = os.path.join(tmp, "home")
      os.makedirs(ws_dir, exist_ok=True)
      os.makedirs(fake_home, exist_ok=True)
      clean_env = {
          k: v
          for k, v in os.environ.items()
          if not k.startswith("MAKEFILE_WORKFLOW_TESTING_")
      }
      clean_env.update({
          "HOME": fake_home,
          "USERPROFILE": fake_home,
          "XDG_CONFIG_HOME": os.path.join(fake_home, ".config"),
      })
      with mock.patch.dict(os.environ, clean_env, clear=True):
        # Default config (300s -> 600s floor, serializeHostTests=true, testLockWaitSeconds=1800) -> 2400.0s.
        self.assertEqual(resolve_git_push_timeout_seconds(ws_dir), 2400.0)

        wf_dir = os.path.join(ws_dir, ".workflow")
        os.makedirs(wf_dir, exist_ok=True)
        cfg_path = os.path.join(wf_dir, "config.json")

        # Disabling serializeHostTests drops lock wait budget -> 600.0s floor on default 300s regression timeout.
        with open(cfg_path, "w", encoding="utf-8") as f:
          json.dump({"testing": {"serializeHostTests": False}}, f)
        self.assertEqual(resolve_git_push_timeout_seconds(ws_dir), 600.0)

        # 600s regressionTimeoutSeconds + 60s buffer + 1800s default lock wait -> 2460.0s.
        with open(cfg_path, "w", encoding="utf-8") as f:
          json.dump({"testing": {"regressionTimeoutSeconds": 600}}, f)
        self.assertEqual(resolve_git_push_timeout_seconds(ws_dir), 2460.0)

        # Custom testLockWaitSeconds=120 adds 120.0s -> 780.0s.
        with open(cfg_path, "w", encoding="utf-8") as f:
          json.dump(
              {
                  "testing": {
                      "regressionTimeoutSeconds": 600,
                      "serializeHostTests": True,
                      "testLockWaitSeconds": 120,
                  }
              },
              f,
          )
        self.assertEqual(resolve_git_push_timeout_seconds(ws_dir), 780.0)

        # testLockWaitSeconds=0 adds 0.0s -> 660.0s.
        with open(cfg_path, "w", encoding="utf-8") as f:
          json.dump(
              {
                  "testing": {
                      "regressionTimeoutSeconds": 600,
                      "serializeHostTests": True,
                      "testLockWaitSeconds": 0,
                  }
              },
              f,
          )
        self.assertEqual(resolve_git_push_timeout_seconds(ws_dir), 660.0)

        # serializeHostTests=False ignores testLockWaitSeconds -> 660.0s.
        with open(cfg_path, "w", encoding="utf-8") as f:
          json.dump(
              {
                  "testing": {
                      "regressionTimeoutSeconds": 600,
                      "serializeHostTests": False,
                      "testLockWaitSeconds": 1800,
                  }
              },
              f,
          )
        self.assertEqual(resolve_git_push_timeout_seconds(ws_dir), 660.0)

        # 900s regressionTimeoutSeconds with serializeHostTests=False -> 960.0s.
        with open(cfg_path, "w", encoding="utf-8") as f:
          json.dump(
              {
                  "testing": {
                      "regressionTimeoutSeconds": 900,
                      "serializeHostTests": False,
                  }
              },
              f,
          )
        self.assertEqual(resolve_git_push_timeout_seconds(ws_dir), 960.0)

        # Invalid values fall back safely to normalized defaults (600.0s floor when unserialized, +1800.0s when serialized).
        for bad, expected in (
            ({"testing": {"regressionTimeoutSeconds": True, "serializeHostTests": False}}, 600.0),
            ({"testing": {"regressionTimeoutSeconds": -10, "serializeHostTests": False}}, 600.0),
            ({"testing": {"regressionTimeoutSeconds": 600, "serializeHostTests": True, "testLockWaitSeconds": -5}}, 2460.0),
            ({"testing": {"regressionTimeoutSeconds": 600, "serializeHostTests": True, "testLockWaitSeconds": True}}, 2460.0),
        ):
          with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(bad, f)
          self.assertEqual(resolve_git_push_timeout_seconds(ws_dir), expected)

  def test_composite_git_push_calls_use_resolved_timeout_and_sanitized_make_env(self) -> None:
    """All three composite git push calls pass resolved >=600s timeout and strip inherited MAKEFLAGS (GH-924)."""
    import lib.gates.autopilot_composite as ac
    from lib.gates.workflow_gates import WorkflowGatesScript

    real_run = ac._run_non_tty
    push_calls: list[tuple[str, float, dict | None]] = []

    def _spy_run(cmd, cwd, *, timeout=60.0, env=None):
      if len(cmd) >= 2 and cmd[0] == "git" and cmd[1] == "push" and "--delete" not in cmd:
        push_calls.append((cwd, timeout, dict(env) if env is not None else None))
      return real_run(cmd, cwd, timeout=timeout, env=env)

    with tempfile.TemporaryDirectory() as tmp:
      fake_home = os.path.join(tmp, "home")
      os.makedirs(fake_home, exist_ok=True)
      clean_env = {
          k: v
          for k, v in os.environ.items()
          if not k.startswith("MAKEFILE_WORKFLOW_TESTING_")
      }
      clean_env.update({
          "HOME": fake_home,
          "USERPROFILE": fake_home,
          "XDG_CONFIG_HOME": os.path.join(fake_home, ".config"),
          "MAKEFLAGS": "-f .workflow/state/Makefile",
          "MAKELEVEL": "2",
      })
      with mock.patch.object(ac, "_run_non_tty", side_effect=_spy_run):
        with mock.patch.dict(os.environ, clean_env, clear=True):
          # 1. autopilot-commit-push
          cp_repo, _ = _init_git_repo(
              os.path.join(tmp, "cp_repo"),
              branch="feat/924-push-timeout",
              with_bare_remote=True,
              remote_dir=os.path.join(tmp, "cp_origin.git"),
          )
          cp_state, cp_tr = _seed_t50_state(
              cp_repo,
              ticket_id="GH-924",
              branch="feat/924-push-timeout",
              arm_autopilot=True,
          )
          with open(os.path.join(cp_repo, ".workflow", "config.json"), "w", encoding="utf-8") as f:
            json.dump(
                {"forge": {"provider": "github"}, "testing": {"regressionTimeoutSeconds": 600}},
                f,
            )
          _run_git(cp_repo, "add", "-A")
          _write_text(
              os.path.join(cp_state, "approved_tree.txt"),
              _run_git(cp_repo, "write-tree").stdout.strip() + "\n",
          )
          out, err = io.StringIO(), io.StringIO()
          rc_cp = WorkflowGatesScript().execute(
              args=["--repo-root", cp_repo, "autopilot-commit-push", "--transcript", cp_tr, "--json"],
              stdout=out,
              stderr=err,
          )
          self.assertEqual(rc_cp, 0, err.getvalue())

          # 2. autopilot-land (Pure Git with remote)
          pg_repo, _ = _init_git_repo(
              os.path.join(tmp, "pg_repo"),
              branch="feat/local-924-land",
              with_bare_remote=True,
              remote_dir=os.path.join(tmp, "pg_origin.git"),
          )
          _, pg_tr = _seed_t70_workspace(
              pg_repo,
              ticket_id="LOCAL-924",
              branch="feat/local-924-land",
              hosting_mode="PURE_GIT",
              pr_number=None,
          )
          with open(os.path.join(pg_repo, ".workflow", "config.json"), "w", encoding="utf-8") as f:
            json.dump(
                {"forge": {"provider": "pure_git"}, "testing": {"regressionTimeoutSeconds": 600}},
                f,
            )
          out, err = io.StringIO(), io.StringIO()
          rc_land = WorkflowGatesScript().execute(
              args=["--repo-root", pg_repo, "autopilot-land", "--no-fetch", "--transcript", pg_tr, "--json"],
              stdout=out,
              stderr=err,
          )
          self.assertEqual(rc_land, 0, err.getvalue())

          # 3. autopilot-finalize
          fin_repo, _ = _init_git_repo(
              os.path.join(tmp, "fin_repo"),
              branch="main",
              with_bare_remote=True,
              remote_dir=os.path.join(tmp, "fin_origin.git"),
          )
          os.makedirs(os.path.join(fin_repo, ".workflow"), exist_ok=True)
          with open(os.path.join(fin_repo, ".workflow", "config.json"), "w", encoding="utf-8") as f:
            json.dump({"testing": {"regressionTimeoutSeconds": 600}}, f)
          _run_git(fin_repo, "add", ".workflow/config.json")
          _run_git(fin_repo, "commit", "-q", "-m", "chore: add workflow config")
          lock_dir = os.path.join(tmp, "locks")
          _, fin_tr = _seed_t90_finalize_workspace(
              fin_repo,
              ticket_id="GH-924",
              commit_ledger_already=False,
              docs_check_exit=0,
              lock_dir=lock_dir,
          )
          _run_git(fin_repo, "push", "--no-progress", "origin", "main")
          out, err = io.StringIO(), io.StringIO()
          rc_fin = WorkflowGatesScript().execute(
              args=[
                  "--repo-root",
                  fin_repo,
                  "autopilot-finalize",
                  "--lock-dir",
                  lock_dir,
                  "--transcript",
                  fin_tr,
                  "--json",
              ],
              stdout=out,
              stderr=err,
          )
          self.assertEqual(rc_fin, 0, err.getvalue())

    self.assertEqual(len(push_calls), 3, f"Expected 3 git push calls, got {len(push_calls)}")
    for idx, (_cwd, timeout_val, passed_env) in enumerate(push_calls):
      self.assertEqual(timeout_val, 2460.0, f"Push call #{idx} used wrong timeout {timeout_val}")
      self.assertIsNotNone(passed_env, f"Push call #{idx} omitted sanitized env")
      self.assertNotIn("MAKEFLAGS", passed_env, f"Push call #{idx} leaked MAKEFLAGS")
      self.assertNotIn("MAKELEVEL", passed_env, f"Push call #{idx} leaked MAKELEVEL")


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic Tier 1 unit tests for pre-Target-50 commit-and-rebase sync (GH-425).

Covers structured pending review action persistence (`lib/sync_state.py`),
`prepare-sync` and `complete-sync` gates (`lib/gates/sync_gates.py`),
`PreToolUse` pre-Target-50 `wip(sync):` commit gating and `git push` WIP
blocking, Target 50/60 `merge-base..HEAD` commit hygiene enforcement,
synthesized `.workflow/state/Makefile` sync recipes, and MCP `workflow_get_state`
`pendingSync` visibility.
"""

import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


def _git(repo_dir: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
  """Runs a Git command inside an isolated temporary repository."""
  return subprocess.run(
      ["git", *args],
      cwd=repo_dir,
      capture_output=True,
      text=True,
      errors="replace",
      check=check,
  )


def _init_git_repo(repo_dir: str, *, branch: str = "main") -> None:
  """Initializes an isolated Git repository with a baseline commit."""
  _git(repo_dir, "init", "-q", "-b", branch)
  _git(repo_dir, "config", "user.email", "test@example.com")
  _git(repo_dir, "config", "user.name", "Test User")
  _git(repo_dir, "config", "commit.gpgsign", "false")
  readme = os.path.join(repo_dir, "README.md")
  with open(readme, "w", encoding="utf-8") as fh:
    fh.write("line1\nline2\nline3\n")
  _git(repo_dir, "add", "README.md")
  _git(repo_dir, "commit", "-q", "-m", "chore: initial commit")


def _init_repo_with_origin(tmp_dir: str) -> tuple:
  """Creates an isolated workspace clone backed by a local bare origin remote."""
  bare_dir = os.path.join(tmp_dir, "origin.git")
  os.makedirs(bare_dir, exist_ok=True)
  _git(bare_dir, "init", "-q", "--bare")

  seed_dir = os.path.join(tmp_dir, "seed")
  os.makedirs(seed_dir, exist_ok=True)
  _init_git_repo(seed_dir, branch="main")
  _git(seed_dir, "remote", "add", "origin", bare_dir)
  _git(seed_dir, "push", "-q", "-u", "origin", "main")
  _git(bare_dir, "symbolic-ref", "HEAD", "refs/heads/main")

  work_dir = os.path.join(tmp_dir, "work")
  _git(tmp_dir, "clone", "-q", bare_dir, work_dir)
  _git(work_dir, "config", "user.email", "test@example.com")
  _git(work_dir, "config", "user.name", "Test User")
  _git(work_dir, "config", "commit.gpgsign", "false")
  return bare_dir, seed_dir, work_dir


class TestSyncStateStoreAndWipDetection(unittest.TestCase):
  """Slice 1 tests for lib/sync_state.py and INTERNAL_STATE_JSON_FILES parity."""

  def test_module_hygiene_and_internal_state_registration(self) -> None:
    """Verifies zero shebang on lib/sync_state.py and INTERNAL_STATE_JSON_FILES registration."""
    from lib.active_state import INTERNAL_STATE_JSON_FILES
    from lib.sync_state import PENDING_REVIEW_ACTIONS_FILENAME

    mod_path = os.path.join(REPO_ROOT, "lib", "sync_state.py")
    self.assertTrue(os.path.isfile(mod_path))
    with open(mod_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))
    self.assertEqual(
        PENDING_REVIEW_ACTIONS_FILENAME, "pending_review_actions.json"
    )
    self.assertIn(PENDING_REVIEW_ACTIONS_FILENAME, INTERNAL_STATE_JSON_FILES)

  def test_store_atomic_roundtrip_and_malformed_fail_closed(self) -> None:
    """SyncStateStore persists and reloads normalized SyncCheckpointState atomically."""
    from lib.sync_state import (
        PendingReviewAction,
        SyncCheckpointState,
        SyncStateStore,
    )

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      store = SyncStateStore(state_dir)
      self.assertFalse(store.exists())
      self.assertIsNone(store.load())

      action = PendingReviewAction(
          id="NBO-1",
          kind="nbo",
          summary="Extract shared parser helper",
          recommended_action="Move helper to lib/sync_state.py",
          source_round=1,
      )
      record = SyncCheckpointState(
          active=True,
          source_target="T45",
          return_target="T30",
          upstream_ref="origin/main",
          conflicting_files=("lib/gates/state_machine.py",),
          checkpoint_commits=("a" * 40,),
          pending_actions=(action,),
          prepared_at="2026-12-09T18:00:00Z",
      )
      store.save(record)
      self.assertTrue(store.exists())

      loaded = store.load()
      self.assertIsNotNone(loaded)
      assert loaded is not None
      self.assertTrue(loaded.active)
      self.assertTrue(loaded.is_checkpoint_commit_authorized())
      self.assertTrue(loaded.has_pending_actions())
      self.assertEqual(loaded.source_target, "T45")
      self.assertEqual(loaded.return_target, "T30")
      self.assertEqual(loaded.upstream_ref, "origin/main")
      self.assertEqual(loaded.conflicting_files, ("lib/gates/state_machine.py",))
      self.assertEqual(loaded.checkpoint_commits, ("a" * 40,))
      self.assertEqual(len(loaded.pending_actions), 1)
      self.assertEqual(loaded.pending_actions[0].id, "NBO-1")
      self.assertEqual(loaded.pending_actions[0].kind, "nbo")

      summary = loaded.summary_dict()
      self.assertEqual(summary["active"], True)
      self.assertEqual(summary["sourceTarget"], "T45")
      self.assertEqual(summary["returnTarget"], "T30")
      self.assertEqual(summary["pendingActionsCount"], 1)

      # Non-pre-T50 source target must never authorize checkpoint commits.
      t50_state = SyncCheckpointState(
          active=True, source_target="T50", return_target="T30"
      )
      self.assertFalse(t50_state.is_checkpoint_commit_authorized())

      # Malformed JSON fails closed to None.
      with open(store.path, "w", encoding="utf-8") as fh:
        fh.write("{not valid json")
      self.assertIsNone(store.load())

      self.assertTrue(store.clear())
      self.assertFalse(store.exists())
      self.assertFalse(store.clear())

  def test_wip_sync_commit_message_parsing_and_default_formatter(self) -> None:
    """is_wip_sync_commit_message validates wip(sync): prefix strictly."""
    from lib.sync_state import (
        format_default_checkpoint_message,
        is_wip_sync_commit_message,
    )

    default_msg = format_default_checkpoint_message("T45", "T30", "origin/main")
    self.assertTrue(is_wip_sync_commit_message(default_msg))
    self.assertIn("wip(sync):", default_msg)
    self.assertIn("origin/main", default_msg)
    self.assertIn("T30", default_msg)

    self.assertTrue(is_wip_sync_commit_message("WIP(sync): temporary rebase save"))
    self.assertTrue(
        is_wip_sync_commit_message("\n\nwip(sync): checkpoint before rebase\n\nbody")
    )
    self.assertFalse(is_wip_sync_commit_message("wip(sync):   "))
    self.assertFalse(is_wip_sync_commit_message("wip(sync):"))
    self.assertFalse(is_wip_sync_commit_message("feat(sync): add native sync"))
    self.assertFalse(is_wip_sync_commit_message(""))

  def test_find_wip_sync_commits_scans_full_range_and_recorded_shas(self) -> None:
    """find_wip_sync_commits catches buried wip(sync): commits, recorded SHAs, and clears after squash."""
    from lib.sync_state import find_wip_sync_commits

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/425-test-sync")

      # Clean branch with zero commits ahead has zero WIP commits.
      self.assertEqual(find_wip_sync_commits(work_dir), [])

      # Commit 1: temporary wip(sync): checkpoint commit.
      f1 = os.path.join(work_dir, "feature.txt")
      with open(f1, "w", encoding="utf-8") as fh:
        fh.write("draft 1\n")
      _git(work_dir, "add", "feature.txt")
      _git(
          work_dir,
          "commit",
          "-q",
          "-m",
          "wip(sync): checkpoint before origin/main rebase; circling back to T30",
      )
      wip_sha = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      found_head = find_wip_sync_commits(work_dir)
      self.assertEqual(len(found_head), 1)
      self.assertEqual(found_head[0][0], wip_sha)

      # Commit 2: valid Conventional Commit stacked on top of the WIP commit.
      with open(f1, "w", encoding="utf-8") as fh:
        fh.write("final implementation\n")
      _git(work_dir, "add", "feature.txt")
      _git(
          work_dir,
          "commit",
          "-q",
          "-m",
          "feat(sync): finish implementation (closes #425)",
      )
      # Scanning merge-base..HEAD must still catch the buried Commit 1!
      found_buried = find_wip_sync_commits(work_dir)
      self.assertEqual(len(found_buried), 1)
      self.assertEqual(found_buried[0][0], wip_sha)

      # Soft-reset to origin/main and squash into one clean commit clears all WIP commits.
      _git(work_dir, "reset", "--soft", "origin/main")
      _git(
          work_dir,
          "commit",
          "-q",
          "-m",
          "feat(sync): clean squashed commit (closes #425)",
      )
      clean_sha = _git(work_dir, "rev-parse", "HEAD").stdout.strip()
      self.assertEqual(find_wip_sync_commits(work_dir), [])
      # Recorded SHA tracking still detects a specifically recorded SHA if still in history.
      self.assertEqual(
          len(find_wip_sync_commits(work_dir, recorded_shas=(clean_sha,))), 1
      )


def _write_minimal_plan(state_dir: str) -> None:
  """Writes a valid canonical 8-section 20_plan.md into state_dir."""
  plan_text = (
      "# Target 20 Implementation Plan: GH-425\n\n"
      "## 1. Problem Statement and Root Cause Summary\n"
      "Fix pre-T50 upstream sync deadlock.\n\n"
      "## 2. BDD Discovery and Acceptance Criteria\n"
      "Given a dirty tree\n"
      "When prepare-sync runs\n"
      "Then checkpoint rebase succeeds.\n\n"
      "## 3. Target Subprojects, Planned File Edits, and Layer Posture\n"
      "Python root.\n\n"
      "### Specific Edits to Existing Files\n"
      "- README.md: update.\n\n"
      "### New Files to Create\n"
      "- None.\n\n"
      "### Untouched Files and Scope Quarantine\n"
      "- None.\n\n"
      "## 4. OO Design Patterns, Module Cohesion, and Documentation Standard\n"
      "Repository pattern.\n\n"
      "## 5. Testing Strategy, Commands, and Burden-Balance Analysis\n"
      "Hermetic unittest.\n\n"
      "## 6. Red-Green-Refactor TDD Plan\n"
      "1 slice.\n\n"
      "## 7. Socratic Invariant Audit Table\n\n"
      "| Invariant / Boundary | Probing Socratic Inquiry | Pre-Implementation Verification / Proof |\n"
      "| :--- | :--- | :--- |\n"
      "| **Fail-Fast** | Fast? | Yes. |\n\n"
      "## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward\n"
      "- `skills/makeflow/references/06_clean_commit_and_pr.md`\n"
  )
  os.makedirs(state_dir, exist_ok=True)
  with open(os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8") as fh:
    fh.write(plan_text)


def _write_sample_critic_review(
    state_dir: str, *, verdict: str = "APPROVED", blockers: list = None, nbos: list = None
) -> None:
  """Writes a minimal valid 40_critic_review.json into state_dir."""
  import json

  payload = {
      "round": 1,
      "verdict": verdict,
      "pillars": {
          "intent": "PASS",
          "verification": "PASS",
          "architecture": "PASS",
          "blast_radius": "PASS",
          "reviewer_defense": "PASS",
          "immune_defenses": "PASS",
      },
      "blockers": blockers or [],
      "non_blocking_observations": nbos or [],
  }
  os.makedirs(state_dir, exist_ok=True)
  with open(
      os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
  ) as fh:
    json.dump(payload, fh, indent=2)


class TestPrepareAndCompleteSyncGates(unittest.TestCase):
  """Slice 2 tests for lib/gates/sync_gates.py, DAG recovery edges, and Makefile synthesis."""

  def test_dag_recovery_edges_include_t40_and_t45_sync_routes(self) -> None:
    """default_config.json and turn_boundary expose T40->T30/T20 and T45->T20 recovery edges."""
    import json
    from lib.guards import turn_boundary as tb

    self.assertIn("T30", tb.VALID_TRANSITIONS["T40"])
    self.assertIn("T20", tb.VALID_TRANSITIONS["T40"])
    self.assertIn("T20", tb.VALID_TRANSITIONS["T45"])

    with open(
        os.path.join(REPO_ROOT, "default_config.json"), "r", encoding="utf-8"
    ) as fh:
      cfg = json.load(fh)
    self.assertIn("T30", cfg["targets"]["T40"]["recoveryNext"])
    self.assertIn("T20", cfg["targets"]["T40"]["recoveryNext"])
    self.assertIn("T20", cfg["targets"]["T45"]["recoveryNext"])

  def test_prepare_sync_rejects_non_pre_t50_targets(self) -> None:
    """prepare-sync fails closed with SYNC_PREPARE_INVALID_TARGET outside T20/T30/T40/T42/T45."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.sync_gates import PrepareSyncRequest, run_prepare_sync_gate

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      state_dir = os.path.join(work_dir, ".workflow", "state")
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T50", target_name="commit", status="ACTIVE")
      )
      out = run_prepare_sync_gate(
          PrepareSyncRequest(repo_root=work_dir, no_fetch=True)
      )
      self.assertFalse(out.ok)
      self.assertIsNotNone(out.failure)
      assert out.failure is not None
      self.assertEqual(out.failure.code, "SYNC_PREPARE_INVALID_TARGET")

  def test_real_git_rebase_conflict_recovery_from_t45_to_t30_and_t20(self) -> None:
    """End-to-end real Git conflict: prepare-sync -> wip(sync): -> rebase -> complete-sync."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.approval_state import ApprovalStateStore
    from lib.gates.sync_gates import (
        CompleteSyncRequest,
        PrepareSyncRequest,
        run_complete_sync_gate,
        run_prepare_sync_gate,
    )
    from lib.sync_state import SyncStateStore

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/425-conflict-sync")

      # Upstream pushes a conflicting edit to README.md on main.
      with open(os.path.join(seed_dir, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("upstream line1\nline2\nline3\n")
      _git(seed_dir, "add", "README.md")
      _git(seed_dir, "commit", "-q", "-m", "chore: upstream conflict edit")
      _git(seed_dir, "push", "-q", "origin", "main")
      _git(work_dir, "fetch", "-q", "origin", "main")

      # Feature branch has uncommitted local edits to README.md at T45 with 1 NBO.
      with open(os.path.join(work_dir, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("local feature line1\nline2\nline3\n")

      state_dir = os.path.join(work_dir, ".workflow", "state")
      _write_minimal_plan(state_dir)
      _write_sample_critic_review(
          state_dir,
          verdict="APPROVED",
          nbos=[
              {
                  "id": "NBO-1",
                  "pillar": "Architecture",
                  "location": "README.md:1",
                  "relationship": "very_related",
                  "disposition": "fix_now",
                  "summary": "Keep upstream header note",
                  "recommended_action": "Merge both header notes",
              },
              {
                  "id": "NBO-2",
                  "pillar": "Intent",
                  "location": "README.md:3",
                  "relationship": "unrelated",
                  "disposition": "dismissed",
                  "summary": "Ignore dismissed item",
                  "recommended_action": "None",
              },
          ],
      )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T45",
              target_name="approved-review",
              previous_target="T40",
              status="ACTIVE",
              ticket_id="GH-425",
              branch="feat/425-conflict-sync",
          )
      )
      ApprovalStateStore(state_dir).record_review_approval(1, "a" * 40)

      # Step 1: prepare-sync captures NBO-1 (skipping dismissed NBO-2) and primes active sync.
      prep = run_prepare_sync_gate(
          PrepareSyncRequest(
              repo_root=work_dir, return_target="T20", no_fetch=True
          )
      )
      self.assertTrue(prep.ok, f"prepare-sync failed: {prep.failure}")
      store = SyncStateStore(state_dir)
      saved = store.load()
      self.assertIsNotNone(saved)
      assert saved is not None
      self.assertTrue(saved.active)
      self.assertEqual(saved.source_target, "T45")
      self.assertEqual(saved.return_target, "T20")
      self.assertEqual(saved.conflicting_files, ("README.md",))
      self.assertEqual(len(saved.pending_actions), 1)
      self.assertEqual(saved.pending_actions[0].id, "NBO-1")

      # Step 2: checkpoint commit and native git rebase hits real conflict markers.
      _git(work_dir, "add", "README.md")
      _git(
          work_dir,
          "commit",
          "-q",
          "-m",
          "wip(sync): checkpoint from T45 before origin/main rebase; circling back to T20",
      )
      reb = _git(work_dir, "rebase", "origin/main", check=False)
      self.assertNotEqual(reb.returncode, 0)

      # Step 3: complete-sync fails closed while rebase is in progress!
      mid = run_complete_sync_gate(
          CompleteSyncRequest(repo_root=work_dir, no_fetch=True)
      )
      self.assertFalse(mid.ok)
      self.assertIsNotNone(mid.failure)
      assert mid.failure is not None
      self.assertEqual(mid.failure.code, "REBASE_IN_PROGRESS")

      # Step 4: resolve conflict markers and finish git rebase --continue.
      with open(os.path.join(work_dir, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("upstream + local feature line1\nline2\nline3\n")
      _git(work_dir, "add", "README.md")
      env = dict(os.environ, GIT_EDITOR="true")
      cont = subprocess.run(
          ["git", "rebase", "--continue"],
          cwd=work_dir,
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(cont.returncode, 0, cont.stderr)

      # Step 5: complete-sync records checkpoint SHA, clears active flag, preserves NBO-1, routes to T20.
      done = run_complete_sync_gate(
          CompleteSyncRequest(repo_root=work_dir, no_fetch=True)
      )
      self.assertTrue(done.ok, f"complete-sync failed: {done.failure}")
      post_sync = store.load()
      self.assertIsNotNone(post_sync)
      assert post_sync is not None
      self.assertFalse(post_sync.active)
      self.assertEqual(len(post_sync.pending_actions), 1)
      self.assertEqual(post_sync.pending_actions[0].id, "NBO-1")
      self.assertEqual(len(post_sync.checkpoint_commits), 1)

      active_after = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(active_after)
      assert active_after is not None
      self.assertEqual(active_after.target, "T20")
      self.assertFalse(ApprovalStateStore(state_dir).load().has_review_approval())

  def test_makefile_synthesis_and_cli_expose_prepare_and_complete_sync(self) -> None:
    """generate_state_makefile and WorkflowGatesScript expose prepare-sync and complete-sync."""
    import io
    import json
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.main_sync import format_upstream_conflict_reflex
    from lib.gates.state_makefile import generate_state_makefile
    from lib.gates.workflow_gates import WorkflowGatesScript

    reflex = format_upstream_conflict_reflex(
        "origin/main", ["README.md"], integration_mode="rebase"
    )
    self.assertIn("prepare-sync", reflex)
    self.assertIn("wip(sync):", reflex)
    self.assertIn("complete-sync", reflex)

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      mk_text = generate_state_makefile(work_dir)
      self.assertIn("prepare-sync:", mk_text)
      self.assertIn("complete-sync:", mk_text)
      self.assertIn("RETURN_TO", mk_text)

      state_dir = os.path.join(work_dir, ".workflow", "state")
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T30",
              target_name="implementation-diff",
              previous_target="T20",
              status="ACTIVE",
              ticket_id="GH-425",
          )
      )
      out_buf = io.StringIO()
      err_buf = io.StringIO()
      rc = WorkflowGatesScript().execute(
          [
              "--repo-root",
              work_dir,
              "prepare-sync",
              "--return-to",
              "T30",
              "--no-fetch",
              "--json",
          ],
          stdout=out_buf,
          stderr=err_buf,
      )
      self.assertEqual(rc, 0, err_buf.getvalue())
      data = json.loads(out_buf.getvalue())
      self.assertTrue(data["ok"])
      self.assertEqual(data["sourceTarget"], "T30")
      self.assertEqual(data["returnTarget"], "T30")


class TestPreToolUseAndTarget5060Hygiene(unittest.TestCase):
  """Slice 3 tests for PreToolUse wip(sync): gating, T50/T60 WIP blocking, and MCP pendingSync."""

  def _valid_commit_msg(self) -> str:
    return (
        "feat(sync): support pre-T50 checkpoint rebase (closes #425)\n\n"
        "Allow operator-approved pre-Target-50 checkpoint commits and rebase sync.\n\n"
        "Files changed:\n"
        "- README.md:\n"
        "  Update documentation line for sync test.\n"
        "  Verifies Target 50 and Target 60 commit hygiene.\n\n"
        "Issue: #425\n"
        "Reviewed-by: adversarial-critic\n"
    )

  def test_pre_tool_guard_gates_wip_sync_commits_and_blocks_wip_push(self) -> None:
    """PreToolUse permits wip(sync): only when active pre-T50 sync exists and blocks git push with WIP."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.pre_tool_guard import evaluate_git_command
    from lib.sync_state import SyncCheckpointState, SyncStateStore

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/425-guard-test")
      state_dir = os.path.join(work_dir, ".workflow", "state")
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T45",
              target_name="approved-review",
              previous_target="T40",
              status="ACTIVE",
              ticket_id="GH-425",
              branch="feat/425-guard-test",
          )
      )
      transcript = os.path.join(tmp, "transcript.jsonl")
      with open(transcript, "w", encoding="utf-8") as fh:
        fh.write('{"type": "USER_INPUT", "content": "sync"}\n')

      wip_cmd = (
          'git commit -m "wip(sync): checkpoint before origin/main rebase;'
          ' circling back to T30"'
      )

      # Without active sync state, wip(sync): commit must be DENIED.
      res_unprimed = evaluate_git_command(
          wip_cmd, has_review=False, state_dir=state_dir, transcript_path=transcript
      )
      self.assertEqual(res_unprimed["decision"], "deny")

      # Activate pre-T50 sync state: wip(sync): commit is now force_ask (operator-approved)!
      store = SyncStateStore(state_dir)
      store.save(
          SyncCheckpointState(
              active=True,
              source_target="T45",
              return_target="T30",
              upstream_ref="origin/main",
          )
      )
      res_primed = evaluate_git_command(
          wip_cmd, has_review=False, state_dir=state_dir, transcript_path=transcript
      )
      self.assertEqual(res_primed["decision"], "force_ask")
      self.assertIn("Sync Checkpoint Gate", res_primed["reason"])

      # Even when active=True, valid non-wip Conventional Commits must be DENIED with SYNC_IN_PROGRESS!
      with open(
          os.path.join(work_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        fh.write(
            '{"forge": {"provider": "github"}, "tracker": {"provider": "github"}}\n'
        )
      valid_msg_file = os.path.join(tmp, "valid_msg.txt")
      with open(valid_msg_file, "w", encoding="utf-8") as fh:
        fh.write(self._valid_commit_msg())
      wip_msg_file = os.path.join(tmp, "wip_msg.txt")
      with open(wip_msg_file, "w", encoding="utf-8") as fh:
        fh.write("wip(sync): file-based checkpoint before rebase\n")

      res_wip_file = evaluate_git_command(
          f'git commit -F "{wip_msg_file}"',
          has_review=False,
          state_dir=state_dir,
          transcript_path=transcript,
      )
      self.assertEqual(res_wip_file["decision"], "force_ask")
      self.assertIn("Sync Checkpoint Gate", res_wip_file["reason"])

      for bad_cmd in (
          f'git commit -F "{valid_msg_file}"',
          'git commit --amend -m "wip(sync): amend blocked"',
          'git commit -e -m "wip(sync): interactive edit blocked"',
          "git commit -C HEAD",
          "git commit -F -",
          f'git commit -m "wip(sync): mixed" -F "{wip_msg_file}"',
      ):
        with self.subTest(blocked_sync_commit=bad_cmd):
          res_bad = evaluate_git_command(
              bad_cmd,
              has_review=False,
              state_dir=state_dir,
              transcript_path=transcript,
          )
          self.assertEqual(res_bad["decision"], "deny")
          self.assertIn("SYNC_IN_PROGRESS", res_bad["reason"])

      # Create a real wip(sync): commit on the branch, then stack a clean commit on top.
      f_path = os.path.join(work_dir, "README.md")
      with open(f_path, "w", encoding="utf-8") as fh:
        fh.write("wip change\n")
      _git(work_dir, "add", "README.md")
      _git(work_dir, "commit", "-q", "-m", "wip(sync): checkpoint before rebase")
      with open(f_path, "w", encoding="utf-8") as fh:
        fh.write("final change\n")
      _git(work_dir, "add", "README.md")
      _git(work_dir, "commit", "-q", "-m", self._valid_commit_msg())

      # Advance state to T60: PreToolUse must DENY git push while buried wip(sync): exists!
      store.save(
          SyncCheckpointState(
              active=False,
              source_target="T45",
              return_target="T30",
              upstream_ref="origin/main",
          )
      )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T60",
              target_name="push",
              previous_target="T50",
              status="ACTIVE",
              ticket_id="GH-425",
              branch="feat/425-guard-test",
          )
      )
      res_push_blocked = evaluate_git_command(
          "git push -u origin feat/425-guard-test",
          has_review=True,
          state_dir=state_dir,
          transcript_path=transcript,
      )
      self.assertEqual(res_push_blocked["decision"], "deny")
      self.assertIn("UNSQUASHED_WIP_SYNC_COMMIT", res_push_blocked["reason"])

      # Soft-reset squash removes wip(sync): and git push returns to Target 60 force_ask.
      _git(work_dir, "reset", "--soft", "origin/main")
      _git(work_dir, "commit", "-q", "-m", self._valid_commit_msg())
      res_push_ok = evaluate_git_command(
          "git push -u origin feat/425-guard-test",
          has_review=True,
          state_dir=state_dir,
          transcript_path=transcript,
      )
      self.assertEqual(res_push_ok["decision"], "force_ask")
      self.assertIn("Target 60 Push Gate", res_push_ok["reason"])

  def test_target50_and_target60_block_unsquashed_wip_and_t90_cleans_up(self) -> None:
    """validate_head_commit, check_post_commit, T45->T50, T50->T60, T60->T70 enforce WIP hygiene."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.approval_state import ApprovalStateStore
    from lib.commit_msg import validate_head_commit
    from lib.gates.commit_gates import check_post_commit
    from lib.gates.state_machine import (
        _finalize_completed_ticket,
        advance_workflow_target_outcome,
    )
    from lib.guards.turn_boundary import mark_gate_human_verified
    from lib.sync_state import SyncCheckpointState, SyncStateStore

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/425-hygiene")
      state_dir = os.path.join(work_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(work_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        fh.write(
            '{"forge": {"provider": "github"}, "tracker": {"provider": "github"}}\n'
        )

      # Stack a wip(sync): commit and a valid Conventional Commit on top.
      f_path = os.path.join(work_dir, "README.md")
      with open(f_path, "w", encoding="utf-8") as fh:
        fh.write("wip content\n")
      _git(work_dir, "add", "README.md")
      _git(work_dir, "commit", "-q", "-m", "wip(sync): pre-rebase save")
      with open(f_path, "w", encoding="utf-8") as fh:
        fh.write("final content\n")
      _git(work_dir, "add", "README.md")
      _git(work_dir, "commit", "-q", "-m", self._valid_commit_msg())

      # Lock approved_tree.txt and 50_commit_msg.txt to match HEAD.
      head_tree = _git(work_dir, "rev-parse", "HEAD^{tree}").stdout.strip()
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(head_tree + "\n")
      with open(
          os.path.join(state_dir, "50_commit_msg.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(self._valid_commit_msg())

      # validate_head_commit and check_post_commit MUST block due to buried wip(sync):!
      head_res = validate_head_commit(work_dir, state_dir=state_dir)
      self.assertFalse(head_res.ok)
      self.assertEqual(head_res.violation_code, "UNSQUASHED_WIP_SYNC_COMMIT")

      post_res = check_post_commit(work_dir)
      self.assertFalse(post_res.ok)
      self.assertIsNotNone(post_res.failure)
      assert post_res.failure is not None
      self.assertEqual(post_res.failure.code, "UNSQUASHED_WIP_SYNC_COMMIT")

      # T45 -> T50 blocks while active sync is unfinished (SYNC_IN_PROGRESS).
      _write_sample_critic_review(state_dir, verdict="APPROVED")
      store = SyncStateStore(state_dir)
      store.save(
          SyncCheckpointState(
              active=True,
              source_target="T45",
              return_target="T30",
              upstream_ref="origin/main",
          )
      )
      blocked_t50 = advance_workflow_target_outcome(
          "T45",
          "T50",
          evidence={"humanReviewApproved": True, "skipMainFetch": True},
          workspace_dir=work_dir,
          state_dir=state_dir,
      )
      self.assertFalse(blocked_t50.ok)
      self.assertIsNotNone(blocked_t50.failure)
      assert blocked_t50.failure is not None
      self.assertEqual(blocked_t50.failure.code, "SYNC_IN_PROGRESS")

      # Once active=False, T45 -> T50 passes with WIP_SYNC_SQUASH_NOTICE!
      store.save(
          SyncCheckpointState(
              active=False,
              source_target="T45",
              return_target="T30",
              upstream_ref="origin/main",
          )
      )
      ok_t50 = advance_workflow_target_outcome(
          "T45",
          "T50",
          evidence={"humanReviewApproved": True, "skipMainFetch": True},
          workspace_dir=work_dir,
          state_dir=state_dir,
      )
      self.assertTrue(ok_t50.ok, ok_t50.message)
      self.assertIn("WIP_SYNC_SQUASH_NOTICE", ok_t50.message)

      # T50 -> T60 blocks while buried wip(sync): remains.
      mark_gate_human_verified(state_dir, "T50")
      ApprovalStateStore(state_dir).record_review_approval(1, head_tree)
      blocked_t60 = advance_workflow_target_outcome(
          "T50",
          "T60",
          evidence={"humanCommitApproved": True, "skipMainFetch": True},
          workspace_dir=work_dir,
          state_dir=state_dir,
      )
      self.assertFalse(blocked_t60.ok)
      self.assertIsNotNone(blocked_t60.failure)
      assert blocked_t60.failure is not None
      self.assertEqual(blocked_t60.failure.code, "UNSQUASHED_WIP_SYNC_COMMIT")

      # T60 -> T70 also blocks while buried wip(sync): remains.
      mark_gate_human_verified(state_dir, "T60")
      blocked_t70 = advance_workflow_target_outcome(
          "T60",
          "T70",
          evidence={"humanPushApproved": True, "skipMainFetch": True},
          workspace_dir=work_dir,
          state_dir=state_dir,
      )
      self.assertFalse(blocked_t70.ok)
      self.assertIsNotNone(blocked_t70.failure)
      assert blocked_t70.failure is not None
      self.assertEqual(blocked_t70.failure.code, "UNSQUASHED_WIP_SYNC_COMMIT")

      # Squash into single final commit: validate_head_commit passes!
      _git(work_dir, "reset", "--soft", "origin/main")
      _git(work_dir, "commit", "-q", "-m", self._valid_commit_msg())
      head_ok = validate_head_commit(work_dir, state_dir=state_dir)
      self.assertTrue(head_ok.ok, head_ok.reason)

      # Target 90 finalize removes pending_review_actions.json.
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="codified-scars-consolidated",
              previous_target="T80",
              status="ACTIVE",
              ticket_id="GH-425",
          )
      )
      _finalize_completed_ticket(state_dir, work_dir, "T80")
      self.assertFalse(store.exists())

  def test_mcp_workflow_get_state_exposes_pending_sync(self) -> None:
    """workflow_get_state surfaces pendingSync summary when pending_review_actions.json exists."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.sync_state import (
        PendingReviewAction,
        SyncCheckpointState,
        SyncStateStore,
    )
    import mcp.server as mcp_server

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      state_dir = os.path.join(work_dir, ".workflow", "state")
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T30",
              target_name="implementation-diff",
              previous_target="T45",
              status="ACTIVE",
              ticket_id="GH-425",
              branch="feat/425-mcp",
          )
      )
      payload_empty = mcp_server._build_workflow_state_payload(work_dir, state_dir)
      self.assertIsNone(payload_empty["pendingSync"])

      SyncStateStore(state_dir).save(
          SyncCheckpointState(
              active=False,
              source_target="T45",
              return_target="T30",
              upstream_ref="origin/main",
              pending_actions=(
                  PendingReviewAction(
                      id="NBO-1",
                      kind="nbo",
                      summary="Fix leftover NBO",
                  ),
              ),
          )
      )
      payload_sync = mcp_server._build_workflow_state_payload(work_dir, state_dir)
      self.assertIsNotNone(payload_sync["pendingSync"])
      self.assertEqual(payload_sync["pendingSync"]["sourceTarget"], "T45")
      self.assertEqual(payload_sync["pendingSync"]["pendingActionsCount"], 1)


class TestGovernanceParityAndDocsSync(unittest.TestCase):
  """Slice 4 tests for governance parity registries and reference manual sync."""

  def test_new_sync_modules_registered_in_all_governance_sets(self) -> None:
    """lib/sync_state.py, lib/gates/sync_gates.py, and pending_review_actions.json are protected."""
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import (
        GOVERNANCE_FILE_RELPATHS,
        STATE_GOVERNANCE_RELPATHS,
    )
    from lib.guards.tdd_guard import CORE_GOVERNANCE_FILES

    for rel in ("lib/sync_state.py", "lib/gates/sync_gates.py"):
      self.assertIn(rel, CORE_GOVERNANCE_FILES)
      self.assertIn(rel, GOVERNANCE_FILE_RELPATHS)
      self.assertIn(rel, HARNESS_INTERNAL_RELPATHS)
    self.assertIn(
        ".workflow/state/pending_review_actions.json", STATE_GOVERNANCE_RELPATHS
    )

  def test_reference_manuals_and_usage_document_pre_t50_sync_workflow(self) -> None:
    """Reference manuals 03, 05, 06 and docs/usage.md document prepare-sync and complete-sync."""
    for rel in (
        "skills/makeflow/references/06_clean_commit_and_pr.md",
        "skills/makeflow/references/05_pre_commit_hygiene.md",
        "skills/makeflow/references/03_tdd_and_code_quality.md",
        "docs/usage.md",
    ):
      with open(os.path.join(REPO_ROOT, rel), "r", encoding="utf-8") as fh:
        text = fh.read()
      self.assertIn("prepare-sync", text, f"Missing prepare-sync in {rel}")
      self.assertIn("complete-sync", text, f"Missing complete-sync in {rel}")


class TestRound1BlockerAndNboRemediations(unittest.TestCase):
  """Regression tests for Round 1 BLOCKER-1..4 and NBO-1..4 (GH-425)."""

  def test_blocker1_complete_sync_turn_boundary_and_t42_approval_guidance(
      self,
  ) -> None:
    """BLOCKER-1: turn_boundary parses complete-sync, enforces T42/T20 gates, and prepare-sync prints APPROVED=1."""
    import io
    import json
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.sync_gates import (
        CompleteSyncRequest,
        PrepareSyncRequest,
        run_complete_sync_gate,
        run_prepare_sync_gate,
    )
    from lib.guards import pre_tool_guard as ptg
    from lib.guards import turn_boundary as tb

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/425-t42-sync")
      state_dir = os.path.join(work_dir, ".workflow", "state")
      _write_minimal_plan(state_dir)
      _write_sample_critic_review(
          state_dir,
          verdict="REJECTED",
          blockers=[
              {
                  "id": "BLOCKER-1",
                  "pillar": "Architecture",
                  "location": "README.md:1",
                  "wound": "Broken invariant",
                  "trap": "Missing check",
                  "diagnostic_invariant": "Must fail closed",
              }
          ],
          nbos=[
              {
                  "id": "NBO-SKIP",
                  "pillar": "Intent",
                  "location": "README.md:2",
                  "relationship": "unrelated",
                  "disposition": "Skip",
                  "summary": "Should be filtered out",
                  "recommended_action": "None",
              },
              {
                  "id": "NBO-APPLY",
                  "pillar": "Intent",
                  "location": "README.md:3",
                  "relationship": "somewhat_related",
                  "disposition": "Apply",
                  "summary": "Keep actionable NBO",
                  "recommended_action": "Fix in T30",
              },
          ],
      )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T42",
              target_name="triaged-blockers",
              previous_target="T40",
              status="ACTIVE",
              ticket_id="GH-425",
              branch="feat/425-t42-sync",
          )
      )
      # Record gate_entry WITHOUT transcriptPath to reproduce BLOCKER-1 deadlock.
      tb.record_gate_entry(state_dir, "T40", "T42", transcript_path="")

      # prepare-sync at T42->T30 prints APPROVED=1 and filters Skip NBO (NBO-3).
      prep = run_prepare_sync_gate(
          PrepareSyncRequest(
              repo_root=work_dir, return_target="T30", no_fetch=True
          )
      )
      self.assertTrue(prep.ok, f"prepare-sync failed: {prep.failure}")
      self.assertIn("APPROVED=1", prep.text_output)
      action_ids = [a["id"] for a in prep.json_payload["pendingActions"]]
      self.assertIn("BLOCKER-1", action_ids)
      self.assertIn("NBO-APPLY", action_ids)
      self.assertNotIn("NBO-SKIP", action_ids)

      # turn_boundary extracts complete-sync from both GNU Make and CLI invocations.
      make_cmd = (
          f"make -f {os.path.join(state_dir, 'Makefile')} complete-sync"
          " RETURN_TO=T30 APPROVED=1"
      )
      adv_make = tb._extract_shell_advance_calls(make_cmd, default_state_dir=state_dir)
      self.assertEqual(len(adv_make), 1)
      self.assertEqual(adv_make[0]["currentTarget"], "T42")
      self.assertEqual(adv_make[0]["nextTarget"], "T30")
      self.assertTrue(adv_make[0]["approved"])
      self.assertFalse(adv_make[0]["fromOmitted"])

      cli_cmd = (
          f"python3 scripts/workflow_gates.py --repo-root {work_dir}"
          " complete-sync --return-to T20"
      )
      adv_cli = tb._extract_shell_advance_calls(cli_cmd, default_state_dir=state_dir)
      self.assertEqual(len(adv_cli), 1)
      self.assertEqual(adv_cli[0]["nextTarget"], "T20")
      self.assertFalse(adv_cli[0]["fromOmitted"])

      # Bundling complete-sync RETURN_TO=T20 with implementation-diff must be DENIED!
      bundle_cmd = (
          f"make -f {os.path.join(state_dir, 'Makefile')} complete-sync"
          " RETURN_TO=T20 && make -f"
          f" {os.path.join(state_dir, 'Makefile')} implementation-diff APPROVED=1"
      )
      bundled_adv = tb._extract_shell_advance_calls(
          bundle_cmd, default_state_dir=state_dir
      )
      violation = tb.classify_bundled_pause_gate_violation(bundled_adv)
      self.assertIsNotNone(violation)

      # PreToolUse without an intervening human USER_INPUT must DENY exiting T42.
      transcript = os.path.join(tmp, "transcript.jsonl")
      t42_digest = (
          "## Target 42: Blocker Digest (Round 1 - VERDICT: REJECTED (1 BLOCKER))\n\n"
          "Full review report: `.workflow/state/40_critic_review.md`\n\n"
          "### 1. Blocker Manifest\n\n"
          "1. **`BLOCKER-1`** (`Architecture`, `README.md:1`)\n"
          "   - **Wound**: Broken invariant.\n"
          "   - **Trap**: Missing check.\n"
          "   - **Diagnostic Invariant**: Must fail closed.\n\n"
          "### 2. Proposed Remediation Strategy\n\n"
          "- **`BLOCKER-1` fix (`SCAR-ARCH-0009`)**: Add failing Red test and guard.\n\n"
          "### 3. Documentation Impact\n\n"
          "- None.\n\n"
          "### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)\n\n"
          "1. **`NBO-APPLY`** (`Intent`, `README.md:3`)\n"
          "   - **Observation**: Keep actionable NBO.\n"
          "   - **Impact & Rationale**: Fix in T30.\n"
          "   - **Scope Relationship**: Somewhat related.\n"
          "   - **Proposed Disposition**: Apply.\n"
      )
      with open(transcript, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "step_index": 0,
                "content": t42_digest,
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {
                            "CommandLine": (
                                f"make -f {os.path.join(state_dir, 'Makefile')}"
                                " triaged-blockers BLOCKERS=1"
                            )
                        },
                    }
                ],
            })
            + "\n"
        )
      payload = {
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": make_cmd},
          },
          "transcriptPath": transcript,
          "workspacePaths": [work_dir],
      }
      deny_out = io.StringIO()
      deny_err = io.StringIO()
      rc_deny = ptg.PreToolGuardScript().execute(
          args=[],
          stdin=io.StringIO(json.dumps(payload)),
          stdout=deny_out,
          stderr=deny_err,
      )
      self.assertEqual(rc_deny, 0, deny_err.getvalue())
      deny_resp = json.loads(deny_out.getvalue())
      self.assertEqual(deny_resp["decision"], "deny", deny_resp)

      # PreToolUse with an intervening human USER_INPUT marks T42 verified and allows complete-sync.
      with open(transcript, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "type": "USER_INPUT",
                "step_index": 1,
                "content": "Approve rebase sync and fix blockers.",
            })
            + "\n"
        )
      out_buf = io.StringIO()
      err_buf = io.StringIO()
      rc = ptg.PreToolGuardScript().execute(
          args=[],
          stdin=io.StringIO(json.dumps(payload)),
          stdout=out_buf,
          stderr=err_buf,
      )
      self.assertEqual(rc, 0, err_buf.getvalue())
      resp = json.loads(out_buf.getvalue())
      self.assertEqual(resp["decision"], "allow", resp)
      # gate_entry.json must now be humanTurnVerified so complete-sync succeeds without transcriptPath!
      entry_after = tb.read_gate_entry(state_dir)
      self.assertIsNotNone(entry_after)
      assert entry_after is not None
      self.assertTrue(entry_after.get("humanTurnVerified"))

      # Without approved=True, T42->T30 fails closed and keeps active=True.
      no_app = run_complete_sync_gate(
          CompleteSyncRequest(
              repo_root=work_dir, return_target="T30", approved=False, no_fetch=True
          )
      )
      self.assertFalse(no_app.ok)

      # With approved=True, T42->T30 succeeds cleanly without transcriptPath!
      ok_t42 = run_complete_sync_gate(
          CompleteSyncRequest(
              repo_root=work_dir, return_target="T30", approved=True, no_fetch=True
          )
      )
      self.assertTrue(ok_t42.ok, f"T42->T30 complete-sync failed: {ok_t42.failure}")
      self.assertEqual(ActiveStateStore(state_dir).load().target, "T30")

  def test_blocker3_sync_in_progress_blocks_all_forward_transitions(self) -> None:
    """BLOCKER-3: active=True blocks T30->T40, T40->T42, and T40->T45 before review locks."""
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.sync_state import SyncCheckpointState, SyncStateStore

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      state_dir = os.path.join(work_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      SyncStateStore(state_dir).save(
          SyncCheckpointState(
              active=True,
              source_target="T30",
              return_target="T30",
              upstream_ref="origin/main",
          )
      )
      for src, dst, extra in (
          ("T30", "T40", {}),
          ("T40", "T42", {"blockersCount": 1}),
          ("T40", "T45", {"blockersCount": 0}),
      ):
        with self.subTest(transition=f"{src}->{dst}"):
          out = advance_workflow_target_outcome(
              src,
              dst,
              evidence={"skipMainFetch": True, **extra},
              workspace_dir=work_dir,
              state_dir=state_dir,
          )
          self.assertFalse(out.ok)
          self.assertIsNotNone(out.failure)
          assert out.failure is not None
          self.assertEqual(out.failure.code, "SYNC_IN_PROGRESS")

  def test_blocker4_and_nbo1_nbo4_sync_gate_boundaries_and_amend_recovery(
      self,
  ) -> None:
    """BLOCKER-4, NBO-1, NBO-4: signature cleanliness, T30/T40 routes, error codes, status fail-closed, and --amend."""
    import inspect
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.commit_msg import validate_head_commit
    from lib.gates.sync_gates import (
        CompleteSyncRequest,
        PrepareSyncRequest,
        run_complete_sync_gate,
        run_prepare_sync_gate,
    )
    from lib.sync_state import SyncCheckpointState, SyncStateStore

    # BLOCKER-4: run_prepare_sync_gate does not expose a dead git_runner parameter.
    self.assertNotIn("git_runner", inspect.signature(run_prepare_sync_gate).parameters)

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/425-boundaries")
      state_dir = os.path.join(work_dir, ".workflow", "state")
      _write_minimal_plan(state_dir)

      # SYNC_NOT_ACTIVE when complete-sync runs without prepare-sync.
      out_inactive = run_complete_sync_gate(
          CompleteSyncRequest(repo_root=work_dir, no_fetch=True)
      )
      self.assertFalse(out_inactive.ok)
      self.assertEqual(out_inactive.failure.code, "SYNC_NOT_ACTIVE")

      # prepare-sync validation error paths: invalid RETURN_TO, bad ACTIONS_JSON, missing ACTIONS_FILE.
      ActiveStateStore(state_dir).save(
          ActiveTargetState(target="T30", target_name="implementation-diff", status="ACTIVE")
      )
      out_bad_ret = run_prepare_sync_gate(
          PrepareSyncRequest(repo_root=work_dir, return_target="T60", no_fetch=True)
      )
      self.assertFalse(out_bad_ret.ok)
      self.assertEqual(out_bad_ret.failure.code, "INVALID_SYNC_RETURN_TARGET")

      out_bad_json = run_prepare_sync_gate(
          PrepareSyncRequest(repo_root=work_dir, actions_json="{bad", no_fetch=True)
      )
      self.assertFalse(out_bad_json.ok)
      self.assertEqual(out_bad_json.failure.code, "INVALID_PENDING_REVIEW_ACTIONS")

      out_missing_file = run_prepare_sync_gate(
          PrepareSyncRequest(
              repo_root=work_dir, actions_file="nonexistent.json", no_fetch=True
          )
      )
      self.assertFalse(out_missing_file.ok)
      self.assertEqual(out_missing_file.failure.code, "INVALID_PENDING_REVIEW_ACTIONS")

      # NBO-4: git status --porcelain failure fails closed with GIT_STATUS_CHECK_FAILED.
      SyncStateStore(state_dir).save(
          SyncCheckpointState(active=True, source_target="T30", return_target="T30")
      )

      def _failing_status_git(*args):
        if args[:2] == ("status", "--porcelain"):
          return subprocess.CompletedProcess(args, 128, stdout="", stderr="index corrupt")
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="")

      out_status_err = run_complete_sync_gate(
          CompleteSyncRequest(repo_root=work_dir, no_fetch=True),
          git_runner=_failing_status_git,
      )
      self.assertFalse(out_status_err.ok)
      self.assertEqual(out_status_err.failure.code, "GIT_STATUS_CHECK_FAILED")

      # UNRESOLVED_MERGE_CONFLICTS fails closed via injected status output.
      def _unmerged_git(*args):
        if args[:2] == ("status", "--porcelain"):
          return subprocess.CompletedProcess(args, 0, stdout="UU README.md\n", stderr="")
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="")

      out_unmerged = run_complete_sync_gate(
          CompleteSyncRequest(repo_root=work_dir, no_fetch=True),
          git_runner=_unmerged_git,
      )
      self.assertFalse(out_unmerged.ok)
      self.assertEqual(out_unmerged.failure.code, "UNRESOLVED_MERGE_CONFLICTS")

      # T30 -> T30, T40 -> T30, and T40 -> T20 complete-sync routes succeed.
      for src_t, dst_t in (("T30", "T30"), ("T40", "T30"), ("T40", "T20")):
        with self.subTest(route=f"{src_t}->{dst_t}"):
          ActiveStateStore(state_dir).save(
              ActiveTargetState(
                  target=src_t,
                  target_name="implementation-diff" if src_t == "T30" else "adversarial-review",
                  status="ACTIVE",
              )
          )
          SyncStateStore(state_dir).save(
              SyncCheckpointState(active=True, source_target=src_t, return_target=dst_t)
          )
          res_route = run_complete_sync_gate(
              CompleteSyncRequest(repo_root=work_dir, return_target=dst_t, no_fetch=True)
          )
          self.assertTrue(res_route.ok, f"Failed {src_t}->{dst_t}: {res_route.failure}")
          self.assertEqual(ActiveStateStore(state_dir).load().target, dst_t)

      # Single-commit git commit --amend recovery at Target 50 clears UNSQUASHED_WIP_SYNC_COMMIT.
      with open(
          os.path.join(work_dir, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        fh.write('{"forge": {"provider": "github"}, "tracker": {"provider": "github"}}\n')
      with open(os.path.join(work_dir, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("single checkpoint edit\n")
      _git(work_dir, "add", "README.md")
      _git(work_dir, "commit", "-q", "-m", "wip(sync): single checkpoint")
      valid_msg = (
          "feat(sync): finalize single commit (closes #425)\n\n"
          "Amend temporary wip(sync) checkpoint into one reviewed commit.\n\n"
          "Files changed:\n"
          "- README.md:\n"
          "  Update readme text.\n"
          "  Verifies single-commit amend recovery.\n\n"
          "Issue: #425\n"
          "Reviewed-by: adversarial-critic\n"
      )
      msg_path = os.path.join(state_dir, "50_commit_msg.txt")
      with open(msg_path, "w", encoding="utf-8") as fh:
        fh.write(valid_msg)
      tree_sha = _git(work_dir, "rev-parse", "HEAD^{tree}").stdout.strip()
      with open(os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8") as fh:
        fh.write(tree_sha + "\n")

      self.assertEqual(
          validate_head_commit(work_dir, state_dir=state_dir).violation_code,
          "UNSQUASHED_WIP_SYNC_COMMIT",
      )
      _git(work_dir, "commit", "--amend", "-q", "-F", msg_path)
      amended_res = validate_head_commit(work_dir, state_dir=state_dir)
      self.assertTrue(amended_res.ok, amended_res.reason)


if __name__ == "__main__":
  unittest.main()

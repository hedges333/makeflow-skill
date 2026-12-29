#!/usr/bin/env python3
"""Hermetic unit tests for Target 30 verify-regression sync and T20 prepare-sync (GH-702).

Covers:
- ``sync.autoFastForwardBeforeRegression`` and
  ``sync.trialMergeBeforeRegressionOnSkip`` config defaults, normalization,
  cascade, and ``MAKEFILE_WORKFLOW_SYNC_*`` environment overrides.
- ``PRE_T50_SYNC_TARGETS`` support for ``T20``, ``prepare-sync`` /
  ``complete-sync`` from ``T20``, and ``MAIN_SYNC_NOTICE`` / skip guidance.
- Disjoint ``BEHIND_CLEAN`` safe auto fast-forward before ``verify-regression``.
- Ephemeral detached worktree trial-merge fallback for overlapping dirty files
  and ``ahead_count > 0``, logical conflict detection, ``CONFLICT``
  ``SCAR-GIT-0020`` preservation, receipt metadata sealing, and ``NO_REMOTE`` /
  ``UP_TO_DATE`` no-ops.
"""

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

_MODULE_HOST_LOCK_TMPDIR = None
_MODULE_HOST_LOCK_PATCH = None


def setUpModule() -> None:
  """Isolates WORKFLOW_HOST_LOCK_DIR per test module run (GH-705, SCAR-TEST-0045)."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  _MODULE_HOST_LOCK_TMPDIR = tempfile.TemporaryDirectory(
      prefix="makeflow-sync-host-lock-"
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


class TestSyncRegressionConfig(unittest.TestCase):
  """Slice 1 tests for sync.autoFastForwardBeforeRegression and trialMergeBeforeRegressionOnSkip."""

  def test_default_sync_config_manifests_and_exports(self) -> None:
    """default_config.json, config.json.example, and lib.config expose new sync defaults."""
    import lib.config as cfg_pkg
    from lib.config import (
        DEFAULT_SYNC_AUTO_FF_BEFORE_REGRESSION,
        DEFAULT_SYNC_TRIAL_MERGE_BEFORE_REGRESSION,
        DEFAULT_WORKFLOW_CONFIG,
        SYNC_BOOL_ENV_MAPPINGS,
        load_default_config,
    )

    self.assertIs(DEFAULT_SYNC_AUTO_FF_BEFORE_REGRESSION, True)
    self.assertIs(DEFAULT_SYNC_TRIAL_MERGE_BEFORE_REGRESSION, True)
    self.assertEqual(
        SYNC_BOOL_ENV_MAPPINGS,
        {
            "MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION": (
                "autoFastForwardBeforeRegression"
            ),
            "MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION": (
                "trialMergeBeforeRegressionOnSkip"
            ),
        },
    )
    self.assertTrue(hasattr(cfg_pkg, "_apply_sync_env_overrides"))

    expected = {
        "deterministicArtifacts": [],
        "autoFastForwardBeforeRegression": True,
        "trialMergeBeforeRegressionOnSkip": True,
    }
    self.assertEqual(DEFAULT_WORKFLOW_CONFIG.get("sync"), expected)
    self.assertEqual(load_default_config().get("sync"), expected)

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      sync_values = {
          k: v
          for k, v in (data.get("sync") or {}).items()
          if not k.startswith("$comment")
      }
      self.assertEqual(sync_values, expected, f"Mismatch in {rel_path}")

  def test_normalize_sync_config_handles_booleans_and_invalid_types(self) -> None:
    """_normalize_sync_config accepts booleans and falls back to True on invalid values."""
    from lib.config.normalizers import _normalize_sync_config

    self.assertEqual(
        _normalize_sync_config(None),
        {
            "deterministicArtifacts": [],
            "autoFastForwardBeforeRegression": True,
            "trialMergeBeforeRegressionOnSkip": True,
        },
    )
    self.assertEqual(
        _normalize_sync_config({
            "autoFastForwardBeforeRegression": False,
            "trialMergeBeforeRegressionOnSkip": False,
        }),
        {
            "deterministicArtifacts": [],
            "autoFastForwardBeforeRegression": False,
            "trialMergeBeforeRegressionOnSkip": False,
        },
    )
    self.assertEqual(
        _normalize_sync_config({
            "autoFastForwardBeforeRegression": "false",
            "trialMergeBeforeRegressionOnSkip": 0,
        }),
        {
            "deterministicArtifacts": [],
            "autoFastForwardBeforeRegression": True,
            "trialMergeBeforeRegressionOnSkip": True,
        },
    )

  def test_workflow_config_loader_cascades_and_applies_sync_env_overrides(
      self,
  ) -> None:
    """WorkflowConfigLoader cascades sync toggles and applies MAKEFILE_WORKFLOW_SYNC_* env vars."""
    from lib.config.agent_paths import PathContext
    from lib.config.loader import WorkflowConfigLoader

    with tempfile.TemporaryDirectory() as tmpdir:
      home = os.path.join(tmpdir, "home")
      ws = os.path.join(tmpdir, "ws")
      os.makedirs(home)
      os.makedirs(os.path.join(ws, ".workflow"))

      with open(
          os.path.join(ws, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "sync": {
                    "autoFastForwardBeforeRegression": False,
                    "trialMergeBeforeRegressionOnSkip": True,
                }
            },
            fh,
        )

      ctx = PathContext(workspace_dir=ws, home_dir=home, agent="gemini")
      loader = WorkflowConfigLoader(context=ctx, env={})
      resolved = loader.resolve_workflow_config()
      hook_cfg, _ = loader.get_workflow_config([ws])
      self.assertIs(resolved["sync"]["autoFastForwardBeforeRegression"], False)
      self.assertIs(resolved["sync"]["trialMergeBeforeRegressionOnSkip"], True)
      self.assertEqual(hook_cfg["sync"], resolved["sync"])

      env_loader = WorkflowConfigLoader(
          context=ctx,
          env={
              "MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION": "true",
              "MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION": "0",
          },
      )
      env_resolved = env_loader.resolve_workflow_config()
      env_hook, env_source = env_loader.get_workflow_config([ws])
      self.assertIs(
          env_resolved["sync"]["autoFastForwardBeforeRegression"], True
      )
      self.assertIs(
          env_resolved["sync"]["trialMergeBeforeRegressionOnSkip"], False
      )
      self.assertEqual(env_hook["sync"], env_resolved["sync"])
      self.assertIn(
          "MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION=True",
          env_resolved["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION=False",
          env_resolved["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION",
          env_source or "",
      )

      # Invalid env strings are ignored without overriding config values.
      bad_env_loader = WorkflowConfigLoader(
          context=ctx,
          env={
              "MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION": "maybe",
              "MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION": "nope",
          },
      )
      bad_resolved = bad_env_loader.resolve_workflow_config()
      self.assertIs(
          bad_resolved["sync"]["autoFastForwardBeforeRegression"], False
      )
      self.assertIs(
          bad_resolved["sync"]["trialMergeBeforeRegressionOnSkip"], True
      )
      self.assertEqual(bad_resolved["envOverrides"], [])


def _git(
    repo_dir: str, *args: str, check: bool = True
) -> subprocess.CompletedProcess:
  """Runs a Git command inside an isolated temporary repository."""
  return subprocess.run(
      ["git", *args],
      cwd=repo_dir,
      capture_output=True,
      text=True,
      errors="replace",
      check=check,
  )


def _write_file(path: str, content: str) -> None:
  """Writes UTF-8 text to path, creating parent directories as needed."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    fh.write(content)


def _init_repo_with_origin(tmp_dir: str) -> tuple:
  """Creates an isolated workspace clone backed by a local bare origin remote."""
  bare_dir = os.path.join(tmp_dir, "origin.git")
  os.makedirs(bare_dir, exist_ok=True)
  _git(bare_dir, "init", "-q", "--bare")

  seed_dir = os.path.join(tmp_dir, "seed")
  os.makedirs(seed_dir, exist_ok=True)
  _git(seed_dir, "init", "-q", "-b", "main")
  _git(seed_dir, "config", "user.email", "test@example.com")
  _git(seed_dir, "config", "user.name", "Test User")
  _git(seed_dir, "config", "commit.gpgsign", "false")
  _write_file(os.path.join(seed_dir, "README.md"), "line1\nline2\nline3\n")
  _git(seed_dir, "add", "README.md")
  _git(seed_dir, "commit", "-q", "-m", "chore: initial commit")
  _git(seed_dir, "remote", "add", "origin", bare_dir)
  _git(seed_dir, "push", "-q", "-u", "origin", "main")
  _git(bare_dir, "symbolic-ref", "HEAD", "refs/heads/main")

  work_dir = os.path.join(tmp_dir, "work")
  _git(tmp_dir, "clone", "-q", bare_dir, work_dir)
  _git(work_dir, "config", "user.email", "test@example.com")
  _git(work_dir, "config", "user.name", "Test User")
  _git(work_dir, "config", "commit.gpgsign", "false")
  _write_file(
      os.path.join(work_dir, ".git", "info", "exclude"),
      ".workflow/state/\n",
  )
  return bare_dir, seed_dir, work_dir


def _write_minimal_plan(state_dir: str, ticket_id: str = "GH-702") -> None:
  """Writes a minimal valid canonical 8-section 20_plan.md into state_dir."""
  plan_text = (
      f"# Target 20 Implementation Plan: {ticket_id}\n\n"
      "## 1. Problem Statement and Root Cause Summary\n"
      "Support T20 prepare-sync and pre-regression sync.\n\n"
      "## 2. BDD Discovery and Acceptance Criteria\n"
      "Given a dirty working tree at T20\n"
      "When prepare-sync runs\n"
      "Then stash-free checkpoint rebase succeeds.\n\n"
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
      "- `skills/makeflow/references/03_tdd_and_code_quality.md`\n"
  )
  _write_file(os.path.join(state_dir, "20_plan.md"), plan_text)


class TestT20PrepareSyncAndNotices(unittest.TestCase):
  """Slice 2 tests for T20 prepare-sync/complete-sync and MAIN_SYNC_NOTICE guidance."""

  def test_pre_t50_sync_targets_includes_t20_and_authorizes_checkpoint(
      self,
  ) -> None:
    """PRE_T50_SYNC_TARGETS includes T20 and SyncCheckpointState authorizes T20 wip(sync)."""
    from lib.sync_state import PRE_T50_SYNC_TARGETS, SyncCheckpointState

    self.assertIn("T20", PRE_T50_SYNC_TARGETS)
    t20_state = SyncCheckpointState(
        active=True, source_target="T20", return_target="T20"
    )
    self.assertTrue(t20_state.is_checkpoint_commit_authorized())

  def test_t20_prepare_sync_wip_commit_rebase_and_complete_sync_to_t20_and_t30(
      self,
  ) -> None:
    """T20 prepare-sync -> wip(sync): -> rebase -> complete-sync succeeds for T20 and APPROVED=1 T30."""
    import io
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.gates.sync_gates import (
        CompleteSyncRequest,
        PrepareSyncRequest,
        run_complete_sync_gate,
        run_prepare_sync_gate,
    )
    from lib.guards import pre_tool_guard as ptg
    from lib.guards import turn_boundary as tb
    from lib.sync_state import SyncStateStore

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-t20-sync")

      # Upstream edits line 3 of README.md cleanly (non-conflicting hunk).
      _write_file(
          os.path.join(seed_dir, "README.md"),
          "line1\nline2\nupstream_line3\n",
      )
      _git(seed_dir, "add", "README.md")
      _git(seed_dir, "commit", "-q", "-m", "chore: upstream hub edit")
      _git(seed_dir, "push", "-q", "origin", "main")
      _git(work_dir, "fetch", "-q", "origin", "main")

      # Dirty uncommitted Round 1 edit on line 1 of the same hub file at T20.
      _write_file(
          os.path.join(work_dir, "README.md"),
          "local_line1\nline2\nline3\n",
      )
      state_dir = os.path.join(work_dir, ".workflow", "state")
      _write_minimal_plan(state_dir)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T20",
              target_name="approved-plan",
              previous_target="T15",
              status="ACTIVE",
              ticket_id="GH-702",
              branch="feat/702-t20-sync",
          )
      )
      tb.record_gate_entry(state_dir, "T15", "T20", transcript_path="")

      # 1. prepare-sync from T20 defaults return_target to T20.
      prep = run_prepare_sync_gate(
          PrepareSyncRequest(repo_root=work_dir, no_fetch=True)
      )
      self.assertTrue(prep.ok, f"prepare-sync from T20 failed: {prep.failure}")
      saved = SyncStateStore(state_dir).load()
      self.assertIsNotNone(saved)
      assert saved is not None
      self.assertTrue(saved.active)
      self.assertEqual(saved.source_target, "T20")
      self.assertEqual(saved.return_target, "T20")

      # 2. Direct T20 -> T30 transition while sync is active is blocked by SYNC_IN_PROGRESS.
      blocked_fwd = advance_workflow_target_outcome(
          "T20",
          "T30",
          evidence={"humanPlanApproved": True, "skipMainFetch": True},
          workspace_dir=work_dir,
          state_dir=state_dir,
      )
      self.assertFalse(blocked_fwd.ok)
      self.assertIsNotNone(blocked_fwd.failure)
      assert blocked_fwd.failure is not None
      self.assertEqual(blocked_fwd.failure.code, "SYNC_IN_PROGRESS")

      # 3. PreToolUse permits wip(sync): checkpoint commit at T20 with force_ask.
      from unittest import mock

      ckpt_cmd = (
          'git commit -m "wip(sync): checkpoint from T20 before origin/main'
          ' rebase; circling back to T20"'
      )
      out_buf = io.StringIO()
      err_buf = io.StringIO()
      with mock.patch.dict(os.environ, {"MAKEFLOW_DISABLE_ALERTS": "1"}):
        rc = ptg.PreToolGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": ckpt_cmd},
                    },
                    "workspacePaths": [work_dir],
                })
            ),
            stdout=out_buf,
            stderr=err_buf,
        )
      self.assertEqual(rc, 0, err_buf.getvalue())
      resp = json.loads(out_buf.getvalue())
      self.assertEqual(resp["decision"], "force_ask", resp)

      # 4. Stage, checkpoint commit, rebase cleanly, and complete-sync -> T20.
      _git(work_dir, "add", "README.md")
      _git(
          work_dir,
          "commit",
          "-q",
          "-m",
          "wip(sync): checkpoint from T20 before origin/main rebase; circling back to T20",
      )
      _git(work_dir, "rebase", "-q", "origin/main")

      done_t20 = run_complete_sync_gate(
          CompleteSyncRequest(repo_root=work_dir, no_fetch=True)
      )
      self.assertTrue(done_t20.ok, f"complete-sync T20->T20 failed: {done_t20.failure}")
      self.assertEqual(ActiveStateStore(state_dir).load().target, "T20")
      with open(os.path.join(work_dir, "README.md"), "r", encoding="utf-8") as fh:
        merged_readme = fh.read()
      self.assertIn("local_line1", merged_readme)
      self.assertIn("upstream_line3", merged_readme)

      # 5. prepare-sync RETURN_TO=T30 at T20 prints APPROVED=1 and requires approval on complete-sync.
      prep_t30 = run_prepare_sync_gate(
          PrepareSyncRequest(
              repo_root=work_dir, return_target="T30", no_fetch=True
          )
      )
      self.assertTrue(prep_t30.ok, prep_t30.failure)
      self.assertIn("APPROVED=1", prep_t30.text_output)

      tb.mark_gate_human_verified(state_dir, "T20")
      no_app = run_complete_sync_gate(
          CompleteSyncRequest(
              repo_root=work_dir,
              return_target="T30",
              approved=False,
              no_fetch=True,
          )
      )
      self.assertFalse(no_app.ok)
      self.assertIsNotNone(no_app.failure)
      assert no_app.failure is not None
      self.assertEqual(no_app.failure.code, "INVALID_TARGET_TRANSITION")
      self.assertIn("humanPlanApproved", no_app.failure.trigger)
      # Failed transition rolls active back to True so operator can retry cleanly.
      rolled_back = SyncStateStore(state_dir).load()
      self.assertIsNotNone(rolled_back)
      assert rolled_back is not None
      self.assertTrue(rolled_back.active)
      ok_t30 = run_complete_sync_gate(
          CompleteSyncRequest(
              repo_root=work_dir,
              return_target="T30",
              approved=True,
              no_fetch=True,
          )
      )
      self.assertTrue(ok_t30.ok, f"complete-sync T20->T30 failed: {ok_t30.failure}")
      self.assertEqual(ActiveStateStore(state_dir).load().target, "T30")

  def test_main_sync_notice_surfaces_prepare_sync_for_dirty_overlapping_trees(
      self,
  ) -> None:
    """MAIN_SYNC_NOTICE in state_machine and main_sync guides agents to prepare-sync."""
    from lib.gates.main_sync import evaluate_main_sync_gate
    from lib.gates.state_machine import _format_behind_clean_notice

    for nxt in ("T15", "T20", "T30", "T40"):
      notice = _format_behind_clean_notice("T15", nxt, "origin/main", 2)
      self.assertIn("MAIN_SYNC_NOTICE:", notice)
      self.assertIn("prepare-sync", notice)
      self.assertIn("SCAR-GIT-0031", notice)

    dec = evaluate_main_sync_gate({
        "status": "BEHIND_CLEAN",
        "upstream_ref": "origin/main",
        "behind_count": 3,
        "conflicting_files": [],
    })
    self.assertTrue(dec.ok)
    self.assertIn("MAIN_SYNC_NOTICE:", dec.notice)
    self.assertIn("prepare-sync", dec.notice)


def _seed_state_makefile(repo_dir: str) -> None:
  """Writes canonical .workflow/state/Makefile into repo_dir for verify-regression."""
  from lib.gates.state_makefile import generate_state_makefile

  _write_file(
      os.path.join(repo_dir, ".workflow", "state", "Makefile"),
      generate_state_makefile(repo_dir),
  )


class TestDisjointFastForwardAndConflictPreservation(unittest.TestCase):
  """Slice 3 tests for Target 30 disjoint auto fast-forward, CONFLICT preservation, and receipt sealing."""

  def test_disjoint_behind_clean_auto_fast_forwards_and_seals_post_ff_tree(
      self,
  ) -> None:
    """Disjoint BEHIND_CLEAN with ahead_count==0 fast-forwards HEAD, keeps dirty edits, and seals receipt."""
    import shlex
    from lib.guards.regression_gate import (
        DEFAULT_REGRESSION_RECEIPT_REL,
        compute_working_tree_hash,
        format_regression_success_summary,
        run_verify_regression,
        verify_regression_receipt,
    )

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-disjoint-ff")
      _seed_state_makefile(work_dir)
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      # Upstream adds a new file helper.py with EXPECTED=2.
      _write_file(os.path.join(seed_dir, "helper.py"), "EXPECTED = 2\n")
      _git(seed_dir, "add", "helper.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: add helper v2")
      _git(seed_dir, "push", "-q", "origin", "main")
      upstream_sha = _git(seed_dir, "rev-parse", "HEAD").stdout.strip()

      # Local workspace has disjoint uncommitted edits in feature.py (untracked) and README.md (not touched upstream).
      _write_file(os.path.join(work_dir, "feature.py"), "LOCAL = 42\n")
      _write_file(os.path.join(work_dir, "README.md"), "local_readme\n")

      check_cmd = (
          f"{shlex.quote(sys.executable)} -c "
          "\"import helper, feature; assert helper.EXPECTED == 2 and feature.LOCAL == 42\""
      )
      ok, receipt = run_verify_regression(work_dir, explicit_cmd=check_cmd)
      self.assertTrue(ok, f"Expected disjoint FF verify-regression to pass: {receipt}")

      new_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()
      self.assertEqual(new_head, upstream_sha)
      self.assertNotEqual(old_head, new_head)
      self.assertEqual(receipt["head_sha"], upstream_sha)
      self.assertEqual(receipt["tree_hash"], compute_working_tree_hash(work_dir))
      self.assertIs(receipt["fast_forward_synced"], True)
      self.assertEqual(receipt["previous_head_sha"], old_head)
      self.assertEqual(receipt["synced_head_sha"], upstream_sha)
      self.assertEqual(receipt["upstream_ref"], "origin/main")
      self.assertIsNone(receipt["fast_forward_skip_reason"])
      self.assertIs(receipt["trial_merge_verified"], False)
      self.assertIsNone(receipt["trial_merge_upstream_sha"])

      # Uncommitted edits are preserved intact.
      with open(os.path.join(work_dir, "README.md"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "local_readme\n")
      with open(os.path.join(work_dir, "feature.py"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "LOCAL = 42\n")

      # Receipt verifies cleanly, and tampering sync metadata fails seal verification.
      ok_v, verified = verify_regression_receipt(work_dir)
      self.assertTrue(ok_v, verified)
      summary = format_regression_success_summary(receipt)
      self.assertIn("MAIN_SYNC_FAST_FORWARD", summary)

      receipt_path = os.path.join(work_dir, DEFAULT_REGRESSION_RECEIPT_REL)
      tampered = dict(receipt)
      tampered["fast_forward_synced"] = False
      _write_file(receipt_path, json.dumps(tampered, indent=2) + "\n")
      ok_bad, bad_payload = verify_regression_receipt(work_dir)
      self.assertFalse(ok_bad)
      self.assertEqual(bad_payload["code"], "REGRESSION_RECEIPT_TAMPERED")

  def test_disjoint_logical_conflict_fails_immediately_in_target_30(
      self,
  ) -> None:
    """Disjoint upstream signature break fails verify-regression immediately after FF."""
    import shlex
    from lib.guards.regression_gate import (
        DEFAULT_REGRESSION_RECEIPT_REL,
        run_verify_regression,
    )

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _write_file(os.path.join(seed_dir, "api.py"), "def greet(): return 'v1'\n")
      _git(seed_dir, "add", "api.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: api v1")
      _git(seed_dir, "push", "-q", "origin", "main")
      _git(work_dir, "pull", "-q", "--ff-only")
      _git(work_dir, "checkout", "-q", "-b", "feat/702-disjoint-logical")
      _seed_state_makefile(work_dir)

      # Upstream changes api.greet() signature to require an argument.
      _write_file(os.path.join(seed_dir, "api.py"), "def greet(name): return name\n")
      _git(seed_dir, "add", "api.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: require name in greet")
      _git(seed_dir, "push", "-q", "origin", "main")

      # Local test in a separate file calls api.greet() with zero args.
      _write_file(
          os.path.join(work_dir, "consumer.py"),
          "import api\nassert api.greet() == 'v1'\n",
      )
      cmd = f"{shlex.quote(sys.executable)} consumer.py"
      ok, payload = run_verify_regression(work_dir, explicit_cmd=cmd)
      self.assertFalse(ok)
      self.assertEqual(payload["code"], "REGRESSION_SUITE_FAILED")
      self.assertFalse(
          os.path.exists(os.path.join(work_dir, DEFAULT_REGRESSION_RECEIPT_REL))
      )

  def test_conflict_status_preserves_scar_git_0020_without_ff_or_trial_merge(
      self,
  ) -> None:
    """status==CONFLICT fails with SCAR-GIT-0020 UPSTREAM_MAIN_CONFLICT without mutating HEAD."""
    from lib.guards.regression_gate import run_verify_regression

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-conflict")
      _seed_state_makefile(work_dir)
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      # Upstream and local both edit line 1 of README.md differently.
      _write_file(os.path.join(seed_dir, "README.md"), "upstream_conflict\nline2\nline3\n")
      _git(seed_dir, "add", "README.md")
      _git(seed_dir, "commit", "-q", "-m", "chore: upstream line1")
      _git(seed_dir, "push", "-q", "origin", "main")

      _write_file(os.path.join(work_dir, "README.md"), "local_conflict\nline2\nline3\n")
      ok, payload = run_verify_regression(work_dir, explicit_cmd="true")
      self.assertFalse(ok)
      self.assertEqual(payload["scar_id"], "GIT-0020")
      self.assertEqual(payload["code"], "UPSTREAM_MAIN_CONFLICT")
      self.assertIn("prepare-sync", payload["reflex"])
      self.assertEqual(_git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head)

  def test_no_remote_up_to_date_and_disabled_auto_ff_noops_and_skip_notice(
      self,
  ) -> None:
    """NO_REMOTE, UP_TO_DATE, and disabled autoFF/trialMerge behave cleanly with prepare-sync notice."""
    from lib.guards.regression_gate import (
        format_regression_success_summary,
        run_verify_regression,
    )

    # 1. NO_REMOTE repo
    with tempfile.TemporaryDirectory() as no_remote_dir:
      _git(no_remote_dir, "init", "-q", "-b", "main")
      _git(no_remote_dir, "config", "user.email", "test@example.com")
      _git(no_remote_dir, "config", "user.name", "Test User")
      _git(no_remote_dir, "config", "commit.gpgsign", "false")
      _write_file(os.path.join(no_remote_dir, "README.md"), "hello\n")
      _git(no_remote_dir, "add", "README.md")
      _git(no_remote_dir, "commit", "-q", "-m", "chore: init")
      _write_file(
          os.path.join(no_remote_dir, ".git", "info", "exclude"),
          ".workflow/state/\n",
      )
      _seed_state_makefile(no_remote_dir)

      ok_nr, rec_nr = run_verify_regression(no_remote_dir, explicit_cmd="true")
      self.assertTrue(ok_nr, rec_nr)
      self.assertNotIn("fast_forward_synced", rec_nr)
      self.assertNotIn("trial_merge_verified", rec_nr)
      self.assertEqual(
          format_regression_success_summary(rec_nr), "Regression verified."
      )

    # 2. UP_TO_DATE and disabled config toggles
    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-toggles")
      _seed_state_makefile(work_dir)

      ok_up, rec_up = run_verify_regression(work_dir, explicit_cmd="true")
      self.assertTrue(ok_up, rec_up)
      self.assertIs(rec_up["fast_forward_synced"], False)
      self.assertIsNone(rec_up["fast_forward_skip_reason"])
      self.assertIs(rec_up["trial_merge_verified"], False)
      self.assertEqual(rec_up["upstream_ref"], "origin/main")

      # Advance origin/main cleanly while disabling both autoFF and trialMerge.
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()
      _write_file(os.path.join(seed_dir, "upstream_only.txt"), "new\n")
      _git(seed_dir, "add", "upstream_only.txt")
      _git(seed_dir, "commit", "-q", "-m", "chore: upstream advance")
      _git(seed_dir, "push", "-q", "origin", "main")
      _write_file(
          os.path.join(work_dir, ".workflow", "config.json"),
          json.dumps({
              "sync": {
                  "autoFastForwardBeforeRegression": False,
                  "trialMergeBeforeRegressionOnSkip": False,
              }
          }),
      )
      ok_dis, rec_dis = run_verify_regression(work_dir, explicit_cmd="true")
      self.assertTrue(ok_dis, rec_dis)
      self.assertEqual(_git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head)
      self.assertIs(rec_dis["fast_forward_synced"], False)
      self.assertEqual(rec_dis["fast_forward_skip_reason"], "disabled_by_config")
      self.assertIs(rec_dis["trial_merge_verified"], False)
      skip_summary = format_regression_success_summary(rec_dis)
      self.assertIn("MAIN_SYNC_FF_SKIPPED", skip_summary)
      self.assertIn("prepare-sync", skip_summary)

  def test_git_operation_in_progress_skips_fast_forward(self) -> None:
    """In-progress cherry-pick or merge skips fast-forward safely (SCAR-GIT-0025)."""
    from lib.gates.main_sync import try_fast_forward_before_regression

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-in-progress")
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      _write_file(os.path.join(seed_dir, "upstream.txt"), "u\n")
      _git(seed_dir, "add", "upstream.txt")
      _git(seed_dir, "commit", "-q", "-m", "chore: upstream")
      _git(seed_dir, "push", "-q", "origin", "main")

      # Simulate CHERRY_PICK_HEAD inside .git.
      _write_file(
          os.path.join(work_dir, ".git", "CHERRY_PICK_HEAD"),
          old_head + "\n",
      )
      res = try_fast_forward_before_regression(work_dir)
      self.assertFalse(res.fast_forward_synced)
      self.assertEqual(res.fast_forward_skip_reason, "git_operation_in_progress:cherry-pick")
      self.assertEqual(_git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head)


class TestEphemeralWorktreeTrialMergeFallback(unittest.TestCase):
  """Slice 4 tests for Target 30 ephemeral detached worktree fallback when FF is skipped."""

  def test_overlapping_dirty_files_run_once_in_ephemeral_worktree_and_seal_live_hash(
      self,
  ) -> None:
    """Overlapping BEHIND_CLEAN leaves live Git untouched, runs suite once in merged worktree, and seals live hash."""
    import shlex
    from lib.guards.regression_gate import (
        compute_working_tree_hash,
        format_regression_success_summary,
        run_verify_regression,
        verify_regression_receipt,
    )

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _write_file(
          os.path.join(seed_dir, "hub.py"),
          "HEADER = 'orig'\n\n\n\n\nFOOTER = 'orig'\n",
      )
      _write_file(os.path.join(seed_dir, "obsolete.txt"), "remove me\n")
      _git(seed_dir, "add", "hub.py", "obsolete.txt")
      _git(seed_dir, "commit", "-q", "-m", "chore: seed hub and obsolete")
      _git(seed_dir, "push", "-q", "origin", "main")
      _git(work_dir, "pull", "-q", "--ff-only")
      _git(work_dir, "checkout", "-q", "-b", "feat/702-overlap-pass")
      _seed_state_makefile(work_dir)
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      # Upstream edits FOOTER in hub.py (non-conflicting hunk).
      _write_file(
          os.path.join(seed_dir, "hub.py"),
          "HEADER = 'orig'\n\n\n\n\nFOOTER = 'upstream_v2'\n",
      )
      _git(seed_dir, "add", "hub.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: update hub footer upstream")
      _git(seed_dir, "push", "-q", "origin", "main")
      upstream_sha = _git(seed_dir, "rev-parse", "HEAD").stdout.strip()

      # Local dirty tree edits HEADER in hub.py (same file!), deletes obsolete.txt, and adds untracked extra.py.
      _write_file(
          os.path.join(work_dir, "hub.py"),
          "HEADER = 'local_v2'\n\n\n\n\nFOOTER = 'orig'\n",
      )
      os.unlink(os.path.join(work_dir, "obsolete.txt"))
      _write_file(os.path.join(work_dir, "extra.py"), "UNTRACKED = 99\n")
      live_tree_before = compute_working_tree_hash(work_dir)

      run_log = os.path.join(tmp, "runs.log")
      cmd = (
          f"{shlex.quote(sys.executable)} -c "
          f"\"import os, hub, extra; "
          f"open({run_log!r}, 'a', encoding='utf-8').write(os.getcwd() + '\\\\n'); "
          f"assert hub.HEADER == 'local_v2' and hub.FOOTER == 'upstream_v2'; "
          f"assert extra.UNTRACKED == 99 and not os.path.exists('obsolete.txt')\""
      )
      ok, receipt = run_verify_regression(work_dir, explicit_cmd=cmd)
      self.assertTrue(ok, f"Expected trial-merge fallback to pass: {receipt}")

      # Suite executed exactly ONCE, inside an ephemeral worktree (not live work_dir).
      with open(run_log, "r", encoding="utf-8") as fh:
        run_cwds = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
      self.assertEqual(len(run_cwds), 1)
      self.assertNotEqual(os.path.realpath(run_cwds[0]), os.path.realpath(work_dir))

      # Live Git state remained completely untouched.
      self.assertEqual(_git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head)
      self.assertEqual(compute_working_tree_hash(work_dir), live_tree_before)
      with open(os.path.join(work_dir, "hub.py"), "r", encoding="utf-8") as fh:
        self.assertIn("FOOTER = 'orig'", fh.read())

      # Receipt seals live tree_hash and trial_merge metadata.
      self.assertEqual(receipt["head_sha"], old_head)
      self.assertEqual(receipt["tree_hash"], live_tree_before)
      self.assertIs(receipt["fast_forward_synced"], False)
      self.assertIsNone(receipt["previous_head_sha"])
      self.assertIsNone(receipt["synced_head_sha"])
      self.assertEqual(receipt["fast_forward_skip_reason"], "dirty_overlap")
      self.assertIs(receipt["trial_merge_verified"], True)
      self.assertEqual(receipt["trial_merge_upstream_sha"], upstream_sha)
      self.assertEqual(receipt["upstream_ref"], "origin/main")

      ok_v, _ = verify_regression_receipt(work_dir)
      self.assertTrue(ok_v)
      summary = format_regression_success_summary(receipt)
      self.assertIn("MAIN_SYNC_TRIAL_MERGE", summary)
      self.assertIn("prepare-sync", summary)

  def test_overlapping_dirty_logical_conflict_fails_with_upstream_delta_and_prepare_sync(
      self,
  ) -> None:
    """Overlapping BEHIND_CLEAN logical conflict fails in Target 30 with upstream delta and prepare-sync reflex."""
    import shlex
    from lib.guards.regression_gate import (
        DEFAULT_REGRESSION_RECEIPT_REL,
        run_verify_regression,
    )

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _write_file(
          os.path.join(seed_dir, "hub.py"),
          "def local_fn(): return 1\n\n\n\n\ndef upstream_fn(): return 'v1'\n",
      )
      _git(seed_dir, "add", "hub.py")
      _git(seed_dir, "commit", "-q", "-m", "chore: seed hub v1")
      _git(seed_dir, "push", "-q", "origin", "main")
      _git(work_dir, "pull", "-q", "--ff-only")
      _git(work_dir, "checkout", "-q", "-b", "feat/702-overlap-logical")
      _seed_state_makefile(work_dir)
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      # Upstream changes upstream_fn() return value in a non-conflicting hunk.
      _write_file(
          os.path.join(seed_dir, "hub.py"),
          "def local_fn(): return 1\n\n\n\n\ndef upstream_fn(): return 'v2_breaking'\n",
      )
      _git(seed_dir, "add", "hub.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: break upstream_fn contract")
      _git(seed_dir, "push", "-q", "origin", "main")

      # Local edits top of hub.py and adds a test expecting upstream_fn() == 'v1'.
      _write_file(
          os.path.join(work_dir, "hub.py"),
          "def local_fn(): return 2\n\n\n\n\ndef upstream_fn(): return 'v1'\n",
      )
      cmd = (
          f"{shlex.quote(sys.executable)} -c "
          "\"import hub; assert hub.local_fn() == 2 and hub.upstream_fn() == 'v1'\""
      )
      ok, payload = run_verify_regression(work_dir, explicit_cmd=cmd)
      self.assertFalse(ok)
      self.assertEqual(payload["code"], "TRIAL_MERGE_SEMANTIC_CONFLICT")
      self.assertIn("break upstream_fn contract", payload["trigger"])
      self.assertIn("prepare-sync", payload["reflex"])
      self.assertEqual(_git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head)
      self.assertFalse(
          os.path.exists(os.path.join(work_dir, DEFAULT_REGRESSION_RECEIPT_REL))
      )

  def test_ahead_count_positive_skips_ff_and_uses_trial_merge_or_disables_cleanly(
      self,
  ) -> None:
    """ahead_count > 0 skips FF and runs trial-merge; disabling trialMergeBeforeRegressionOnSkip runs live."""
    import shlex
    from lib.guards.regression_gate import run_verify_regression

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-ahead")
      _seed_state_makefile(work_dir)

      # Local branch commits one commit (ahead_count == 1).
      _write_file(os.path.join(work_dir, "local_mod.py"), "X = 7\n")
      _git(work_dir, "add", "local_mod.py")
      _git(work_dir, "commit", "-q", "-m", "feat: local commit")
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      # Upstream commits a separate file.
      _write_file(os.path.join(seed_dir, "up_mod.py"), "Y = 8\n")
      _git(seed_dir, "add", "up_mod.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: upstream commit")
      _git(seed_dir, "push", "-q", "origin", "main")
      upstream_sha = _git(seed_dir, "rev-parse", "HEAD").stdout.strip()

      # With trialMergeBeforeRegressionOnSkip=true (default), up_mod is visible in merged worktree.
      cmd = (
          f"{shlex.quote(sys.executable)} -c "
          "\"import local_mod, up_mod; assert local_mod.X == 7 and up_mod.Y == 8\""
      )
      ok, receipt = run_verify_regression(work_dir, explicit_cmd=cmd)
      self.assertTrue(ok, receipt)
      self.assertEqual(_git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head)
      self.assertIs(receipt["fast_forward_synced"], False)
      self.assertEqual(receipt["fast_forward_skip_reason"], "ahead_of_upstream")
      self.assertIs(receipt["trial_merge_verified"], True)
      self.assertEqual(receipt["trial_merge_upstream_sha"], upstream_sha)

      # Disabling trialMergeBeforeRegressionOnSkip skips trial-merge and runs on live tree.
      _write_file(
          os.path.join(work_dir, ".workflow", "config.json"),
          json.dumps({"sync": {"trialMergeBeforeRegressionOnSkip": False}}),
      )
      live_cmd = (
          f"{shlex.quote(sys.executable)} -c "
          "\"import os, local_mod; assert local_mod.X == 7 and not os.path.exists('up_mod.py')\""
      )
      ok_no_tm, rec_no_tm = run_verify_regression(work_dir, explicit_cmd=live_cmd)
      self.assertTrue(ok_no_tm, rec_no_tm)
      self.assertIs(rec_no_tm["fast_forward_synced"], False)
      self.assertEqual(rec_no_tm["fast_forward_skip_reason"], "ahead_of_upstream")
      self.assertIs(rec_no_tm["trial_merge_verified"], False)
      self.assertIsNone(rec_no_tm["trial_merge_upstream_sha"])


class TestRound1BlockerAndNboRemediations(unittest.TestCase):
  """Round 1 remediation tests for BLOCKER-1, BLOCKER-2, NBO-1, NBO-2, NBO-3, and NBO-4."""

  def test_blocker1_check_regression_locked_tree_never_fast_forwards_head(
      self,
  ) -> None:
    """BLOCKER-1: check-regression with REGRESSION_CMD never mutates HEAD or locked approved_tree.txt."""
    import io
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards.regression_gate import compute_working_tree_hash

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-locked-check")
      _seed_state_makefile(work_dir)
      _write_file(os.path.join(work_dir, "local.py"), "VAL = 1\n")
      locked_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()
      locked_tree = compute_working_tree_hash(work_dir)
      _write_file(
          os.path.join(work_dir, ".workflow", "state", "approved_tree.txt"),
          locked_tree + "\n",
      )

      # Upstream advances cleanly in a disjoint file AFTER approved_tree.txt is locked.
      _write_file(os.path.join(seed_dir, "upstream_new.py"), "UP = 2\n")
      _git(seed_dir, "add", "upstream_new.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: disjoint upstream after lock")
      _git(seed_dir, "push", "-q", "origin", "main")

      out_buf = io.StringIO()
      err_buf = io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              work_dir,
              "check-regression",
              "--regression-cmd",
              "true",
              "--json",
          ],
          stdout=out_buf,
          stderr=err_buf,
      )
      self.assertEqual(rc, 0, f"check-regression failed: {err_buf.getvalue()}")
      self.assertEqual(
          _git(work_dir, "rev-parse", "HEAD").stdout.strip(), locked_head
      )
      self.assertEqual(compute_working_tree_hash(work_dir), locked_tree)
      self.assertFalse(
          os.path.exists(os.path.join(work_dir, "upstream_new.py"))
      )
      payload = json.loads(out_buf.getvalue())
      self.assertIs(payload["fast_forward_synced"], False)
      self.assertIs(payload["trial_merge_verified"], True)

  def test_blocker2_no_fetch_cli_and_gate_forwarding_prevents_remote_fetch(
      self,
  ) -> None:
    """BLOCKER-2: verify-regression --no-fetch and check-regression --no-fetch skip remote fetch."""
    import io
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-no-fetch")
      _seed_state_makefile(work_dir)
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      # Push an upstream commit to bare origin WITHOUT fetching in work_dir.
      _write_file(os.path.join(seed_dir, "unfetched.py"), "X = 1\n")
      _git(seed_dir, "add", "unfetched.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: unfetched upstream commit")
      _git(seed_dir, "push", "-q", "origin", "main")

      # 1. verify-regression --no-fetch sees stale local origin/main (UP_TO_DATE), never fetches or fast-forwards.
      out_v = io.StringIO()
      err_v = io.StringIO()
      rc_v = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              work_dir,
              "verify-regression",
              "--regression-cmd",
              "true",
              "--no-fetch",
              "--json",
          ],
          stdout=out_v,
          stderr=err_v,
      )
      self.assertEqual(rc_v, 0, err_v.getvalue())
      self.assertEqual(
          _git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head
      )
      self.assertFalse(os.path.exists(os.path.join(work_dir, "unfetched.py")))
      rec_v = json.loads(out_v.getvalue())
      self.assertIs(rec_v["fast_forward_synced"], False)
      self.assertIs(rec_v["trial_merge_verified"], False)

      # 2. check-regression --no-fetch with a new explicit command also skips remote fetch.
      out_c = io.StringIO()
      err_c = io.StringIO()
      rc_c = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              work_dir,
              "check-regression",
              "--regression-cmd",
              "true && true",
              "--no-fetch",
              "--json",
          ],
          stdout=out_c,
          stderr=err_c,
      )
      self.assertEqual(rc_c, 0, err_c.getvalue())
      self.assertEqual(
          _git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head
      )
      rec_c = json.loads(out_c.getvalue())
      self.assertIs(rec_c["fast_forward_synced"], False)
      self.assertIs(rec_c["trial_merge_verified"], False)

  def test_blocker2_auto_ff_false_with_trial_merge_true_runs_worktree_without_moving_head(
      self,
  ) -> None:
    """BLOCKER-2: autoFastForwardBeforeRegression=False with trialMergeBeforeRegressionOnSkip=True runs worktree only."""
    import shlex
    from lib.guards.regression_gate import (
        format_regression_success_summary,
        run_verify_regression,
    )

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-ff-off-tm-on")
      _seed_state_makefile(work_dir)
      old_head = _git(work_dir, "rev-parse", "HEAD").stdout.strip()

      _write_file(os.path.join(seed_dir, "up_only.py"), "UP_VAL = 123\n")
      _git(seed_dir, "add", "up_only.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: upstream disjoint file")
      _git(seed_dir, "push", "-q", "origin", "main")
      upstream_sha = _git(seed_dir, "rev-parse", "HEAD").stdout.strip()

      _write_file(
          os.path.join(work_dir, ".workflow", "config.json"),
          json.dumps({
              "sync": {
                  "autoFastForwardBeforeRegression": False,
                  "trialMergeBeforeRegressionOnSkip": True,
              }
          }),
      )
      cmd = (
          f"{shlex.quote(sys.executable)} -c "
          "\"import up_only; assert up_only.UP_VAL == 123\""
      )
      ok, receipt = run_verify_regression(work_dir, explicit_cmd=cmd)
      self.assertTrue(ok, receipt)
      self.assertEqual(
          _git(work_dir, "rev-parse", "HEAD").stdout.strip(), old_head
      )
      self.assertFalse(os.path.exists(os.path.join(work_dir, "up_only.py")))
      self.assertIs(receipt["fast_forward_synced"], False)
      self.assertEqual(receipt["fast_forward_skip_reason"], "disabled_by_config")
      self.assertIs(receipt["trial_merge_verified"], True)
      self.assertEqual(receipt["trial_merge_upstream_sha"], upstream_sha)
      # NBO-3: MAIN_SYNC_TRIAL_MERGE avoids semicolons.
      summary = format_regression_success_summary(receipt)
      self.assertIn("MAIN_SYNC_TRIAL_MERGE:", summary)
      self.assertNotIn(";", summary)

  def test_blocker2_partial_and_invalid_sync_metadata_fields_fail_tamper_check(
      self,
  ) -> None:
    """BLOCKER-2: Stripping any sync key or using invalid types fails with REGRESSION_RECEIPT_TAMPERED."""
    from lib.guards.regression_gate import (
        DEFAULT_REGRESSION_RECEIPT_REL,
        run_verify_regression,
        verify_regression_receipt,
    )

    with tempfile.TemporaryDirectory() as tmp:
      _, _, work_dir = _init_repo_with_origin(tmp)
      _git(work_dir, "checkout", "-q", "-b", "feat/702-sync-meta-tamper")
      _seed_state_makefile(work_dir)

      ok, receipt = run_verify_regression(work_dir, explicit_cmd="true")
      self.assertTrue(ok, receipt)
      receipt_path = os.path.join(work_dir, DEFAULT_REGRESSION_RECEIPT_REL)

      for label, mutator in (
          ("strip_one_key", lambda d: d.pop("trial_merge_upstream_sha", None)),
          ("bool_as_str", lambda d: d.update({"fast_forward_synced": "false"})),
          ("trial_bool_as_int", lambda d: d.update({"trial_merge_verified": 0})),
          ("upstream_ref_as_int", lambda d: d.update({"upstream_ref": 123})),
      ):
        with self.subTest(mutation=label):
          mut = dict(receipt)
          mutator(mut)
          _write_file(receipt_path, json.dumps(mut, indent=2) + "\n")
          ok_bad, bad_payload = verify_regression_receipt(work_dir)
          self.assertFalse(ok_bad, f"Expected tamper rejection for {label}")
          self.assertEqual(bad_payload["code"], "REGRESSION_RECEIPT_TAMPERED")

  def test_nbo1_upstream_rename_includes_source_path_in_overlap_detection(
      self,
  ) -> None:
    """NBO-1: _list_upstream_changed_paths uses --no-renames so renamed source path triggers dirty_overlap."""
    from lib.gates.main_sync import try_fast_forward_before_regression

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      _write_file(
          os.path.join(seed_dir, "old_name.py"),
          "def payload():\n  return 'unique content for git rename detection 1234567890'\n",
      )
      _git(seed_dir, "add", "old_name.py")
      _git(seed_dir, "commit", "-q", "-m", "feat: seed old_name")
      _git(seed_dir, "push", "-q", "origin", "main")
      _git(work_dir, "pull", "-q", "--ff-only")
      _git(work_dir, "checkout", "-q", "-b", "feat/702-rename-overlap")

      # Upstream renames old_name.py -> new_name.py cleanly.
      _git(seed_dir, "mv", "old_name.py", "new_name.py")
      _git(seed_dir, "commit", "-q", "-m", "refactor: rename old_name to new_name")
      _git(seed_dir, "push", "-q", "origin", "main")

      # Local workspace has an untracked file after deleting or editing old_name.py
      # Simulate an untracked file at old_name.py after upstream removed it: delete locally or add untracked at old_name.py.
      # Here keep tracked old_name.py untouched while making a dirty untracked collision under old_name.py/ or editing old_name.py:
      # Actually edit old_name.py in a way inspect_main_sync sees BEHIND_CLEAN (via explicit sync payload) to test overlap directly.
      _write_file(os.path.join(work_dir, "old_name.py"), "local edit\n")
      _git(work_dir, "fetch", "-q", "origin", "main")
      head_sha = _git(work_dir, "rev-parse", "HEAD").stdout.strip()
      up_sha = _git(work_dir, "rev-parse", "origin/main").stdout.strip()
      res = try_fast_forward_before_regression(
          work_dir,
          sync={
              "status": "BEHIND_CLEAN",
              "upstream_ref": "origin/main",
              "head_sha": head_sha,
              "upstream_sha": up_sha,
              "behind_count": 1,
              "ahead_count": 0,
          },
      )
      self.assertFalse(res.fast_forward_synced)
      self.assertEqual(res.fast_forward_skip_reason, "dirty_overlap")
      self.assertIn("old_name.py", res.overlapping_paths)

  def test_nbo2_post_fast_forward_reresolves_upstream_regression_command(
      self,
  ) -> None:
    """NBO-2: Disjoint fast-forward re-resolves testing.regressionCommand from updated upstream config."""
    import shlex
    from lib.guards.regression_gate import run_verify_regression

    with tempfile.TemporaryDirectory() as tmp:
      _, seed_dir, work_dir = _init_repo_with_origin(tmp)
      marker = os.path.join(tmp, "post_ff_ran.txt")
      old_cmd = f"{shlex.quote(sys.executable)} -c \"open({marker!r}, 'w').write('old')\""
      new_cmd = f"{shlex.quote(sys.executable)} -c \"open({marker!r}, 'w').write('new')\""

      _write_file(
          os.path.join(seed_dir, ".workflow", "config.json"),
          json.dumps({"testing": {"regressionCommand": old_cmd}}),
      )
      _git(seed_dir, "add", ".workflow/config.json")
      _git(seed_dir, "commit", "-q", "-m", "chore: seed old regressionCommand")
      _git(seed_dir, "push", "-q", "origin", "main")
      _git(work_dir, "pull", "-q", "--ff-only")
      _git(work_dir, "checkout", "-q", "-b", "feat/702-reresolve-cmd")
      _seed_state_makefile(work_dir)

      # Upstream updates testing.regressionCommand in .workflow/config.json.
      _write_file(
          os.path.join(seed_dir, ".workflow", "config.json"),
          json.dumps({"testing": {"regressionCommand": new_cmd}}),
      )
      _git(seed_dir, "add", ".workflow/config.json")
      _git(seed_dir, "commit", "-q", "-m", "chore: update regressionCommand upstream")
      _git(seed_dir, "push", "-q", "origin", "main")

      # Local branch edits a disjoint file and calls run_verify_regression with no explicit_cmd.
      _write_file(os.path.join(work_dir, "disjoint.py"), "OK = True\n")
      ok, receipt = run_verify_regression(work_dir)
      self.assertTrue(ok, receipt)
      self.assertIs(receipt["fast_forward_synced"], True)
      self.assertEqual(receipt["regression_cmd"], new_cmd)
      with open(marker, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "new")


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit and Git worktree tests for Target 75 trial-merge verification (GH-343).

Covers lib/gates/main_sync.py SHA reporting and lib/gates/trial_merge.py ephemeral detached
git worktree verification, receipt caching and staleness invalidation, semantic
conflict detection on BEHIND_CLEAN branches, fail-closed missing regression
command handling, SignalTrap/exception worktree cleanup, and live workspace
immutability (SCAR-GIT-0018, SCAR-GIT-0020, SCAR-GIT-0023, SCAR-GIT-0025,
SCAR-SYS-0007, SCAR-TEST-0008, SCAR-TEST-0045).
"""

import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_MODULE_HOST_LOCK_TMPDIR = None
_MODULE_HOST_LOCK_PATCH = None


def setUpModule() -> None:
  """Isolates WORKFLOW_HOST_LOCK_DIR per test module run (GH-834, SCAR-TEST-0045)."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  _MODULE_HOST_LOCK_TMPDIR = tempfile.TemporaryDirectory(
      prefix="makeflow-tm-host-lock-"
  )
  _MODULE_HOST_LOCK_PATCH = patch.dict(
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

from lib.gates.main_sync import inspect_main_sync
import lib.gates.trial_merge as trial_merge_mod
from lib.gates.trial_merge import (
    DEFAULT_TRIAL_MERGE_RECEIPT_REL,
    TrialMergeDecision,
    ensure_trial_merge_verified,
    format_upstream_delta_summary,
    load_trial_merge_receipt,
    run_trial_merge_verification,
)


def _git(cwd: str, *args: str) -> str:
  """Run a git command inside cwd, raising AssertionError on failure."""
  proc = subprocess.run(
      ["git", *args],
      cwd=cwd,
      capture_output=True,
      text=True,
      check=False,
  )
  if proc.returncode != 0:
    raise AssertionError(
        f"git {' '.join(args)} failed in {cwd} (rc={proc.returncode}): "
        f"{proc.stderr or proc.stdout}"
    )
  return (proc.stdout or "").strip()


def _configure_git_identity(repo_dir: str) -> None:
  """Configure local git user identity inside an ephemeral test repo."""
  _git(repo_dir, "config", "user.name", "Test Operator")
  _git(repo_dir, "config", "user.email", "test@makeflow.local")
  _git(repo_dir, "config", "commit.gpgsign", "false")


def _list_worktree_paths(repo_dir: str) -> list:
  """Return all worktree paths reported by git worktree list --porcelain."""
  out = _git(repo_dir, "worktree", "list", "--porcelain")
  paths = []
  for line in out.splitlines():
    if line.startswith("worktree "):
      paths.append(os.path.realpath(line[len("worktree ") :].strip()))
  return paths


def _create_bare_and_clone_repo(
    tmp_root: str,
    *,
    regression_cmd: str = "python3 -m unittest discover -s . -p 'test_*.py'",
) -> dict:
  """Create an isolated bare remote, seed clone, and working clone on a PR branch."""
  os.makedirs(tmp_root, exist_ok=True)
  bare_dir = os.path.join(tmp_root, "origin.git")
  seed_dir = os.path.join(tmp_root, "seed")
  work_dir = os.path.join(tmp_root, "work")

  _git(tmp_root, "init", "--bare", "-b", "main", bare_dir)
  _git(tmp_root, "clone", bare_dir, seed_dir)
  _configure_git_identity(seed_dir)

  with open(os.path.join(seed_dir, "shared.py"), "w", encoding="utf-8") as fh:
    fh.write("def compute(x):\n  return x + 1\n")
  with open(os.path.join(seed_dir, "test_app.py"), "w", encoding="utf-8") as fh:
    fh.write(
        "import unittest\n"
        "from shared import compute\n"
        "class TestApp(unittest.TestCase):\n"
        "  def test_base(self):\n"
        "    self.assertEqual(compute(1), 2)\n"
    )
  _git(seed_dir, "add", "-A")
  _git(seed_dir, "commit", "-m", "chore: initial main commit")
  _git(seed_dir, "push", "-u", "origin", "main")

  _git(tmp_root, "clone", bare_dir, work_dir)
  _configure_git_identity(work_dir)
  _git(work_dir, "checkout", "-b", "feat/pr-branch")

  with open(os.path.join(work_dir, "feature.py"), "w", encoding="utf-8") as fh:
    fh.write(
        "from shared import compute\n"
        "def run_feature():\n"
        "  return compute(5)\n"
    )
  with open(
      os.path.join(work_dir, "test_feature.py"), "w", encoding="utf-8"
  ) as fh:
    fh.write(
        "import unittest\n"
        "from feature import run_feature\n"
        "class TestFeature(unittest.TestCase):\n"
        "  def test_feature(self):\n"
        "    self.assertEqual(run_feature(), 6)\n"
    )
  _git(work_dir, "add", "-A")
  _git(work_dir, "commit", "-m", "feat: add feature caller")

  if regression_cmd:
    cfg_dir = os.path.join(work_dir, ".workflow")
    os.makedirs(cfg_dir, exist_ok=True)
    with open(
        os.path.join(cfg_dir, "config.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump({"testing": {"regressionCommand": regression_cmd}}, fh)

  return {"bare": bare_dir, "seed": seed_dir, "work": work_dir}


class TestTrialMergeEngine(unittest.TestCase):
  """Hermetic Git worktree tests for Target 75 BEHIND_CLEAN trial-merge engine (GH-343)."""

  def test_main_sync_reports_head_and_upstream_shas(self) -> None:
    """Verify inspect_main_sync exposes head_sha and upstream_sha while keeping existing keys."""
    with tempfile.TemporaryDirectory() as tmpdir:
      # No-remote repo returns None for head_sha and upstream_sha.
      no_remote = os.path.join(tmpdir, "no_remote")
      os.makedirs(no_remote, exist_ok=True)
      _git(no_remote, "init", "-b", "main")
      _configure_git_identity(no_remote)
      with open(os.path.join(no_remote, "a.txt"), "w", encoding="utf-8") as fh:
        fh.write("a\n")
      _git(no_remote, "add", "-A")
      _git(no_remote, "commit", "-m", "chore: init")
      sync_none = inspect_main_sync(no_remote)
      self.assertEqual(sync_none["status"], "NO_REMOTE")
      self.assertIsNone(sync_none["head_sha"])
      self.assertIsNone(sync_none["upstream_sha"])

      # Cloned repo returns exact SHAs on UP_TO_DATE and BEHIND_CLEAN.
      repos = _create_bare_and_clone_repo(os.path.join(tmpdir, "with_remote"))
      head_sha = _git(repos["work"], "rev-parse", "HEAD")
      main_sha = _git(repos["work"], "rev-parse", "origin/main")
      sync_up = inspect_main_sync(repos["work"])
      self.assertEqual(sync_up["status"], "UP_TO_DATE")
      self.assertEqual(sync_up["head_sha"], head_sha)
      self.assertEqual(sync_up["upstream_sha"], main_sha)

      with open(
          os.path.join(repos["seed"], "extra.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write("EXTRA = 1\n")
      _git(repos["seed"], "add", "-A")
      _git(repos["seed"], "commit", "-m", "chore: advance main")
      _git(repos["seed"], "push", "origin", "main")
      _git(repos["work"], "fetch", "origin", "main")

      new_main_sha = _git(repos["work"], "rev-parse", "origin/main")
      sync_behind = inspect_main_sync(repos["work"])
      self.assertEqual(sync_behind["status"], "BEHIND_CLEAN")
      self.assertEqual(sync_behind["head_sha"], head_sha)
      self.assertEqual(sync_behind["upstream_sha"], new_main_sha)

  def test_up_to_date_and_no_remote_skip_worktree_execution(self) -> None:
    """Verify UP_TO_DATE and NO_REMOTE pass without creating worktrees or receipts."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir, regression_cmd="")
      decision = ensure_trial_merge_verified(repos["work"])
      self.assertIsInstance(decision, TrialMergeDecision)
      self.assertTrue(decision.ok)
      self.assertEqual(decision.status, "UP_TO_DATE")
      self.assertIsNone(load_trial_merge_receipt(repos["work"]))

      no_remote = os.path.join(tmpdir, "plain")
      os.makedirs(no_remote, exist_ok=True)
      _git(no_remote, "init", "-b", "main")
      decision_nr = ensure_trial_merge_verified(no_remote)
      self.assertTrue(decision_nr.ok)
      self.assertEqual(decision_nr.status, "NO_REMOTE")

  def test_behind_clean_passing_trial_merge_writes_receipt_surfaces_delta_and_preserves_workspace(
      self,
  ) -> None:
    """Verify passing BEHIND_CLEAN trial-merge writes receipt, caches cleanly, surfaces delta, and keeps live tree untouched."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]

      # Advance origin/main with a non-conflicting compatible commit.
      with open(
          os.path.join(repos["seed"], "main_note.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write("NOTE = 'compatible'\n")
      _git(repos["seed"], "add", "-A")
      _git(repos["seed"], "commit", "-m", "docs: add compatible main note")
      _git(repos["seed"], "push", "origin", "main")

      # Seed approved_tree.txt and an uncommitted local marker to prove immutability.
      state_dir = os.path.join(work, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      approved_path = os.path.join(state_dir, "approved_tree.txt")
      with open(approved_path, "w", encoding="utf-8") as fh:
        fh.write("deadbeef1234567890\n")
      untracked_marker = os.path.join(work, "local_scratch.txt")
      with open(untracked_marker, "w", encoding="utf-8") as fh:
        fh.write("must remain untouched\n")

      head_before = _git(work, "rev-parse", "HEAD")
      branch_before = _git(work, "rev-parse", "--abbrev-ref", "HEAD")

      decision = ensure_trial_merge_verified(work)
      self.assertTrue(decision.ok, f"Unexpected failure: {decision.failure}")
      self.assertEqual(decision.status, "PASSED")
      self.assertFalse(decision.cached)
      self.assertEqual(decision.head_sha, head_before)
      upstream_sha = _git(work, "rev-parse", "origin/main")
      self.assertEqual(decision.upstream_main_sha, upstream_sha)
      self.assertIn("docs: add compatible main note", decision.upstream_delta)
      self.assertIn("main_note.py", decision.upstream_delta)

      # Canonical receipt written and bound to (head_sha, upstream_main_sha).
      receipt = load_trial_merge_receipt(work)
      self.assertIsNotNone(receipt)
      self.assertTrue(receipt["verified"])
      self.assertEqual(receipt["exit_code"], 0)
      self.assertEqual(receipt["head_sha"], head_before)
      self.assertEqual(receipt["upstream_main_sha"], upstream_sha)
      self.assertTrue(
          os.path.isfile(os.path.join(work, DEFAULT_TRIAL_MERGE_RECEIPT_REL))
      )

      # Live workspace, branch, HEAD, approved_tree.txt, and worktree list untouched.
      self.assertEqual(_git(work, "rev-parse", "HEAD"), head_before)
      self.assertEqual(_git(work, "rev-parse", "--abbrev-ref", "HEAD"), branch_before)
      self.assertFalse(os.path.exists(os.path.join(work, "main_note.py")))
      with open(approved_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "deadbeef1234567890\n")
      with open(untracked_marker, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "must remain untouched\n")
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

      # Standalone delta summary helper matches.
      delta_text = format_upstream_delta_summary(work, "origin/main")
      self.assertIn("main_note.py", delta_text)

      # Second call hits cached receipt without re-running worktree tests.
      with patch.object(
          trial_merge_mod,
          "run_trial_merge_verification",
          side_effect=AssertionError("Should use fresh cached receipt"),
      ):
        cached_decision = ensure_trial_merge_verified(work)
      self.assertTrue(cached_decision.ok)
      self.assertEqual(cached_decision.status, "CACHED")
      self.assertTrue(cached_decision.cached)
      self.assertIn("main_note.py", cached_decision.upstream_delta)

  def test_behind_clean_semantic_conflict_fails_closed_and_cleans_worktree(
      self,
  ) -> None:
    """Verify non-overlapping semantic breakage on origin/main blocks with TRIAL_MERGE_SEMANTIC_CONFLICT."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]

      # origin/main changes compute(x) -> compute(x, y) without touching feature.py (BEHIND_CLEAN!).
      with open(
          os.path.join(repos["seed"], "shared.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write("def compute(x, y):\n  return x + y\n")
      with open(
          os.path.join(repos["seed"], "test_app.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write(
            "import unittest\n"
            "from shared import compute\n"
            "class TestApp(unittest.TestCase):\n"
            "  def test_base(self):\n"
            "    self.assertEqual(compute(1, 2), 3)\n"
        )
      _git(repos["seed"], "add", "-A")
      _git(repos["seed"], "commit", "-m", "refactor: add required y parameter")
      _git(repos["seed"], "push", "origin", "main")

      # Pre-seed a stale receipt to verify failure removes it.
      receipt_path = os.path.join(work, DEFAULT_TRIAL_MERGE_RECEIPT_REL)
      os.makedirs(os.path.dirname(receipt_path), exist_ok=True)
      with open(receipt_path, "w", encoding="utf-8") as fh:
        json.dump({"verified": True, "head_sha": "old", "upstream_main_sha": "old"}, fh)

      head_before = _git(work, "rev-parse", "HEAD")
      decision = ensure_trial_merge_verified(work)

      self.assertFalse(decision.ok)
      self.assertEqual(decision.status, "SEMANTIC_CONFLICT")
      self.assertIsNotNone(decision.failure)
      self.assertEqual(decision.failure.code, "TRIAL_MERGE_SEMANTIC_CONFLICT")
      self.assertEqual(decision.failure.scar_id, "GIT-0018")
      self.assertIn("git merge origin/main", decision.failure.reflex)
      self.assertIn("shared.py", decision.upstream_delta)
      self.assertFalse(os.path.exists(receipt_path))
      self.assertEqual(_git(work, "rev-parse", "HEAD"), head_before)
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

  def test_missing_regression_command_fails_closed(self) -> None:
    """Verify BEHIND_CLEAN fails closed with MISSING_REGRESSION_COMMAND when no test command is configured."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir, regression_cmd="")
      with open(
          os.path.join(repos["seed"], "note.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write("advance main\n")
      _git(repos["seed"], "add", "-A")
      _git(repos["seed"], "commit", "-m", "chore: advance main")
      _git(repos["seed"], "push", "origin", "main")

      decision = ensure_trial_merge_verified(repos["work"])
      self.assertFalse(decision.ok)
      self.assertEqual(decision.status, "MISSING_REGRESSION_COMMAND")
      self.assertIsNotNone(decision.failure)
      self.assertEqual(decision.failure.code, "MISSING_REGRESSION_COMMAND")
      self.assertEqual(
          _list_worktree_paths(repos["work"]),
          [os.path.realpath(repos["work"])],
      )

  def test_stale_receipt_invalidates_when_origin_main_advances(self) -> None:
    """Verify cached receipt invalidates and re-runs verification when origin/main advances."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]

      # First advance: compatible
      with open(
          os.path.join(repos["seed"], "note1.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write("N1 = 1\n")
      _git(repos["seed"], "add", "-A")
      _git(repos["seed"], "commit", "-m", "chore: first main advance")
      _git(repos["seed"], "push", "origin", "main")

      first = ensure_trial_merge_verified(work)
      self.assertTrue(first.ok)
      sha1 = first.upstream_main_sha

      # Second advance: still compatible, new upstream_main_sha
      with open(
          os.path.join(repos["seed"], "note2.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write("N2 = 2\n")
      _git(repos["seed"], "add", "-A")
      _git(repos["seed"], "commit", "-m", "chore: second main advance")
      _git(repos["seed"], "push", "origin", "main")

      second = ensure_trial_merge_verified(work)
      self.assertTrue(second.ok)
      self.assertEqual(second.status, "PASSED")
      self.assertFalse(second.cached)
      self.assertNotEqual(second.upstream_main_sha, sha1)
      receipt = load_trial_merge_receipt(work)
      self.assertEqual(receipt["upstream_main_sha"], second.upstream_main_sha)

  def test_signal_trap_and_exception_cleanup_leaves_zero_orphaned_worktrees(
      self,
  ) -> None:
    """Verify interrupted or raising trial-merge runs always remove ephemeral worktrees (SCAR-SYS-0007)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      with open(
          os.path.join(repos["seed"], "note.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write("X = 1\n")
      _git(repos["seed"], "add", "-A")
      _git(repos["seed"], "commit", "-m", "chore: advance main")
      _git(repos["seed"], "push", "origin", "main")

      observed_cwds = []

      def _boom_shell(cmd, cwd, timeout_seconds, **_kwargs):
        observed_cwds.append(cwd)
        raise KeyboardInterrupt("simulated SIGINT during trial-merge test run")

      with patch.object(
          trial_merge_mod, "_run_regression_shell", side_effect=_boom_shell
      ):
        with self.assertRaises(KeyboardInterrupt):
          run_trial_merge_verification(work)

      self.assertEqual(len(observed_cwds), 1)
      self.assertFalse(os.path.exists(observed_cwds[0]))
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

  def test_real_sigint_during_regression_blocks_receipt_and_kills_child(
      self,
  ) -> None:
    """Verify a real SIGINT never yields a verified receipt or a live child (SCAR-SYS-0007)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      pid_file = os.path.join(tmpdir, "regression.pid")
      repos = _create_bare_and_clone_repo(
          tmpdir,
          regression_cmd=f"echo $$ > '{pid_file}'; exec sleep 60",
      )
      work = repos["work"]
      with open(
          os.path.join(repos["seed"], "note.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write("X = 1\n")
      _git(repos["seed"], "add", "-A")
      _git(repos["seed"], "commit", "-m", "chore: advance main")
      _git(repos["seed"], "push", "origin", "main")

      helper = subprocess.Popen(
          [
              sys.executable,
              "-c",
              "import sys; sys.path.insert(0, sys.argv[1]);"
              "from lib.gates.trial_merge import run_trial_merge_verification;"
              "run_trial_merge_verification(sys.argv[2])",
              _REPO_ROOT,
              work,
          ],
          stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL,
      )
      try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
          if os.path.isfile(pid_file) and os.path.getsize(pid_file) > 0:
            break
          time.sleep(0.05)
        self.assertTrue(os.path.isfile(pid_file), "regression never started")
        with open(pid_file, encoding="utf-8") as fh:
          child_pid = int(fh.read().strip())
        helper.send_signal(signal.SIGINT)
        helper.wait(timeout=30)
      finally:
        if helper.poll() is None:
          helper.kill()
          helper.wait()

      child_alive = True
      for _ in range(100):
        try:
          os.kill(child_pid, 0)
        except ProcessLookupError:
          child_alive = False
          break
        time.sleep(0.05)
      if child_alive:
        os.kill(child_pid, signal.SIGKILL)
      self.assertFalse(child_alive, "regression child survived SIGINT")
      self.assertIsNone(load_trial_merge_receipt(work))
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

  def test_ephemeral_worktree_disables_host_git_hooks(self) -> None:
    """Verify host post-checkout and post-merge hooks never execute during trial-merge (GH-350)."""
    for use_custom_hooks_path in (False, True):
      with self.subTest(custom_hooks_path=use_custom_hooks_path):
        with tempfile.TemporaryDirectory() as tmpdir:
          repos = _create_bare_and_clone_repo(tmpdir)
          work = repos["work"]
          _advance_main(repos, "ok.py", "OK = 1\n", "chore: advance main")

          sentinel = os.path.join(tmpdir, "hook_fired.txt")
          if use_custom_hooks_path:
            hooks_dir = os.path.join(work, ".custom-hooks")
            os.makedirs(hooks_dir, exist_ok=True)
            _git(work, "config", "core.hooksPath", hooks_dir)
          else:
            hooks_dir = os.path.join(work, ".git", "hooks")
            os.makedirs(hooks_dir, exist_ok=True)

          for hook_name in ("post-checkout", "post-merge"):
            hook_path = os.path.join(hooks_dir, hook_name)
            with open(hook_path, "w", encoding="utf-8") as fh:
              fh.write(
                  f"#!/bin/sh\necho {hook_name} >> '{sentinel}'\nexit 1\n"
              )
            os.chmod(hook_path, 0o755)

          decision = run_trial_merge_verification(work)
          self.assertTrue(
              decision.ok, f"Unexpected failure with host hooks: {decision.failure}"
          )
          self.assertEqual(decision.status, "PASSED")
          self.assertFalse(
              os.path.exists(sentinel),
              "Host Git hook executed during ephemeral trial-merge",
          )

  def test_pre_prune_clears_sigkill_orphan_worktree_preserving_active_sibling(
      self,
  ) -> None:
    """Verify git worktree prune runs before worktree add and preserves active siblings (GH-350)."""
    import shutil

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(repos, "ok.py", "OK = 1\n", "chore: advance main")

      sibling_wt = os.path.join(tmpdir, "active_sibling_wt")
      orphan_wt = os.path.join(tmpdir, "sigkill_orphan_wt")
      head_sha = _git(work, "rev-parse", "HEAD")
      _git(work, "worktree", "add", "--detach", sibling_wt, head_sha)
      _git(work, "worktree", "add", "--detach", orphan_wt, head_sha)

      # Simulate a prior SIGKILL whose temp worktree directory disappeared without remove/prune.
      shutil.rmtree(orphan_wt)
      orphan_admin_dir = os.path.join(work, ".git", "worktrees", "sigkill_orphan_wt")
      self.assertTrue(os.path.isdir(orphan_admin_dir))

      real_run_git = trial_merge_mod._run_repo_git
      observed_git_cmds = []

      def _spy_run_git(cwd, *git_args, **kwargs):
        observed_git_cmds.append(git_args)
        return real_run_git(cwd, *git_args, **kwargs)

      with patch.object(trial_merge_mod, "_run_repo_git", side_effect=_spy_run_git):
        decision = run_trial_merge_verification(work)

      self.assertTrue(decision.ok, f"Unexpected failure: {decision.failure}")
      self.assertEqual(decision.status, "PASSED")
      self.assertFalse(os.path.exists(orphan_admin_dir))
      self.assertTrue(os.path.isdir(sibling_wt))
      self.assertEqual(
          sorted(_list_worktree_paths(work)),
          sorted([os.path.realpath(work), os.path.realpath(sibling_wt)]),
      )
      prune_indices = [
          i
          for i, args in enumerate(observed_git_cmds)
          if "worktree" in args and "prune" in args
      ]
      add_indices = [
          i
          for i, args in enumerate(observed_git_cmds)
          if "worktree" in args and "add" in args
      ]
      self.assertTrue(prune_indices, "Expected git worktree prune invocation")
      self.assertTrue(add_indices, "Expected git worktree add invocation")
      self.assertLess(
          prune_indices[0],
          add_indices[0],
          "Expected git worktree prune before git worktree add",
      )

  def test_trial_merge_symlink_paths_links_ignored_deps_and_unlinks_before_removal(
      self,
  ) -> None:
    """Verify opt-in testing.trialMergeSymlinkPaths links ignored deps and unlinks symlinks before removal (GH-350)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]

      # Add a tracked test requiring a gitignored dependency directory (including a nested path).
      with open(os.path.join(work, ".gitignore"), "w", encoding="utf-8") as fh:
        fh.write("vendor_deps/\npackages/ui/node_modules/\n")
      with open(
          os.path.join(work, "test_ignored_dep.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write(
            "import os\n"
            "import unittest\n"
            "class TestIgnoredDep(unittest.TestCase):\n"
            "  def test_deps_present(self):\n"
            "    with open('vendor_deps/token.txt', encoding='utf-8') as f:\n"
            "      self.assertEqual(f.read().strip(), 'dep-ok')\n"
            "    with open('packages/ui/node_modules/pkg.txt', encoding='utf-8') as f:\n"
            "      self.assertEqual(f.read().strip(), 'ui-ok')\n"
        )
      _git(work, "add", ".gitignore", "test_ignored_dep.py")
      _git(work, "commit", "-m", "test: require gitignored deps")
      _advance_main(repos, "main_ok.py", "MAIN_OK = 1\n", "chore: advance main")

      # Populate gitignored directories in host workspace only.
      host_vendor = os.path.join(work, "vendor_deps")
      host_ui_mods = os.path.join(work, "packages", "ui", "node_modules")
      os.makedirs(host_vendor, exist_ok=True)
      os.makedirs(host_ui_mods, exist_ok=True)
      with open(
          os.path.join(host_vendor, "token.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write("dep-ok\n")
      with open(
          os.path.join(host_ui_mods, "pkg.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write("ui-ok\n")

      # Default behavior stays fail-closed when trialMergeSymlinkPaths is unset.
      default_decision = run_trial_merge_verification(work)
      self.assertFalse(default_decision.ok)
      self.assertEqual(default_decision.status, "SEMANTIC_CONFLICT")

      # Opt-in trialMergeSymlinkPaths enables passing verification.
      cfg_path = os.path.join(work, ".workflow", "config.json")
      with open(cfg_path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
      cfg["testing"]["trialMergeSymlinkPaths"] = [
          "vendor_deps",
          "packages/ui/node_modules",
      ]
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)

      real_run_git = trial_merge_mod._run_repo_git
      symlink_present_at_remove = []

      def _spy_remove(cwd, *git_args, **kwargs):
        if "worktree" in git_args and "remove" in git_args:
          wt_path = git_args[-1]
          symlink_present_at_remove.append(
              os.path.lexists(os.path.join(wt_path, "vendor_deps"))
              or os.path.lexists(
                  os.path.join(wt_path, "packages", "ui", "node_modules")
              )
          )
        return real_run_git(cwd, *git_args, **kwargs)

      with patch.object(trial_merge_mod, "_run_repo_git", side_effect=_spy_remove):
        decision = run_trial_merge_verification(work)

      self.assertTrue(decision.ok, f"Unexpected failure: {decision.failure}")
      self.assertEqual(decision.status, "PASSED")
      self.assertEqual(symlink_present_at_remove, [False])

      # Host ignored dependency files remain untouched on disk.
      with open(
          os.path.join(host_vendor, "token.txt"), "r", encoding="utf-8"
      ) as fh:
        self.assertEqual(fh.read().strip(), "dep-ok")
      with open(
          os.path.join(host_ui_mods, "pkg.txt"), "r", encoding="utf-8"
      ) as fh:
        self.assertEqual(fh.read().strip(), "ui-ok")

  def test_trial_merge_symlink_paths_rejects_invalid_missing_and_colliding_paths(
      self,
  ) -> None:
    """Verify invalid, escaping, reserved, missing, or colliding symlink paths fail closed as WORKTREE_ERROR (GH-350)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(repos, "main_ok.py", "MAIN_OK = 1\n", "chore: advance main")
      _git(work, "fetch", "origin", "main")

      outside_dir = os.path.join(tmpdir, "outside_secret")
      os.makedirs(outside_dir, exist_ok=True)
      escape_symlink = os.path.join(work, "escape_link")
      os.symlink(outside_dir, escape_symlink)
      os.makedirs(os.path.join(work, ".workflow", "state"), exist_ok=True)
      git_alias = os.path.join(work, "git_alias")
      os.symlink(os.path.join(work, ".git"), git_alias)
      state_alias = os.path.join(work, "state_alias")
      os.symlink(os.path.join(work, ".workflow", "state"), state_alias)
      workflow_alias = os.path.join(work, "workflow_alias")
      os.symlink(os.path.join(work, ".workflow"), workflow_alias)
      valid_dir = os.path.join(work, "valid_dep")
      os.makedirs(os.path.join(valid_dir, "nested"), exist_ok=True)
      with open(
          os.path.join(valid_dir, "keep.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write("keep\n")

      bad_cases = [
          ("absolute_path", [outside_dir]),
          ("parent_traversal", ["../outside_secret"]),
          ("repo_root_dot", ["."]),
          ("git_dir", [".git"]),
          ("git_subpath", [".git/hooks"]),
          ("workflow_state", [".workflow/state"]),
          ("workflow_ancestor", [".workflow"]),
          ("intra_repo_symlink_to_git", ["git_alias"]),
          ("intra_repo_symlink_to_workflow_state", ["state_alias"]),
          ("intra_repo_symlink_to_workflow_ancestor", ["workflow_alias"]),
          ("host_symlink_escape", ["escape_link"]),
          ("missing_host_path", ["valid_dep", "does_not_exist"]),
          ("tracked_collision", ["shared.py"]),
          ("nested_under_symlink", ["valid_dep", "valid_dep/nested"]),
      ]

      cfg_path = os.path.join(work, ".workflow", "config.json")
      for label, paths_cfg in bad_cases:
        with self.subTest(case=label):
          with open(cfg_path, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
          cfg["testing"]["trialMergeSymlinkPaths"] = paths_cfg
          with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

          decision = run_trial_merge_verification(work, no_fetch=True)
          self.assertFalse(decision.ok)
          self.assertEqual(decision.status, "WORKTREE_ERROR")
          self.assertIsNotNone(decision.failure)
          self.assertEqual(decision.failure.code, "TRIAL_MERGE_WORKTREE_ERROR")
          self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])
          self.assertTrue(os.path.isfile(os.path.join(valid_dir, "keep.txt")))

  def test_trial_merge_setup_command_combines_with_symlinks_and_fails_as_worktree_error(
      self,
  ) -> None:
    """Verify testing.trialMergeSetupCommand runs after symlinks, preserves host workspace, and fails as WORKTREE_ERROR (GH-350)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]

      with open(os.path.join(work, ".gitignore"), "w", encoding="utf-8") as fh:
        fh.write("vendor_deps/\ngenerated_manifest.txt\n")
      with open(
          os.path.join(work, "test_generated.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write(
            "import unittest\n"
            "class TestGenerated(unittest.TestCase):\n"
            "  def test_manifest_generated(self):\n"
            "    with open('generated_manifest.txt', encoding='utf-8') as f:\n"
            "      self.assertEqual(f.read().strip(), 'seed-42')\n"
        )
      _git(work, "add", ".gitignore", "test_generated.py")
      _git(work, "commit", "-m", "test: require setup-generated manifest")
      _advance_main(repos, "main_ok.py", "MAIN_OK = 1\n", "chore: advance main")
      _git(work, "fetch", "origin", "main")

      host_vendor = os.path.join(work, "vendor_deps")
      os.makedirs(host_vendor, exist_ok=True)
      with open(
          os.path.join(host_vendor, "seed.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write("seed-42\n")

      cfg_path = os.path.join(work, ".workflow", "config.json")
      with open(cfg_path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
      cfg["testing"]["trialMergeSymlinkPaths"] = ["vendor_deps"]
      cfg["testing"]["trialMergeSetupCommand"] = (
          "cp vendor_deps/seed.txt generated_manifest.txt"
      )
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)

      passed = run_trial_merge_verification(work, no_fetch=True)
      self.assertTrue(passed.ok, f"Unexpected failure: {passed.failure}")
      self.assertEqual(passed.status, "PASSED")
      self.assertFalse(
          os.path.exists(os.path.join(work, "generated_manifest.txt")),
          "Setup command must not mutate live host workspace",
      )
      receipt = load_trial_merge_receipt(work)
      self.assertIsNotNone(receipt)
      self.assertEqual(receipt["trial_merge_symlink_paths"], ["vendor_deps"])
      self.assertEqual(
          receipt["trial_merge_setup_cmd"],
          "cp vendor_deps/seed.txt generated_manifest.txt",
      )

      # Failing setup command fails closed with TRIAL_MERGE_WORKTREE_ERROR, not SEMANTIC_CONFLICT.
      cfg["testing"]["trialMergeSetupCommand"] = (
          "echo 'offline cache missing' >&2; exit 7"
      )
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)

      failed = run_trial_merge_verification(work, no_fetch=True)
      self.assertFalse(failed.ok)
      self.assertEqual(failed.status, "WORKTREE_ERROR")
      self.assertEqual(failed.exit_code, 7)
      self.assertIsNotNone(failed.failure)
      self.assertEqual(failed.failure.code, "TRIAL_MERGE_WORKTREE_ERROR")
      self.assertIn("offline cache missing", failed.failure.trigger)
      self.assertIn("trialMergeSetupCommand", failed.failure.reflex)
      self.assertIsNone(load_trial_merge_receipt(work))
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])
      self.assertTrue(os.path.isfile(os.path.join(host_vendor, "seed.txt")))

  def test_trial_merge_hardening_config_change_invalidates_cached_receipt(
      self,
  ) -> None:
    """Verify updating trialMergeSetupCommand or trialMergeSymlinkPaths invalidates cached receipts (GH-350)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(repos, "main_ok.py", "MAIN_OK = 1\n", "chore: advance main")
      _git(work, "fetch", "origin", "main")

      host_vendor = os.path.join(work, "vendor_deps")
      os.makedirs(host_vendor, exist_ok=True)
      with open(
          os.path.join(host_vendor, "marker.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write("ok\n")

      first = ensure_trial_merge_verified(work, no_fetch=True)
      self.assertTrue(first.ok)
      self.assertEqual(first.status, "PASSED")

      second = ensure_trial_merge_verified(work, no_fetch=True)
      self.assertTrue(second.ok)
      self.assertEqual(second.status, "CACHED")

      cfg_path = os.path.join(work, ".workflow", "config.json")
      with open(cfg_path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
      cfg["testing"]["trialMergeSetupCommand"] = "true"
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)

      after_setup_change = ensure_trial_merge_verified(work, no_fetch=True)
      self.assertTrue(after_setup_change.ok)
      self.assertEqual(after_setup_change.status, "PASSED")
      self.assertFalse(after_setup_change.cached)

      cached_setup = ensure_trial_merge_verified(work, no_fetch=True)
      self.assertTrue(cached_setup.ok)
      self.assertEqual(cached_setup.status, "CACHED")

      cfg["testing"]["trialMergeSymlinkPaths"] = ["vendor_deps"]
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)

      after_symlink_change = ensure_trial_merge_verified(work, no_fetch=True)
      self.assertTrue(after_symlink_change.ok)
      self.assertEqual(after_symlink_change.status, "PASSED")
      self.assertFalse(after_symlink_change.cached)

      # Verify exception after symlink creation still preserves host directory.
      def _boom_shell(cmd, cwd, timeout_seconds, **_kwargs):
        raise KeyboardInterrupt("simulated interrupt after symlink creation")

      with patch.object(
          trial_merge_mod, "_run_regression_shell", side_effect=_boom_shell
      ):
        with self.assertRaises(KeyboardInterrupt):
          run_trial_merge_verification(work, no_fetch=True)
      self.assertTrue(os.path.isfile(os.path.join(host_vendor, "marker.txt")))
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

  def test_deleted_subproject_not_synthesized_by_nested_symlink_path(
      self,
  ) -> None:
    """Verify wt_sub_dir divergence guard runs before _prepare_worktree_symlinks (GH-350 BLOCKER-1)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      seed = repos["seed"]
      work = repos["work"]

      # Create a tracked subproject on main and bring it into the PR branch.
      sub_rel = os.path.join("packages", "api")
      os.makedirs(os.path.join(seed, sub_rel), exist_ok=True)
      with open(
          os.path.join(seed, sub_rel, "test_api.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write(
            "import unittest\n"
            "class TestApi(unittest.TestCase):\n"
            "  def test_ok(self):\n"
            "    self.assertTrue(True)\n"
        )
      _git(seed, "add", "-A")
      _git(seed, "commit", "-m", "feat: add packages/api subproject")
      _git(seed, "push", "origin", "main")
      _git(work, "fetch", "origin", "main")
      _git(work, "merge", "--no-edit", "origin/main")

      # Upstream origin/main removes packages/api completely.
      _git(seed, "rm", "-r", "packages/api")
      _git(seed, "commit", "-m", "refactor: remove packages/api")
      _git(seed, "push", "origin", "main")
      _git(work, "fetch", "origin", "main")

      # Host workspace still has gitignored packages/api/node_modules configured to symlink.
      host_nm = os.path.join(work, "packages", "api", "node_modules")
      os.makedirs(host_nm, exist_ok=True)
      with open(os.path.join(host_nm, "pkg.txt"), "w", encoding="utf-8") as fh:
        fh.write("ok\n")
      cfg_path = os.path.join(work, ".workflow", "config.json")
      with open(cfg_path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
      cfg["testing"]["trialMergeSymlinkPaths"] = ["packages/api/node_modules"]
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)

      decision = run_trial_merge_verification(
          work, subproject="packages/api", no_fetch=True
      )
      self.assertFalse(decision.ok)
      self.assertEqual(decision.status, "WORKTREE_ERROR")
      self.assertIsNotNone(decision.failure)
      self.assertEqual(decision.failure.code, "TRIAL_MERGE_WORKTREE_ERROR")
      self.assertIn("does not exist in combined", decision.failure.trigger)
      self.assertIsNone(load_trial_merge_receipt(work))
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

  def test_trial_merge_setup_command_timeout_and_shared_timeout_budget(
      self,
  ) -> None:
    """Verify setup timeout exits 124 as WORKTREE_ERROR and shares one monotonic budget with regression (GH-350 NBO-1, NBO-3)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(repos, "main_ok.py", "MAIN_OK = 1\n", "chore: advance main")
      _git(work, "fetch", "origin", "main")

      cfg_path = os.path.join(work, ".workflow", "config.json")
      with open(cfg_path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)

      # NBO-1: setup command timeout fails closed as WORKTREE_ERROR with exit_code=124.
      cfg["testing"]["trialMergeSetupCommand"] = "exec sleep 30"
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)

      timed_out = run_trial_merge_verification(
          work, timeout_seconds=0.2, no_fetch=True
      )
      self.assertFalse(timed_out.ok)
      self.assertEqual(timed_out.status, "WORKTREE_ERROR")
      self.assertEqual(timed_out.exit_code, 124)
      self.assertIsNotNone(timed_out.failure)
      self.assertEqual(timed_out.failure.code, "TRIAL_MERGE_WORKTREE_ERROR")
      self.assertIn("timed out", timed_out.failure.trigger.lower())
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

      # NBO-3: setup and regression share one monotonic deadline budget.
      cfg["testing"]["trialMergeSetupCommand"] = (
          "python3 -c 'import time; time.sleep(0.15)'"
      )
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)

      real_run_shell = trial_merge_mod._run_regression_shell
      observed_timeouts = []

      def _spy_shell(cmd, cwd, timeout_sec, **kwargs):
        observed_timeouts.append(timeout_sec)
        return real_run_shell(cmd, cwd, timeout_sec, **kwargs)

      with patch.object(
          trial_merge_mod, "_run_regression_shell", side_effect=_spy_shell
      ):
        shared_ok = run_trial_merge_verification(
            work, timeout_seconds=2.0, no_fetch=True
        )
      self.assertTrue(shared_ok.ok, f"Unexpected failure: {shared_ok.failure}")
      self.assertEqual(len(observed_timeouts), 2)
      self.assertAlmostEqual(observed_timeouts[0], 2.0, places=2)
      self.assertLess(observed_timeouts[1], 1.92)
      self.assertGreater(observed_timeouts[1], 0.0)

      # When setup exhausts the full budget, regression is not launched and fails with exit 124.
      with patch.dict(os.environ, {"MAKEFLOW_DISABLE_TEST_LOCK": "1"}):
        with patch.object(
            trial_merge_mod.time, "monotonic", side_effect=[100.0, 102.5]
        ):
          with patch.object(
              trial_merge_mod,
              "_run_regression_shell",
              return_value=(
                  subprocess.CompletedProcess(
                      args=["/bin/sh", "-c", "setup"],
                      returncode=0,
                      stdout="",
                      stderr="",
                  ),
                  "",
              ),
          ) as mock_shell:
            exhausted = run_trial_merge_verification(
                work, timeout_seconds=2.0, no_fetch=True
            )
      self.assertFalse(exhausted.ok)
      self.assertEqual(exhausted.status, "WORKTREE_ERROR")
      self.assertEqual(exhausted.exit_code, 124)
      self.assertEqual(mock_shell.call_count, 1)

  def test_ephemeral_trial_merge_disables_gpg_commit_signing(self) -> None:
    """Verify ephemeral trial-merge disables GPG signing under global or local commit.gpgsign=true (GH-448)."""
    broken_gpg = "/nonexistent/makeflow-broken-gpg-signer"
    for scope in ("global_git_config", "local_repo_config"):
      with self.subTest(scope=scope):
        with tempfile.TemporaryDirectory() as tmpdir:
          repos = _create_bare_and_clone_repo(tmpdir)
          work = repos["work"]
          _advance_main(repos, "ok.py", "OK = 1\n", "chore: advance main")

          if scope == "global_git_config":
            poisoned_cfg = os.path.join(tmpdir, "poisoned.gitconfig")
            with open(poisoned_cfg, "w", encoding="utf-8") as fh:
              fh.write(
                  "[commit]\n"
                  "\tgpgsign = true\n"
                  "[gpg]\n"
                  f"\tprogram = {broken_gpg}\n"
              )
            # Remove fixture's local override so work inherits host GIT_CONFIG_GLOBAL.
            _git(work, "config", "--unset", "commit.gpgsign")
            env_patch = {
                "GIT_CONFIG_GLOBAL": poisoned_cfg,
                "GIT_CONFIG_NOSYSTEM": "1",
            }
          else:
            _git(work, "config", "commit.gpgsign", "true")
            _git(work, "config", "gpg.program", broken_gpg)
            env_patch = {
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
            }

          with patch.dict(os.environ, env_patch):
            # Confirm poisoned signing config is genuinely active on work before trial-merge.
            self.assertEqual(
                _git(work, "config", "--bool", "--get", "commit.gpgsign"),
                "true",
            )
            self.assertEqual(
                _git(work, "config", "--get", "gpg.program"),
                broken_gpg,
            )

            decision = ensure_trial_merge_verified(work)

          self.assertTrue(
              decision.ok,
              f"Expected trial-merge to disable GPG signing ({scope}): {decision.failure}",
          )
          self.assertEqual(decision.status, "PASSED")
          self.assertFalse(decision.cached)
          receipt = load_trial_merge_receipt(work)
          self.assertIsNotNone(receipt)
          self.assertTrue(receipt["verified"])
          self.assertEqual(receipt["exit_code"], 0)
          self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])


def _advance_main(repos: dict, name: str, content: str, message: str) -> None:
  """Commit and push one file to origin/main from the seed clone."""
  with open(os.path.join(repos["seed"], name), "w", encoding="utf-8") as fh:
    fh.write(content)
  _git(repos["seed"], "add", "-A")
  _git(repos["seed"], "commit", "-m", message)
  _git(repos["seed"], "push", "origin", "main")


def _run_gate(work: str, *args: str) -> subprocess.CompletedProcess:
  """Run scripts/workflow_gates.py against a temporary repo root."""
  return subprocess.run(
      [
          sys.executable,
          os.path.join(_REPO_ROOT, "scripts", "workflow_gates.py"),
          "--repo-root",
          work,
          *args,
      ],
      capture_output=True,
      text=True,
      check=False,
  )


class TestTrialMergeTransitionWiring(unittest.TestCase):
  """Target 75 state machine, CLI, Makefile, and governance wiring (GH-343)."""

  def test_ready_to_land_and_land_pass_with_trial_merge_receipt(self) -> None:
    """Verify T70->T75 and T75->T80 pass on BEHIND_CLEAN with a passing trial-merge."""
    from lib.gates.state_machine import advance_workflow_target

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(repos, "ok.py", "OK = 1\n", "chore: compatible advance")
      head_before = _git(work, "rev-parse", "HEAD")
      ev = {"skipMainFetch": True}
      _git(work, "fetch", "origin", "main")
      ok, msg = advance_workflow_target("T70", "T75", ev, workspace_dir=work)
      self.assertTrue(ok, msg)
      self.assertIn("MAIN_SYNC_NOTICE", msg)
      self.assertIn("TRIAL_MERGE_VERIFIED", msg)
      self.assertIn("compatible advance", msg)
      self.assertTrue(
          os.path.isfile(os.path.join(work, DEFAULT_TRIAL_MERGE_RECEIPT_REL))
      )
      ok2, msg2 = advance_workflow_target(
          "T75", "T80", {**ev, "humanLandingApproved": True}, workspace_dir=work
      )
      self.assertTrue(ok2, msg2)
      self.assertIn("TRIAL_MERGE_VERIFIED", msg2)
      self.assertEqual(_git(work, "rev-parse", "HEAD"), head_before)
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

  def test_ready_to_land_blocks_on_semantic_conflict(self) -> None:
    """Verify T70->T75 fails closed with TRIAL_MERGE_SEMANTIC_CONFLICT after a semantic break."""
    from lib.gates.state_machine import advance_workflow_target

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(
          repos, "shared.py", "def compute(x):\n  return x + 100\n",
          "fix: change compute contract",
      )
      _git(work, "fetch", "origin", "main")
      ok, msg = advance_workflow_target(
          "T70", "T75", {"skipMainFetch": True}, workspace_dir=work
      )
      self.assertFalse(ok)
      self.assertIn("TRIAL_MERGE_SEMANTIC_CONFLICT", msg)
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

  def test_land_blocks_with_missing_regression_command(self) -> None:
    """Verify T75->T80 fails closed with MISSING_REGRESSION_COMMAND when none is configured."""
    from lib.gates.state_machine import advance_workflow_target

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir, regression_cmd="")
      work = repos["work"]
      _advance_main(repos, "ok.py", "OK = 1\n", "chore: advance")
      _git(work, "fetch", "origin", "main")
      ok, msg = advance_workflow_target(
          "T75",
          "T80",
          {"skipMainFetch": True, "humanLandingApproved": True},
          workspace_dir=work,
      )
      self.assertFalse(ok)
      self.assertIn("MISSING_REGRESSION_COMMAND", msg)

  def test_behind_clean_notice_keeps_scar_git_18_reference(self) -> None:
    """Verify the open-PR notice mentions the trial-merge and keeps SCAR-GIT-0018."""
    from lib.gates.state_machine import _format_behind_clean_notice

    text = _format_behind_clean_notice("T70", "T75", "origin/main", 2)
    self.assertIn("SCAR-GIT-0018", text)
    self.assertIn("trial-merge", text)

  def test_make_advance_timeout_for_t75_and_t80_uses_regression_timeout(
      self,
  ) -> None:
    """Verify T75 and T80 Make timeouts align with regression and host lock budgets (GH-834)."""
    from lib.gates.state_machine import _resolve_make_advance_timeout

    clean_lock_env = dict(os.environ)
    clean_lock_env.pop("MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS", None)
    clean_lock_env.pop("MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS", None)
    with tempfile.TemporaryDirectory() as tmpdir, patch.dict(
        os.environ, clean_lock_env, clear=True
    ):
      self.assertEqual(_resolve_make_advance_timeout("T75", {}, tmpdir), 2105.0)
      self.assertEqual(_resolve_make_advance_timeout("T80", {}, tmpdir), 2105.0)
      self.assertEqual(_resolve_make_advance_timeout("T45", {}, tmpdir), 30.0)

      cfg_dir = os.path.join(tmpdir, ".workflow")
      os.makedirs(cfg_dir, exist_ok=True)
      cfg_path = os.path.join(cfg_dir, "config.json")
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "testing": {
                    "regressionTimeoutSeconds": 300,
                    "serializeHostTests": True,
                    "testLockWaitSeconds": 120,
                }
            },
            fh,
        )
      self.assertEqual(_resolve_make_advance_timeout("T75", {}, tmpdir), 425.0)
      self.assertEqual(_resolve_make_advance_timeout("T80", {}, tmpdir), 425.0)

      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "testing": {
                    "regressionTimeoutSeconds": 300,
                    "serializeHostTests": False,
                    "testLockWaitSeconds": 120,
                }
            },
            fh,
        )
      self.assertEqual(_resolve_make_advance_timeout("T75", {}, tmpdir), 305.0)
      self.assertEqual(_resolve_make_advance_timeout("T80", {}, tmpdir), 305.0)

  def test_verify_trial_merge_cli_pass_and_semantic_fail_exit_codes(self) -> None:
    """Verify the verify-trial-merge gate exits 0 on pass and 2 with a Reflex on failure."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(repos, "ok.py", "OK = 1\n", "chore: advance")
      passed = _run_gate(work, "verify-trial-merge", "--json")
      self.assertEqual(passed.returncode, 0, passed.stderr)
      self.assertEqual(json.loads(passed.stdout)["status"], "PASSED")
      _advance_main(
          repos, "shared.py", "def compute(x):\n  return 0\n", "fix: break"
      )
      failed = _run_gate(work, "verify-trial-merge")
      self.assertEqual(failed.returncode, 2, failed.stderr)
      self.assertIn("TRIAL_MERGE_SEMANTIC_CONFLICT", failed.stdout + failed.stderr)

  def test_makefile_and_receipt_cleanup_and_governance_registration(self) -> None:
    """Verify Makefile recipe, intake cleanup, and governance tables know the trial-merge."""
    from lib.gates.intake_gates import cleanup_tdd_receipt
    from lib.gates.state_makefile import generate_state_makefile
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import (
        GOVERNANCE_FILE_RELPATHS,
        STATE_GOVERNANCE_RELPATHS,
    )
    from lib.guards.tdd_guard import CORE_GOVERNANCE_FILES

    with tempfile.TemporaryDirectory() as tmpdir:
      self.assertIn("verify-trial-merge:", generate_state_makefile(tmpdir))
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)
      receipt = os.path.join(state_dir, "75_trial_merge_receipt.json")
      with open(receipt, "w", encoding="utf-8") as fh:
        fh.write("{}")
      cleanup_tdd_receipt(tmpdir, "LOCAL-1")
      self.assertFalse(os.path.exists(receipt))
    self.assertIn("lib/gates/trial_merge.py", CORE_GOVERNANCE_FILES)
    self.assertIn("lib/gates/trial_merge.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/gates/trial_merge.py", HARNESS_INTERNAL_RELPATHS)
    self.assertIn(
        ".workflow/state/75_trial_merge_receipt.json", STATE_GOVERNANCE_RELPATHS
    )


class TestTrialMergeStructuredReflexPropagation(unittest.TestCase):
  """Verifies WorkflowGatesScript emits exact upstream trial-merge reflexes (GH-349)."""

  @staticmethod
  def _seed_ready_bot_triage(repo_root: str) -> None:
    """Seeds a valid canonical 70_bot_triage.json ready for T70 -> T75."""
    from lib.state_reports import StateReportStore

    state_dir = os.path.join(repo_root, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    res = StateReportStore(state_dir).submit(
        "bot_triage",
        {
            "hosting_mode": "GITHUB",
            "pr_number": 349,
            "ci_status": "PASSING",
            "quiescence_satisfied": True,
            "checks": [
                {"name": "ci", "status": "SUCCESS", "details": "All passed"}
            ],
            "findings": [],
            "ready_to_land": True,
        },
    )
    assert res.ok, res.errors

  def test_advance_ready_to_land_preserves_missing_regression_command_reflex(
      self,
  ) -> None:
    """T70->T75 emits MISSING_REGRESSION_COMMAND with config reflex, not merge reflex."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir, regression_cmd="")
      work = repos["work"]
      self._seed_ready_bot_triage(work)
      _advance_main(repos, "ok.py", "OK = 1\n", "chore: advance")
      _git(work, "fetch", "origin", "main")

      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              work,
              "advance",
              "--from",
              "T70",
              "--to",
              "T75",
              "--no-fetch",
              "--json",
          ],
          stdout=out,
          stderr=err,
      )

      self.assertEqual(rc, 2)
      payload = json.loads(err.getvalue())
      self.assertEqual(payload["scar_id"], "SCAR-GIT-0018")
      self.assertEqual(payload["violation_code"], "MISSING_REGRESSION_COMMAND")
      self.assertIn("testing.regressionCommand", payload["reflex"])
      self.assertNotIn("git merge origin/main", payload["reflex"])
      self.assertNotIn("rewind T30 -> T40", payload["reflex"])

  def test_advance_ready_to_land_preserves_worktree_error_reflex(self) -> None:
    """T70->T75 emits TRIAL_MERGE_WORKTREE_ERROR with its exact worktree reflex."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      self._seed_ready_bot_triage(work)
      _advance_main(repos, "ok.py", "OK = 1\n", "chore: advance")
      _git(work, "fetch", "origin", "main")

      real_run_git = trial_merge_mod._run_repo_git

      def _fail_worktree_add(cwd, *git_args, **kwargs):
        if "worktree" in git_args and "add" in git_args:
          return subprocess.CompletedProcess(
              args=["git", *git_args],
              returncode=128,
              stdout="",
              stderr="fatal: simulated worktree permission denied",
          )
        return real_run_git(cwd, *git_args, **kwargs)

      out, err = io.StringIO(), io.StringIO()
      with patch.object(
          trial_merge_mod, "_run_repo_git", side_effect=_fail_worktree_add
      ):
        rc = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                work,
                "advance",
                "--from",
                "T70",
                "--to",
                "T75",
                "--no-fetch",
                "--json",
            ],
            stdout=out,
            stderr=err,
        )

      self.assertEqual(rc, 2)
      payload = json.loads(err.getvalue())
      self.assertEqual(payload["scar_id"], "SCAR-GIT-0018")
      self.assertEqual(payload["violation_code"], "TRIAL_MERGE_WORKTREE_ERROR")
      self.assertIn("Inspect git worktree state and permissions", payload["reflex"])
      self.assertNotIn("rewind T30 -> T40", payload["reflex"])

  def test_advance_ready_to_land_preserves_semantic_conflict_reflex(self) -> None:
    """T70->T75 emits TRIAL_MERGE_SEMANTIC_CONFLICT with upstream semantic reflex."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      self._seed_ready_bot_triage(work)
      _advance_main(
          repos,
          "shared.py",
          "def compute(x):\n  return x + 100\n",
          "fix: change compute contract",
      )
      _git(work, "fetch", "origin", "main")

      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              work,
              "advance",
              "--from",
              "T70",
              "--to",
              "T75",
              "--no-fetch",
              "--json",
          ],
          stdout=out,
          stderr=err,
      )

      self.assertEqual(rc, 2)
      payload = json.loads(err.getvalue())
      self.assertEqual(payload["scar_id"], "SCAR-GIT-0018")
      self.assertEqual(payload["violation_code"], "TRIAL_MERGE_SEMANTIC_CONFLICT")
      self.assertIn("git merge origin/main", payload["reflex"])
      self.assertIn("Target 40 adversarial review", payload["reflex"])

  def test_trial_merge_module_removes_prose_scraping_helper(self) -> None:
    """lib.gates.trial_merge no longer exposes failure_from_blocked_message."""
    self.assertFalse(hasattr(trial_merge_mod, "failure_from_blocked_message"))


class TestTrialMergeFailureLogPersistence(unittest.TestCase):
  """GH-905: Primary-workspace failure log persistence before worktree teardown."""

  def test_working_tree_trial_merge_failure_persists_log_before_teardown_and_surfaces_summary(
      self,
  ) -> None:
    """GH-905: run_working_tree_trial_merge persists full log before worktree removal and surfaces test names."""
    from lib.gates.trial_merge import run_working_tree_trial_merge
    from lib.guards.regression_gate import (
        DEFAULT_REGRESSION_FAILURE_LOG_REL,
        compute_working_tree_hash,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(
          repos,
          "shared.py",
          "def compute(x):\n  return x + 100\n",
          "fix: change compute contract",
      )
      _git(work, "fetch", "origin", "main")

      # Add a wrapper script in the working tree that appends a long reflex footer.
      wrapper_path = os.path.join(work, "run_wrapped_tm.py")
      with open(wrapper_path, "w", encoding="utf-8") as fh:
        fh.write(
            "import subprocess, sys\n"
            "p = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', '.', '-p', 'test_*.py'], capture_output=True, text=True)\n"
            "sys.stdout.write('TM_STDOUT_MARKER\\n' + p.stdout)\n"
            "sys.stderr.write(p.stderr)\n"
            "if p.returncode != 0:\n"
            "  sys.stderr.write('=' * 80 + '\\n')\n"
            "  sys.stderr.write('[SCAR-ID: TEST-0009] WRAPPER_FAIL\\n')\n"
            "  sys.stderr.write('REFLEX (ACTION): ' + ('Y' * 280) + '\\n')\n"
            "  sys.stderr.write('=' * 80 + '\\n')\n"
            "  sys.stderr.write('make: *** [Makefile:442: _test-body] Error 2\\n')\n"
            "sys.exit(p.returncode)\n"
        )

      head_sha = _git(work, "rev-parse", "HEAD")
      upstream_sha = _git(work, "rev-parse", "origin/main")
      tree_hash = compute_working_tree_hash(work)
      log_path = os.path.join(work, DEFAULT_REGRESSION_FAILURE_LOG_REL)

      saw_log_before_teardown = []
      real_run_repo_git = trial_merge_mod._run_repo_git

      def _spy_run_repo_git(cwd, *args, **kwargs):
        if len(args) >= 2 and args[0] == "worktree" and args[1] == "remove":
          saw_log_before_teardown.append(os.path.isfile(log_path))
        return real_run_repo_git(cwd, *args, **kwargs)

      with patch.object(trial_merge_mod, "_run_repo_git", side_effect=_spy_run_repo_git):
        decision = run_working_tree_trial_merge(
            work,
            head_sha=head_sha,
            tree_hash=tree_hash,
            upstream_sha=upstream_sha,
            upstream_ref="origin/main",
            behind_count=1,
            rel_sub=".",
            resolved_cmd=f"{sys.executable} run_wrapped_tm.py",
            timeout_seconds=30.0,
        )

      self.assertFalse(decision.ok)
      self.assertEqual(decision.status, "SEMANTIC_CONFLICT")
      self.assertIsNotNone(decision.failure)
      self.assertEqual(decision.failure.code, "TRIAL_MERGE_SEMANTIC_CONFLICT")
      self.assertTrue(
          saw_log_before_teardown and all(saw_log_before_teardown),
          f"Expected 30_regression_failure.log written before worktree teardown, got {saw_log_before_teardown}",
      )
      self.assertIn("FAIL:", decision.failure.trigger)
      self.assertIn("test_feature", decision.failure.trigger)
      self.assertIn(DEFAULT_REGRESSION_FAILURE_LOG_REL, decision.failure.trigger)
      self.assertIn(DEFAULT_REGRESSION_FAILURE_LOG_REL, decision.failure.reflex)
      self.assertTrue(os.path.isfile(log_path))
      with open(log_path, "r", encoding="utf-8") as fh:
        log_text = fh.read()
      self.assertIn("TM_STDOUT_MARKER", log_text)
      self.assertIn("test_feature", log_text)
      self.assertIn("make: *** [Makefile:442: _test-body] Error 2", log_text)
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])

  def test_trial_merge_verification_failure_persists_log_and_pass_cleans_stale_log(
      self,
  ) -> None:
    """GH-905: Target 75 trial-merge persists failure log on conflict and unlinks it on pass."""
    from lib.guards.regression_gate import DEFAULT_REGRESSION_FAILURE_LOG_REL

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(
          repos,
          "shared.py",
          "def compute(x):\n  return x + 100\n",
          "fix: break compute contract",
      )
      _git(work, "fetch", "origin", "main")

      fail_dec = run_trial_merge_verification(work, no_fetch=True)
      self.assertFalse(fail_dec.ok)
      self.assertEqual(fail_dec.failure.code, "TRIAL_MERGE_SEMANTIC_CONFLICT")
      self.assertIn("test_feature", fail_dec.failure.trigger)
      self.assertIn(DEFAULT_REGRESSION_FAILURE_LOG_REL, fail_dec.failure.trigger)
      log_path = os.path.join(work, DEFAULT_REGRESSION_FAILURE_LOG_REL)
      self.assertTrue(os.path.isfile(log_path))

      # Restore compatible contract on origin/main and verify passing run removes stale log.
      _advance_main(
          repos,
          "shared.py",
          "def compute(x):\n  return x + 1\n",
          "fix: restore compute contract",
      )
      _git(work, "fetch", "origin", "main")
      pass_dec = run_trial_merge_verification(work, no_fetch=True)
      self.assertTrue(pass_dec.ok, f"Unexpected failure: {pass_dec.failure}")
      self.assertFalse(os.path.exists(log_path))

  def test_trial_merge_cleans_up_worktree_even_when_failure_log_is_symlink(
      self,
  ) -> None:
    """GH-905: Symlink failure log never blocks worktree cleanup or mutates symlink targets."""
    from lib.guards.regression_gate import DEFAULT_REGRESSION_FAILURE_LOG_REL

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      outside = os.path.join(tmpdir, "outside.txt")
      with open(outside, "w", encoding="utf-8") as fh:
        fh.write("KEEP_ME\n")
      log_path = os.path.join(work, DEFAULT_REGRESSION_FAILURE_LOG_REL)
      os.makedirs(os.path.dirname(log_path), exist_ok=True)
      os.symlink(outside, log_path)

      _advance_main(
          repos,
          "shared.py",
          "def compute(x):\n  return x + 100\n",
          "fix: break compute contract",
      )
      _git(work, "fetch", "origin", "main")

      fail_dec = run_trial_merge_verification(work, no_fetch=True)
      self.assertFalse(fail_dec.ok)
      self.assertEqual(fail_dec.failure.code, "TRIAL_MERGE_SEMANTIC_CONFLICT")
      self.assertIn("test_feature", fail_dec.failure.trigger)
      self.assertEqual(_list_worktree_paths(work), [os.path.realpath(work)])
      with open(outside, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "KEEP_ME\n")

  def test_nbo2_and_nbo3_custom_state_dir_and_reflex_omits_inspect_on_log_error(
      self,
  ) -> None:
    """GH-905 NBO-2/NBO-3: Custom state_dir hosts failure log, log_err is single-line, and reflex omits inspect on failure."""
    from lib.active_state import REGRESSION_FAILURE_LOG_FILENAME
    from lib.guards.regression_gate import DEFAULT_REGRESSION_FAILURE_LOG_REL

    with tempfile.TemporaryDirectory() as tmpdir:
      repos = _create_bare_and_clone_repo(tmpdir)
      work = repos["work"]
      _advance_main(
          repos,
          "shared.py",
          "def compute(x):\n  return x + 100\n",
          "fix: break compute contract",
      )
      _git(work, "fetch", "origin", "main")

      custom_state_dir = os.path.join(tmpdir, "custom_state")
      os.makedirs(custom_state_dir, exist_ok=True)
      fail_custom = run_trial_merge_verification(
          work, no_fetch=True, state_dir=custom_state_dir
      )
      self.assertFalse(fail_custom.ok)
      self.assertEqual(fail_custom.failure.code, "TRIAL_MERGE_SEMANTIC_CONFLICT")
      custom_log = os.path.join(custom_state_dir, REGRESSION_FAILURE_LOG_FILENAME)
      self.assertTrue(os.path.isfile(custom_log))
      self.assertFalse(os.path.exists(os.path.join(work, DEFAULT_REGRESSION_FAILURE_LOG_REL)))

      # Simulate multiline write error -> trigger stays single-line and reflex omits Inspect hint.
      with patch.object(
          trial_merge_mod,
          "write_regression_failure_log",
          return_value="line1\nline2 write error",
      ):
        fail_err = run_trial_merge_verification(work, no_fetch=True)
      self.assertFalse(fail_err.ok)
      self.assertNotIn("\n", fail_err.failure.trigger)
      self.assertIn("line1 line2 write error", fail_err.failure.trigger)
      self.assertNotIn(DEFAULT_REGRESSION_FAILURE_LOG_REL, fail_err.failure.reflex)


if __name__ == "__main__":
  unittest.main()

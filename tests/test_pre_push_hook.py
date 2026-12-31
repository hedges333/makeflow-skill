#!/usr/bin/env python3
"""Hermetic unit tests for .githooks/pre-push and Makefile setup-hooks (GH-366)."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)
HOOK_PATH = os.path.join(REPO_ROOT, ".githooks", "pre-push")
MAKEFILE_PATH = os.path.join(REPO_ROOT, "Makefile")
RECORD_SCRIPT_PATH = os.path.join(REPO_ROOT, "scripts", "record_verified_tree.py")
ZERO_SHA = "0" * 40
COMMIT_SHA = "a" * 40
REMOTE_SHA = "b" * 40


def _write_stub_make(directory: str, exit_code: int = 0) -> tuple[str, str]:
  """Creates an executable stub make script that logs invocations and exits with exit_code."""
  log_path = os.path.join(directory, "make_calls.log")
  stub_path = os.path.join(directory, "stub_make.sh")
  script = (
      "#!/bin/sh\n"
      f'printf "%s|%s\\n" "$(pwd)" "$*" >> "{log_path}"\n'
      f"exit {exit_code}\n"
  )
  with open(stub_path, "w", encoding="utf-8") as f:
    f.write(script)
  os.chmod(stub_path, os.stat(stub_path).st_mode | stat.S_IXUSR)
  return stub_path, log_path


def _init_temp_git_repo(directory: str) -> None:
  """Initializes an isolated Git repository in directory."""
  subprocess.run(
      ["git", "init", "-q", "-b", "main", directory],
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "-C", directory, "config", "user.email", "test@example.com"],
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "-C", directory, "config", "user.name", "Test User"],
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "-C", directory, "config", "commit.gpgsign", "false"],
      check=True,
      capture_output=True,
      text=True,
  )


def _commit_file(
    repo_dir: str, rel_path: str, content: str, message: str = "update"
) -> tuple[str, str]:
  """Writes rel_path, commits it, and returns (commit_sha, tree_sha)."""
  full_path = os.path.join(repo_dir, rel_path)
  os.makedirs(os.path.dirname(full_path), exist_ok=True)
  with open(full_path, "w", encoding="utf-8") as f:
    f.write(content)
  subprocess.run(
      ["git", "-C", repo_dir, "add", "--", rel_path],
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "-C", repo_dir, "commit", "-q", "-m", message],
      check=True,
      capture_output=True,
      text=True,
  )
  commit_sha = subprocess.run(
      ["git", "-C", repo_dir, "rev-parse", "HEAD"],
      check=True,
      capture_output=True,
      text=True,
  ).stdout.strip()
  tree_sha = subprocess.run(
      ["git", "-C", repo_dir, "rev-parse", "HEAD^{tree}"],
      check=True,
      capture_output=True,
      text=True,
  ).stdout.strip()
  return commit_sha, tree_sha


class TestPrePushHook(unittest.TestCase):
  """Verifies .githooks/pre-push behavior against Git pre-push stdin contracts."""

  def _run_hook(
      self,
      repo_dir: str,
      stdin_text: str,
      make_exit_code: int = 0,
      extra_env: dict[str, str] | None = None,
  ) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Executes .githooks/pre-push in repo_dir with a stub MAKE binary."""
    with tempfile.TemporaryDirectory() as stub_dir:
      stub_make, log_path = _write_stub_make(stub_dir, exit_code=make_exit_code)
      env = os.environ.copy()
      env["MAKE"] = stub_make
      env.pop("MAKEFLOW_FORCE_PRE_PUSH_TEST", None)
      env.pop("MAKEFLOW_VERIFIED_TREE_TTL", None)
      if extra_env:
        env.update(extra_env)
      proc = subprocess.run(
          [HOOK_PATH, "origin", "git@example.com:repo.git"],
          input=stdin_text,
          cwd=repo_dir,
          env=env,
          capture_output=True,
          text=True,
          timeout=15,
      )
      calls = []
      if os.path.exists(log_path):
        with open(log_path, "r", encoding="utf-8") as f:
          calls = [line.strip() for line in f if line.strip()]
      return proc, calls

  def test_hook_file_exists_and_is_executable(self) -> None:
    """Verifies .githooks/pre-push exists and has the executable permission bit."""
    self.assertTrue(
        os.path.isfile(HOOK_PATH), f"Missing pre-push hook at {HOOK_PATH}"
    )
    self.assertTrue(
        os.access(HOOK_PATH, os.X_OK),
        f"Pre-push hook must be executable: {HOOK_PATH}",
    )

  def test_push_to_main_runs_make_test_and_succeeds(self) -> None:
    """Verifies pushing refs/heads/main runs make test and exits 0 when tests pass."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      stdin_text = f"refs/heads/main {COMMIT_SHA} refs/heads/main {REMOTE_SHA}\n"
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=0)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(len(calls), 1)
      self.assertEqual(calls[0], f"{os.path.realpath(tmpdir)}|test")

  def test_push_to_main_blocks_when_make_test_fails(self) -> None:
    """Verifies pushing refs/heads/main blocks the push with non-zero exit when make test fails."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      stdin_text = f"refs/heads/main {COMMIT_SHA} refs/heads/main {REMOTE_SHA}\n"
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=2)
      self.assertEqual(proc.returncode, 2)
      self.assertEqual(len(calls), 1)
      self.assertIn("make test", proc.stderr.lower())

  def test_push_to_feature_branch_skips_make_test(self) -> None:
    """Verifies pushing a non-main branch exits 0 without invoking make test."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      stdin_text = (
          f"refs/heads/fix/366-make-test {COMMIT_SHA} "
          f"refs/heads/fix/366-make-test {REMOTE_SHA}\n"
      )
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=2)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(calls, [])

  def test_delete_main_ref_skips_make_test(self) -> None:
    """Verifies deleting refs/heads/main (zero local SHA) does not run make test."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      stdin_text = f"(delete) {ZERO_SHA} refs/heads/main {REMOTE_SHA}\n"
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=2)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(calls, [])

  def test_multi_ref_push_including_main_runs_make_test_once(self) -> None:
    """Verifies pushing multiple refs including main invokes make test exactly once."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      stdin_text = (
          f"refs/heads/feat/demo {COMMIT_SHA} refs/heads/feat/demo {REMOTE_SHA}\n"
          f"refs/heads/main {COMMIT_SHA} refs/heads/main {REMOTE_SHA}\n"
      )
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=0)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(len(calls), 1)
      self.assertEqual(calls[0], f"{os.path.realpath(tmpdir)}|test")

  def test_empty_stdin_exits_zero_without_running_make(self) -> None:
    """Verifies empty stdin exits 0 without invoking make test."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      proc, calls = self._run_hook(tmpdir, "", make_exit_code=2)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(calls, [])

  def test_fresh_verified_tree_stamp_skips_duplicate_make_test(self) -> None:
    """Verifies pre-push skips make test when a fresh stamp matches local_sha^{tree} (GH-924)."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      commit_sha, _ = _commit_file(tmpdir, "version.txt", "1.0.1\n", "release")
      record_verified_tree(tmpdir, shard="", now_epoch=int(time.time()))
      stdin_text = f"refs/heads/main {commit_sha} refs/heads/main {REMOTE_SHA}\n"
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=2)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(calls, [])
      self.assertIn("skipping duplicate run", proc.stderr.lower())

  def test_fresh_stamp_skips_when_pushing_main_and_release_tag_together(self) -> None:
    """Verifies pushing main plus a release tag skips make test when main tree matches stamp (GH-924)."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      commit_sha, _ = _commit_file(tmpdir, "version.txt", "1.0.1\n", "release")
      record_verified_tree(tmpdir, shard="", now_epoch=int(time.time()))
      stdin_text = (
          f"refs/heads/main {commit_sha} refs/heads/main {REMOTE_SHA}\n"
          f"refs/tags/v1.0.1 {commit_sha} refs/tags/v1.0.1 {ZERO_SHA}\n"
      )
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=2)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(calls, [])

  def test_stale_verified_tree_stamp_runs_make_test(self) -> None:
    """Verifies an expired stamp older than 900 seconds still runs make test (GH-924)."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      commit_sha, _ = _commit_file(tmpdir, "version.txt", "1.0.1\n", "release")
      record_verified_tree(tmpdir, shard="", now_epoch=int(time.time()) - 901)
      stdin_text = f"refs/heads/main {commit_sha} refs/heads/main {REMOTE_SHA}\n"
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=0)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(len(calls), 1)

  def test_future_and_malformed_stamps_fail_closed_and_run_make_test(self) -> None:
    """Verifies future-dated or malformed stamp files fail closed and run make test (GH-924)."""
    from lib.verified_tree import VERIFIED_TREE_STAMP_FILENAME

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      commit_sha, tree_sha = _commit_file(tmpdir, "a.txt", "v1\n", "init")
      stamp_path = os.path.join(tmpdir, ".git", VERIFIED_TREE_STAMP_FILENAME)
      stdin_text = f"refs/heads/main {commit_sha} refs/heads/main {REMOTE_SHA}\n"

      for bad_payload in (
          f"{tree_sha} {int(time.time()) + 120}\n",
          f"{tree_sha} {int(time.time())} extra\n",
          f"{tree_sha} 0{int(time.time())}\n",
          f"{tree_sha.upper()} {int(time.time())}\n",
          f"NOT_A_SHA {int(time.time())}\n",
          f"{tree_sha} notanumber\n",
          "",
      ):
        with open(stamp_path, "w", encoding="utf-8") as f:
          f.write(bad_payload)
        proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=0)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(calls), 1, f"Expected make test for bad stamp {bad_payload!r}")

  def test_custom_and_invalid_ttl_env_override_behavior(self) -> None:
    """Verifies MAKEFLOW_VERIFIED_TREE_TTL overrides TTL and invalid values fall back to 900s (GH-924)."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      commit_sha, _ = _commit_file(tmpdir, "version.txt", "1.0.1\n", "release")
      stdin_text = f"refs/heads/main {commit_sha} refs/heads/main {REMOTE_SHA}\n"
      now = int(time.time())

      # Age 10s skips under TTL=30 and runs under TTL=5.
      record_verified_tree(tmpdir, shard="", now_epoch=now - 10)
      proc_ok, calls_ok = self._run_hook(
          tmpdir, stdin_text, make_exit_code=2, extra_env={"MAKEFLOW_VERIFIED_TREE_TTL": "30"}
      )
      self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
      self.assertEqual(calls_ok, [])

      proc_exp, calls_exp = self._run_hook(
          tmpdir, stdin_text, make_exit_code=0, extra_env={"MAKEFLOW_VERIFIED_TREE_TTL": "5"}
      )
      self.assertEqual(proc_exp.returncode, 0, proc_exp.stderr)
      self.assertEqual(len(calls_exp), 1)

      # Invalid TTL values (non-numeric or leading zero) fall back to 900s default.
      for bad_ttl in ("abc", "010", "-5", ""):
        record_verified_tree(tmpdir, shard="", now_epoch=now - 10)
        proc_fb_hit, calls_fb_hit = self._run_hook(
            tmpdir, stdin_text, make_exit_code=2, extra_env={"MAKEFLOW_VERIFIED_TREE_TTL": bad_ttl}
        )
        self.assertEqual(proc_fb_hit.returncode, 0, proc_fb_hit.stderr)
        self.assertEqual(calls_fb_hit, [], f"Expected 900s fallback skip for TTL={bad_ttl!r}")

        record_verified_tree(tmpdir, shard="", now_epoch=now - 901)
        proc_fb_miss, calls_fb_miss = self._run_hook(
            tmpdir, stdin_text, make_exit_code=0, extra_env={"MAKEFLOW_VERIFIED_TREE_TTL": bad_ttl}
        )
        self.assertEqual(proc_fb_miss.returncode, 0, proc_fb_miss.stderr)
        self.assertEqual(len(calls_fb_miss), 1, f"Expected 900s fallback run for TTL={bad_ttl!r}")

  def test_file_edit_after_stamp_invalidates_tree_match_and_runs_make_test(self) -> None:
    """Verifies modifying any file after make test invalidates the stamp so pre-push runs make test (GH-924)."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      _commit_file(tmpdir, "version.txt", "1.0.1\n", "v1")
      record_verified_tree(tmpdir, shard="", now_epoch=int(time.time()))
      new_commit_sha, _ = _commit_file(tmpdir, "version.txt", "1.0.2\n", "v2")
      stdin_text = f"refs/heads/main {new_commit_sha} refs/heads/main {REMOTE_SHA}\n"
      proc, calls = self._run_hook(tmpdir, stdin_text, make_exit_code=0)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(len(calls), 1)

  def test_force_env_var_bypasses_fresh_verified_tree_stamp(self) -> None:
    """Verifies MAKEFLOW_FORCE_PRE_PUSH_TEST=1 always runs make test even on a fresh match (GH-924)."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      commit_sha, _ = _commit_file(tmpdir, "version.txt", "1.0.1\n", "release")
      record_verified_tree(tmpdir, shard="", now_epoch=int(time.time()))
      stdin_text = f"refs/heads/main {commit_sha} refs/heads/main {REMOTE_SHA}\n"
      proc, calls = self._run_hook(
          tmpdir,
          stdin_text,
          make_exit_code=0,
          extra_env={"MAKEFLOW_FORCE_PRE_PUSH_TEST": "1"},
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      self.assertEqual(len(calls), 1)

  def test_worktree_stamp_isolation_in_pre_push_hook(self) -> None:
    """Verifies pre-push reads only the active worktree git-dir stamp (GH-924)."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      main_repo = os.path.join(tmpdir, "main")
      wt_dir = os.path.join(tmpdir, "wt")
      _init_temp_git_repo(main_repo)
      commit_sha, _ = _commit_file(main_repo, "app.py", "x = 1\n", "init")
      subprocess.run(
          ["git", "-C", main_repo, "worktree", "add", "-q", "--detach", wt_dir, commit_sha],
          check=True,
          capture_output=True,
          text=True,
      )
      record_verified_tree(main_repo, shard="", now_epoch=int(time.time()))
      stdin_text = f"HEAD {commit_sha} refs/heads/main {REMOTE_SHA}\n"

      # Worktree has no stamp of its own, so pre-push must still run make test.
      proc_wt_miss, calls_wt_miss = self._run_hook(wt_dir, stdin_text, make_exit_code=0)
      self.assertEqual(proc_wt_miss.returncode, 0, proc_wt_miss.stderr)
      self.assertEqual(len(calls_wt_miss), 1)

      # Recording inside worktree allows worktree to skip duplicate make test.
      record_verified_tree(wt_dir, shard="", now_epoch=int(time.time()))
      proc_wt_hit, calls_wt_hit = self._run_hook(wt_dir, stdin_text, make_exit_code=2)
      self.assertEqual(proc_wt_hit.returncode, 0, proc_wt_hit.stderr)
      self.assertEqual(calls_wt_hit, [])


class TestSetupHooksMakefileTarget(unittest.TestCase):
  """Verifies Makefile setup-hooks target and help documentation."""

  def test_makefile_declares_setup_hooks_target_and_help(self) -> None:
    """Verifies Makefile includes setup-hooks in .PHONY, help, and recipes."""
    with open(MAKEFILE_PATH, "r", encoding="utf-8") as f:
      mk_text = f.read()
    self.assertIn("setup-hooks", mk_text)
    self.assertIn("setup-hooks:", mk_text)
    self.assertIn("make setup-hooks", mk_text)
    self.assertIn("core.hooksPath", mk_text)

  def test_make_setup_hooks_configures_core_hooks_path_hermetically(self) -> None:
    """Verifies make setup-hooks sets core.hooksPath to .githooks in an isolated temp repo."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      proc = subprocess.run(
          ["make", "-f", MAKEFILE_PATH, f"REPO_ROOT={tmpdir}", "setup-hooks"],
          capture_output=True,
          text=True,
          timeout=15,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      cfg = subprocess.run(
          ["git", "-C", tmpdir, "config", "--local", "--get", "core.hooksPath"],
          capture_output=True,
          text=True,
          check=True,
      )
      self.assertEqual(cfg.stdout.strip(), ".githooks")


class TestVerifiedTreeRecorder(unittest.TestCase):
  """Verifies lib/verified_tree.py, scripts/record_verified_tree.py, and Makefile wiring (GH-924)."""

  def test_clean_repo_records_head_tree_stamp_atomically(self) -> None:
    """Verifies record_verified_tree writes HEAD^{tree} and epoch inside .git/makeflow_verified_tree."""
    from lib.verified_tree import VERIFIED_TREE_STAMP_FILENAME, record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      _, tree_sha = _commit_file(tmpdir, "README.md", "hello\n", "init")
      result = record_verified_tree(tmpdir, shard="", now_epoch=1700000123)
      self.assertEqual(result.status, "recorded")
      self.assertEqual(result.tree_sha, tree_sha)
      self.assertEqual(result.epoch, 1700000123)
      expected_path = os.path.join(tmpdir, ".git", VERIFIED_TREE_STAMP_FILENAME)
      self.assertEqual(os.path.realpath(result.stamp_path), os.path.realpath(expected_path))
      with open(expected_path, "r", encoding="utf-8") as f:
        self.assertEqual(f.read(), f"{tree_sha} 1700000123\n")

  def test_unstaged_release_edits_record_working_tree_without_mutating_index(self) -> None:
    """Verifies unstaged edits hash the tested working tree and match the subsequent commit without dirtying index."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      _commit_file(tmpdir, "version.txt", "1.0.0\n", "init")
      with open(os.path.join(tmpdir, "version.txt"), "w", encoding="utf-8") as f:
        f.write("1.0.1\n")

      staged_before = subprocess.run(
          ["git", "-C", tmpdir, "diff", "--cached", "--name-only"],
          check=True,
          capture_output=True,
          text=True,
      ).stdout
      result = record_verified_tree(tmpdir, shard="", now_epoch=1700000200)
      staged_after = subprocess.run(
          ["git", "-C", tmpdir, "diff", "--cached", "--name-only"],
          check=True,
          capture_output=True,
          text=True,
      ).stdout
      self.assertEqual(staged_before, "")
      self.assertEqual(staged_after, "")
      self.assertEqual(result.status, "recorded")

      _, committed_tree = _commit_file(tmpdir, "version.txt", "1.0.1\n", "release")
      self.assertEqual(result.tree_sha, committed_tree)

  def test_worktree_writes_stamp_to_isolated_git_dir(self) -> None:
    """Verifies linked Git worktrees write stamps into their own git-dir without touching main .git."""
    from lib.verified_tree import VERIFIED_TREE_STAMP_FILENAME, record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      main_repo = os.path.join(tmpdir, "main")
      wt_dir = os.path.join(tmpdir, "wt")
      _init_temp_git_repo(main_repo)
      _commit_file(main_repo, "app.py", "x = 1\n", "init")
      subprocess.run(
          ["git", "-C", main_repo, "worktree", "add", "-q", "-b", "feat/wt", wt_dir],
          check=True,
          capture_output=True,
          text=True,
      )
      _, wt_tree = _commit_file(wt_dir, "app.py", "x = 2\n", "wt edit")

      result = record_verified_tree(wt_dir, shard="", now_epoch=1700000300)
      self.assertEqual(result.status, "recorded")
      self.assertEqual(result.tree_sha, wt_tree)
      self.assertTrue(os.path.isfile(result.stamp_path))
      self.assertIn("worktrees", result.stamp_path)
      main_stamp = os.path.join(main_repo, ".git", VERIFIED_TREE_STAMP_FILENAME)
      self.assertFalse(os.path.exists(main_stamp))

  def test_sharded_run_skips_writing_stamp(self) -> None:
    """Verifies non-empty SHARD skips writing a verified-tree stamp."""
    from lib.verified_tree import VERIFIED_TREE_STAMP_FILENAME, record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      _commit_file(tmpdir, "README.md", "hello\n", "init")
      result = record_verified_tree(tmpdir, shard="1/4", now_epoch=1700000400)
      self.assertEqual(result.status, "skipped")
      self.assertEqual(result.reason, "sharded_run")
      self.assertFalse(
          os.path.exists(os.path.join(tmpdir, ".git", VERIFIED_TREE_STAMP_FILENAME))
      )

  def test_non_git_directory_skips_cleanly(self) -> None:
    """Verifies non-Git directories skip stamp creation with exit code 0."""
    from lib.verified_tree import record_verified_tree

    with tempfile.TemporaryDirectory() as tmpdir:
      result = record_verified_tree(tmpdir, shard="", now_epoch=1700000500)
      self.assertEqual(result.status, "skipped")
      self.assertEqual(result.reason, "not_git_repo")

  def test_cli_script_and_makefile_wiring(self) -> None:
    """Verifies scripts/record_verified_tree.py CLI works and Makefile _test-body invokes it."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _init_temp_git_repo(tmpdir)
      _, tree_sha = _commit_file(tmpdir, "a.txt", "ok\n", "init")
      proc = subprocess.run(
          [
              sys.executable,
              RECORD_SCRIPT_PATH,
              "--repo-root",
              tmpdir,
              "--shard",
              "",
              "--json",
          ],
          capture_output=True,
          text=True,
          timeout=15,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      payload = json.loads(proc.stdout)
      self.assertEqual(payload["status"], "recorded")
      self.assertEqual(payload["treeSha"], tree_sha)

    with open(MAKEFILE_PATH, "r", encoding="utf-8") as f:
      mk_text = f.read()
    self.assertIn("record_verified_tree.py", mk_text)
    self.assertIn('--repo-root "$(REPO_ROOT)" --shard "$(SHARD)"', mk_text)


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit tests for .githooks/pre-push and Makefile setup-hooks (GH-366)."""

import os
import stat
import subprocess
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK_PATH = os.path.join(REPO_ROOT, ".githooks", "pre-push")
MAKEFILE_PATH = os.path.join(REPO_ROOT, "Makefile")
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
      ["git", "init", "-q", directory],
      check=True,
      capture_output=True,
      text=True,
  )


class TestPrePushHook(unittest.TestCase):
  """Verifies .githooks/pre-push behavior against Git pre-push stdin contracts."""

  def _run_hook(
      self,
      repo_dir: str,
      stdin_text: str,
      make_exit_code: int = 0,
  ) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Executes .githooks/pre-push in repo_dir with a stub MAKE binary."""
    stub_make, log_path = _write_stub_make(repo_dir, exit_code=make_exit_code)
    env = os.environ.copy()
    env["MAKE"] = stub_make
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


if __name__ == "__main__":
  unittest.main()

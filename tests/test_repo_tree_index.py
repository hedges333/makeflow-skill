#!/usr/bin/env python3
"""Unit, Git boundary, and CLI/Makefile tests for repository Git file tree indexing (GH-246)."""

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

import lib.repo_tree as repo_tree_mod  # noqa: E402
from lib.repo_tree import (  # noqa: E402
    RepoTreeCollector,
    RepoTreeError,
    RepoTreeIndex,
)
from lib.gates.workflow_gates import (  # noqa: E402
    WorkflowGatesScript,
    generate_state_makefile,
)


def _init_git_repo(repo_dir: str) -> None:
  """Initializes a minimal Git repository with local committer metadata."""
  subprocess.run(
      ["git", "init", "-q"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "config", "user.email", "test@example.com"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "config", "user.name", "Test User"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "config", "commit.gpgsign", "false"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
      text=True,
  )


class TestRepoTreeIndexUnit(unittest.TestCase):
  """Pure in-memory unit tests for RepoTreeIndex and RepoTreeCollector (GH-246, GH-514)."""

  def test_empty_greenfield_repo_index(self) -> None:
    """Empty greenfield repos report clean 0 files wording without threshold fields."""

    def fake_runner(cmd, cwd):
      self.assertEqual(
          cmd,
          ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
      )
      self.assertEqual(cwd, "/virtual/greenfield")
      return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    index = RepoTreeCollector("/virtual/greenfield", runner=fake_runner).collect()
    self.assertIsInstance(index, RepoTreeIndex)
    self.assertEqual(index.repo_root, "/virtual/greenfield")
    self.assertEqual(index.files, ())
    self.assertEqual(index.total_count, 0)
    self.assertEqual(index.filtered_count, 0)
    self.assertEqual(index.prefix, "")
    self.assertEqual(index.top_level_counts, {})
    self.assertFalse(hasattr(repo_tree_mod, "DEFAULT_REPO_TREE_THRESHOLD"))
    self.assertFalse(hasattr(RepoTreeIndex, "exceeds_threshold"))
    self.assertFalse(hasattr(RepoTreeIndex, "format_triage_summary"))

    formatted = index.format_index()
    self.assertIn("(0 files):", formatted)
    self.assertNotIn("0 of 0 files", formatted)

    count_summary = index.format_count_summary()
    self.assertIn("(0 files):", count_summary)
    self.assertNotIn("0 of 0 files", count_summary)

    payload = index.to_dict()
    self.assertEqual(payload["totalCount"], 0)
    self.assertEqual(payload["filteredCount"], 0)
    self.assertEqual(payload["returnedCount"], 0)
    self.assertEqual(payload["denominator"], "0 files")
    self.assertEqual(payload["files"], [])
    for removed_key in ("threshold", "triageRequired", "triageSummary", "triagePaths", "noLimit"):
      self.assertNotIn(removed_key, payload)

  def test_singular_and_sorted_deduplicated_nul_paths_with_spaces(self) -> None:
    """Collector formats singular/plural unfiltered counts and preserves spaces from NUL output."""

    def single_runner(cmd, cwd):
      return subprocess.CompletedProcess(cmd, 0, stdout="README.md\x00", stderr="")

    single_index = RepoTreeCollector("/virtual/single", runner=single_runner).collect()
    self.assertEqual(single_index.total_count, 1)
    self.assertIn("(1 file):", single_index.format_index())
    self.assertIn("(1 file):", single_index.format_count_summary())
    self.assertEqual(single_index.to_dict()["denominator"], "1 file")

    def fake_runner(cmd, cwd):
      return subprocess.CompletedProcess(
          cmd,
          0,
          stdout="dir with space/z file.py\x00README.md\x00dir with space/z file.py\x00lib/a.py\x00",
          stderr="",
      )

    index = RepoTreeCollector("/virtual/repo", runner=fake_runner).collect()
    self.assertEqual(
        index.files,
        ("README.md", "dir with space/z file.py", "lib/a.py"),
    )
    self.assertEqual(index.total_count, 3)
    self.assertEqual(index.filtered_count, 3)
    self.assertEqual(
        index.top_level_counts,
        {".": 1, "dir with space": 1, "lib": 1},
    )

    formatted = index.format_index()
    self.assertIn("(3 files):", formatted)
    self.assertNotIn("3 of 3 files", formatted)
    self.assertIn("dir with space/z file.py", formatted)
    self.assertIn("README.md", formatted)
    self.assertIn("lib/a.py", formatted)

  def test_prefix_filtering_preserves_total_denominator(self) -> None:
    """Prefix filtering restricts files to segment matches while keeping K of N files denominator."""

    def fake_runner(cmd, cwd):
      return subprocess.CompletedProcess(
          cmd,
          0,
          stdout="lib/a.py\x00lib/b.py\x00lib_extra/c.py\x00tests/test_a.py\x00",
          stderr="",
      )

    index = RepoTreeCollector("/virtual/repo", runner=fake_runner).collect(
        prefix="./lib/"
    )
    self.assertEqual(index.prefix, "lib")
    self.assertEqual(index.files, ("lib/a.py", "lib/b.py"))
    self.assertEqual(index.total_count, 4)
    self.assertEqual(index.filtered_count, 2)
    self.assertEqual(
        index.top_level_counts,
        {"lib": 2, "lib_extra": 1, "tests": 1},
    )
    formatted = index.format_index()
    self.assertIn("2 of 4 files, prefix=lib", formatted)
    self.assertNotIn("lib_extra/c.py", formatted)
    self.assertIn("2 of 4 files, prefix=lib", index.format_count_summary())
    self.assertEqual(index.to_dict()["denominator"], "2 of 4 files")

  def test_over_500_files_returns_unbounded_with_count_only_and_approved_limit(self) -> None:
    """Trees with >500 files return all paths without threshold triage; count_only and approved_limit work."""
    paths = [f"pkg_{i // 100}/mod_{i:03d}.py" for i in range(600)]

    def fake_runner(cmd, cwd):
      return subprocess.CompletedProcess(
          cmd,
          0,
          stdout="\x00".join(paths) + "\x00",
          stderr="",
      )

    index = RepoTreeCollector("/virtual/large", runner=fake_runner).collect()
    self.assertEqual(index.total_count, 600)
    self.assertEqual(index.filtered_count, 600)

    full_dict = index.to_dict()
    self.assertEqual(full_dict["totalCount"], 600)
    self.assertEqual(full_dict["filteredCount"], 600)
    self.assertEqual(full_dict["returnedCount"], 600)
    self.assertEqual(full_dict["denominator"], "600 files")
    self.assertIs(full_dict["truncated"], False)
    self.assertIs(full_dict["countOnly"], False)
    self.assertEqual(len(full_dict["files"]), 600)
    self.assertIn("(600 files):", full_dict["formattedIndex"])
    self.assertNotIn("600 of 600", full_dict["formattedIndex"])

    count_dict = index.to_dict(count_only=True)
    self.assertIs(count_dict["countOnly"], True)
    self.assertEqual(count_dict["files"], [])
    self.assertEqual(count_dict["returnedCount"], 0)
    self.assertEqual(count_dict["denominator"], "600 files")
    self.assertEqual(count_dict["topLevelCounts"], {f"pkg_{k}": 100 for k in range(6)})

    limited_dict = index.to_dict(approved_limit=2)
    self.assertIs(limited_dict["truncated"], True)
    self.assertEqual(limited_dict["approvedLimit"], 2)
    self.assertEqual(limited_dict["files"], ["pkg_0/mod_000.py", "pkg_0/mod_001.py"])
    self.assertEqual(limited_dict["denominator"], "2 of 600 files")
    self.assertIn("2 of 600 files, approved_limit=2", limited_dict["formattedIndex"])

  def test_invalid_inputs_and_runner_failures_raise(self) -> None:
    """Git failures and invalid prefix or approved_limit values raise explicit errors."""

    def failing_runner(cmd, cwd):
      return subprocess.CompletedProcess(
          cmd, 128, stdout="", stderr="fatal: not a git repository"
      )

    collector = RepoTreeCollector("/virtual/non-git", runner=failing_runner)
    with self.assertRaises(RepoTreeError):
      collector.collect()

    def ok_runner(cmd, cwd):
      return subprocess.CompletedProcess(cmd, 0, stdout="a.py\x00", stderr="")

    ok_collector = RepoTreeCollector("/virtual/repo", runner=ok_runner)
    for bad_prefix in ("../outside", "/etc/passwd", "a/../b"):
      with self.subTest(bad_prefix=bad_prefix):
        with self.assertRaises(RepoTreeError):
          ok_collector.collect(prefix=bad_prefix)

    idx = ok_collector.collect()
    for bad_int in (0, -1, True):
      with self.subTest(bad_int=bad_int):
        with self.assertRaises(ValueError):
          idx.format_index(approved_limit=bad_int)
        with self.assertRaises(ValueError):
          idx.to_dict(approved_limit=bad_int)


class TestRepoTreeGitBoundary(unittest.TestCase):
  """Hermetic Git repository boundary tests using TemporaryDirectory (GH-246, GH-514)."""

  def test_real_git_ls_files_empty_greenfield_repo(self) -> None:
    """Fresh git init repository produces 0 files without error."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      _init_git_repo(tmp_dir)
      index = RepoTreeCollector(tmp_dir).collect()
      self.assertEqual(index.total_count, 0)
      self.assertEqual(index.filtered_count, 0)
      self.assertEqual(index.files, ())
      self.assertIn("(0 files):", index.format_index())

  def test_real_git_ls_files_tracked_untracked_spaces_and_gitignore(self) -> None:
    """Collects tracked and untracked files with spaces while excluding gitignored files."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      _init_git_repo(tmp_dir)
      with open(os.path.join(tmp_dir, ".gitignore"), "w", encoding="utf-8") as f:
        f.write("*.log\nignored_dir/\n")
      with open(os.path.join(tmp_dir, "tracked.py"), "w", encoding="utf-8") as f:
        f.write("print('tracked')\n")
      subprocess.run(
          ["git", "add", ".gitignore", "tracked.py"],
          cwd=tmp_dir,
          check=True,
          capture_output=True,
          text=True,
      )
      subprocess.run(
          ["git", "commit", "-m", "init", "-q"],
          cwd=tmp_dir,
          check=True,
          capture_output=True,
          text=True,
      )

      spaced_dir = os.path.join(tmp_dir, "sub dir")
      os.makedirs(spaced_dir)
      with open(os.path.join(spaced_dir, "new file.py"), "w", encoding="utf-8") as f:
        f.write("# untracked\n")
      with open(os.path.join(tmp_dir, "debug.log"), "w", encoding="utf-8") as f:
        f.write("ignored\n")
      ignored_dir = os.path.join(tmp_dir, "ignored_dir")
      os.makedirs(ignored_dir)
      with open(os.path.join(ignored_dir, "secret.txt"), "w", encoding="utf-8") as f:
        f.write("ignored\n")

      index = RepoTreeCollector(tmp_dir).collect()
      self.assertEqual(
          index.files,
          (".gitignore", "sub dir/new file.py", "tracked.py"),
      )
      self.assertEqual(index.total_count, 3)
      self.assertNotIn("debug.log", index.files)
      self.assertNotIn("ignored_dir/secret.txt", index.files)

  def test_real_non_git_directory_raises_repo_tree_error(self) -> None:
    """Non-Git workspace directory raises RepoTreeError."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      with self.assertRaises(RepoTreeError):
        RepoTreeCollector(tmp_dir).collect()


class TestWorkflowGatesRepoTreeCliAndMakefile(unittest.TestCase):
  """Tests WorkflowGatesScript repo-tree subcommand and Makefile target generation (GH-246, GH-514)."""

  def test_generate_state_makefile_declares_repo_tree(self) -> None:
    """generate_state_makefile declares repo-tree target, PHONY, and active env vars without NO_LIMIT."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      mk_text = generate_state_makefile(tmp_dir)
      for expected in (
          "repo-tree",
          "PATH_PREFIX ?=",
          "TREE_LIMIT ?=",
          "COUNT_ONLY ?=",
          "repo-tree:",
      ):
        with self.subTest(token=expected):
          self.assertIn(expected, mk_text)
      self.assertNotIn("NO_LIMIT", mk_text)

  def test_cli_repo_tree_empty_singular_and_populated_repos(self) -> None:
    """repo-tree exits 0 and prints clean unfiltered wording on empty, singular, and populated repos."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      _init_git_repo(tmp_dir)
      out = io.StringIO()
      err = io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "repo-tree"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertIn("(0 files):", out.getvalue())
      self.assertNotIn("0 of 0 files", out.getvalue())

      with open(os.path.join(tmp_dir, "main.py"), "w", encoding="utf-8") as f:
        f.write("print('ok')\n")
      out2 = io.StringIO()
      err2 = io.StringIO()
      rc2 = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "repo-tree"],
          stdout=out2,
          stderr=err2,
      )
      self.assertEqual(rc2, 0, err2.getvalue())
      self.assertIn("(1 file):", out2.getvalue())
      self.assertIn("main.py", out2.getvalue())

  def test_cli_repo_tree_over_500_files_and_on_demand_options(self) -> None:
    """Repositories over 500 files exit 0 without triage; --prefix, --count-only, --approved-limit, and --make-env work."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      _init_git_repo(tmp_dir)
      with open(os.path.join(tmp_dir, ".gitignore"), "w", encoding="utf-8") as f:
        f.write(".venv/\n*.tmp\n")
      os.makedirs(os.path.join(tmp_dir, "lib"))
      os.makedirs(os.path.join(tmp_dir, "tests"))
      os.makedirs(os.path.join(tmp_dir, ".venv"))
      with open(os.path.join(tmp_dir, ".venv", "ignored.py"), "w", encoding="utf-8") as f:
        f.write("# ignored\n")
      with open(os.path.join(tmp_dir, "skip.tmp"), "w", encoding="utf-8") as f:
        f.write("# ignored\n")
      for i in range(510):
        subdir = "lib" if i < 260 else "tests"
        with open(os.path.join(tmp_dir, subdir, f"f_{i:03d}.py"), "w", encoding="utf-8") as f:
          f.write("# file\n")

      # Unbounded default over 500 files exits 0 with simplified count wording (511 files including .gitignore)
      out_full = io.StringIO()
      err_full = io.StringIO()
      rc_full = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "repo-tree"],
          stdout=out_full,
          stderr=err_full,
      )
      self.assertEqual(rc_full, 0, err_full.getvalue())
      self.assertNotIn("REPO_TREE_VOLUME_TRIAGE_REQUIRED", err_full.getvalue())
      self.assertIn("(511 files):", out_full.getvalue())
      self.assertNotIn("511 of 511", out_full.getvalue())
      self.assertIn("lib/f_000.py", out_full.getvalue())
      self.assertNotIn(".venv/ignored.py", out_full.getvalue())
      self.assertNotIn("skip.tmp", out_full.getvalue())

      # JSON output over 500 files returns full list with no triage fields
      out_json = io.StringIO()
      err_json = io.StringIO()
      rc_json = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "repo-tree", "--json"],
          stdout=out_json,
          stderr=err_json,
      )
      self.assertEqual(rc_json, 0, err_json.getvalue())
      payload = json.loads(out_json.getvalue())
      self.assertEqual(payload["totalCount"], 511)
      self.assertEqual(payload["returnedCount"], 511)
      self.assertEqual(payload["denominator"], "511 files")
      self.assertNotIn("triageRequired", payload)
      self.assertNotIn("threshold", payload)

      # --prefix lib filters cleanly
      out_prefix = io.StringIO()
      err_prefix = io.StringIO()
      rc_prefix = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "repo-tree", "--prefix", "lib"],
          stdout=out_prefix,
          stderr=err_prefix,
      )
      self.assertEqual(rc_prefix, 0, err_prefix.getvalue())
      self.assertIn("260 of 511 files, prefix=lib", out_prefix.getvalue())
      self.assertIn("lib/f_000.py", out_prefix.getvalue())
      self.assertNotIn("tests/f_260.py", out_prefix.getvalue())

      # --approved-limit 2 bounds output
      out_limit = io.StringIO()
      err_limit = io.StringIO()
      rc_limit = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "repo-tree", "--approved-limit", "2"],
          stdout=out_limit,
          stderr=err_limit,
      )
      self.assertEqual(rc_limit, 0, err_limit.getvalue())
      self.assertIn("2 of 511 files, approved_limit=2", out_limit.getvalue())

      # --count-only prints top-level breakdown without file paths
      out_count = io.StringIO()
      err_count = io.StringIO()
      rc_count = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "repo-tree", "--count-only"],
          stdout=out_count,
          stderr=err_count,
      )
      self.assertEqual(rc_count, 0, err_count.getvalue())
      self.assertIn("(511 files):", out_count.getvalue())
      self.assertIn("lib/: 260", out_count.getvalue())
      self.assertNotIn("lib/f_000.py", out_count.getvalue())

      # --make-env hydration for PATH_PREFIX, TREE_LIMIT, and COUNT_ONLY
      with mock.patch.dict(
          os.environ,
          {"PATH_PREFIX": "lib", "TREE_LIMIT": "1"},
          clear=False,
      ):
        out_env = io.StringIO()
        err_env = io.StringIO()
        rc_env = WorkflowGatesScript().execute(
            args=["--repo-root", tmp_dir, "repo-tree", "--make-env"],
            stdout=out_env,
            stderr=err_env,
        )
        self.assertEqual(rc_env, 0, err_env.getvalue())
        self.assertIn("1 of 511 files", out_env.getvalue())
        self.assertIn("lib/f_000.py", out_env.getvalue())
        self.assertNotIn("lib/f_001.py", out_env.getvalue())

      with mock.patch.dict(
          os.environ,
          {"COUNT_ONLY": "1"},
          clear=False,
      ):
        out_cnt_env = io.StringIO()
        err_cnt_env = io.StringIO()
        rc_cnt_env = WorkflowGatesScript().execute(
            args=["--repo-root", tmp_dir, "repo-tree", "--make-env"],
            stdout=out_cnt_env,
            stderr=err_cnt_env,
        )
        self.assertEqual(rc_cnt_env, 0, err_cnt_env.getvalue())
        self.assertIn("(511 files):", out_cnt_env.getvalue())
        self.assertNotIn("lib/f_000.py", out_cnt_env.getvalue())

      with mock.patch.dict(os.environ, {"TREE_LIMIT": "0"}, clear=False):
        out_bad_env = io.StringIO()
        err_bad_env = io.StringIO()
        rc_bad_env = WorkflowGatesScript().execute(
            args=["--repo-root", tmp_dir, "repo-tree", "--make-env"],
            stdout=out_bad_env,
            stderr=err_bad_env,
        )
        self.assertEqual(rc_bad_env, 1)
        self.assertIn(
            "TREE_LIMIT must be a positive integer.",
            err_bad_env.getvalue(),
        )

  def test_cli_repo_tree_rejects_removed_or_invalid_args_and_non_git(self) -> None:
    """Removed flags and invalid args fail on a valid Git repo with exact stderr; non-Git emits REPO_TREE_COLLECTION_FAILED."""
    with tempfile.TemporaryDirectory() as git_dir:
      _init_git_repo(git_dir)
      with open(os.path.join(git_dir, "main.py"), "w", encoding="utf-8") as f:
        f.write("print('ok')\n")

      # Baseline proof (SCAR-TEST-0050): bare repo-tree succeeds on this fixture.
      base_out = io.StringIO()
      base_err = io.StringIO()
      base_rc = WorkflowGatesScript().execute(
          args=["--repo-root", git_dir, "repo-tree"],
          stdout=base_out,
          stderr=base_err,
      )
      self.assertEqual(base_rc, 0, base_err.getvalue())

      for bad_args, expected_err in (
          (
              ["--repo-root", git_dir, "repo-tree", "--threshold", "500"],
              "unrecognized arguments: --threshold 500",
          ),
          (
              ["--repo-root", git_dir, "repo-tree", "--no-limit"],
              "unrecognized arguments: --no-limit",
          ),
          (
              ["--repo-root", git_dir, "repo-tree", "--approved-limit", "0"],
              "--approved-limit must be a positive integer.",
          ),
          (
              ["--repo-root", git_dir, "repo-tree", "--count-only", "--approved-limit", "2"],
              "--count-only cannot be combined with --approved-limit.",
          ),
      ):
        with self.subTest(bad_args=bad_args):
          out = io.StringIO()
          err = io.StringIO()
          rc = WorkflowGatesScript().execute(
              args=bad_args,
              stdout=out,
              stderr=err,
          )
          self.assertEqual(rc, 1)
          self.assertIn(expected_err, err.getvalue())

    with tempfile.TemporaryDirectory() as non_git_dir:
      out = io.StringIO()
      err = io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=["--repo-root", non_git_dir, "repo-tree"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 2)
      self.assertIn("REPO_TREE_COLLECTION_FAILED", err.getvalue())


if __name__ == "__main__":
  unittest.main()

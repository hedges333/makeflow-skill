"""Unit and hermetic Git integration tests for lib/repo_grep.py (GH-610)."""

import dataclasses
import os
import subprocess
import sys
import tempfile
import unittest
from typing import List, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.repo_grep import (  # noqa: E402
    DEFAULT_TIMEOUT_SECONDS,
    MAX_TIMEOUT_SECONDS,
    RepoGrepCollector,
    RepoGrepError,
    RepoGrepMatch,
    RepoGrepResult,
    run_repo_grep_query,
)


def _completed(
    args: List[str], returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess:
  """Builds a synthetic CompletedProcess for in-memory runner tests."""
  return subprocess.CompletedProcess(
      args=args, returncode=returncode, stdout=stdout, stderr=stderr
  )


def _init_git_repo(repo_dir: str, files: dict) -> None:
  """Initializes a hermetic Git repository with committed files."""
  env = dict(os.environ)
  env.update({
      "GIT_CONFIG_GLOBAL": os.devnull,
      "GIT_AUTHOR_NAME": "Test User",
      "GIT_AUTHOR_EMAIL": "test@example.com",
      "GIT_COMMITTER_NAME": "Test User",
      "GIT_COMMITTER_EMAIL": "test@example.com",
  })
  subprocess.run(
      ["git", "init", "-q"],
      cwd=repo_dir,
      env=env,
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "config", "commit.gpgsign", "false"],
      cwd=repo_dir,
      env=env,
      check=True,
      capture_output=True,
      text=True,
  )
  for rel_path, content in files.items():
    abs_path = os.path.join(repo_dir, rel_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    with open(abs_path, "w", encoding="utf-8") as fh:
      fh.write(content)
  subprocess.run(
      ["git", "add", "."],
      cwd=repo_dir,
      env=env,
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "commit", "-q", "-m", "init"],
      cwd=repo_dir,
      env=env,
      check=True,
      capture_output=True,
      text=True,
  )


class TestRepoGrepUnit(unittest.TestCase):
  """Pure in-memory unit tests for RepoGrepCollector and value objects (GH-610)."""

  def test_constants_and_value_object_immutability(self) -> None:
    """Checks default timeout bounds and frozen dataclass fields."""
    self.assertEqual(DEFAULT_TIMEOUT_SECONDS, 15)
    self.assertEqual(MAX_TIMEOUT_SECONDS, 30)

    match = RepoGrepMatch(path="lib/a.py", line=12, text="def foo():")
    self.assertEqual(
        match.to_dict(),
        {"path": "lib/a.py", "line": 12, "text": "def foo():"},
    )
    with self.assertRaises(dataclasses.FrozenInstanceError):
      match.line = 99  # type: ignore[misc]

  def test_normal_match_parsing_and_argv_hardening(self) -> None:
    """Parses NUL-delimited matches (with colons) and enforces -e, --no-textconv, and --."""
    recorded: List[Tuple[List[str], str, int]] = []

    def fake_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      recorded.append((list(cmd), cwd, timeout))
      stdout = (
          "lib/a.py\x0010\x00url = 'https://example.com:8080/a'\n"
          "lib/a.py\x0025\x00\n"
          "lib/b.py\x003\x00def bar(x: int) -> None:\n"
      )
      return _completed(cmd, 0, stdout=stdout)

    collector = RepoGrepCollector(
        "/virtual/repo", runner=fake_runner, timeout_seconds=12
    )
    result = collector.collect(
        pattern="-n",
        path_prefix="./lib/",
        fixed_strings=True,
        ignore_case=True,
    )

    self.assertIsInstance(result, RepoGrepResult)
    self.assertEqual(len(recorded), 1)
    cmd, cwd, timeout = recorded[0]
    self.assertEqual(cwd, "/virtual/repo")
    self.assertEqual(timeout, 12)
    self.assertEqual(cmd[:8], [
        "git",
        "-c",
        "grep.column=false",
        "-c",
        "grep.fallbackToNoIndex=false",
        "-c",
        "grep.patternType=basic",
        "grep",
    ])
    for flag in ("-n", "-I", "--no-color", "--no-textconv", "--no-column", "-z", "-F", "-i"):
      self.assertIn(flag, cmd)
    e_idx = cmd.index("-e")
    self.assertEqual(cmd[e_idx + 1], "-n")
    self.assertEqual(cmd[-2:], ["--", "lib"])

    self.assertEqual(result.total_matches, 3)
    self.assertEqual(result.file_count, 2)
    self.assertEqual(result.paths, ("lib",))
    self.assertEqual(result.matches[0], RepoGrepMatch("lib/a.py", 10, "url = 'https://example.com:8080/a'"))
    self.assertEqual(result.matches[1], RepoGrepMatch("lib/a.py", 25, ""))
    self.assertEqual(result.matches[2], RepoGrepMatch("lib/b.py", 3, "def bar(x: int) -> None:"))

    payload = result.to_dict()
    self.assertEqual(payload["totalMatches"], 3)
    self.assertEqual(payload["fileCount"], 2)
    self.assertEqual(payload["returnedCount"], 3)
    self.assertEqual(payload["denominator"], "3 matches")
    self.assertIs(payload["truncated"], False)
    self.assertIsNone(payload["approvedLimit"])
    self.assertIs(payload["countOnly"], False)
    self.assertIs(payload["filesOnly"], False)
    self.assertEqual(len(payload["matches"]), 3)

  def test_approved_limit_reports_exact_m_of_n_without_silent_truncation(self) -> None:
    """Enforces SCAR-TOOL-0016 exact M of N coverage on approvedLimit and zero default cap."""
    stdout = "".join(f"lib/f{i}.py\x00{i}\x00match {i}\n" for i in range(1, 6))

    def fake_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      return _completed(cmd, 0, stdout=stdout)

    result = RepoGrepCollector("/virtual/repo", runner=fake_runner).collect(
        pattern="match"
    )
    unlimited = result.to_dict()
    self.assertEqual(unlimited["totalMatches"], 5)
    self.assertEqual(unlimited["returnedCount"], 5)
    self.assertIs(unlimited["truncated"], False)
    self.assertEqual(len(unlimited["matches"]), 5)

    limited = result.to_dict(approved_limit=2)
    self.assertEqual(limited["totalMatches"], 5)
    self.assertEqual(limited["fileCount"], 5)
    self.assertEqual(limited["returnedCount"], 2)
    self.assertEqual(limited["approvedLimit"], 2)
    self.assertIs(limited["truncated"], True)
    self.assertEqual(limited["denominator"], "2 of 5 matches")
    self.assertEqual(len(limited["matches"]), 2)
    self.assertEqual(limited["matches"][0]["path"], "lib/f1.py")
    self.assertEqual(limited["matches"][1]["path"], "lib/f2.py")

  def test_count_only_mode_returns_exact_counts_without_match_lines(self) -> None:
    """countOnly runs git grep -c -z and returns totalMatches, fileCount, and fileCounts."""
    recorded: List[List[str]] = []

    def fake_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      recorded.append(list(cmd))
      return _completed(cmd, 0, stdout="lib/a.py\x004\nlib/b.py\x002\n")

    result = run_repo_grep_query(
        "/virtual/repo",
        pattern="def ",
        count_only=True,
        runner=fake_runner,
    )
    self.assertIn("-c", recorded[0])
    self.assertNotIn("-n", recorded[0])
    self.assertNotIn("-l", recorded[0])

    payload = result.to_dict()
    self.assertIs(payload["countOnly"], True)
    self.assertIs(payload["filesOnly"], False)
    self.assertEqual(payload["totalMatches"], 6)
    self.assertEqual(payload["fileCount"], 2)
    self.assertEqual(payload["returnedCount"], 0)
    self.assertEqual(payload["fileCounts"], {"lib/a.py": 4, "lib/b.py": 2})
    self.assertEqual(payload["matches"], [])
    self.assertEqual(payload["files"], [])
    self.assertIs(payload["truncated"], False)
    self.assertEqual(payload["denominator"], "6 matches in 2 files")

  def test_files_only_mode_and_approved_limit(self) -> None:
    """filesOnly runs git grep -l -z and supports exact M of N approvedLimit."""
    recorded: List[List[str]] = []

    def fake_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      recorded.append(list(cmd))
      return _completed(cmd, 0, stdout="lib/b.py\x00lib/a.py\x00lib/c.py\x00")

    result = run_repo_grep_query(
        "/virtual/repo",
        pattern="foo",
        files_only=True,
        runner=fake_runner,
    )
    self.assertIn("-l", recorded[0])
    self.assertNotIn("-n", recorded[0])

    full_payload = result.to_dict()
    self.assertIs(full_payload["filesOnly"], True)
    self.assertIsNone(full_payload["totalMatches"])
    self.assertEqual(full_payload["fileCount"], 3)
    self.assertEqual(full_payload["returnedCount"], 3)
    self.assertEqual(full_payload["files"], ["lib/a.py", "lib/b.py", "lib/c.py"])
    self.assertEqual(full_payload["matches"], [])
    self.assertIs(full_payload["truncated"], False)
    self.assertEqual(full_payload["denominator"], "3 files")

    limited_payload = result.to_dict(approved_limit=2)
    self.assertIsNone(limited_payload["totalMatches"])
    self.assertEqual(limited_payload["fileCount"], 3)
    self.assertEqual(limited_payload["returnedCount"], 2)
    self.assertEqual(limited_payload["files"], ["lib/a.py", "lib/b.py"])
    self.assertIs(limited_payload["truncated"], True)
    self.assertEqual(limited_payload["denominator"], "2 of 3 files")

  def test_zero_matches_exit_code_1_returns_empty_result(self) -> None:
    """git grep exit code 1 with empty stderr returns zero matches cleanly."""
    def fake_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      return _completed(cmd, 1, stdout="", stderr="")

    result = run_repo_grep_query(
        "/virtual/repo", pattern="no_such_symbol", runner=fake_runner
    )
    payload = result.to_dict()
    self.assertEqual(payload["totalMatches"], 0)
    self.assertEqual(payload["fileCount"], 0)
    self.assertEqual(payload["matches"], [])
    self.assertEqual(payload["files"], [])
    self.assertIs(payload["truncated"], False)

  def test_embedded_control_and_unicode_separators_not_split(self) -> None:
    """Preserves form feeds and Unicode line separators inside matched lines while handling CRLF."""
    def normal_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      stdout = (
          "lib/a.py\x001\x00before\x0cafter\r\n"
          "lib/a.py\x002\x00uni\u2028sep\u2029end\n"
      )
      return _completed(cmd, 0, stdout=stdout)

    result = run_repo_grep_query(
        "/virtual/repo", pattern="before", runner=normal_runner
    )
    self.assertEqual(result.total_matches, 2)
    self.assertEqual(result.matches[0], RepoGrepMatch("lib/a.py", 1, "before\x0cafter"))
    self.assertEqual(result.matches[1], RepoGrepMatch("lib/a.py", 2, "uni\u2028sep\u2029end"))

    def count_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      return _completed(cmd, 0, stdout="lib/a.py\x002\r\n")

    count_res = run_repo_grep_query(
        "/virtual/repo", pattern="before", count_only=True, runner=count_runner
    )
    self.assertEqual(count_res.file_counts, {"lib/a.py": 2})

  def test_validation_errors_and_option_injection_rejection(self) -> None:
    """Rejects bad patterns, traversal/option-like paths, bad limits, and mode conflicts with explicit reasons."""
    def noop_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      raise AssertionError(f"Runner must not be called on invalid input: {cmd}")

    collector = RepoGrepCollector("/virtual/repo", runner=noop_runner)

    for bad_pattern, reason_re in (
        ("", r"non-empty string"),
        ("\x00bad", r"NUL bytes"),
        (123, r"non-empty string"),
    ):
      with self.subTest(bad_pattern=bad_pattern):
        with self.assertRaisesRegex(RepoGrepError, reason_re):
          collector.collect(pattern=bad_pattern)  # type: ignore[arg-type]

    for bad_path, reason_re in (
        ("/", r"repository-relative"),
        ("///", r"repository-relative"),
        ("\\", r"repository-relative"),
        ("/etc/passwd", r"repository-relative"),
        ("../secret.py", r"traversal"),
        ("lib/../secret.py", r"traversal"),
        ("--exec=sh", r"option injection"),
        ("-n", r"option injection"),
        ("a\x00b", r"NUL bytes"),
    ):
      with self.subTest(bad_path=bad_path):
        with self.assertRaisesRegex(RepoGrepError, reason_re):
          collector.collect(pattern="foo", path_prefix=bad_path)
        with self.assertRaisesRegex(RepoGrepError, reason_re):
          collector.collect(pattern="foo", paths=[bad_path])

    with self.assertRaisesRegex(RepoGrepError, r"sequence of path strings"):
      collector.collect(pattern="foo", paths="lib/a.py")  # type: ignore[arg-type]

    with self.assertRaisesRegex(ValueError, r"either path_prefix or paths"):
      collector.collect(pattern="foo", path_prefix="lib", paths=["tests"])

    with self.assertRaisesRegex(ValueError, r"files_only.*count_only"):
      collector.collect(pattern="foo", files_only=True, count_only=True)

    for bad_timeout in (0, -1, 31, True, "10"):
      with self.subTest(bad_timeout=bad_timeout):
        with self.assertRaisesRegex(ValueError, r"timeout_seconds must be an integer"):
          RepoGrepCollector("/virtual/repo", runner=noop_runner, timeout_seconds=bad_timeout)  # type: ignore[arg-type]

    empty_res = RepoGrepResult(repo_root="/virtual/repo", pattern="foo", count_only=True)
    with self.assertRaisesRegex(ValueError, r"approved_limit.*count_only"):
      empty_res.to_dict(approved_limit=5)

    normal_res = RepoGrepResult(repo_root="/virtual/repo", pattern="foo")
    for bad_limit in (0, -2, True, False, "5"):
      with self.subTest(bad_limit=bad_limit):
        with self.assertRaisesRegex(ValueError, r"approved_limit must be a positive integer"):
          normal_res.to_dict(approved_limit=bad_limit)  # type: ignore[arg-type]

  def test_git_error_and_timeout_raise_repo_grep_error(self) -> None:
    """Non-zero exit codes >= 2 and subprocess TimeoutExpired raise RepoGrepError with reason."""
    def failing_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      return _completed(cmd, 128, stdout="", stderr="fatal: not a git repository")

    with self.assertRaisesRegex(RepoGrepError, r"not a git repository"):
      run_repo_grep_query("/virtual/repo", pattern="foo", runner=failing_runner)

    def timeout_runner(
        cmd: List[str], cwd: str, timeout: int
    ) -> subprocess.CompletedProcess:
      raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)

    with self.assertRaisesRegex(RepoGrepError, r"Failed to run git grep"):
      run_repo_grep_query("/virtual/repo", pattern="foo", runner=timeout_runner)


class TestRepoGrepRealGitIntegration(unittest.TestCase):
  """Hermetic real-Git tests inside tempfile.TemporaryDirectory() (GH-610)."""

  def test_real_git_grep_filters_modes_and_leading_dash_pattern(self) -> None:
    """Verifies real git grep execution across normal, countOnly, filesOnly, fixedStrings, and -e."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      _init_git_repo(
          tmp_dir,
          {
              "lib/alpha.py": "def Alpha():\n  flag = '--open-files-in-pager'\n  url = 'http://x:1'\n",
              "lib/beta.py": "def alpha_helper():\n  return 'alpha.beta'\n",
              "tests/test_alpha.py": "def test_alpha():\n  assert 'alpha.beta'\n",
          },
      )

      # Case-insensitive normal search across full repo
      res_all = run_repo_grep_query(tmp_dir, pattern="alpha", ignore_case=True)
      payload_all = res_all.to_dict()
      self.assertEqual(payload_all["totalMatches"], 5)
      self.assertEqual(payload_all["fileCount"], 3)
      self.assertIs(payload_all["truncated"], False)

      # path_prefix restricts to lib/
      res_lib = run_repo_grep_query(
          tmp_dir, pattern="alpha", ignore_case=True, path_prefix="lib"
      )
      self.assertEqual(res_lib.file_count, 2)
      self.assertEqual(res_lib.total_matches, 3)

      # paths list deduplicates and filters
      res_paths = run_repo_grep_query(
          tmp_dir,
          pattern="alpha",
          ignore_case=True,
          paths=["./tests/test_alpha.py", "tests/test_alpha.py"],
      )
      self.assertEqual(res_paths.file_count, 1)
      self.assertEqual(res_paths.total_matches, 2)

      # fixed_strings treats '.' literally
      res_fixed = run_repo_grep_query(
          tmp_dir, pattern="alpha.beta", fixed_strings=True
      )
      self.assertEqual(res_fixed.total_matches, 2)
      self.assertEqual(res_fixed.file_count, 2)

      # Leading-dash pattern does not trigger option injection
      res_dash = run_repo_grep_query(
          tmp_dir, pattern="--open-files-in-pager", fixed_strings=True
      )
      self.assertEqual(res_dash.total_matches, 1)
      self.assertEqual(res_dash.matches[0].path, "lib/alpha.py")
      self.assertEqual(res_dash.matches[0].line, 2)

      # count_only returns exact counts
      res_count = run_repo_grep_query(
          tmp_dir, pattern="alpha", ignore_case=True, count_only=True
      )
      count_payload = res_count.to_dict()
      self.assertEqual(count_payload["totalMatches"], 5)
      self.assertEqual(count_payload["fileCount"], 3)
      self.assertEqual(
          count_payload["fileCounts"],
          {"lib/alpha.py": 1, "lib/beta.py": 2, "tests/test_alpha.py": 2},
      )

      # files_only returns sorted matching paths and totalMatches=None
      res_files = run_repo_grep_query(
          tmp_dir, pattern="alpha", ignore_case=True, files_only=True
      )
      self.assertIsNone(res_files.total_matches)
      files_payload = res_files.to_dict()
      self.assertIsNone(files_payload["totalMatches"])
      self.assertEqual(
          files_payload["files"],
          ["lib/alpha.py", "lib/beta.py", "tests/test_alpha.py"],
      )

      # approved_limit returns exact M of N
      limited = res_all.to_dict(approved_limit=2)
      self.assertEqual(limited["returnedCount"], 2)
      self.assertEqual(limited["denominator"], "2 of 5 matches")
      self.assertIs(limited["truncated"], True)

      # Zero matches returns empty result
      res_none = run_repo_grep_query(tmp_dir, pattern="zzz_not_present_zzz")
      self.assertEqual(res_none.total_matches, 0)

  def test_non_git_directory_and_missing_root_raise_error(self) -> None:
    """Rejects non-Git directories and nonexistent workspace paths with explicit reasons."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      with self.assertRaisesRegex(RepoGrepError, r"git grep failed"):
        run_repo_grep_query(tmp_dir, pattern="foo")
      missing = os.path.join(tmp_dir, "does-not-exist")
      with self.assertRaisesRegex(RepoGrepError, r"does not exist"):
        run_repo_grep_query(missing, pattern="foo")

  def test_user_gitconfig_grep_settings_neutralized(self) -> None:
    """Neutralizes host grep.column, grep.fallbackToNoIndex, and grep.patternType config."""
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp_dir:
      repo_dir = os.path.join(tmp_dir, "repo")
      non_git_dir = os.path.join(tmp_dir, "non_git")
      os.makedirs(repo_dir)
      os.makedirs(non_git_dir)
      _init_git_repo(
          repo_dir,
          {"lib/sample.py": "val = 'alphaXbeta'\n"},
      )
      with open(
          os.path.join(non_git_dir, "host_secret.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write("alphaXbeta\n")

      poisoned_cfg = os.path.join(tmp_dir, "poisoned.gitconfig")
      with open(poisoned_cfg, "w", encoding="utf-8") as fh:
        fh.write(
            "[grep]\n"
            "  column = true\n"
            "  fallbackToNoIndex = true\n"
            "  patternType = fixed\n"
        )

      with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": poisoned_cfg}):
        # Regex '.' must still match 'alphaXbeta' and match text must have no '<col>\x00' prefix
        res = run_repo_grep_query(repo_dir, pattern="alpha.beta")
        self.assertEqual(res.total_matches, 1)
        self.assertEqual(res.matches[0].line, 1)
        self.assertEqual(res.matches[0].text, "val = 'alphaXbeta'")
        self.assertNotIn("\x00", res.matches[0].text)

        # Non-Git directory must still fail closed despite grep.fallbackToNoIndex=true
        with self.assertRaisesRegex(RepoGrepError, r"git grep failed"):
          run_repo_grep_query(non_git_dir, pattern="alphaXbeta")


if __name__ == "__main__":
  unittest.main()

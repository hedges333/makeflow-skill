#!/usr/bin/env python3
"""Hermetic unit and Git boundary tests for bounded Git ancestry inspection (GH-393)."""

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

from lib.git_ancestry import (  # noqa: E402
    DEFAULT_MAX_PATCH_BYTES,
    DEFAULT_ONELINE_LIMIT,
    DEFAULT_PATCH_LIMIT,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_ONELINE_LIMIT,
    MAX_PATCH_BYTES_CEILING,
    MAX_PATCH_LIMIT,
    MAX_TIMEOUT_SECONDS,
    MIN_PATCH_BYTES,
    VALID_ANCESTRY_MODES,
    GitAncestryCollector,
    GitAncestryError,
    GitAncestryResult,
    GitCommitEntry,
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


def _commit_file(repo_dir: str, rel_path: str, content: str, message: str) -> None:
  """Writes a file inside repo_dir, stages it, and commits with message."""
  full_path = os.path.join(repo_dir, rel_path)
  os.makedirs(os.path.dirname(full_path), exist_ok=True)
  with open(full_path, "w", encoding="utf-8") as handle:
    handle.write(content)
  subprocess.run(
      ["git", "add", rel_path],
      cwd=repo_dir,
      check=True,
      capture_output=True,
      text=True,
  )
  subprocess.run(
      ["git", "commit", "-m", message, "-q"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
      text=True,
  )


class TestGitAncestryUnit(unittest.TestCase):
  """Pure in-memory unit tests for GitAncestryCollector and value objects (GH-393)."""

  def test_constants_and_module_has_no_shebang(self) -> None:
    """Verifies bounded default constants and zero-shebang SCAR-ARCH-0005 rule."""
    self.assertEqual(DEFAULT_ONELINE_LIMIT, 10)
    self.assertEqual(MAX_ONELINE_LIMIT, 50)
    self.assertEqual(DEFAULT_PATCH_LIMIT, 3)
    self.assertEqual(MAX_PATCH_LIMIT, 10)
    self.assertEqual(DEFAULT_MAX_PATCH_BYTES, 32768)
    self.assertEqual(MIN_PATCH_BYTES, 256)
    self.assertEqual(MAX_PATCH_BYTES_CEILING, 131072)
    self.assertEqual(DEFAULT_TIMEOUT_SECONDS, 15)
    self.assertEqual(MAX_TIMEOUT_SECONDS, 30)
    self.assertEqual(VALID_ANCESTRY_MODES, ("oneline", "patch"))

    mod_path = os.path.join(REPO_ROOT, "lib", "git_ancestry.py")
    with open(mod_path, "r", encoding="utf-8") as handle:
      first_line = handle.readline()
    self.assertFalse(
        first_line.startswith("#!"),
        "lib/git_ancestry.py must omit executable shebang headers (SCAR-ARCH-0005).",
    )

  def test_collect_oneline_parses_structured_records_and_pr_numbers(self) -> None:
    """Parses RS/US-delimited git log records into frozen GitCommitEntry objects."""
    seen_calls = []
    raw_output = (
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\x1faaaaaaa\x1f"
        "2026-12-01T10:00:00Z\x1fAlice\x1f"
        "feat(scars): add lifecycle (closes #391) (#398)\x1e"
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\x1fbbbbbbb\x1f"
        "2026-11-30T09:00:00Z\x1fBob\x1f"
        "fix(mcp): guard deleted cwd (#352) (#352)\x1e"
    )

    def fake_runner(cmd, cwd, timeout):
      seen_calls.append((cmd, cwd, timeout))
      return subprocess.CompletedProcess(cmd, 0, stdout=raw_output, stderr="")

    collector = GitAncestryCollector(
        "/virtual/repo", runner=fake_runner, timeout_seconds=10
    )
    result = collector.collect_oneline(
        paths=["./lib/repo_tree.py", "lib/repo_tree.py"], limit=5
    )

    self.assertIsInstance(result, GitAncestryResult)
    self.assertEqual(result.mode, "oneline")
    self.assertEqual(result.paths, ("lib/repo_tree.py",))
    self.assertEqual(result.limit, 5)
    self.assertFalse(result.empty_repo)
    self.assertFalse(result.truncated)
    self.assertEqual(len(result.commits), 2)

    first = result.commits[0]
    self.assertIsInstance(first, GitCommitEntry)
    self.assertEqual(first.sha, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    self.assertEqual(first.short_sha, "aaaaaaa")
    self.assertEqual(first.date, "2026-12-01T10:00:00Z")
    self.assertEqual(first.author, "Alice")
    self.assertEqual(first.subject, "feat(scars): add lifecycle (closes #391) (#398)")
    self.assertEqual(first.pr_numbers, (398,))
    self.assertEqual(
        first.format_oneline(),
        "aaaaaaa feat(scars): add lifecycle (closes #391) (#398)",
    )
    self.assertEqual(result.commits[1].pr_numbers, (352,))

    self.assertEqual(len(seen_calls), 1)
    cmd, cwd, timeout = seen_calls[0]
    self.assertEqual(cwd, "/virtual/repo")
    self.assertEqual(timeout, 10)
    self.assertEqual(cmd[:3], ["git", "log", "-n5"])
    self.assertEqual(cmd[-2:], ["--", "lib/repo_tree.py"])

    payload = result.to_dict()
    self.assertEqual(payload["mode"], "oneline")
    self.assertEqual(payload["commitCount"], 2)
    self.assertEqual(payload["paths"], ["lib/repo_tree.py"])
    self.assertEqual(payload["commits"][0]["shortSha"], "aaaaaaa")
    self.assertEqual(payload["commits"][0]["prNumbers"], [398])
    self.assertIn("aaaaaaa feat(scars): add lifecycle", payload["formattedText"])

  def test_collect_patch_uses_safe_flags_and_truncates_utf8_bytes(self) -> None:
    """collect_patch passes --no-ext-diff --no-textconv and truncates oversized diffs."""
    seen_cmds = []
    meta_out = (
        "cccccccccccccccccccccccccccccccccccccccc\x1fccccccc\x1f"
        "2026-12-02T12:00:00Z\x1fAlice\x1ffix: harden guard (#401)\x1e"
    )
    patch_body = "diff --git a/lib/x.py b/lib/x.py\n" + ("+é" * 200)

    def fake_runner(cmd, cwd, timeout):
      seen_cmds.append(cmd)
      if "-p" in cmd:
        return subprocess.CompletedProcess(cmd, 0, stdout=patch_body, stderr="")
      return subprocess.CompletedProcess(cmd, 0, stdout=meta_out, stderr="")

    collector = GitAncestryCollector("/virtual/repo", runner=fake_runner)
    # 33-byte header + 74 * 3-byte '+é' = 255 bytes; byte 256 is '+',
    # byte 257 splits the 2-byte 'é' codepoint mid-character (NBO-3).
    result = collector.collect_patch(
        paths=["lib/x.py"], limit=2, max_patch_bytes=257
    )

    self.assertEqual(len(seen_cmds), 2)
    patch_cmd = seen_cmds[1]
    self.assertIn("--no-ext-diff", patch_cmd)
    self.assertIn("--no-textconv", patch_cmd)
    self.assertIn("-p", patch_cmd)
    self.assertEqual(patch_cmd[-2:], ["--", "lib/x.py"])

    self.assertEqual(result.mode, "patch")
    self.assertTrue(result.truncated)
    self.assertEqual(result.max_patch_bytes, 257)
    self.assertEqual(len(result.patch.encode("utf-8")), 256)
    self.assertTrue(result.patch.endswith("+"))
    self.assertIn("truncated at 257 bytes", result.format_text())
    self.assertIs(result.to_dict()["truncated"], True)

  def test_validation_rejects_bad_paths_limits_timeouts_and_empty_patch_paths(
      self,
  ) -> None:
    """Rejects path traversal, flag injection, invalid bounds, and empty patch paths."""

    def noop_runner(cmd, cwd, timeout):
      return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    for bad_timeout in (0, -1, MAX_TIMEOUT_SECONDS + 1, True):
      with self.subTest(bad_timeout=bad_timeout):
        with self.assertRaises(ValueError):
          GitAncestryCollector(
              "/virtual/repo", runner=noop_runner, timeout_seconds=bad_timeout
          )

    collector = GitAncestryCollector("/virtual/repo", runner=noop_runner)
    for bad_path in (
        "",
        "   ",
        "/etc/passwd",
        "../outside.py",
        "a/../b.py",
        "--exec=sh",
        "-n100",
        "bad\x00path.py",
    ):
      with self.subTest(bad_path=bad_path):
        with self.assertRaises(GitAncestryError):
          collector.collect_oneline(paths=[bad_path])

    with self.assertRaises(GitAncestryError):
      collector.collect_patch(paths=[])

    for bad_limit in (0, -2, MAX_ONELINE_LIMIT + 1, False):
      with self.subTest(oneline_limit=bad_limit):
        with self.assertRaises(ValueError):
          collector.collect_oneline(limit=bad_limit)

    for bad_patch_limit in (0, MAX_PATCH_LIMIT + 1, True):
      with self.subTest(patch_limit=bad_patch_limit):
        with self.assertRaises(ValueError):
          collector.collect_patch(paths=["lib/a.py"], limit=bad_patch_limit)

    for bad_bytes in (MIN_PATCH_BYTES - 1, MAX_PATCH_BYTES_CEILING + 1, True):
      with self.subTest(max_patch_bytes=bad_bytes):
        with self.assertRaises(ValueError):
          collector.collect_patch(paths=["lib/a.py"], max_patch_bytes=bad_bytes)

  def test_timeout_and_git_error_raise_git_ancestry_error(self) -> None:
    """TimeoutExpired and non-unborn git failures raise GitAncestryError."""

    def timeout_runner(cmd, cwd, timeout):
      raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)

    with self.assertRaises(GitAncestryError):
      GitAncestryCollector(
          "/virtual/repo", runner=timeout_runner
      ).collect_oneline()

    def non_git_runner(cmd, cwd, timeout):
      return subprocess.CompletedProcess(
          cmd, 128, stdout="", stderr="fatal: not a git repository"
      )

    with self.assertRaises(GitAncestryError):
      GitAncestryCollector(
          "/virtual/not-git", runner=non_git_runner
      ).collect_oneline()

  def test_default_runner_forces_c_locale_and_deleted_cwd_safe_abspath(self) -> None:
    """NBO-4 and NBO-5: Forces LC_ALL=C in git env and handles deleted CWD cleanly."""
    with mock.patch("lib.git_ancestry.subprocess.run") as mock_run:
      mock_run.return_value = subprocess.CompletedProcess(
          ["git", "log"], 0, stdout="", stderr=""
      )
      with tempfile.TemporaryDirectory() as tmp_dir:
        GitAncestryCollector(tmp_dir).collect_oneline()
      self.assertEqual(mock_run.call_count, 1)
      run_kwargs = mock_run.call_args.kwargs
      self.assertIsInstance(run_kwargs.get("env"), dict)
      self.assertEqual(run_kwargs["env"].get("LC_ALL"), "C")

    with mock.patch("os.getcwd", side_effect=FileNotFoundError(2, "deleted cwd")):
      collector = GitAncestryCollector("relative/deleted/cwd")
      with self.assertRaises(GitAncestryError):
        collector.collect_oneline()


class TestGitAncestryGitBoundary(unittest.TestCase):
  """Hermetic real-Git repository boundary tests using TemporaryDirectory (GH-393)."""

  def test_unborn_empty_repo_returns_empty_result_cleanly(self) -> None:
    """Fresh git init repo with zero commits returns empty_repo=True without error."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      _init_git_repo(tmp_dir)
      collector = GitAncestryCollector(tmp_dir)
      oneline = collector.collect_oneline()
      self.assertTrue(oneline.empty_repo)
      self.assertEqual(oneline.commits, ())
      self.assertIn("empty repository", oneline.format_text())

      patch_res = collector.collect_patch(paths=["README.md"])
      self.assertTrue(patch_res.empty_repo)
      self.assertEqual(patch_res.commits, ())
      self.assertEqual(patch_res.patch, "")

  def test_real_git_oneline_and_patch_ancestry_respects_paths_and_limits(
      self,
  ) -> None:
    """Collects real Git history filtered by relative paths and bounded limits."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      _init_git_repo(tmp_dir)
      _commit_file(tmp_dir, "lib/alpha.py", "X = 1\n", "feat: init alpha (#10)")
      _commit_file(tmp_dir, "lib/beta.py", "Y = 1\n", "feat: init beta (#11)")
      _commit_file(tmp_dir, "lib/alpha.py", "X = 2\n", "fix: guard alpha (#12)")
      _commit_file(tmp_dir, "lib/alpha.py", "X = 3\n", "refactor: polish alpha (#13)")

      collector = GitAncestryCollector(tmp_dir)
      oneline = collector.collect_oneline(paths=["lib/alpha.py"], limit=2)
      self.assertFalse(oneline.empty_repo)
      self.assertEqual(len(oneline.commits), 2)
      self.assertEqual(oneline.commits[0].subject, "refactor: polish alpha (#13)")
      self.assertEqual(oneline.commits[0].pr_numbers, (13,))
      self.assertEqual(oneline.commits[1].subject, "fix: guard alpha (#12)")
      self.assertEqual(oneline.commits[1].pr_numbers, (12,))

      patch_res = collector.collect_patch(paths=["lib/alpha.py"], limit=1)
      self.assertEqual(len(patch_res.commits), 1)
      self.assertFalse(patch_res.truncated)
      self.assertIn("-X = 2", patch_res.patch)
      self.assertIn("+X = 3", patch_res.patch)
      self.assertNotIn("Y = 1", patch_res.patch)

  def test_non_git_directory_raises_git_ancestry_error(self) -> None:
    """Non-Git directory fails closed with GitAncestryError."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      with self.assertRaises(GitAncestryError):
        GitAncestryCollector(tmp_dir).collect_oneline()


class TestWorkflowGatesGitAncestryCliAndMakefile(unittest.TestCase):
  """Tests WorkflowGatesScript git-ancestry subcommand and Makefile target (GH-393)."""

  def test_generate_state_makefile_declares_git_ancestry(self) -> None:
    """generate_state_makefile declares git-ancestry target, PHONY, and Make vars."""
    from lib.gates.workflow_gates import generate_state_makefile

    with tempfile.TemporaryDirectory() as tmp_dir:
      mk_text = generate_state_makefile(tmp_dir)
      for expected in (
          "git-ancestry",
          "ANCESTRY_PATHS ?=",
          "ANCESTRY_MODE ?=",
          "ANCESTRY_LIMIT ?=",
          "git-ancestry:",
      ):
        with self.subTest(expected=expected):
          self.assertIn(expected, mk_text)

  def test_git_ancestry_cli_text_json_make_env_and_reflex_errors(self) -> None:
    """WorkflowGatesScript git-ancestry supports text, JSON, Make env, and Reflex failures."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      _init_git_repo(tmp_dir)
      _commit_file(tmp_dir, "lib/sample.py", "A = 1\n", "feat: seed sample (#101)")
      _commit_file(tmp_dir, "lib/sample.py", "A = 2\n", "fix: guard sample (#102)")

      out = io.StringIO()
      err = io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              tmp_dir,
              "git-ancestry",
              "--path",
              "lib/sample.py",
              "--limit",
              "1",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertIn("fix: guard sample (#102)", out.getvalue())
      self.assertNotIn("seed sample", out.getvalue())

      out_json = io.StringIO()
      err_json = io.StringIO()
      with mock.patch.dict(
          os.environ,
          {
              "ANCESTRY_PATHS": "lib/sample.py",
              "ANCESTRY_MODE": "patch",
              "ANCESTRY_LIMIT": "1",
          },
          clear=False,
      ):
        rc_json = WorkflowGatesScript().execute(
            args=["--repo-root", tmp_dir, "git-ancestry", "--make-env", "--json"],
            stdout=out_json,
            stderr=err_json,
        )
      self.assertEqual(rc_json, 0, err_json.getvalue())
      payload = json.loads(out_json.getvalue())
      self.assertEqual(payload["mode"], "patch")
      self.assertEqual(payload["commitCount"], 1)
      self.assertIn("+A = 2", payload["patch"])

      # Invalid traversal path emits exit 2 Vector 4 Reflex
      out_bad = io.StringIO()
      err_bad = io.StringIO()
      rc_bad = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "git-ancestry", "--path", "../escape.py"],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertEqual(rc_bad, 2)
      self.assertIn("GIT_ANCESTRY_COLLECTION_FAILED", err_bad.getvalue())

      # Patch mode without paths emits exit 2 Vector 4 Reflex
      out_nop = io.StringIO()
      err_nop = io.StringIO()
      rc_nop = WorkflowGatesScript().execute(
          args=["--repo-root", tmp_dir, "git-ancestry", "--mode", "patch"],
          stdout=out_nop,
          stderr=err_nop,
      )
      self.assertEqual(rc_nop, 2)
      self.assertIn("GIT_ANCESTRY_COLLECTION_FAILED", err_nop.getvalue())


class TestTemporalArchaeologyDocsContract(unittest.TestCase):
  """Verifies Target 15 agent, reference, and architecture docs for GH-393."""

  @staticmethod
  def _read(rel_path: str) -> str:
    with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
      return fh.read()

  def test_archaeology_worker_keeps_zero_run_command_and_uses_workflow_git_ancestry(
      self,
  ) -> None:
    """agents/archaeology-worker.md omits run_command and instructs temporal ancestry."""
    aw = self._read("agents/archaeology-worker.md")
    frontmatter = aw.split("---", 2)[1]
    self.assertNotIn("run_command", frontmatter)
    self.assertIn("workflow_git_ancestry", aw)
    self.assertIn("Purpose Contract", aw)
    self.assertIn("historical_precedents", aw)

  def test_reference_manuals_and_docs_document_git_ancestry_and_eleven_mcp_tools(
      self,
  ) -> None:
    """References, SKILL.md, and docs/architecture.md document temporal archaeology and 11 MCP tools."""
    from lib.gates.workflow_gates_cli import hydrate_from_make_env

    r02 = self._read("skills/makeflow/references/02_archaeology_and_planning.md")
    self.assertIn("workflow_git_ancestry", r02)
    self.assertIn("git-ancestry", r02)
    self.assertIn("Purpose Contract", r02)
    self.assertIn("historical_precedents", r02)
    self.assertNotIn("Submit all eight fields", r02)

    doc_str = hydrate_from_make_env.__doc__ or ""
    for env_key in ("TREE_LIMIT", "ANCESTRY_PATHS", "ANCESTRY_MODE", "ANCESTRY_LIMIT"):
      self.assertIn(env_key, doc_str)

    skill_md = self._read("skills/makeflow/SKILL.md")
    self.assertIn("workflow_git_ancestry", skill_md)
    self.assertLessEqual(len(skill_md.encode("utf-8")), 24576)

    arch_md = self._read("docs/architecture.md")
    self.assertIn("11 deterministic tools", arch_md)
    self.assertIn("workflow_git_ancestry", arch_md)
    self.assertIn("workflow_repo_grep", arch_md)


if __name__ == "__main__":
  unittest.main()

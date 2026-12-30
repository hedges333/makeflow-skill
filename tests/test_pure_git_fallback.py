#!/usr/bin/env python3
"""Hermetic unit tests for Pure Git Mode fallback when gh CLI is missing or unauthenticated (GH-37, SCAR-GIT-0030).

Directly verifies ``GitHubForgeProvider.detect`` in ``lib/forges/github.py``
under missing ``gh`` binary, failed ``gh auth status``, failed ``gh repo view``,
and positive GitHub detection, and links mocked fallback detection through a
compact Pure Git Mode workflow flow (Target 15 through Target 70 and Target 80).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Callable, List, Optional, Sequence
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.ci_polling import detect_hosting_mode, poll_ci_status  # noqa: E402
from lib.config.agent_paths import PathContext  # noqa: E402
from lib.forges.github import GitHubForgeProvider  # noqa: E402
from lib.forges.pure_git import PureGitForgeProvider  # noqa: E402
from lib.forges.registry import resolve_forge_provider  # noqa: E402
from lib.gates.state_machine import advance_workflow_target_outcome  # noqa: E402
from lib.state_reports import (  # noqa: E402
    StateReportStore,
    load_archaeology_hosting_mode,
)

_GITHUB_ORIGIN_URL = "https://github.com/example/makeflow-demo.git"


def _git(repo_dir: str, *args: str) -> subprocess.CompletedProcess:
  """Runs a local git command inside ``repo_dir``.

  Args:
    repo_dir: Temporary Git repository directory.
    *args: Git subcommand and arguments.

  Returns:
    Completed process result.
  """
  return subprocess.run(
      ["git", *args],
      cwd=repo_dir,
      capture_output=True,
      text=True,
      check=True,
  )


def _init_temp_git_repo(
    repo_dir: str,
    *,
    origin_url: Optional[str] = _GITHUB_ORIGIN_URL,
    feature_branch: Optional[str] = None,
) -> None:
  """Initializes a hermetic local Git repository on ``main``.

  Args:
    repo_dir: Destination repository directory inside a temporary folder.
    origin_url: Optional ``origin`` remote URL to configure without network I/O.
    feature_branch: Optional feature branch to check out after the initial commit.
  """
  os.makedirs(repo_dir, exist_ok=True)
  _git(repo_dir, "init", "-q")
  _git(repo_dir, "config", "user.name", "Makeflow Test")
  _git(repo_dir, "config", "user.email", "test@example.com")
  _git(repo_dir, "config", "commit.gpgsign", "false")
  _git(repo_dir, "branch", "-M", "main")
  with open(os.path.join(repo_dir, "README.md"), "w", encoding="utf-8") as fh:
    fh.write("# Pure Git Fallback Demo\n")
  _git(repo_dir, "add", "README.md")
  _git(repo_dir, "commit", "-q", "-m", "chore: initial commit")
  if origin_url:
    _git(repo_dir, "remote", "add", "origin", origin_url)
  exclude_path = os.path.join(repo_dir, ".git", "info", "exclude")
  os.makedirs(os.path.dirname(exclude_path), exist_ok=True)
  with open(exclude_path, "a", encoding="utf-8") as fh:
    fh.write("\n.workflow/state/\n.workflow/archive/\n")
  if feature_branch:
    _git(repo_dir, "checkout", "-q", "-b", feature_branch)


def _make_gh_which(
    gh_path: Optional[str],
    recorded_which: Optional[List[str]] = None,
) -> Callable[..., Optional[str]]:
  """Creates a ``shutil.which`` double that overrides only ``gh`` lookups.

  Args:
    gh_path: Return value when ``shutil.which("gh")`` is called.
    recorded_which: Optional list recording queried binary names for ``gh``.

  Returns:
    Drop-in replacement callable for ``shutil.which``.
  """
  real_which = shutil.which

  def _which(cmd: str, *args: Any, **kwargs: Any) -> Optional[str]:
    if cmd == "gh":
      if recorded_which is not None:
        recorded_which.append(cmd)
      return gh_path
    return real_which(cmd, *args, **kwargs)

  return _which


def _make_gh_boundary_runner(
    gh_handler: Callable[[Sequence[str]], subprocess.CompletedProcess],
    recorded_gh_cmds: List[List[str]],
) -> Callable[..., subprocess.CompletedProcess]:
  """Creates a subprocess runner that executes real ``git`` and intercepts ``gh``.

  Args:
    gh_handler: Callback returning a fake ``CompletedProcess`` for ``gh`` calls.
    recorded_gh_cmds: Mutable list recording every intercepted ``gh`` invocation.

  Returns:
    Drop-in replacement callable for ``subprocess.run``.
  """
  real_run = subprocess.run

  def _runner(cmd: Sequence[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess:
    cmd_list = list(cmd)
    if cmd_list and cmd_list[0] == "gh":
      recorded_gh_cmds.append(cmd_list)
      return gh_handler(cmd_list)
    return real_run(cmd, *args, **kwargs)

  return _runner


class TestGitHubForgeDetectGhFallback(unittest.TestCase):
  """Hermetic tests for GitHubForgeProvider.detect when gh CLI is missing or unauthenticated (GH-37, SCAR-GIT-0030)."""

  def test_detect_returns_false_when_gh_binary_is_missing(self) -> None:
    """Missing gh binary (shutil.which('gh') -> None) returns False and resolves PureGitForgeProvider."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repo = os.path.join(tmpdir, "repo")
      _init_temp_git_repo(repo)
      gh_calls: List[List[str]] = []
      which_calls: List[str] = []

      def _unexpected_gh(cmd: Sequence[str]) -> subprocess.CompletedProcess:
        raise AssertionError(f"gh must not be invoked when missing: {cmd!r}")

      runner = _make_gh_boundary_runner(_unexpected_gh, gh_calls)
      with mock.patch("shutil.which", side_effect=_make_gh_which(None, which_calls)), \
           mock.patch("subprocess.run", side_effect=runner):
        detected = GitHubForgeProvider.detect(repo)
        forge = resolve_forge_provider(
            repo_root=repo, config={"forge": {"provider": "auto"}}
        )
        mode = detect_hosting_mode(repo)

      self.assertFalse(detected)
      self.assertIsInstance(forge, PureGitForgeProvider)
      self.assertEqual(forge.provider_name, "pure_git")
      self.assertEqual(mode, "pure_git")
      self.assertEqual(gh_calls, [])
      self.assertEqual(which_calls, ["gh", "gh", "gh"])

  def test_detect_returns_false_when_gh_auth_status_fails(self) -> None:
    """Failed gh auth status returns False, skips gh repo view, and resolves PureGitForgeProvider."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repo = os.path.join(tmpdir, "repo")
      _init_temp_git_repo(repo)
      gh_calls: List[List[str]] = []

      def _auth_fail(cmd: Sequence[str]) -> subprocess.CompletedProcess:
        if list(cmd[:3]) == ["gh", "auth", "status"]:
          return subprocess.CompletedProcess(
              args=list(cmd),
              returncode=1,
              stdout="",
              stderr="You are not logged into any GitHub hosts.",
          )
        raise AssertionError(f"Unexpected gh command after auth failure: {cmd!r}")

      runner = _make_gh_boundary_runner(_auth_fail, gh_calls)
      with mock.patch("shutil.which", side_effect=_make_gh_which("/usr/bin/gh")), \
           mock.patch("subprocess.run", side_effect=runner):
        detected = GitHubForgeProvider.detect(repo)
        forge = resolve_forge_provider(
            repo_root=repo, config={"forge": {"provider": "auto"}}
        )

      self.assertFalse(detected)
      self.assertIsInstance(forge, PureGitForgeProvider)
      self.assertEqual(forge.provider_name, "pure_git")
      self.assertEqual(
          gh_calls, [["gh", "auth", "status"], ["gh", "auth", "status"]]
      )

  def test_detect_returns_false_when_gh_repo_view_fails(self) -> None:
    """Failed gh repo view after successful auth returns False and resolves PureGitForgeProvider."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repo = os.path.join(tmpdir, "repo")
      _init_temp_git_repo(repo)
      gh_calls: List[List[str]] = []

      def _repo_view_fail(cmd: Sequence[str]) -> subprocess.CompletedProcess:
        if list(cmd[:3]) == ["gh", "auth", "status"]:
          return subprocess.CompletedProcess(
              args=list(cmd), returncode=0, stdout="Logged in\n", stderr=""
          )
        if list(cmd[:3]) == ["gh", "repo", "view"]:
          return subprocess.CompletedProcess(
              args=list(cmd),
              returncode=1,
              stdout="",
              stderr="GraphQL: Could not resolve to a Repository",
          )
        raise AssertionError(f"Unexpected gh command: {cmd!r}")

      runner = _make_gh_boundary_runner(_repo_view_fail, gh_calls)
      with mock.patch("shutil.which", side_effect=_make_gh_which("/usr/bin/gh")), \
           mock.patch("subprocess.run", side_effect=runner):
        detected = GitHubForgeProvider.detect(repo)
        forge = resolve_forge_provider(
            repo_root=repo, config={"forge": {"provider": "auto"}}
        )

      self.assertFalse(detected)
      self.assertIsInstance(forge, PureGitForgeProvider)
      self.assertEqual(forge.provider_name, "pure_git")
      self.assertEqual(
          gh_calls,
          [
              ["gh", "auth", "status"],
              ["gh", "repo", "view"],
              ["gh", "auth", "status"],
              ["gh", "repo", "view"],
          ],
      )

  def test_detect_returns_true_when_gh_cli_authenticated_and_repo_reachable(
      self,
  ) -> None:
    """Negative falsification: authenticated gh with reachable repo selects GitHubForgeProvider."""
    with tempfile.TemporaryDirectory() as tmpdir:
      repo = os.path.join(tmpdir, "repo")
      _init_temp_git_repo(repo)
      gh_calls: List[List[str]] = []

      def _all_ok(cmd: Sequence[str]) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(
            args=list(cmd), returncode=0, stdout="ok\n", stderr=""
        )

      runner = _make_gh_boundary_runner(_all_ok, gh_calls)
      with mock.patch("shutil.which", side_effect=_make_gh_which("/usr/bin/gh")), \
           mock.patch("subprocess.run", side_effect=runner):
        detected = GitHubForgeProvider.detect(repo)
        forge = resolve_forge_provider(
            repo_root=repo, config={"forge": {"provider": "auto"}}
        )

      self.assertTrue(detected)
      self.assertIsInstance(forge, GitHubForgeProvider)
      self.assertEqual(forge.provider_name, "github")
      self.assertIn(["gh", "auth", "status"], gh_calls)
      self.assertIn(["gh", "repo", "view"], gh_calls)


class TestPureGitFallbackWorkflowPath(unittest.TestCase):
  """Connects mocked GitHubForgeProvider.detect fallback through T15, T70, and T80 (GH-37, SCAR-GIT-0030)."""

  def _append_human_turn(
      self, transcript_path: str, step_index: int, content: str
  ) -> None:
    """Appends one USER_INPUT step to a temporary session transcript.

    Args:
      transcript_path: Path to the temporary JSONL transcript file.
      step_index: Monotonic step index.
      content: Human approval message text.
    """
    record = {"step_index": step_index, "type": "USER_INPUT", "content": content}
    with open(transcript_path, "a", encoding="utf-8") as fh:
      fh.write(json.dumps(record) + "\n")

  def _run_fallback_workflow(
      self,
      *,
      gh_which: Optional[str],
      gh_handler: Callable[[Sequence[str]], subprocess.CompletedProcess],
      expected_post_detect_gh_calls: List[List[str]],
  ) -> List[List[str]]:
    """Executes a compact Pure Git Mode fallback flow from T15 through T70 and T80.

    Args:
      gh_which: Mock return value for ``shutil.which("gh")``.
      gh_handler: Callback handling intercepted ``gh`` subprocess calls.
      expected_post_detect_gh_calls: Allowed ``gh`` commands during Target 70
        detection (for example ``gh auth status`` probe only, never ``gh pr``
        or ``gh api``).

    Returns:
      All intercepted ``gh`` commands invoked during the flow.
    """
    branch_name = "fix/local-1-gh-fallback"
    with tempfile.TemporaryDirectory() as tmpdir:
      repo = os.path.join(tmpdir, "repo")
      fake_home = os.path.join(tmpdir, "home")
      os.makedirs(fake_home, exist_ok=True)
      _init_temp_git_repo(
          repo, origin_url=_GITHUB_ORIGIN_URL, feature_branch=branch_name
      )
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      transcript = os.path.join(tmpdir, "transcript.jsonl")
      step_no = 1

      def _human_turn(msg: str) -> None:
        nonlocal step_no
        self._append_human_turn(transcript, step_no, msg)
        step_no += 1

      # Seed feature commit and Target 50 artifacts so transitions validate real Git state.
      feature_path = os.path.join(repo, "feature.py")
      with open(feature_path, "w", encoding="utf-8") as fh:
        fh.write("PURE_GIT_FALLBACK = True\n")
      _git(repo, "add", "feature.py")
      tree_sha = _git(repo, "write-tree").stdout.strip()
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree_sha + "\n")
      commit_msg_path = os.path.join(state_dir, "50_commit_msg.txt")
      with open(commit_msg_path, "w", encoding="utf-8") as fh:
        fh.write(
            "fix(git): verify Pure Git fallback without gh\n\n"
            "- feature.py: add fallback verification fixture.\n\n"
            "Ticket: LOCAL-1\n"
        )
      _git(repo, "commit", "-q", "-F", commit_msg_path)

      gh_calls: List[List[str]] = []
      runner = _make_gh_boundary_runner(gh_handler, gh_calls)
      ctx = PathContext(
          workspace_dir=repo, home_dir=fake_home, plugin_root=REPO_ROOT
      )
      report_store = StateReportStore(state_dir)

      with mock.patch.dict(os.environ, {"GIT_TERMINAL_PROMPT": "0"}), \
           mock.patch("shutil.which", side_effect=_make_gh_which(gh_which)), \
           mock.patch("subprocess.run", side_effect=runner):
        # Target 15: Detect forge via GitHubForgeProvider.detect -> PureGitForgeProvider.
        self.assertFalse(GitHubForgeProvider.detect(repo))
        forge = resolve_forge_provider(
            repo_root=repo, config={"forge": {"provider": "auto"}}
        )
        self.assertIsInstance(forge, PureGitForgeProvider)
        hosting_mode = forge.provider_name.upper()
        self.assertEqual(hosting_mode, "PURE_GIT")

        arch_res = report_store.submit(
            "archaeology",
            {
                "ticket_id": "LOCAL-1",
                "hosting_mode": hosting_mode,
                "subprojects": ["root (.) - Python 3"],
                "belnap_facts": [
                    {
                        "claim": "gh CLI unavailable. Pure Git Mode selected.",
                        "truth_state": "ESTABLISHED",
                        "evidence": "GitHubForgeProvider.detect returned False",
                    }
                ],
                "testing_strategy": {
                    "failure_mechanism": "Missing or unauthenticated gh CLI",
                    "burden_balance": "Hermetic tempdir flow without network",
                    "scenarios": [
                        "Fallback from GitHubForgeProvider.detect to PURE_GIT"
                    ],
                },
                "consulted_references": [
                    "skills/makeflow/references/scars/git_and_shell.md"
                ],
                "applicable_scars": [
                    {
                        "id": "SCAR-GIT-0030",
                        "probe": "Does missing or unauthenticated gh fall back cleanly?",
                    }
                ],
            },
        )
        self.assertTrue(arch_res.ok, arch_res.errors)
        self.assertEqual(load_archaeology_hosting_mode(state_dir), "PURE_GIT")
        with open(arch_res.md_path, "r", encoding="utf-8") as fh:
          self.assertIn("- **HOSTING_MODE**: `PURE_GIT`", fh.read())

        # Target 50 -> Target 60: origin remote present, so SCAR-GIT-0030 routes via T60
        # and skips hosted PR creation without invoking gh.
        _human_turn("Commit approved")
        blocked_bypass = advance_workflow_target_outcome(
            "T50",
            "T70",
            evidence={
                "humanCommitApproved": True,
                "skipMainFetch": True,
                "transcriptPath": transcript,
            },
            workspace_dir=repo,
            state_dir=state_dir,
        )
        self.assertFalse(blocked_bypass.ok)
        self.assertIsNotNone(blocked_bypass.failure)
        self.assertEqual(blocked_bypass.failure.scar_id, "GIT-0030")

        t60_outcome = advance_workflow_target_outcome(
            "T50",
            "T60",
            evidence={
                "humanCommitApproved": True,
                "skipMainFetch": True,
                "transcriptPath": transcript,
            },
            workspace_dir=repo,
            state_dir=state_dir,
        )
        self.assertTrue(t60_outcome.ok, t60_outcome.message)
        cr = forge.create_change_request(
            title="Pure Git fallback", body="No gh CLI required"
        )
        self.assertFalse(cr["created"])
        self.assertEqual(cr["mode"], "pure_git")

        # Target 60 -> Target 70: poll_ci_status resolves pure_git and skips gh polling.
        _human_turn("Push approved")
        t70_outcome = advance_workflow_target_outcome(
            "T60",
            "T70",
            evidence={
                "humanPushApproved": True,
                "skipMainFetch": True,
                "transcriptPath": transcript,
            },
            workspace_dir=repo,
            state_dir=state_dir,
        )
        self.assertTrue(t70_outcome.ok, t70_outcome.message)

        detect_call_count = len(gh_calls)
        poll_res = poll_ci_status(pr_number=37, ws=repo, context=ctx)
        self.assertEqual(poll_res["mode"], "pure_git")
        self.assertEqual(poll_res["forgeMode"], "pure_git")
        self.assertEqual(poll_res["ciStatus"], "SKIPPED")
        self.assertIs(poll_res["quiescenceSatisfied"], True)
        self.assertIs(poll_res["readyToLand"], True)
        self.assertEqual(
            gh_calls[detect_call_count:], expected_post_detect_gh_calls
        )

        triage_res = report_store.submit(
            "bot_triage",
            {
                "hosting_mode": hosting_mode,
                "pr_number": None,
                "ci_status": "PASSING",
                "quiescence_satisfied": True,
                "checks": [
                    {
                        "name": "local-unit-tests",
                        "status": "PASS",
                        "details": "Hermetic local checks passed",
                    }
                ],
                "findings": [],
                "ready_to_land": True,
            },
        )
        self.assertTrue(triage_res.ok, triage_res.errors)

        t75_outcome = advance_workflow_target_outcome(
            "T70",
            "T75",
            evidence={"skipMainFetch": True, "transcriptPath": transcript},
            workspace_dir=repo,
            state_dir=state_dir,
        )
        self.assertTrue(t75_outcome.ok, t75_outcome.message)

        # Target 75 -> Target 80: Local squash merge via PureGitForgeProvider.
        _human_turn("Landing approved")
        t80_outcome = advance_workflow_target_outcome(
            "T75",
            "T80",
            evidence={
                "humanLandingApproved": True,
                "skipMainFetch": True,
                "transcriptPath": transcript,
            },
            workspace_dir=repo,
            state_dir=state_dir,
        )
        self.assertTrue(t80_outcome.ok, t80_outcome.message)

        _git(repo, "checkout", "-q", "main")
        merge_res = forge.merge_change_request(
            branch=branch_name, strategy="squash"
        )
        self.assertTrue(merge_res["merged"], merge_res)
        self.assertEqual(merge_res["mode"], "pure_git")
        _git(repo, "commit", "-q", "-F", commit_msg_path)
        _git(repo, "branch", "-D", branch_name)

        self.assertTrue(os.path.isfile(feature_path))
        with open(feature_path, "r", encoding="utf-8") as fh:
          self.assertEqual(fh.read(), "PURE_GIT_FALLBACK = True\n")
        self.assertNotIn(branch_name, _git(repo, "branch").stdout)

      return gh_calls

  def test_missing_gh_fallback_completes_t15_t70_t80_without_gh_calls(
      self,
  ) -> None:
    """Missing gh binary drives Pure Git Mode from T15 through T70 and T80 with zero gh calls."""
    def _forbid_gh(cmd: Sequence[str]) -> subprocess.CompletedProcess:
      raise AssertionError(f"gh must never run when missing: {cmd!r}")

    gh_calls = self._run_fallback_workflow(
        gh_which=None,
        gh_handler=_forbid_gh,
        expected_post_detect_gh_calls=[],
    )
    self.assertEqual(gh_calls, [])

  def test_unauthenticated_gh_fallback_completes_t15_t70_t80_without_pr_or_api_calls(
      self,
  ) -> None:
    """Failed gh auth status drives Pure Git Mode from T15 through T70 and T80 without gh pr/api calls."""
    def _auth_fail_only(cmd: Sequence[str]) -> subprocess.CompletedProcess:
      if list(cmd[:3]) == ["gh", "auth", "status"]:
        return subprocess.CompletedProcess(
            args=list(cmd),
            returncode=1,
            stdout="",
            stderr="not logged in",
        )
      raise AssertionError(f"Unexpected gh command in Pure Git fallback: {cmd!r}")

    gh_calls = self._run_fallback_workflow(
        gh_which="/usr/bin/gh",
        gh_handler=_auth_fail_only,
        expected_post_detect_gh_calls=[["gh", "auth", "status"]],
    )
    self.assertEqual(
        gh_calls,
        [
            ["gh", "auth", "status"],
            ["gh", "auth", "status"],
            ["gh", "auth", "status"],
        ],
    )


if __name__ == "__main__":
  unittest.main()

"""Null-Object Pure Git forge provider for local and generic Git remotes (GH-314).

Provides zero-API-call fallback behavior for repositories without a hosted
code-review forge or CLI authentication (SCAR-GIT-30), relying exclusively on
raw local ``git`` commands.
"""

import subprocess
from typing import Any, Dict, Optional

from lib.forges.base import ForgeCapabilities, GitForgeProvider


class PureGitForgeProvider(GitForgeProvider):
  """Null-Object ``GitForgeProvider`` for local-only and generic Git repos."""

  provider_name: str = "pure_git"
  capabilities: ForgeCapabilities = ForgeCapabilities(
      supports_change_requests=False,
      supports_ci_polling=False,
      supports_peer_reviews=False,
      auto_closes_same_provider_issues=False,
      merge_cli_commands=(),
  )

  @classmethod
  def detect(cls, repo_root: str) -> bool:
    """Always returns True as the safe fallback forge provider.

    Args:
      repo_root: Git repository root directory path.

    Returns:
      Always True.
    """
    return True

  def create_change_request(
      self,
      title: str,
      body: str = "",
      base_branch: str = "",
      head_branch: str = "",
      draft: bool = False,
  ) -> Dict[str, Any]:
    """Skips hosted PR creation in Pure Git Mode with zero external calls.

    Args:
      title: Unused change request title.
      body: Unused change request body.
      base_branch: Unused base branch name.
      head_branch: Unused head branch name.
      draft: Unused draft flag.

    Returns:
      Dictionary with ``created: False`` and ``mode: "pure_git"``.
    """
    return {
        "created": False,
        "mode": "pure_git",
        "message": (
            "Pure Git Mode: Repository has no hosted forge configured. "
            "Push directly or merge locally without opening a pull request."
        ),
    }

  def poll_change_request(
      self,
      pr_number: int = 0,
      ws: str = "",
      quiescence_sec: int = 180,
      poll_interval_sec: int = 30,
      max_wait_sec: int = 600,
      expected_branch: Optional[str] = None,
      enable_peer_reviews: bool = False,
      min_approvals: int = 0,
      require_code_owner_reviews: bool = False,
      enable_session_parking: bool = False,
  ) -> Dict[str, Any]:
    """Returns immediate ``SKIPPED`` / ``READY`` verification status with zero API calls.

    Args:
      pr_number: Optional PR number (ignored in Pure Git Mode).
      ws: Workspace root directory path.
      quiescence_sec: Unused quiescence window.
      poll_interval_sec: Unused polling interval.
      max_wait_sec: Unused wait timeout.
      expected_branch: Unused branch firewall value.
      enable_peer_reviews: Unused peer review toggle.
      min_approvals: Unused approval threshold.
      require_code_owner_reviews: Unused CODEOWNERS toggle.
      enable_session_parking: Unused parking toggle.

    Returns:
      Normalized Pure Git status dictionary matching ``poll_ci_status``.
    """
    return {
        "mode": "pure_git",
        "ciStatus": "SKIPPED",
        "quiescenceSatisfied": True,
        "readyToLand": True,
        "sessionStatus": "READY",
        "parkingRecommended": False,
        "unresolvedBotCommentsCount": 0,
        "botComments": [],
        "message": (
            "Pure Git Mode: Repository is not GitHub-hosted, GitHub CLI is not"
            " available, or PR number is 0. Run local tests (make all) for"
            " verification."
        ),
    }

  def merge_change_request(
      self,
      pr_number: int = 0,
      branch: str = "",
      strategy: str = "squash",
      delete_branch: bool = True,
  ) -> Dict[str, Any]:
    """Performs a local ``git merge --squash`` for Pure Git Mode landing.

    Args:
      pr_number: Unused PR number.
      branch: Feature branch name to squash-merge into the active default branch.
      strategy: Merge strategy (``squash`` default).
      delete_branch: Unused in non-commit squash staging; callers remove branch
        after committing under operator approval.

    Returns:
      Dictionary with ``merged`` boolean, ``mode``, and optional ``error``.
    """
    clean_branch = (branch or "").strip()
    if not clean_branch:
      return {
          "merged": False,
          "mode": "pure_git",
          "error": "Feature branch name is required for Pure Git local merge.",
      }
    cmd = (
        ["git", "merge", "--squash", clean_branch]
        if strategy == "squash"
        else ["git", "merge", clean_branch]
    )
    try:
      proc = subprocess.run(
          cmd,
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=30,
      )
      if proc.returncode == 0:
        return {
            "merged": True,
            "mode": "pure_git",
            "branch": clean_branch,
            "strategy": strategy,
        }
      return {
          "merged": False,
          "mode": "pure_git",
          "branch": clean_branch,
          "error": (proc.stderr or proc.stdout or "").strip(),
      }
    except (subprocess.SubprocessError, OSError) as exc:
      return {
          "merged": False,
          "mode": "pure_git",
          "branch": clean_branch,
          "error": str(exc),
      }

"""Null-Object Pure Git forge provider for local and generic Git remotes (GH-314).

Provides zero-API-call fallback behavior for repositories without a hosted
code-review forge or CLI authentication (SCAR-GIT-0030), relying exclusively on
raw local ``git`` commands.
"""

from datetime import datetime, timezone
import os
import re
import socket
import subprocess
from typing import Any, Callable, Dict, List, Optional
import uuid

from lib.forges.base import ForgeCapabilities, GitForgeProvider

REMOTE_CLAIM_REF_PREFIX = "refs/makeflow/claims/"
_LOCAL_CLAIM_TICKET_RE = re.compile(r"^local-([1-9][0-9]*)$", re.IGNORECASE)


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
      human_comment_policy: str = "triage",
      *,
      wait_fn: Optional[Callable[[float], Any]] = None,
      progress_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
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
      human_comment_policy: Active human PR comment policy echoed in output.
      wait_fn: Unused wait callback.
      progress_fn: Unused progress callback.

    Returns:
      Normalized Pure Git status dictionary matching ``poll_ci_status``.
    """
    del wait_fn, progress_fn
    return {
        "mode": "pure_git",
        "ciStatus": "SKIPPED",
        "quiescenceSatisfied": True,
        "readyToLand": True,
        "sessionStatus": "READY",
        "parkingRecommended": False,
        "prAuthor": "",
        "humanCommentPolicy": human_comment_policy,
        "unresolvedBotCommentsCount": 0,
        "botComments": [],
        "humanCommentsCount": 0,
        "humanComments": [],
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

  @staticmethod
  def remote_claim_ref(ticket_id: str) -> Optional[str]:
    """Formats the canonical remote claim ref for a local ticket identifier.

    Args:
      ticket_id: Local ticket identifier (for example ``LOCAL-5`` or ``local-5``).

    Returns:
      Canonical ref name ``refs/makeflow/claims/local-<N>`` for valid local
      ticket identifiers, or ``None`` for non-local identifiers.
    """
    clean = (ticket_id or "").strip()
    match = _LOCAL_CLAIM_TICKET_RE.match(clean)
    if not match:
      return None
    return f"{REMOTE_CLAIM_REF_PREFIX}local-{int(match.group(1))}"

  def list_remote_claims(
      self,
      repo_root: Optional[str] = None,
  ) -> Optional[List[str]]:
    """Lists active remote claim refs under ``refs/makeflow/claims/*`` on ``origin``.

    Args:
      repo_root: Optional repository root path override.

    Returns:
      List of non-empty ``<sha>\\t<ref>`` lines when ``origin`` is reachable,
      or ``None`` when no ``origin`` remote exists, Git fails, or the query
      times out.
    """
    target = repo_root or self.repo_root
    try:
      proc = subprocess.run(
          ["git", "ls-remote", "origin", f"{REMOTE_CLAIM_REF_PREFIX}*"],
          cwd=target,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode != 0:
        return None
      return [
          ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()
      ]
    except (subprocess.SubprocessError, OSError):
      return None

  def check_remote_claim_conflict(
      self,
      ticket_id: str,
      repo_root: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Checks ``origin`` for an active ``refs/makeflow/claims/local-<N>`` claim ref.

    Args:
      ticket_id: Ticket identifier to check against remote claim refs.
      repo_root: Optional repository root path override.

    Returns:
      Dictionary with ``conflict`` boolean, ``hosting_mode``, ``refs`` list,
      and ``reason`` (``"REMOTE_CLAIM_EXISTS"``) when conflicted.
    """
    expected_ref = self.remote_claim_ref(ticket_id)
    if not expected_ref:
      return {
          "conflict": False,
          "hosting_mode": "PURE_GIT",
          "refs": [],
      }

    claims = self.list_remote_claims(repo_root=repo_root)
    if not claims:
      return {
          "conflict": False,
          "hosting_mode": "PURE_GIT",
          "refs": [],
      }

    expected_lower = expected_ref.lower()
    matched: List[str] = []
    for line in claims:
      parts = line.split(None, 1)
      ref_name = parts[1] if len(parts) == 2 else parts[0]
      if ref_name.strip().lower() == expected_lower:
        matched.append(line)

    if matched:
      return {
          "conflict": True,
          "hosting_mode": "PURE_GIT",
          "reason": "REMOTE_CLAIM_EXISTS",
          "refs": matched,
      }
    return {
        "conflict": False,
        "hosting_mode": "PURE_GIT",
        "refs": [],
    }

  def publish_remote_claim(
      self,
      ticket_id: str,
      workspace_path: str = "",
      repo_root: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Atomically publishes a non-force remote claim ref on ``origin``.

    Creates a parentless ephemeral root commit over an empty tree via
    ``git -c commit.gpgsign=false commit-tree`` without touching ``HEAD``,
    local branches, the index, or the working tree, then pushes it non-force
    with ``-c core.hooksPath=<os.devnull>`` and ``-c push.gpgsign=false`` to
    ``refs/makeflow/claims/local-<N>`` (SCAR-GIT-0025). Because each claim commit
    is a unique root commit, non-force push atomically rejects any pre-existing
    claim commit and never uploads unpushed local commits or files.

    Args:
      ticket_id: Local ticket identifier to claim on ``origin``.
      workspace_path: Optional workspace directory recorded in claim metadata.
      repo_root: Optional repository root path override.

    Returns:
      Dictionary containing ``published`` boolean, ``conflict`` boolean,
      ``ref`` name, and optional ``reason``, ``refs``, or ``error`` details.
    """
    claim_ref = self.remote_claim_ref(ticket_id)
    if not claim_ref:
      return {
          "published": False,
          "conflict": False,
          "ref": "",
          "error": f"Remote claim refs require a LOCAL-<N> ticket ID, got '{ticket_id}'.",
      }

    target = repo_root or self.repo_root
    try:
      tree_proc = subprocess.run(
          ["git", "mktree"],
          cwd=target,
          input="",
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      tree_sha = (tree_proc.stdout or "").strip()
      if tree_proc.returncode != 0 or not tree_sha:
        return {
            "published": False,
            "conflict": False,
            "ref": claim_ref,
            "error": (tree_proc.stderr or tree_proc.stdout or "").strip()
            or "Failed to construct empty tree for remote claim publication.",
        }

      claim_msg = (
          f"makeflow-claim: {ticket_id.strip().upper()}\n\n"
          f"host={socket.gethostname()}\n"
          f"pid={os.getpid()}\n"
          f"workspace={workspace_path or target}\n"
          f"timestamp={datetime.now(timezone.utc).isoformat()}\n"
          f"nonce={uuid.uuid4().hex}\n"
      )
      commit_env = dict(os.environ)
      commit_env.setdefault("GIT_AUTHOR_NAME", "makeflow")
      commit_env.setdefault("GIT_AUTHOR_EMAIL", "makeflow@local")
      commit_env.setdefault("GIT_COMMITTER_NAME", "makeflow")
      commit_env.setdefault("GIT_COMMITTER_EMAIL", "makeflow@local")

      commit_proc = subprocess.run(
          [
              "git",
              "-c",
              "commit.gpgsign=false",
              "commit-tree",
              tree_sha,
              "-m",
              claim_msg,
          ],
          cwd=target,
          env=commit_env,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      claim_oid = (commit_proc.stdout or "").strip()
      if commit_proc.returncode != 0 or not claim_oid:
        return {
            "published": False,
            "conflict": False,
            "ref": claim_ref,
            "error": (commit_proc.stderr or commit_proc.stdout or "").strip(),
        }

      push_proc = subprocess.run(
          [
              "git",
              "-c",
              f"core.hooksPath={os.devnull}",
              "-c",
              "push.gpgsign=false",
              "push",
              "origin",
              f"{claim_oid}:{claim_ref}",
          ],
          cwd=target,
          capture_output=True,
          text=True,
          check=False,
          timeout=15,
      )
      if push_proc.returncode == 0:
        return {
            "published": True,
            "conflict": False,
            "ref": claim_ref,
            "oid": claim_oid,
        }

      existing = self.check_remote_claim_conflict(ticket_id, repo_root=target)
      if existing.get("conflict"):
        return {
            "published": False,
            "conflict": True,
            "reason": "REMOTE_CLAIM_EXISTS",
            "ref": claim_ref,
            "refs": list(existing.get("refs", [])),
        }

      return {
          "published": False,
          "conflict": False,
          "ref": claim_ref,
          "error": (push_proc.stderr or push_proc.stdout or "").strip(),
      }
    except (subprocess.SubprocessError, OSError) as exc:
      return {
          "published": False,
          "conflict": False,
          "ref": claim_ref,
          "error": str(exc),
      }

  def delete_remote_claim(
      self,
      ticket_id: str,
      repo_root: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Deletes an existing ``refs/makeflow/claims/local-<N>`` claim ref on ``origin``.

    Performs a read-only check first so cleanup is idempotent and exits cleanly
    without errors when offline, when no ``origin`` exists, or when the claim
    ref was already removed.

    Args:
      ticket_id: Local ticket identifier whose remote claim should be deleted.
      repo_root: Optional repository root path override.

    Returns:
      Dictionary containing ``deleted`` boolean, ``ref`` name, and optional
      ``error`` text.
    """
    claim_ref = self.remote_claim_ref(ticket_id)
    if not claim_ref:
      return {
          "deleted": False,
          "ref": "",
      }

    target = repo_root or self.repo_root
    existing = self.check_remote_claim_conflict(ticket_id, repo_root=target)
    if not existing.get("conflict"):
      return {
          "deleted": False,
          "ref": claim_ref,
      }

    matched_refs: List[str] = []
    for line in existing.get("refs") or []:
      parts = str(line).split(None, 1)
      ref_name = (parts[1] if len(parts) == 2 else parts[0]).strip()
      if ref_name.startswith(REMOTE_CLAIM_REF_PREFIX) and ref_name not in matched_refs:
        matched_refs.append(ref_name)
    if not matched_refs:
      matched_refs = [claim_ref]

    try:
      refspecs = [f":{ref_name}" for ref_name in matched_refs]
      proc = subprocess.run(
          [
              "git",
              "-c",
              f"core.hooksPath={os.devnull}",
              "-c",
              "push.gpgsign=false",
              "push",
              "origin",
              *refspecs,
          ],
          cwd=target,
          capture_output=True,
          text=True,
          check=False,
          timeout=15,
      )
      if proc.returncode == 0:
        return {
            "deleted": True,
            "ref": matched_refs[0],
            "refs": matched_refs,
        }
      return {
          "deleted": False,
          "ref": matched_refs[0],
          "refs": matched_refs,
          "error": (proc.stderr or proc.stdout or "").strip(),
      }
    except (subprocess.SubprocessError, OSError) as exc:
      return {
          "deleted": False,
          "ref": matched_refs[0],
          "refs": matched_refs,
          "error": str(exc),
      }

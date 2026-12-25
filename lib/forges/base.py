"""Hosted Git forge provider base classes and declarative capabilities (GH-314).

Defines ``MergeCliPattern``, ``ForgeCapabilities``, and the abstract
``GitForgeProvider`` interface so hosted code-review, CI polling, peer review
rules, and remote merge operations are decoupled from raw local ``git`` and
issue tracking.
"""

import abc
from dataclasses import dataclass
import re
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union


@dataclass(frozen=True)
class MergeCliPattern:
  """Declarative CLI token pattern gated at the Target 75 Landing Gate.

  Attributes:
    tokens: Leading executable and subcommand token tuple (for example
      ``("gh", "pr", "merge")`` or ``("glab", "mr", "merge")``).
    rule: Canonical classification rule ID emitted by ``classify_git_tokens``
      (defaults to ``"forge_merge"``; GitHub uses ``"gh_pr_merge"``).
    short_value_chars: Single-character CLI flags consuming a separate value.
    long_value_flags: Long ``--flag`` names consuming a separate value.
  """

  tokens: Tuple[str, ...]
  rule: str = "forge_merge"
  short_value_chars: str = ""
  long_value_flags: Tuple[str, ...] = ()

  def __post_init__(self) -> None:
    """Validates that ``rule`` is a supported Target 75 gate rule identifier.

    Raises:
      ValueError: If ``rule`` is not ``"gh_pr_merge"`` or ``"forge_merge"``.
    """
    if self.rule not in ("gh_pr_merge", "forge_merge"):
      raise ValueError(
          f"Unsupported MergeCliPattern rule '{self.rule}'. "
          "Expected 'gh_pr_merge' or 'forge_merge'."
      )

  @property
  def executable(self) -> str:
    """Returns the lowercase executable basename for this CLI pattern.

    Returns:
      Executable token string, or empty string when ``tokens`` is empty.
    """
    return self.tokens[0].lower() if self.tokens else ""

  @property
  def subcommand_tokens(self) -> Tuple[str, ...]:
    """Returns required subcommand positional tokens following the executable.

    Returns:
      Tuple of subcommand tokens (for example ``("pr", "merge")``).
    """
    return tuple(tok.lower() for tok in self.tokens[1:])


@dataclass(frozen=True)
class ForgeCapabilities:
  """Immutable feature capability matrix for a hosted Git forge provider.

  Attributes:
    supports_change_requests: True when the forge supports PRs or MRs.
    supports_ci_polling: True when the forge exposes remote CI status polling.
    supports_peer_reviews: True when the forge supports peer approval rules.
    auto_closes_same_provider_issues: True when merging auto-closes issues on
      the same provider via commit trailers (for example ``closes #<N>``).
    merge_cli_commands: Tuple of ``MergeCliPattern`` entries or raw token tuples
      (for example ``("gh", "pr", "merge")``) gated at Target 75.
  """

  supports_change_requests: bool = False
  supports_ci_polling: bool = False
  supports_peer_reviews: bool = False
  auto_closes_same_provider_issues: bool = False
  merge_cli_commands: Tuple[Union[MergeCliPattern, Tuple[str, ...]], ...] = ()

  def iter_merge_patterns(self) -> Tuple[MergeCliPattern, ...]:
    """Normalizes ``merge_cli_commands`` into ``MergeCliPattern`` instances.

    Returns:
      Tuple of validated ``MergeCliPattern`` entries.
    """
    normalized: List[MergeCliPattern] = []
    for entry in self.merge_cli_commands:
      if isinstance(entry, MergeCliPattern):
        if entry.tokens:
          normalized.append(entry)
      elif isinstance(entry, (tuple, list)) and entry:
        tokens = tuple(str(tok).strip() for tok in entry if str(tok).strip())
        if tokens:
          rule = (
              "gh_pr_merge"
              if tuple(t.lower() for t in tokens) == ("gh", "pr", "merge")
              else "forge_merge"
          )
          normalized.append(MergeCliPattern(tokens=tokens, rule=rule))
    return tuple(normalized)


class GitForgeProvider(abc.ABC):
  """Abstract base class for hosted Git forge providers (PRs, CI, and landing)."""

  provider_name: str = ""
  capabilities: ForgeCapabilities = ForgeCapabilities()

  def __init__(
      self,
      repo_root: str = ".",
      config: Optional[Mapping[str, Any]] = None,
  ) -> None:
    """Initializes the forge provider for a repository workspace.

    Args:
      repo_root: Git repository root directory path.
      config: Optional normalized ``forge`` configuration dictionary.
    """
    self.repo_root: str = repo_root or "."
    self.config: Dict[str, Any] = (
        dict(config) if isinstance(config, Mapping) else {}
    )

  @classmethod
  def matches_remote_url(cls, remote_url: str) -> bool:
    """Returns True when a Git remote URL belongs to this forge offline.

    Subclasses override this lightweight check so offline call sites (such as
    commit validation, intake, and MCP state inspection) can auto-detect the
    forge from ``git remote get-url origin`` without spawning network CLI tools.

    Args:
      remote_url: Raw Git remote URL string.

    Returns:
      True when ``remote_url`` matches this forge provider, otherwise False.
    """
    return False

  @classmethod
  @abc.abstractmethod
  def detect(cls, repo_root: str) -> bool:
    """Returns True when ``repo_root`` matches this forge in ``"auto"`` mode.

    Args:
      repo_root: Git repository root directory path.

    Returns:
      True when this forge is configured and reachable for ``repo_root``.
    """

  def has_remote(self, repo_root: Optional[str] = None) -> bool:
    """Returns True when the repository configures one or more Git remotes.

    Args:
      repo_root: Optional repository root path override.

    Returns:
      True if ``git remote`` reports at least one remote, otherwise False.
    """
    target = repo_root or self.repo_root
    try:
      proc = subprocess.run(
          ["git", "remote"],
          cwd=target,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      if proc.returncode != 0:
        return False
      return any(line.strip() for line in (proc.stdout or "").splitlines())
    except (subprocess.SubprocessError, OSError):
      return False

  def list_remote_heads(
      self,
      repo_root: Optional[str] = None,
  ) -> Optional[List[str]]:
    """Lists live remote head lines from ``git ls-remote --heads origin``.

    Args:
      repo_root: Optional repository root path override.

    Returns:
      List of non-empty ``<sha>\\t<ref>`` output lines when ``origin`` is
      reachable, or ``None`` when no ``origin`` remote exists, Git fails, or
      the query times out.
    """
    target = repo_root or self.repo_root
    try:
      proc = subprocess.run(
          ["git", "ls-remote", "--heads", "origin"],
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

  def check_remote_branch_conflict(
      self,
      ticket_id: str,
      repo_root: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Checks live remote heads on ``origin`` for case-insensitive ticket branch collisions.

    Lists remote heads via ``git ls-remote --heads origin`` and matches
    ``ticket_id`` case-insensitively on segment boundaries (supporting both
    ``feat/local-5-slug`` and ``feat/LOCAL-5-slug`` while ignoring
    ``feat/local-50-slug``).

    Args:
      ticket_id: Ticket identifier prefix to search on remote ``origin``.
      repo_root: Optional repository root path override.

    Returns:
      Dictionary containing ``conflict`` boolean, ``hosting_mode``, and
      matching ``refs`` list.
    """
    clean_ticket = (ticket_id or "").strip()
    if not clean_ticket:
      return {
          "conflict": False,
          "hosting_mode": "PURE_GIT",
          "refs": [],
      }

    heads = self.list_remote_heads(repo_root=repo_root)
    if heads is None:
      return {
          "conflict": False,
          "hosting_mode": "PURE_GIT",
          "refs": [],
          "remote_reachable": False,
      }
    if not heads:
      return {
          "conflict": False,
          "hosting_mode": "PURE_GIT",
          "refs": [],
          "remote_reachable": True,
      }

    pattern = re.compile(
        rf"(?:^|/){re.escape(clean_ticket)}(?:-|$)",
        re.IGNORECASE,
    )
    matched: List[str] = []
    for line in heads:
      parts = line.split(None, 1)
      ref_name = parts[1] if len(parts) == 2 else parts[0]
      branch_path = (
          ref_name[len("refs/heads/") :]
          if ref_name.startswith("refs/heads/")
          else ref_name
      )
      if pattern.search(branch_path):
        matched.append(line)

    if matched:
      return {
          "conflict": True,
          "hosting_mode": "PURE_GIT",
          "reason": "REMOTE_BRANCH_EXISTS",
          "refs": matched,
      }
    return {
        "conflict": False,
        "hosting_mode": "PURE_GIT",
        "refs": [],
    }

  @abc.abstractmethod
  def create_change_request(
      self,
      title: str,
      body: str = "",
      base_branch: str = "",
      head_branch: str = "",
      draft: bool = False,
  ) -> Dict[str, Any]:
    """Creates a pull request or merge request on the hosted forge (Target 60).

    Args:
      title: Change request title.
      body: Optional Markdown description body.
      base_branch: Optional target base branch name.
      head_branch: Optional source head branch name.
      draft: True to create a draft change request.

    Returns:
      Dictionary with ``created`` boolean and forge-specific metadata.
    """

  @abc.abstractmethod
  def poll_change_request(
      self,
      pr_number: int,
      ws: str,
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
    """Polls CI checks, bot comments, peer reviews, and parking state (Target 70).

    Args:
      pr_number: Change request identifier number (or ``0`` for Pure Git).
      ws: Workspace root directory path.
      quiescence_sec: Post-CI silence window in seconds (>= 0).
      poll_interval_sec: Polling sleep interval in seconds (>= 1).
      max_wait_sec: Maximum seconds to wait before returning ``TIMEOUT``.
      expected_branch: Optional expected head branch name for branch firewalling.
      enable_peer_reviews: True to enforce peer review approval policies.
      min_approvals: Minimum human approvals floor (>= 0).
      require_code_owner_reviews: True to require pending CODEOWNERS reviews.
      enable_session_parking: True to recommend session parking while pending.
      human_comment_policy: Policy for non-author human PR comments
        (``"triage"``, ``"advisory"``, or ``"ignore"``).
      wait_fn: Optional injectable wait callback receiving wait seconds and
        returning truthy when interrupted by a signal or cancellation event.
      progress_fn: Optional callback receiving a compact status dict before
        each wait interval.

    Returns:
      Normalized dictionary matching the ``poll_ci_status`` response contract.
    """

  @abc.abstractmethod
  def merge_change_request(
      self,
      pr_number: int = 0,
      branch: str = "",
      strategy: str = "squash",
      delete_branch: bool = True,
  ) -> Dict[str, Any]:
    """Merges an approved change request or branch at Target 80.

    Args:
      pr_number: Change request number on hosted forges.
      branch: Feature branch name for local squash merges.
      strategy: Merge strategy (for example ``squash``).
      delete_branch: True to delete the feature branch after merging.

    Returns:
      Dictionary containing ``merged`` boolean and diagnostic details.
    """

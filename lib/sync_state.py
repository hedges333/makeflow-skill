"""Structured pre-Target-50 sync checkpoint and pending review action state (GH-425).

Provides immutable ``PendingReviewAction`` and ``SyncCheckpointState`` value
objects, the atomic ``SyncStateStore`` repository for
``.workflow/state/pending_review_actions.json``, ``wip(sync):`` checkpoint
message matching, and full ``merge-base..HEAD`` temporary-commit scanning. This
pure leaf module imports only the Python standard library and
``lib.active_state.atomic_write_text``.
"""

from dataclasses import dataclass
import datetime
import json
import os
import re
import subprocess
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple, Union

from lib.active_state import atomic_write_text

PENDING_REVIEW_ACTIONS_FILENAME = "pending_review_actions.json"

SYNC_CHECKPOINT_PREFIX = "wip(sync):"

PRE_T50_SYNC_TARGETS: FrozenSet[str] = frozenset({"T20", "T30", "T40", "T42", "T45"})

VALID_RETURN_TARGETS: FrozenSet[str] = frozenset({"T20", "T30"})

VALID_ACTION_KINDS: FrozenSet[str] = frozenset({"blocker", "nbo", "conflict"})

_WIP_SYNC_SUBJECT_RE = re.compile(r"^wip\(sync\):\s+\S", re.IGNORECASE)
_HEX_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)

GitRunner = Callable[..., subprocess.CompletedProcess]


def _utc_now_iso() -> str:
  """Returns the current UTC timestamp formatted as ISO-8601 ending in Z."""
  return (
      datetime.datetime.now(datetime.timezone.utc)
      .replace(microsecond=0)
      .isoformat()
      .replace("+00:00", "Z")
  )


def _clean_str(value: Any) -> str:
  """Coerces a non-null scalar value to a stripped string."""
  if value is None:
    return ""
  return str(value).strip()


def _clean_non_neg_int(value: Any) -> int:
  """Coerces a non-boolean non-negative integer value safely."""
  if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
    return value
  return 0


def _clean_str_tuple(raw_items: Any) -> Tuple[str, ...]:
  """Normalizes a sequence of strings into a deduplicated ordered tuple."""
  if not isinstance(raw_items, (list, tuple)):
    return ()
  seen: List[str] = []
  for item in raw_items:
    text = _clean_str(item) if isinstance(item, str) else ""
    if text and text not in seen:
      seen.append(text)
  return tuple(seen)


def _clean_sha_tuple(raw_items: Any) -> Tuple[str, ...]:
  """Normalizes a sequence of Git commit SHA strings into lowercase hex tuples."""
  if not isinstance(raw_items, (list, tuple)):
    return ()
  seen: List[str] = []
  for item in raw_items:
    text = _clean_str(item).lower() if isinstance(item, str) else ""
    if text and _HEX_SHA_RE.match(text) and text not in seen:
      seen.append(text)
  return tuple(seen)


def is_wip_sync_commit_message(message: str) -> bool:
  """Returns True when ``message`` starts with a valid ``wip(sync):`` subject.

  Inspects the first non-empty line of ``message`` for the case-insensitive
  prefix ``wip(sync):`` followed by whitespace and at least one non-whitespace
  description character.

  Args:
    message: Raw commit message text or single subject line.

  Returns:
    True when ``message`` is a formatted temporary pre-Target-50 sync
    checkpoint commit message, otherwise False.
  """
  if not isinstance(message, str) or not message.strip():
    return False
  for line in message.replace("\r\n", "\n").splitlines():
    stripped = line.strip()
    if stripped:
      return bool(_WIP_SYNC_SUBJECT_RE.match(stripped))
  return False


def format_default_checkpoint_message(
    source_target: str,
    return_target: str,
    upstream_ref: str = "origin/main",
) -> str:
  """Formats the default temporary pre-Target-50 sync checkpoint commit message.

  Args:
    source_target: Active workflow target where conflict sync began (for
      example ``"T45"``).
    return_target: Target destination after rebase completes (``"T20"`` or
      ``"T30"``).
    upstream_ref: Upstream tracking branch ref (default ``"origin/main"``).

  Returns:
    Single-line ``wip(sync):`` commit subject suitable for ``git commit -m``.
  """
  upstream = _clean_str(upstream_ref) or "origin/main"
  dest = _clean_str(return_target).upper() or "T30"
  src = _clean_str(source_target).upper()
  origin_note = f" from {src}" if src else ""
  return (
      f"{SYNC_CHECKPOINT_PREFIX} checkpoint{origin_note} before {upstream}"
      f" rebase; circling back to {dest}"
  )


@dataclass(frozen=True)
class PendingReviewAction:
  """Immutable pending blocker, NBO, or conflict action preserved across sync.

  Attributes:
    id: Short identifier such as ``"BLOCKER-1"`` or ``"NBO-1"``.
    kind: Normalized category (``"blocker"``, ``"nbo"``, or ``"conflict"``).
    summary: Concise description of the finding or remediation item.
    recommended_action: Optional concrete follow-up action text.
    source_round: Optional critic review round number (0 when not from review).
  """

  id: str
  kind: str
  summary: str
  recommended_action: str = ""
  source_round: int = 0

  @classmethod
  def from_dict(cls, data: Any) -> Optional["PendingReviewAction"]:
    """Constructs a validated ``PendingReviewAction`` from a JSON dictionary.

    Args:
      data: Candidate mapping describing one pending action.

    Returns:
      Normalized immutable ``PendingReviewAction``, or None when invalid or
      missing a non-empty summary.
    """
    if not isinstance(data, dict):
      return None
    summary = _clean_str(data.get("summary"))
    if not summary:
      return None
    raw_kind = _clean_str(data.get("kind")).lower()
    kind = raw_kind if raw_kind in VALID_ACTION_KINDS else "nbo"
    action_id = _clean_str(data.get("id")) or kind.upper()
    recommended = _clean_str(
        data.get("recommended_action") or data.get("recommendedAction")
    )
    source_round = _clean_non_neg_int(
        data.get("source_round", data.get("sourceRound", 0))
    )
    return cls(
        id=action_id,
        kind=kind,
        summary=summary,
        recommended_action=recommended,
        source_round=source_round,
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this pending action into a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``id``, ``kind``, ``summary``,
      ``recommended_action``, and ``source_round``.
    """
    return {
        "id": self.id,
        "kind": self.kind,
        "recommended_action": self.recommended_action,
        "source_round": _clean_non_neg_int(self.source_round),
        "summary": self.summary,
    }


@dataclass(frozen=True)
class SyncCheckpointState:
  """Immutable pre-Target-50 sync checkpoint state persisted on disk.

  Attributes:
    active: True while pre-Target-50 checkpoint commit and rebase sync are in
      progress; False once ``complete-sync`` finishes.
    source_target: Canonical workflow target where ``prepare-sync`` ran (for
      example ``"T20"``, ``"T30"``, ``"T40"``, ``"T42"``, or ``"T45"``).
    return_target: Canonical target to route into after rebase (``"T20"`` or
      ``"T30"``).
    upstream_ref: Upstream Git reference targeted for rebase (for example
      ``"origin/main"``).
    conflicting_files: Tuple of conflicting repository-relative file paths
      captured at sync preparation.
    checkpoint_commits: Tuple of temporary checkpoint commit SHAs detected on
      the feature branch so Target 50 and Target 60 require squashing them.
    pending_actions: Tuple of preserved ``PendingReviewAction`` items.
    prepared_at: UTC ISO-8601 timestamp when ``prepare-sync`` ran.
    completed_at: UTC ISO-8601 timestamp when ``complete-sync`` ran.
  """

  active: bool = False
  source_target: str = ""
  return_target: str = "T30"
  upstream_ref: str = "origin/main"
  conflicting_files: Tuple[str, ...] = ()
  checkpoint_commits: Tuple[str, ...] = ()
  pending_actions: Tuple[PendingReviewAction, ...] = ()
  prepared_at: str = ""
  completed_at: str = ""

  @classmethod
  def from_dict(cls, data: Any) -> Optional["SyncCheckpointState"]:
    """Constructs a normalized ``SyncCheckpointState`` from a JSON dictionary.

    Args:
      data: Candidate mapping loaded from ``pending_review_actions.json``.

    Returns:
      Normalized immutable ``SyncCheckpointState``, or None when ``data`` is
      not a dictionary.
    """
    if not isinstance(data, dict):
      return None
    raw_active = data.get("active")
    active = raw_active if isinstance(raw_active, bool) else False
    source_target = _clean_str(
        data.get("source_target", data.get("sourceTarget"))
    ).upper()
    raw_return = _clean_str(
        data.get("return_target", data.get("returnTarget"))
    ).upper()
    return_target = (
        raw_return if raw_return in VALID_RETURN_TARGETS else "T30"
    )
    upstream_ref = (
        _clean_str(data.get("upstream_ref", data.get("upstreamRef")))
        or "origin/main"
    )
    conflicting_files = _clean_str_tuple(
        data.get("conflicting_files", data.get("conflictingFiles"))
    )
    checkpoint_commits = _clean_sha_tuple(
        data.get("checkpoint_commits", data.get("checkpointCommits"))
    )
    raw_actions = data.get("pending_actions", data.get("pendingActions"))
    actions: List[PendingReviewAction] = []
    if isinstance(raw_actions, (list, tuple)):
      for item in raw_actions:
        parsed = PendingReviewAction.from_dict(item)
        if parsed is not None:
          actions.append(parsed)
    return cls(
        active=active,
        source_target=source_target,
        return_target=return_target,
        upstream_ref=upstream_ref,
        conflicting_files=conflicting_files,
        checkpoint_commits=checkpoint_commits,
        pending_actions=tuple(actions),
        prepared_at=_clean_str(data.get("prepared_at", data.get("preparedAt"))),
        completed_at=_clean_str(
            data.get("completed_at", data.get("completedAt"))
        ),
    )

  def is_checkpoint_commit_authorized(self) -> bool:
    """Returns True when an active pre-Target-50 sync authorizes ``wip(sync):`` commits.

    Returns:
      True only when ``active`` is True and ``source_target`` is one of
      ``T20``, ``T30``, ``T40``, ``T42``, or ``T45``.
    """
    return bool(self.active) and self.source_target in PRE_T50_SYNC_TARGETS

  def has_pending_actions(self) -> bool:
    """Returns True when one or more pending review actions are persisted.

    Returns:
      True if ``pending_actions`` is non-empty, otherwise False.
    """
    return bool(self.pending_actions)

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this state into canonical snake_case JSON fields.

    Returns:
      Dictionary suitable for atomic JSON persistence.
    """
    return {
        "active": bool(self.active),
        "checkpoint_commits": list(self.checkpoint_commits),
        "completed_at": self.completed_at,
        "conflicting_files": list(self.conflicting_files),
        "pending_actions": [action.to_dict() for action in self.pending_actions],
        "prepared_at": self.prepared_at,
        "return_target": (
            self.return_target
            if self.return_target in VALID_RETURN_TARGETS
            else "T30"
        ),
        "source_target": self.source_target,
        "upstream_ref": self.upstream_ref or "origin/main",
    }

  def summary_dict(self) -> Dict[str, Any]:
    """Returns a compact camelCase summary for ``workflow_get_state``.

    Returns:
      Dictionary containing ``active``, ``sourceTarget``, ``returnTarget``,
      ``upstreamRef``, ``conflictingFiles``, ``checkpointCommits``,
      ``pendingActionsCount``, and ``pendingActions``.
    """
    return {
        "active": bool(self.active),
        "sourceTarget": self.source_target,
        "returnTarget": (
            self.return_target
            if self.return_target in VALID_RETURN_TARGETS
            else "T30"
        ),
        "upstreamRef": self.upstream_ref or "origin/main",
        "conflictingFiles": list(self.conflicting_files),
        "checkpointCommits": list(self.checkpoint_commits),
        "pendingActionsCount": len(self.pending_actions),
        "pendingActions": [action.to_dict() for action in self.pending_actions],
    }


class SyncStateStore:
  """Atomic repository for ``.workflow/state/pending_review_actions.json``.

  Attributes:
    state_dir: Path to the ``.workflow/state`` directory.
  """

  def __init__(self, state_dir: str) -> None:
    """Initializes the store for a workflow state directory.

    Args:
      state_dir: Path to ``.workflow/state``.
    """
    self.state_dir: str = state_dir

  @classmethod
  def from_repo_root(cls, repo_root: str) -> "SyncStateStore":
    """Constructs a store anchored at ``<repo_root>/.workflow/state``.

    Args:
      repo_root: Git repository root directory path.

    Returns:
      ``SyncStateStore`` pointing to the repository state directory.
    """
    return cls(os.path.join(os.path.abspath(repo_root), ".workflow", "state"))

  @property
  def path(self) -> str:
    """Resolves the full path to ``pending_review_actions.json``.

    Returns:
      Filesystem path inside ``state_dir``.
    """
    return os.path.join(self.state_dir, PENDING_REVIEW_ACTIONS_FILENAME)

  def exists(self) -> bool:
    """Returns True when ``pending_review_actions.json`` exists on disk.

    Returns:
      True when the JSON file exists as a regular file, otherwise False.
    """
    return bool(self.state_dir) and os.path.isfile(self.path)

  def load(self) -> Optional[SyncCheckpointState]:
    """Loads and validates ``SyncCheckpointState`` fail-closed from disk.

    Returns:
      Normalized immutable ``SyncCheckpointState`` when valid, or None when
      missing, unreadable, non-UTF8, non-object, or malformed JSON.
    """
    if not self.exists():
      return None
    try:
      with open(self.path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
      return None
    return SyncCheckpointState.from_dict(data)

  def save(self, state: Union[SyncCheckpointState, Dict[str, Any]]) -> str:
    """Atomically persists pretty-printed ``pending_review_actions.json``.

    Args:
      state: ``SyncCheckpointState`` instance or raw dictionary to normalize.

    Returns:
      Path to the written ``pending_review_actions.json`` file.

    Raises:
      TypeError: If ``state`` is neither ``SyncCheckpointState`` nor ``dict``.
      ValueError: If a raw dictionary fails normalization.
      OSError: If atomic persistence fails.
    """
    if isinstance(state, SyncCheckpointState):
      record = state
    elif isinstance(state, dict):
      parsed = SyncCheckpointState.from_dict(state)
      if parsed is None:
        raise ValueError("Invalid SyncCheckpointState payload.")
      record = parsed
    else:
      raise TypeError(
          "SyncStateStore.save expects SyncCheckpointState or dict."
      )
    serialized = json.dumps(record.to_dict(), indent=2, sort_keys=True) + "\n"
    return atomic_write_text(
        self.path,
        serialized,
        prefix=".tmp_sync_state_",
        suffix=".json",
    )

  def clear(self) -> bool:
    """Removes ``pending_review_actions.json`` when present.

    Returns:
      True when removed, or False when absent.
    """
    if not self.exists():
      return False
    try:
      os.unlink(self.path)
      return True
    except FileNotFoundError:
      return False


def _default_git_runner(
    repo_root: str, *git_args: str, timeout: int = 10
) -> subprocess.CompletedProcess:
  """Runs a read-only Git command inside ``repo_root`` without raising."""
  try:
    return subprocess.run(
        ["git", *git_args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=timeout,
    )
  except (subprocess.SubprocessError, OSError) as exc:
    return subprocess.CompletedProcess(
        args=["git", *git_args],
        returncode=128,
        stdout="",
        stderr=str(exc),
    )


def resolve_branch_base_ref(
    repo_root: str,
    *,
    preferred_ref: Optional[str] = None,
    git_runner: Optional[GitRunner] = None,
) -> Optional[str]:
  """Resolves the upstream or local default branch reference for range scans.

  Checks ``preferred_ref`` first, then ``origin/HEAD``, ``origin/main``,
  ``origin/master``, and finally local ``main`` / ``master`` (only when ``HEAD``
  is not on that branch).

  Args:
    repo_root: Git repository root directory path.
    preferred_ref: Optional explicit base ref override (for example
      ``"origin/main"``).
    git_runner: Optional injectable Git runner matching ``git *args``.

  Returns:
    Verified Git ref string (such as ``"origin/main"`` or ``"main"``), or None
    when no base branch ref is available.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return None
  run_git = (
      git_runner
      if git_runner is not None
      else (lambda *args: _default_git_runner(repo_root, *args))
  )

  candidates: List[str] = []
  pref = _clean_str(preferred_ref)
  if pref:
    candidates.append(pref)

  sym_proc = run_git(
      "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"
  )
  if sym_proc.returncode == 0:
    sym_ref = (sym_proc.stdout or "").strip()
    if sym_ref and sym_ref not in candidates:
      candidates.append(sym_ref)

  for remote_cand in ("origin/main", "origin/master"):
    if remote_cand not in candidates:
      candidates.append(remote_cand)

  for cand in candidates:
    ver = run_git("rev-parse", "--verify", "-q", cand)
    if ver.returncode == 0:
      return cand

  branch_proc = run_git("rev-parse", "--abbrev-ref", "HEAD")
  curr_branch = (
      (branch_proc.stdout or "").strip() if branch_proc.returncode == 0 else ""
  )
  for local_cand in ("main", "master"):
    if curr_branch == local_cand:
      continue
    ver = run_git("rev-parse", "--verify", "-q", f"refs/heads/{local_cand}")
    if ver.returncode == 0:
      return local_cand
  return None


def count_commits_ahead_of_base(
    repo_root: str,
    *,
    base_ref: Optional[str] = None,
    git_runner: Optional[GitRunner] = None,
) -> int:
  """Counts commits reachable from ``HEAD`` that are not on the resolved base ref.

  Args:
    repo_root: Git repository root directory path.
    base_ref: Optional explicit base ref override.
    git_runner: Optional injectable Git runner matching ``git *args``.

  Returns:
    Non-negative commit count ahead of ``merge-base(HEAD, base_ref)``, or ``0``
    when the repository or base ref cannot be resolved.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return 0
  run_git = (
      git_runner
      if git_runner is not None
      else (lambda *args: _default_git_runner(repo_root, *args))
  )
  resolved_base = resolve_branch_base_ref(
      repo_root, preferred_ref=base_ref, git_runner=run_git
  )
  if not resolved_base:
    return 0
  mb_proc = run_git("merge-base", "HEAD", resolved_base)
  merge_base = (mb_proc.stdout or "").strip() if mb_proc.returncode == 0 else ""
  if not merge_base:
    return 0
  cnt_proc = run_git("rev-list", "--count", f"{merge_base}..HEAD")
  if cnt_proc.returncode != 0:
    return 0
  try:
    return max(0, int((cnt_proc.stdout or "").strip()))
  except ValueError:
    return 0


def find_wip_sync_commits(
    repo_root: str,
    *,
    base_ref: Optional[str] = None,
    recorded_shas: Sequence[str] = (),
    git_runner: Optional[GitRunner] = None,
) -> List[Tuple[str, str]]:
  """Scans ``merge-base..HEAD`` (and ``HEAD``) for unamended ``wip(sync):`` commits.

  Flags any commit in ``merge-base(HEAD, base_ref)..HEAD`` whose subject starts
  with ``wip(sync):`` or whose commit hash matches ``recorded_shas``. When no
  base branch ref exists (for example single-branch minimal test repos), falls
  back to inspecting ``HEAD`` directly so temporary checkpoints never slip
  through.

  Args:
    repo_root: Git repository root directory path.
    base_ref: Optional explicit base ref (defaults to resolved ``origin/main``,
      ``origin/master``, or local ``main`` / ``master``).
    recorded_shas: Optional sequence of recorded checkpoint commit SHAs from
      ``pending_review_actions.json``.
    git_runner: Optional injectable Git runner matching ``git *args``.

  Returns:
    Ordered list of ``(commit_sha, subject)`` tuples for every temporary sync
    checkpoint commit remaining in branch history.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return []
  run_git = (
      git_runner
      if git_runner is not None
      else (lambda *args: _default_git_runner(repo_root, *args))
  )

  recorded_set = {
      sha.strip().lower()
      for sha in (recorded_shas or ())
      if isinstance(sha, str) and sha.strip()
  }

  resolved_base = resolve_branch_base_ref(
      repo_root, preferred_ref=base_ref, git_runner=run_git
  )
  log_proc: Optional[subprocess.CompletedProcess] = None
  if resolved_base:
    mb_proc = run_git("merge-base", "HEAD", resolved_base)
    merge_base = (mb_proc.stdout or "").strip() if mb_proc.returncode == 0 else ""
    if merge_base:
      log_proc = run_git("log", "--format=%H%x1f%s", f"{merge_base}..HEAD")

  if log_proc is None:
    log_proc = run_git("log", "-1", "--format=%H%x1f%s", "HEAD")

  if log_proc.returncode != 0:
    return []

  matches: List[Tuple[str, str]] = []
  seen_shas = set()
  for raw_line in (log_proc.stdout or "").splitlines():
    if "\x1f" not in raw_line:
      continue
    sha, subject = raw_line.split("\x1f", 1)
    sha_clean = sha.strip().lower()
    subj_clean = subject.strip()
    if not sha_clean or sha_clean in seen_shas:
      continue
    sha_matched = any(
        sha_clean == rec or sha_clean.startswith(rec) or rec.startswith(sha_clean)
        for rec in recorded_set
    )
    if is_wip_sync_commit_message(subj_clean) or sha_matched:
      seen_shas.add(sha_clean)
      matches.append((sha_clean, subj_clean))
  return matches


def format_wip_squash_guidance(
    repo_root: str,
    wip_commits: Sequence[Tuple[str, str]],
    *,
    base_ref: Optional[str] = None,
    git_runner: Optional[GitRunner] = None,
) -> str:
  """Formats actionable amend or soft-reset squash instructions for WIP commits.

  Args:
    repo_root: Git repository root directory path.
    wip_commits: Sequence of ``(sha, subject)`` checkpoint commit tuples.
    base_ref: Optional explicit base branch ref.
    git_runner: Optional injectable Git runner.

  Returns:
    Concise Simple English recovery guidance string.
  """
  resolved_base = (
      resolve_branch_base_ref(
          repo_root, preferred_ref=base_ref, git_runner=git_runner
      )
      or "origin/main"
  )
  commits_ahead = count_commits_ahead_of_base(
      repo_root, base_ref=resolved_base, git_runner=git_runner
  )
  if commits_ahead == 1 and len(wip_commits) == 1:
    return (
        "Amend the temporary wip(sync): checkpoint commit with"
        " 'git commit --amend -F .workflow/state/50_commit_msg.txt' after"
        " operator approval, then re-run check-post-commit."
    )
  return (
      f"Squash temporary wip(sync): commits into one reviewed commit with"
      f" 'git reset --soft $(git merge-base HEAD {resolved_base}) &&"
      " git commit -F .workflow/state/50_commit_msg.txt' after operator"
      " approval, then re-run check-post-commit."
  )

"""Canonical JSON approval state modeling and atomic persistence (GH-388, GH-590).

Provides immutable ``PlanApproval``, ``ReviewApproval``, ``AutopilotApproval``,
and ``ApprovalState`` value objects, file SHA-256 verification, and the atomic
``ApprovalStateStore`` repository for ``.workflow/state/approvals.json``. This
leaf module imports only the Python standard library and
``lib.active_state.atomic_write_text``.
"""

import copy
from dataclasses import dataclass
import datetime
import hashlib
import json
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from lib.active_state import atomic_write_text

APPROVAL_STATE_FILENAME = "approvals.json"

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_STATE_PREFIX = ".workflow/state/"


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


def _normalize_relpath(raw_path: Any) -> str:
  """Normalizes a candidate repository-relative POSIX path string."""
  if not isinstance(raw_path, str):
    return ""
  norm = raw_path.strip().replace("\\", "/")
  while norm.startswith("./"):
    norm = norm[2:]
  norm = norm.lstrip("/").rstrip("/")
  return norm


def _normalize_authorized_paths(raw_items: Any) -> Tuple[str, ...]:
  """Normalizes, deduplicates, and sorts authorized governance relative paths.

  Excludes ``.workflow/state/*`` runtime governance paths unconditionally so
  plan approval records never authorize direct state file edits.
  """
  if not isinstance(raw_items, (list, tuple, set, frozenset)):
    return ()
  normalized: List[str] = []
  seen = set()
  for item in raw_items:
    rel = _normalize_relpath(item)
    if (
        not rel
        or rel == ".workflow/state"
        or rel.startswith(_STATE_PREFIX)
        or ".." in rel.split("/")
        or rel in seen
    ):
      continue
    seen.add(rel)
    normalized.append(rel)
  normalized.sort()
  return tuple(normalized)


def compute_file_sha256(path: str) -> str:
  """Computes the lowercase hex SHA-256 digest of a regular file on disk.

  Args:
    path: Filesystem path to hash.

  Returns:
    64-character lowercase hexadecimal SHA-256 digest, or empty string when
    ``path`` is missing, unreadable, or not a regular file.
  """
  if not path or not isinstance(path, str) or not os.path.isfile(path):
    return ""
  hasher = hashlib.sha256()
  try:
    with open(path, "rb") as fh:
      while True:
        chunk = fh.read(65536)
        if not chunk:
          break
        hasher.update(chunk)
  except OSError:
    return ""
  return hasher.hexdigest()


@dataclass(frozen=True)
class PlanApproval:
  """Immutable Target 20 plan approval record stored in ``approvals.json``.

  Attributes:
    plan_sha256: Lowercase 64-character SHA-256 hex digest of ``20_plan.md`` at
      the moment human approval passed.
    authorized_governance_files: Sorted tuple of POSIX repository-relative paths
      authorized for edits by the approved plan.
    approved_at: UTC ISO-8601 timestamp when approval was recorded.
  """

  plan_sha256: str
  authorized_governance_files: Tuple[str, ...] = ()
  approved_at: str = ""

  @classmethod
  def from_dict(cls, data: Any) -> Optional["PlanApproval"]:
    """Constructs a validated ``PlanApproval`` from a JSON dictionary.

    Args:
      data: Candidate mapping loaded from ``approvals.json["plan"]``.

    Returns:
      Normalized immutable ``PlanApproval``, or None when invalid or missing a
      valid 64-character hex ``plan_sha256``.
    """
    if not isinstance(data, dict):
      return None
    raw_sha = _clean_str(data.get("plan_sha256")).lower()
    if not _SHA256_HEX_RE.match(raw_sha):
      return None
    return cls(
        plan_sha256=raw_sha,
        authorized_governance_files=_normalize_authorized_paths(
            data.get("authorized_governance_files")
        ),
        approved_at=_clean_str(data.get("approved_at")),
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this plan approval into a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``plan_sha256``, ``authorized_governance_files``,
      and ``approved_at``.
    """
    return {
        "approved_at": self.approved_at,
        "authorized_governance_files": list(self.authorized_governance_files),
        "plan_sha256": self.plan_sha256,
    }

  def matches_plan_file(self, plan_path: str) -> bool:
    """Checks whether ``plan_path`` currently matches ``plan_sha256``.

    Args:
      plan_path: Path to ``.workflow/state/20_plan.md``.

    Returns:
      True when ``plan_path`` exists and its SHA-256 equals ``plan_sha256``.
    """
    if not _SHA256_HEX_RE.match(self.plan_sha256):
      return False
    current_sha = compute_file_sha256(plan_path)
    return bool(current_sha) and current_sha == self.plan_sha256

  def allows_path(self, rel_path: str) -> bool:
    """Returns True when normalized ``rel_path`` is in ``authorized_governance_files``.

    Args:
      rel_path: Candidate repository-relative POSIX file path.

    Returns:
      True when ``rel_path`` matches an authorized path, otherwise False.
    """
    norm = _normalize_relpath(rel_path)
    if (
        not norm
        or norm == ".workflow/state"
        or norm.startswith(_STATE_PREFIX)
        or ".." in norm.split("/")
    ):
      return False
    return norm in self.authorized_governance_files


@dataclass(frozen=True)
class ReviewApproval:
  """Immutable Target 45 review approval record stored in ``approvals.json``.

  Attributes:
    review_round: Positive integer review round from ``40_critic_review.json``.
    locked_tree_sha: Locked Git tree SHA read from ``approved_tree.txt``.
    approved_at: UTC ISO-8601 timestamp when review approval was recorded.
  """

  review_round: int
  locked_tree_sha: str = ""
  approved_at: str = ""

  @classmethod
  def from_dict(cls, data: Any) -> Optional["ReviewApproval"]:
    """Constructs a validated ``ReviewApproval`` from a JSON dictionary.

    Args:
      data: Candidate mapping loaded from ``approvals.json["review"]``.

    Returns:
      Normalized immutable ``ReviewApproval``, or None when invalid or when
      ``review_round`` is not a positive integer.
    """
    if not isinstance(data, dict):
      return None
    raw_round = data.get("review_round")
    if isinstance(raw_round, bool) or not isinstance(raw_round, int) or raw_round < 1:
      return None
    return cls(
        review_round=raw_round,
        locked_tree_sha=_clean_str(data.get("locked_tree_sha")),
        approved_at=_clean_str(data.get("approved_at")),
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this review approval into a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``review_round``, ``locked_tree_sha``, and
      ``approved_at``.
    """
    return {
        "approved_at": self.approved_at,
        "locked_tree_sha": self.locked_tree_sha,
        "review_round": self.review_round,
    }

  def matches_locked_tree(self, state_dir: str) -> bool:
    """Checks review approval parity against ``approved_tree.txt`` when present.

    Args:
      state_dir: Path to ``.workflow/state``.

    Returns:
      True when ``review_round >= 1`` and either ``approved_tree.txt`` matches
      ``locked_tree_sha`` or ``approved_tree.txt`` is absent while
      ``locked_tree_sha`` is empty.
    """
    if self.review_round < 1:
      return False
    if not state_dir:
      return True
    tree_path = os.path.join(state_dir, "approved_tree.txt")
    if not os.path.isfile(tree_path):
      return not bool(self.locked_tree_sha)
    try:
      with open(tree_path, "r", encoding="utf-8", errors="replace") as fh:
        expected = fh.read().strip()
    except OSError:
      return False
    return bool(expected) and self.locked_tree_sha == expected


@dataclass(frozen=True)
class AutopilotApproval:
  """Immutable per-ticket Target 50 post-commit autopilot record (GH-590).

  Attributes:
    armed: True when post-commit autopilot (``T50 -> T90``) is currently active.
    ticket_id: Canonical ticket identifier scoping autopilot to one session.
    armed_from_target: Source target where human authorization occurred
      (must be ``"T50"`` while ``armed`` is True).
    human_turn_step_index: Non-negative transcript step index of the
      authorizing human ``USER_INPUT`` turn.
    armed_at: UTC ISO-8601 timestamp when autopilot was armed.
    transcript_path: Session transcript path anchoring the human turn.
    disarmed_at: UTC ISO-8601 timestamp when autopilot was disarmed, if any.
    disarmed_reason: Concrete fail-closed halt reason recorded on disarm.
  """

  armed: bool
  ticket_id: str
  armed_from_target: str = "T50"
  human_turn_step_index: int = -1
  armed_at: str = ""
  transcript_path: str = ""
  disarmed_at: str = ""
  disarmed_reason: str = ""

  @classmethod
  def from_dict(cls, data: Any) -> Optional["AutopilotApproval"]:
    """Constructs a validated ``AutopilotApproval`` from a JSON dictionary.

    Fails closed by returning None when types are invalid, booleans masquerade
    as integers (SCAR-LANG-PYTHON-DATA-0005), or an armed record lacks a valid
    ticket ID, ``"T50"`` source target, or non-negative human turn step index.

    Args:
      data: Candidate mapping loaded from ``approvals.json["autopilot"]``.

    Returns:
      Normalized immutable ``AutopilotApproval``, or None when invalid.
    """
    if not isinstance(data, dict):
      return None
    raw_armed = data.get("armed")
    if not isinstance(raw_armed, bool):
      return None
    raw_step = data.get("human_turn_step_index", -1)
    if isinstance(raw_step, bool) or not isinstance(raw_step, int):
      return None
    ticket_id = _clean_str(data.get("ticket_id"))
    armed_from = _clean_str(data.get("armed_from_target") or "T50").upper()
    if raw_armed:
      if not ticket_id or armed_from != "T50" or raw_step < 0:
        return None
    elif raw_step < -1:
      return None
    return cls(
        armed=raw_armed,
        ticket_id=ticket_id,
        armed_from_target=armed_from,
        human_turn_step_index=raw_step,
        armed_at=_clean_str(data.get("armed_at")),
        transcript_path=_clean_str(data.get("transcript_path")),
        disarmed_at=_clean_str(data.get("disarmed_at")),
        disarmed_reason=_clean_str(data.get("disarmed_reason")),
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this autopilot approval into a JSON-compatible dictionary.

    Returns:
      Dictionary containing canonical ``AutopilotApproval`` fields.
    """
    return {
        "armed": self.armed,
        "armed_at": self.armed_at,
        "armed_from_target": self.armed_from_target,
        "disarmed_at": self.disarmed_at,
        "disarmed_reason": self.disarmed_reason,
        "human_turn_step_index": self.human_turn_step_index,
        "ticket_id": self.ticket_id,
        "transcript_path": self.transcript_path,
    }

  def is_active_for_ticket(self, ticket_id: str = "") -> bool:
    """Checks whether autopilot is actively armed for ``ticket_id``.

    Args:
      ticket_id: Optional active ticket identifier to match case-insensitively.

    Returns:
      True only when armed from ``T50`` with a valid step index and matching
      ticket identifier.
    """
    if (
        not self.armed
        or self.armed_from_target != "T50"
        or self.human_turn_step_index < 0
        or not self.ticket_id
    ):
      return False
    clean_expected = _clean_str(ticket_id)
    if clean_expected:
      return self.ticket_id.lower() == clean_expected.lower()
    return True


@dataclass(frozen=True)
class ApprovalState:
  """Immutable aggregate holding plan, review, autopilot, and optional pack compliance in ``approvals.json``.

  Attributes:
    plan: Optional ``PlanApproval`` recorded when Target 20 approval passes.
    review: Optional ``ReviewApproval`` recorded when Target 45 approval passes.
    autopilot: Optional ``AutopilotApproval`` recorded when Target 50 human
      autopilot authorization passes (GH-590).
    pack_compliance: Optional Scar Pack compliance metadata dictionary persisted
      strictly when packs are active (GH-682). Omitted from serialized JSON when
      None to preserve byte-identical empty-config schemas.
  """

  plan: Optional[PlanApproval] = None
  review: Optional[ReviewApproval] = None
  autopilot: Optional[AutopilotApproval] = None
  pack_compliance: Optional[Dict[str, Any]] = None

  @classmethod
  def from_dict(cls, data: Any) -> "ApprovalState":
    """Constructs a normalized ``ApprovalState`` from a parsed JSON dictionary.

    Args:
      data: Parsed JSON object from ``approvals.json``.

    Returns:
      Normalized immutable ``ApprovalState`` failing closed on malformed entries.
    """
    if not isinstance(data, dict):
      return cls()
    raw_pc = data.get("packCompliance")
    norm_pc = copy.deepcopy(raw_pc) if isinstance(raw_pc, dict) and raw_pc else None
    return cls(
        plan=PlanApproval.from_dict(data.get("plan")),
        review=ReviewApproval.from_dict(data.get("review")),
        autopilot=AutopilotApproval.from_dict(data.get("autopilot")),
        pack_compliance=norm_pc,
    )

  def has_plan_approval(self) -> bool:
    """Checks whether a valid ``PlanApproval`` record is present.

    Returns:
      True when ``plan`` is populated, otherwise False.
    """
    return self.plan is not None

  def has_review_approval(self) -> bool:
    """Checks whether a valid ``ReviewApproval`` record is present.

    Returns:
      True when ``review`` is populated, otherwise False.
    """
    return self.review is not None

  def has_armed_autopilot(self, ticket_id: str = "") -> bool:
    """Checks whether an active ``AutopilotApproval`` is armed for ``ticket_id``.

    Args:
      ticket_id: Optional canonical ticket identifier to verify scope against.

    Returns:
      True when ``autopilot`` is actively armed for ``ticket_id``, otherwise False.
    """
    return self.autopilot is not None and self.autopilot.is_active_for_ticket(
        ticket_id
    )

  def is_empty(self) -> bool:
    """Checks whether no plan, review, autopilot, or pack compliance record is stored.

    Returns:
      True when ``plan``, ``review``, ``autopilot``, and ``pack_compliance`` are all None.
    """
    return (
        self.plan is None
        and self.review is None
        and self.autopilot is None
        and self.pack_compliance is None
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this aggregate into a JSON-compatible dictionary.

    Returns:
      Dictionary with ``plan``, ``review``, ``autopilot``, and optional
      ``packCompliance`` (only when packs are active).
    """
    payload: Dict[str, Any] = {
        "autopilot": (
            self.autopilot.to_dict() if self.autopilot is not None else None
        ),
        "plan": self.plan.to_dict() if self.plan is not None else None,
        "review": self.review.to_dict() if self.review is not None else None,
    }
    if self.pack_compliance is not None:
      payload["packCompliance"] = copy.deepcopy(self.pack_compliance)
    return payload

  def summary_dict(self) -> Dict[str, Any]:
    """Returns a compact camelCase approval summary for ``workflow_get_state``.

    Returns:
      Dictionary containing plan, review, post-commit autopilot, and optional
      pack compliance fields.
    """
    auto = self.autopilot
    payload: Dict[str, Any] = {
        "planApproved": self.plan is not None,
        "planSha256": self.plan.plan_sha256 if self.plan is not None else "",
        "authorizedGovernanceFiles": (
            list(self.plan.authorized_governance_files)
            if self.plan is not None
            else []
        ),
        "reviewApproved": self.review is not None,
        "reviewRound": (
            self.review.review_round if self.review is not None else None
        ),
        "lockedTreeSha": (
            self.review.locked_tree_sha if self.review is not None else ""
        ),
        "autopilotArmed": self.has_armed_autopilot(),
        "autopilotTicketId": auto.ticket_id if auto is not None else "",
        "autopilotArmedAt": auto.armed_at if auto is not None else "",
        "autopilotHumanTurnStepIndex": (
            auto.human_turn_step_index
            if (auto is not None and auto.human_turn_step_index >= 0)
            else None
        ),
        "autopilotDisarmedReason": (
            auto.disarmed_reason if auto is not None else ""
        ),
    }
    if self.pack_compliance is not None:
      payload["packCompliance"] = copy.deepcopy(self.pack_compliance)
    return payload


class ApprovalStateStore:
  """Atomic repository for ``.workflow/state/approvals.json``.

  Attributes:
    state_dir: Path to the ``.workflow/state`` directory.
  """

  def __init__(self, state_dir: str) -> None:
    """Initializes the approval store for a workflow state directory.

    Args:
      state_dir: Path to ``.workflow/state``.
    """
    self.state_dir: str = state_dir

  @classmethod
  def from_repo_root(cls, repo_root: str) -> "ApprovalStateStore":
    """Constructs a store anchored at ``<repo_root>/.workflow/state``.

    Args:
      repo_root: Git repository root directory path.

    Returns:
      ``ApprovalStateStore`` pointing to the repository state directory.
    """
    return cls(os.path.join(os.path.abspath(repo_root), ".workflow", "state"))

  @property
  def path(self) -> str:
    """Resolves the path to ``approvals.json`` inside ``state_dir``.

    Returns:
      Full filesystem path to ``approvals.json``.
    """
    return os.path.join(self.state_dir, APPROVAL_STATE_FILENAME)

  def exists(self) -> bool:
    """Checks whether ``approvals.json`` exists as a regular file.

    Returns:
      True when ``approvals.json`` exists on disk, otherwise False.
    """
    return bool(self.state_dir) and os.path.isfile(self.path)

  def load(self) -> ApprovalState:
    """Loads and validates ``ApprovalState`` from ``approvals.json``.

    Fails closed by returning an empty ``ApprovalState`` on missing, unreadable,
    non-UTF8, non-object, or malformed JSON.

    Returns:
      Normalized immutable ``ApprovalState`` instance.
    """
    if not self.exists():
      return ApprovalState()
    try:
      with open(self.path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
      return ApprovalState()
    return ApprovalState.from_dict(data)

  def save(self, state: Union[ApprovalState, Dict[str, Any]]) -> str:
    """Atomically persists pretty-printed ``approvals.json`` to disk.

    Args:
      state: ``ApprovalState`` instance or raw dictionary to normalize.

    Returns:
      Path to the written ``approvals.json`` file.

    Raises:
      TypeError: If ``state`` is neither ``ApprovalState`` nor ``dict``.
      OSError: If atomic persistence fails.
    """
    if isinstance(state, ApprovalState):
      record = state
    elif isinstance(state, dict):
      record = ApprovalState.from_dict(state)
    else:
      raise TypeError(
          "ApprovalStateStore.save expects ApprovalState or dict."
      )
    serialized = json.dumps(record.to_dict(), indent=2, sort_keys=True) + "\n"
    return atomic_write_text(
        self.path,
        serialized,
        prefix=".tmp_approvals_",
        suffix=".json",
    )

  def record_plan_approval(
      self,
      plan_sha256: str,
      authorized_governance_files: Sequence[str],
      approved_at: str = "",
      pack_compliance: Optional[Dict[str, Any]] = None,
  ) -> ApprovalState:
    """Atomically records a Target 20 plan approval while clearing stale review approval.

    Args:
      plan_sha256: Lowercase 64-character SHA-256 hex digest of ``20_plan.md``.
      authorized_governance_files: Sequence of authorized repository-relative paths.
      approved_at: Optional UTC ISO-8601 timestamp (defaults to current UTC time).
      pack_compliance: Optional Scar Pack compliance metadata dictionary when
        packs are active.

    Returns:
      Persisted immutable ``ApprovalState``.

    Raises:
      ValueError: If ``plan_sha256`` is not a valid 64-character hex digest.
    """
    plan = PlanApproval.from_dict({
        "plan_sha256": plan_sha256,
        "authorized_governance_files": list(authorized_governance_files),
        "approved_at": approved_at or _utc_now_iso(),
    })
    if plan is None:
      raise ValueError(
          "PlanApproval requires a valid 64-character hex plan_sha256."
      )
    norm_pc = (
        copy.deepcopy(pack_compliance)
        if isinstance(pack_compliance, dict) and pack_compliance
        else None
    )
    updated = ApprovalState(
        plan=plan, review=None, autopilot=None, pack_compliance=norm_pc
    )
    self.save(updated)
    return updated

  def record_review_approval(
      self,
      review_round: int,
      locked_tree_sha: str,
      approved_at: str = "",
      pack_compliance: Optional[Dict[str, Any]] = None,
  ) -> ApprovalState:
    """Atomically records a Target 45 review approval while preserving plan and autopilot.

    Args:
      review_round: Positive integer review round from ``40_critic_review.json``.
      locked_tree_sha: Locked Git tree SHA from ``approved_tree.txt``.
      approved_at: Optional UTC ISO-8601 timestamp (defaults to current UTC time).
      pack_compliance: Optional Scar Pack compliance metadata dictionary when
        packs are active.

    Returns:
      Persisted immutable ``ApprovalState``.

    Raises:
      ValueError: If ``review_round`` is not a positive integer.
    """
    review = ReviewApproval.from_dict({
        "review_round": review_round,
        "locked_tree_sha": locked_tree_sha,
        "approved_at": approved_at or _utc_now_iso(),
    })
    if review is None:
      raise ValueError(
          "ReviewApproval requires a positive integer review_round."
      )
    existing = self.load()
    norm_pc = (
        copy.deepcopy(pack_compliance)
        if isinstance(pack_compliance, dict) and pack_compliance
        else existing.pack_compliance
    )
    updated = ApprovalState(
        plan=existing.plan,
        review=review,
        autopilot=existing.autopilot,
        pack_compliance=norm_pc,
    )
    self.save(updated)
    return updated

  def arm_autopilot(
      self,
      ticket_id: str,
      human_turn_step_index: int,
      transcript_path: str = "",
      armed_at: str = "",
  ) -> ApprovalState:
    """Atomically arms per-ticket Target 50 post-commit autopilot in ``approvals.json``.

    Args:
      ticket_id: Canonical ticket identifier scoping the session.
      human_turn_step_index: Non-negative step index of the authorizing human
        ``USER_INPUT`` turn.
      transcript_path: Session transcript path anchoring the human turn.
      armed_at: Optional UTC ISO-8601 timestamp (defaults to current UTC time).

    Returns:
      Persisted immutable ``ApprovalState``.

    Raises:
      ValueError: If ``ticket_id`` is empty or ``human_turn_step_index`` is not
        a non-negative integer.
    """
    autopilot = AutopilotApproval.from_dict({
        "armed": True,
        "ticket_id": ticket_id,
        "armed_from_target": "T50",
        "human_turn_step_index": human_turn_step_index,
        "armed_at": armed_at or _utc_now_iso(),
        "transcript_path": transcript_path,
        "disarmed_at": "",
        "disarmed_reason": "",
    })
    if autopilot is None:
      raise ValueError(
          "AutopilotApproval requires a non-empty ticket_id and non-negative"
          " integer human_turn_step_index."
      )
    existing = self.load()
    updated = ApprovalState(
        plan=existing.plan,
        review=existing.review,
        autopilot=autopilot,
        pack_compliance=existing.pack_compliance,
    )
    self.save(updated)
    return updated

  def disarm_autopilot(
      self,
      reason: str,
      disarmed_at: str = "",
  ) -> ApprovalState:
    """Atomically disarms an armed autopilot record with an audit reason.

    Preserves ``plan``, ``review``, and prior autopilot metadata while setting
    ``armed=False`` and recording ``disarmed_reason``. Acts as a no-op when
    autopilot is not currently armed.

    Args:
      reason: Concrete fail-closed reason explaining why autopilot halted.
      disarmed_at: Optional UTC ISO-8601 timestamp (defaults to current UTC time).

    Returns:
      Updated ``ApprovalState`` after disarming (or unchanged when not armed).
    """
    existing = self.load()
    if existing.autopilot is None or not existing.autopilot.armed:
      return existing
    clean_reason = _clean_str(reason) or "Autopilot disarmed fail-closed."
    disarmed = AutopilotApproval(
        armed=False,
        ticket_id=existing.autopilot.ticket_id,
        armed_from_target=existing.autopilot.armed_from_target,
        human_turn_step_index=existing.autopilot.human_turn_step_index,
        armed_at=existing.autopilot.armed_at,
        transcript_path=existing.autopilot.transcript_path,
        disarmed_at=disarmed_at or _utc_now_iso(),
        disarmed_reason=clean_reason,
    )
    updated = ApprovalState(
        plan=existing.plan,
        review=existing.review,
        autopilot=disarmed,
        pack_compliance=existing.pack_compliance,
    )
    self.save(updated)
    return updated

  def clear_autopilot(self) -> ApprovalState:
    """Removes the autopilot record while preserving plan and review approvals.

    Removes ``approvals.json`` completely when no approvals remain.

    Returns:
      Updated ``ApprovalState`` with ``autopilot=None``.
    """
    existing = self.load()
    updated = ApprovalState(
        plan=existing.plan,
        review=existing.review,
        autopilot=None,
        pack_compliance=existing.pack_compliance,
    )
    if updated.is_empty():
      self.clear_all()
    else:
      self.save(updated)
    return updated

  def clear_review_approval(self) -> ApprovalState:
    """Clears Target 45 review approval while preserving plan and autopilot approvals.

    Removes ``approvals.json`` completely when no plan or autopilot record remains.

    Returns:
      Updated ``ApprovalState`` after clearing review approval.
    """
    existing = self.load()
    updated = ApprovalState(
        plan=existing.plan,
        review=None,
        autopilot=existing.autopilot,
        pack_compliance=existing.pack_compliance,
    )
    if updated.is_empty():
      self.clear_all()
    else:
      self.save(updated)
    return updated

  def clear_all(self) -> bool:
    """Removes ``approvals.json`` when present.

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

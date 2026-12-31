"""Canonical active workflow target state modeling and atomic persistence (GH-281).

Provides the immutable ``ActiveTargetState`` value object, the atomic
``ActiveStateStore`` repository for ``.workflow/state/active_target.json``,
status predicates, atomic UTF-8 file persistence, and shared state-card
enumeration. This is a pure leaf module with zero upward Makeflow imports.
"""

from dataclasses import dataclass
import json
import os
import re
import tempfile
from typing import Any, Dict, FrozenSet, List, Optional, Tuple, Union

ACTIVE_TARGET_FILENAME = "active_target.json"
COMPACTION_CURSOR_FILENAME = "compaction_cursor.json"
TICKET_JSON_FILENAME = "10_ticket.json"
FINISH_ALERT_PENDING_FILENAME = ".finish_alert_pending"
REGRESSION_FAILURE_LOG_FILENAME = "30_regression_failure.log"

CLEANABLE_STATE_ARTIFACTS: Tuple[str, ...] = (
    "30_tdd_receipt.json",
    "30_static_receipt.json",
    "30_regression_receipt.json",
    REGRESSION_FAILURE_LOG_FILENAME,
    "30_advisory_pack_report.md",
    "75_trial_merge_receipt.json",
    "90_pack_feedback.json",
    "90_scar_mining_receipt.json",
    "loaded_scars.json",
    "ticket_packs.json",
)

VALID_ACTIVE_STATUSES: FrozenSet[str] = frozenset({
    "ACTIVE",
    "PARKED",
    "COMPLETE",
    "CANCELED",
})

POST_LANDING_TARGETS: FrozenSet[str] = frozenset({"T80", "T90"})

INTERNAL_STATE_JSON_FILES: FrozenSet[str] = frozenset({
    ACTIVE_TARGET_FILENAME,
    "approvals.json",
    "gate_entry.json",
    "active_subagent.json",
    COMPACTION_CURSOR_FILENAME,
    "loaded_scars.json",
    "pending_review_actions.json",
    "30_tdd_receipt.json",
    "30_static_receipt.json",
    "30_regression_receipt.json",
    "40_auto_remediate_state.json",
    "40_review_rounds.json",
    "70_parking_state.json",
    "90_pack_feedback.json",
    "90_scar_mining_receipt.json",
    "artifact_sync_state.json",
    "ticket_packs.json",
})

_NUMBERED_STATE_JSON_RE = re.compile(r"^[1-9][0-9]_.*\.json$")


def _clean_str(value: Any) -> str:
  """Coerces a non-null scalar value to a stripped string.

  Args:
    value: Raw value from a parsed JSON mapping.

  Returns:
    Trimmed string representation, or empty string when value is None.
  """
  if value is None:
    return ""
  return str(value).strip()


def _clean_non_neg_int(value: Any) -> int:
  """Coerces a non-boolean non-negative integer value safely.

  Args:
    value: Candidate integer from a parsed JSON mapping.

  Returns:
    Non-negative integer value, or ``0`` when absent or invalid.
  """
  if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
    return value
  return 0


def _clean_str_tuple(raw_items: Any) -> Tuple[str, ...]:
  """Normalizes a sequence of target strings into a deduplicated tuple.

  Args:
    raw_items: Candidate list or tuple of target identifier strings.

  Returns:
    Tuple of unique non-empty stripped strings preserving order.
  """
  if not isinstance(raw_items, (list, tuple)):
    return ()
  seen: List[str] = []
  for item in raw_items:
    text = _clean_str(item) if isinstance(item, str) else ""
    if text and text not in seen:
      seen.append(text)
  return tuple(seen)


def _resolve_lifecycle(
    raw_status: Any,
    raw_complete: Any,
    raw_parked: Any,
    raw_parking_reason: Any,
    raw_cancel_reason: Any = "",
) -> Tuple[str, bool, bool, str, str]:
  """Normalizes status, complete, parked, parking_reason, and cancel_reason.

  Precedence order:
  1. ``COMPLETE`` (``status == "COMPLETE"`` or ``complete is True``) clears
     ``parked``, ``parking_reason``, and ``cancel_reason``.
  2. ``CANCELED`` (``status == "CANCELED"``) clears ``complete``, ``parked``,
     and ``parking_reason``, keeping ``cancel_reason``.
  3. ``PARKED`` (``status == "PARKED"`` or ``parked is True`` when status is
     not explicitly ``"ACTIVE"``) enforces ``parked=True`` and keeps
     ``parking_reason``.
  4. ``ACTIVE`` (``status == "ACTIVE"`` or ``complete is False``) clears
     ``parked``, ``parking_reason``, and ``cancel_reason``.
  5. Legacy pre-GH-281 records omitting all lifecycle markers return
     ``("", False, False, "", "")``.

  Args:
    raw_status: Candidate lifecycle status value (case-insensitive string).
    raw_complete: Candidate completion boolean (non-bool values are ignored).
    raw_parked: Candidate parking boolean (non-bool values are ignored).
    raw_parking_reason: Candidate parking reason text.
    raw_cancel_reason: Candidate cancellation reason text.

  Returns:
    Normalized ``(status, complete, parked, parking_reason, cancel_reason)``
    tuple.
  """
  status_token = _clean_str(raw_status).upper()
  complete_bool = raw_complete if isinstance(raw_complete, bool) else None
  parked_bool = raw_parked if isinstance(raw_parked, bool) else False
  reason = _clean_str(raw_parking_reason)
  cancel_reason = _clean_str(raw_cancel_reason)

  if status_token == "COMPLETE" or complete_bool is True:
    return ("COMPLETE", True, False, "", "")
  if status_token == "CANCELED":
    return ("CANCELED", False, False, "", cancel_reason)
  if status_token == "PARKED" or (status_token != "ACTIVE" and parked_bool):
    return ("PARKED", False, True, reason, "")
  if status_token == "ACTIVE" or complete_bool is False:
    return ("ACTIVE", False, False, "", "")
  return ("", False, False, "", "")


def stage_atomic_text(
    target_path: str,
    content: str,
    *,
    prefix: str = ".tmp_state_",
    suffix: str = ".tmp",
) -> str:
  """Stages UTF-8 text into a flushed, fsynced temporary file next to target_path.

  Cleans up the temporary file on any write, encoding, or fsync exception so
  orphan temp files never leak inside the destination directory.

  Args:
    target_path: Final destination file path whose directory hosts the temp file.
    content: Full UTF-8 text content to stage.
    prefix: Temporary filename prefix inside the destination directory.
    suffix: Temporary filename suffix inside the destination directory.

  Returns:
    Path to the flushed and fsynced temporary file ready for ``os.replace``.

  Raises:
    OSError: If directory creation, writing, or fsync fails.
    UnicodeEncodeError: If ``content`` cannot be encoded as UTF-8.
  """
  parent_dir = os.path.dirname(os.path.abspath(target_path))
  os.makedirs(parent_dir, exist_ok=True)
  tmp_path: Optional[str] = None
  succeeded = False
  try:
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=parent_dir,
        prefix=prefix,
        suffix=suffix,
        delete=False,
    ) as tmp_file:
      tmp_path = tmp_file.name
      tmp_file.write(content)
      tmp_file.flush()
      os.fsync(tmp_file.fileno())
    succeeded = True
    return tmp_path
  finally:
    if not succeeded and tmp_path is not None:
      try:
        os.unlink(tmp_path)
      except OSError:
        pass


def atomic_write_text(
    target_path: str,
    content: str,
    *,
    prefix: str = ".tmp_state_",
    suffix: str = ".tmp",
) -> str:
  """Atomically writes UTF-8 text via temporary file, fsync, and os.replace.

  Guarantees readers never observe partial or truncated files and cleans up
  temporary files on any exception (SCAR-TOOL-0013).

  Args:
    target_path: Destination file path to create or replace.
    content: Full UTF-8 text content to persist.
    prefix: Temporary filename prefix inside the destination directory.
    suffix: Temporary filename suffix inside the destination directory.

  Returns:
    The written ``target_path``.

  Raises:
    OSError: If directory creation, temporary write, fsync, or replacement fails.
    UnicodeEncodeError: If ``content`` cannot be encoded as UTF-8.
  """
  tmp_path = stage_atomic_text(
      target_path, content, prefix=prefix, suffix=suffix
  )
  replaced = False
  try:
    os.replace(tmp_path, target_path)
    replaced = True
    return target_path
  finally:
    if not replaced:
      try:
        os.unlink(tmp_path)
      except OSError:
        pass


@dataclass(frozen=True)
class ActiveTargetState:
  """Immutable structured state persisted in ``.workflow/state/active_target.json``.

  Preserves GH-47 camelCase keys (``previousTarget``, ``target``,
  ``targetName``, ``skippedTargets``, ``parked``, ``parkingReason``) alongside
  explicit lifecycle fields (``status``, ``complete``, ``ticketId``,
  ``branch``).

  Attributes:
    target: Canonical Makeflow target ID (for example ``"T30"`` or ``"T90"``).
    target_name: Human-readable target goal name (for example ``"finish"``).
    previous_target: Prior canonical Makeflow target ID before transition.
    status: Explicit lifecycle status (``"ACTIVE"``, ``"PARKED"``,
      ``"COMPLETE"``, ``"CANCELED"``), or ``""`` when loaded from a legacy
      pre-GH-281 file omitting both ``status`` and ``complete``.
    complete: True when ``make finish`` has completed the ticket lifecycle.
    ticket_id: Canonical ticket identifier (for example ``"GH-281"``).
    branch: Active Git branch associated with the ticket.
    skipped_targets: Tuple of skipped canonical target IDs (such as ``"T60"``).
    parked: True when a Target 70 session is actively parked (GH-47).
    parking_reason: Concise human-readable reason for Target 70 parking.
    cancel_reason: Optional human-readable reason recorded by ``make cancel``
      (GH-784).
    min_review_round: Minimum critic review round allowed in Target 40 (GH-396).
    review_tree_sha: Locked ``approved_tree.txt`` SHA bound to Target 40 (GH-396).
    retracted_premise_bounces: Count of recorded ``RETRACTED_PREMISE`` bounces
      (``T30 -> T20`` or ``T42 -> T20``) persisted through Target 90 (GH-402).
    supervisor_conversation_id: Conversation ID of the human-owned supervisor
      session that owns Stop alert notifications for this ticket (GH-783).
    t70_remediation_bounces: Count of recorded post-Target-70 remediation
      bounces (``T70/T75/T80 -> T30/T40``) persisted across the active ticket
      session (GH-781).
  """

  target: str = ""
  target_name: str = ""
  previous_target: str = ""
  status: str = ""
  complete: bool = False
  ticket_id: str = ""
  branch: str = ""
  skipped_targets: Tuple[str, ...] = ()
  parked: bool = False
  parking_reason: str = ""
  cancel_reason: str = ""
  min_review_round: int = 0
  review_tree_sha: str = ""
  retracted_premise_bounces: int = 0
  supervisor_conversation_id: str = ""
  t70_remediation_bounces: int = 0

  @classmethod
  def from_dict(cls, data: Dict[str, Any]) -> "ActiveTargetState":
    """Constructs a normalized ``ActiveTargetState`` from a JSON dictionary.

    Args:
      data: Parsed dictionary loaded from ``active_target.json``.

    Returns:
      Normalized immutable ``ActiveTargetState`` instance.

    Raises:
      TypeError: If ``data`` is not a dictionary.
    """
    if not isinstance(data, dict):
      raise TypeError("ActiveTargetState.from_dict expects a dict.")

    (
        status,
        is_complete,
        is_parked,
        parking_reason,
        cancel_reason,
    ) = _resolve_lifecycle(
        data.get("status"),
        data.get("complete"),
        data.get("parked"),
        data.get("parkingReason"),
        data.get("cancelReason"),
    )

    return cls(
        target=_clean_str(data.get("target")),
        target_name=_clean_str(data.get("targetName")),
        previous_target=_clean_str(data.get("previousTarget")),
        status=status,
        complete=is_complete,
        ticket_id=_clean_str(data.get("ticketId")),
        branch=_clean_str(data.get("branch")),
        skipped_targets=_clean_str_tuple(data.get("skippedTargets")),
        parked=is_parked,
        parking_reason=parking_reason,
        cancel_reason=cancel_reason,
        min_review_round=_clean_non_neg_int(data.get("minReviewRound")),
        review_tree_sha=_clean_str(data.get("reviewTreeSha")),
        retracted_premise_bounces=_clean_non_neg_int(
            data.get("retractedPremiseBounces")
        ),
        supervisor_conversation_id=_clean_str(
            data.get("supervisorConversationId")
        ),
        t70_remediation_bounces=_clean_non_neg_int(
            data.get("t70RemediationBounces")
        ),
    )

  def _resolved_lifecycle(self) -> Tuple[str, bool, bool, str, str]:
    """Resolves normalized ``(status, complete, parked, parking_reason, cancel_reason)``."""
    return _resolve_lifecycle(
        self.status,
        self.complete,
        self.parked,
        self.parking_reason,
        self.cancel_reason,
    )

  def has_explicit_status(self) -> bool:
    """Returns True when ``status`` holds a canonical explicit status token.

    Returns:
      True for ``"ACTIVE"``, ``"PARKED"``, ``"COMPLETE"``, or ``"CANCELED"``;
      False for legacy pre-GH-281 files lacking explicit lifecycle metadata.
    """
    return self.status in VALID_ACTIVE_STATUSES

  def is_complete(self) -> bool:
    """Returns True when the ticket lifecycle is completed (``finish`` ran).

    Returns:
      True when ``complete`` is True or ``status == "COMPLETE"``.
    """
    return self._resolved_lifecycle()[1]

  def is_canceled(self) -> bool:
    """Returns True when the ticket lifecycle ended via ``make cancel``.

    Returns:
      True when resolved ``status == "CANCELED"``.
    """
    return self._resolved_lifecycle()[0] == "CANCELED"

  def is_terminal(self) -> bool:
    """Returns True when the ticket lifecycle is closed (COMPLETE or CANCELED).

    Returns:
      True when ``is_complete()`` or ``is_canceled()`` is True.
    """
    return self.is_complete() or self.is_canceled()

  def is_active(self) -> bool:
    """Returns True when an in-progress (active or parked) ticket is running.

    Returns:
      True when the state is not terminal and targets a post-T00 workflow step.
    """
    if self.is_terminal():
      return False
    return bool(self.target) and self.target != "T00"

  def is_target_90(self) -> bool:
    """Returns True when the workflow is actively in Target 90 before finish.

    Returns:
      True when ``target == "T90"`` and ``is_terminal()`` is False.
    """
    return self.target == "T90" and not self.is_terminal()

  def is_post_landing(self) -> bool:
    """Returns True when the workflow is in T80 (land), T90, or COMPLETE state.

    Returns:
      True for non-canceled ``T80``, ``T90``, or completed lifecycles so
      post-landing commits bypass Target 50 feature commit validation.
    """
    if self.is_canceled():
      return False
    return self.target in POST_LANDING_TARGETS or self.is_complete()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this state into canonical camelCase JSON fields.

    Returns:
      Dictionary preserving GH-47 camelCase keys and explicit lifecycle status.
    """
    (
        effective_status,
        effective_complete,
        effective_parked,
        effective_reason,
        effective_cancel_reason,
    ) = self._resolved_lifecycle()

    payload: Dict[str, Any] = {
        "branch": self.branch,
        "complete": effective_complete,
        "previousTarget": self.previous_target,
        "skippedTargets": list(self.skipped_targets),
        "status": effective_status or "ACTIVE",
        "target": self.target,
        "targetName": self.target_name,
        "ticketId": self.ticket_id,
    }
    if effective_parked:
      payload["parked"] = True
      if effective_reason:
        payload["parkingReason"] = effective_reason
    if effective_status == "CANCELED" and effective_cancel_reason:
      payload["cancelReason"] = effective_cancel_reason
    min_round = _clean_non_neg_int(self.min_review_round)
    if min_round >= 1:
      payload["minReviewRound"] = min_round
    tree_sha = _clean_str(self.review_tree_sha)
    if tree_sha:
      payload["reviewTreeSha"] = tree_sha
    bounces = _clean_non_neg_int(self.retracted_premise_bounces)
    if bounces >= 1:
      payload["retractedPremiseBounces"] = bounces
    sup_cid = _clean_str(self.supervisor_conversation_id)
    if sup_cid:
      payload["supervisorConversationId"] = sup_cid
    t70_bounces = _clean_non_neg_int(self.t70_remediation_bounces)
    if t70_bounces >= 1:
      payload["t70RemediationBounces"] = t70_bounces
    return payload


class ActiveStateStore:
  """Atomic repository for ``.workflow/state/active_target.json``.

  Attributes:
    state_dir: Path to the workflow state directory.
  """

  def __init__(self, state_dir: str) -> None:
    """Initializes the store for a workflow state directory.

    Args:
      state_dir: Path to ``.workflow/state``.
    """
    self.state_dir: str = state_dir

  @classmethod
  def from_repo_root(cls, repo_root: str) -> "ActiveStateStore":
    """Constructs a store anchored at ``<repo_root>/.workflow/state``.

    Args:
      repo_root: Git repository root directory path.

    Returns:
      ``ActiveStateStore`` pointing to the repository state directory.
    """
    return cls(os.path.join(os.path.abspath(repo_root), ".workflow", "state"))

  @property
  def path(self) -> str:
    """Returns the full path to ``active_target.json`` inside ``state_dir``.

    Returns:
      Absolute or relative file path to ``active_target.json``.
    """
    return os.path.join(self.state_dir, ACTIVE_TARGET_FILENAME)

  def exists(self) -> bool:
    """Returns True when ``active_target.json`` exists as a regular file.

    Returns:
      True if ``active_target.json`` exists on disk, otherwise False.
    """
    return bool(self.state_dir) and os.path.isfile(self.path)

  def load_raw(self) -> Optional[Dict[str, Any]]:
    """Loads the raw JSON object dictionary from ``active_target.json``.

    Returns:
      Parsed dictionary when valid, or None on missing, unreadable, non-UTF8,
      non-object, or malformed JSON.
    """
    if not self.exists():
      return None
    try:
      with open(self.path, "r", encoding="utf-8") as f:
        data = json.load(f)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
      return None
    return data if isinstance(data, dict) else None

  def load(self) -> Optional[ActiveTargetState]:
    """Loads and normalizes ``ActiveTargetState`` from ``active_target.json``.

    Returns:
      ``ActiveTargetState`` when present and valid, otherwise None.
    """
    data = self.load_raw()
    if data is None:
      return None
    return ActiveTargetState.from_dict(data)

  def save(self, state: Union[ActiveTargetState, Dict[str, Any]]) -> str:
    """Atomically persists pretty-printed ``active_target.json`` to disk.

    Args:
      state: ``ActiveTargetState`` instance or raw dictionary to normalize.

    Returns:
      Path to the written ``active_target.json`` file.

    Raises:
      TypeError: If ``state`` is neither ``ActiveTargetState`` nor ``dict``.
      OSError: If atomic persistence fails.
    """
    if isinstance(state, ActiveTargetState):
      record = state
    elif isinstance(state, dict):
      record = ActiveTargetState.from_dict(state)
    else:
      raise TypeError(
          "ActiveStateStore.save expects ActiveTargetState or dict."
      )
    serialized = json.dumps(record.to_dict(), indent=2, sort_keys=True) + "\n"
    return atomic_write_text(
        self.path,
        serialized,
        prefix=".tmp_active_target_",
        suffix=".json",
    )

  def clear(self) -> bool:
    """Removes ``active_target.json`` when present.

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


def is_state_card_filename(filename: str) -> bool:
  """Checks whether a filename is a Memento state card (Markdown or report JSON).

  Includes all ``*.md`` cards and numbered ``<NN>_*.json`` report/ticket cards
  while excluding runtime lock, receipt, and parking state JSON files.

  Args:
    filename: Base filename inside ``.workflow/state``.

  Returns:
    True when ``filename`` represents a user-facing or report state card.
  """
  if not filename or not isinstance(filename, str):
    return False
  if filename.endswith(".md"):
    return True
  if filename in INTERNAL_STATE_JSON_FILES:
    return False
  return bool(_NUMBERED_STATE_JSON_RE.match(filename))


def list_state_card_files(state_dir: str) -> List[str]:
  """Lists sorted Memento state card filenames present inside ``state_dir``.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.

  Returns:
    Sorted list of regular state card filenames, or empty list when absent or
    unreadable.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return []
  try:
    entries = os.listdir(state_dir)
  except OSError:
    return []
  return sorted(
      name
      for name in entries
      if is_state_card_filename(name)
      and os.path.isfile(os.path.join(state_dir, name))
  )

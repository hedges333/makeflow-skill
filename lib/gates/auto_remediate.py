"""Opt-in supervisor auto-remediation policy, state store, and NBO re-lock gate (GH-597).

Provides immutable value objects, atomic persistence for
``.workflow/state/40_auto_remediate_state.json``, deterministic blocker
fingerprinting (including shifted line numbers), recommended ``Apply`` NBO
selection, fail-closed ``T40 -> T30`` policy evaluation, and the verified
``relock-nbo-remediation`` gate that re-locks ``approved_tree.txt`` and lands
strictly on Target 45 (``AWAITING_DECLARATION``) without bypassing human
approval (SCAR-PROC-0102). Top-level imports stay strictly inside
``CORE_GOVERNANCE_FILES`` to preserve zero-allowlist AST import closure.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
import os
import re
import subprocess
import sys
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from lib.active_state import ActiveStateStore, ActiveTargetState, atomic_write_text
from lib.config import resolve_workflow_config, sanitize_make_subprocess_env
from lib.config.defaults import PLUGIN_ROOT
from lib.git_index import ephemeral_git_index
from lib.reflex import GateFailure
from lib.state_reports import (
    CRITIC_REVIEW_JSON_FILENAME,
    validate_stage_report_file,
)

AUTO_REMEDIATE_STATE_FILENAME = "40_auto_remediate_state.json"
APPROVED_TREE_FILENAME = "approved_tree.txt"
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_LOCATION_LINE_SUFFIX_RE = re.compile(r":\d+(?:-\d+)?$")
_WHITESPACE_RE = re.compile(r"\s+")
_VALID_RECORD_KINDS = frozenset({"blockers", "recommended_nbos"})


def _utc_now_iso() -> str:
  """Returns the current UTC timestamp formatted as ISO-8601 ending in Z."""
  return (
      datetime.now(timezone.utc)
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
  """Coerces a non-boolean non-negative integer, failing closed to 0."""
  if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
    return value
  return 0


def _clean_str_tuple(raw: Any) -> Tuple[str, ...]:
  """Normalizes an iterable of strings into a deduplicated order-preserving tuple."""
  if not isinstance(raw, (list, tuple)):
    return ()
  seen: List[str] = []
  for item in raw:
    if isinstance(item, str) and item.strip():
      cleaned = item.strip()
      if cleaned not in seen:
        seen.append(cleaned)
  return tuple(seen)


def _normalize_text_token(value: Any) -> str:
  """Normalizes text to lowercase collapsed whitespace for deterministic matching."""
  cleaned = _clean_str(value).lower()
  return _WHITESPACE_RE.sub(" ", cleaned)


def _normalize_location_path(raw_location: Any) -> Tuple[str, str]:
  """Returns ``(full_location_norm, file_only_norm)`` for a blocker location."""
  loc = _clean_str(raw_location).replace("\\", "/")
  while loc.startswith("./"):
    loc = loc[2:]
  full_norm = _normalize_text_token(loc)
  file_only = _LOCATION_LINE_SUFFIX_RE.sub("", full_norm)
  return full_norm, file_only


def compute_blocker_fingerprints(blocker: Mapping[str, Any]) -> Tuple[str, ...]:
  """Computes canonical fingerprints for one structured critic blocker entry.

  Produces two normalized keys so repeated-blocker detection catches both
  identical ``file:line`` repeats and same-file repeats whose line numbers
  shifted after an edit, without false positives when ``BLOCKER-1`` IDs reuse
  across unrelated defects.

  Args:
    blocker: Blocker dictionary from ``40_critic_review.json["blockers"]``.

  Returns:
    Deduplicated tuple of canonical fingerprint strings.
  """
  if not isinstance(blocker, Mapping):
    return ()
  pillar = _normalize_text_token(blocker.get("pillar"))
  full_loc, file_only = _normalize_location_path(blocker.get("location"))
  trap = _normalize_text_token(blocker.get("trap"))
  wound = _normalize_text_token(blocker.get("wound"))

  fps: List[str] = []
  if pillar or full_loc:
    fps.append(f"loc:{pillar}|{full_loc}")
  if trap:
    fps.append(f"trap:{pillar}|{file_only}|{trap}")
  elif wound:
    fps.append(f"wound:{pillar}|{file_only}|{wound}")
  return tuple(dict.fromkeys(fps))


def find_repeated_blockers(
    blockers: Sequence[Mapping[str, Any]],
    prior_fingerprints: Iterable[str],
) -> List[str]:
  """Identifies blocker IDs in ``blockers`` that repeat prior auto-remediated blockers.

  Args:
    blockers: Sequence of blocker dictionaries from the current critic review.
    prior_fingerprints: Iterable of canonical fingerprints from earlier
      auto-remediation rounds.

  Returns:
    Ordered list of repeated blocker IDs (empty when all blockers are distinct).
  """
  seen_prior = {
      fp.strip()
      for fp in (prior_fingerprints or ())
      if isinstance(fp, str) and fp.strip()
  }
  if not seen_prior:
    return []
  repeated: List[str] = []
  for idx, blocker in enumerate(blockers or ()):
    if not isinstance(blocker, Mapping):
      continue
    fps = compute_blocker_fingerprints(blocker)
    if any(fp in seen_prior for fp in fps):
      bid = _clean_str(blocker.get("id")) or f"BLOCKER-{idx + 1}"
      if bid not in repeated:
        repeated.append(bid)
  return repeated


def extract_recommended_apply_nbos(
    review_data: Mapping[str, Any],
) -> List[Dict[str, str]]:
  """Extracts critic-recommended ``Apply`` NBO entries from canonical review JSON.

  Args:
    review_data: Validated ``40_critic_review.json`` payload dictionary.

  Returns:
    List of normalized NBO dictionaries whose ``disposition`` equals ``"apply"``
    case-insensitively.
  """
  if not isinstance(review_data, Mapping):
    return []
  raw_nbos = review_data.get("non_blocking_observations")
  if not isinstance(raw_nbos, list):
    return []
  matched: List[Dict[str, str]] = []
  for item in raw_nbos:
    if not isinstance(item, Mapping):
      continue
    disp = _clean_str(item.get("disposition")).lower()
    if disp == "apply":
      matched.append({str(k): _clean_str(v) for k, v in item.items()})
  return matched


def _extract_unapplied_nbo_ids(
    review_data: Mapping[str, Any],
) -> Tuple[str, ...]:
  """Returns ordered IDs of NBOs whose disposition is not ``Apply``."""
  if not isinstance(review_data, Mapping):
    return ()
  raw_nbos = review_data.get("non_blocking_observations")
  if not isinstance(raw_nbos, list):
    return ()
  remaining: List[str] = []
  for idx, item in enumerate(raw_nbos):
    if not isinstance(item, Mapping):
      continue
    disp = _clean_str(item.get("disposition")).lower()
    if disp != "apply":
      nid = _clean_str(item.get("id")) or f"NBO-{idx + 1}"
      if nid not in remaining:
        remaining.append(nid)
  return tuple(remaining)


@dataclass(frozen=True)
class AutoRemediateRoundRecord:
  """Immutable audit entry for one supervisor auto-remediation pass.

  Attributes:
    round_number: Positive critic review round that triggered remediation.
    kind: Remediation kind (``"blockers"`` or ``"recommended_nbos"``).
    item_ids: Ordered tuple of remediated blocker or NBO IDs.
    fingerprints: Ordered tuple of canonical blocker fingerprints captured.
    source_tree_sha: Locked ``approved_tree.txt`` SHA before remediation.
    remediated_tree_sha: Optional re-locked tree SHA after NBO-only re-lock.
    skip_reaudit_applied: True when ``relock-nbo-remediation`` skipped a second
      full critic run for an NBO-only remediation pass.
    recorded_at: UTC ISO-8601 timestamp when the pass was recorded.
  """

  round_number: int
  kind: str
  item_ids: Tuple[str, ...] = ()
  fingerprints: Tuple[str, ...] = ()
  source_tree_sha: str = ""
  remediated_tree_sha: str = ""
  skip_reaudit_applied: bool = False
  recorded_at: str = ""

  @classmethod
  def from_dict(cls, data: Any) -> Optional["AutoRemediateRoundRecord"]:
    """Deserializes and validates an ``AutoRemediateRoundRecord`` fail-closed.

    Args:
      data: Candidate mapping loaded from ``40_auto_remediate_state.json``.

    Returns:
      Validated ``AutoRemediateRoundRecord``, or None when invalid.
    """
    if not isinstance(data, Mapping):
      return None
    raw_round = data.get("roundNumber")
    if (
        isinstance(raw_round, bool)
        or not isinstance(raw_round, int)
        or raw_round < 1
    ):
      return None
    kind = _clean_str(data.get("kind")).lower()
    if kind not in _VALID_RECORD_KINDS:
      return None
    raw_skip = data.get("skipReauditApplied", False)
    skip_applied = raw_skip if isinstance(raw_skip, bool) else False
    return cls(
        round_number=raw_round,
        kind=kind,
        item_ids=_clean_str_tuple(data.get("itemIds")),
        fingerprints=_clean_str_tuple(data.get("fingerprints")),
        source_tree_sha=_clean_str(data.get("sourceTreeSha")),
        remediated_tree_sha=_clean_str(data.get("remediatedTreeSha")),
        skip_reaudit_applied=skip_applied,
        recorded_at=_clean_str(data.get("recordedAt")),
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this audit record into camelCase JSON fields.

    Returns:
      JSON-compatible dictionary representation.
    """
    return {
        "fingerprints": list(self.fingerprints),
        "itemIds": list(self.item_ids),
        "kind": self.kind,
        "recordedAt": self.recorded_at,
        "remediatedTreeSha": self.remediated_tree_sha,
        "roundNumber": self.round_number,
        "skipReauditApplied": self.skip_reaudit_applied,
        "sourceTreeSha": self.source_tree_sha,
    }


@dataclass(frozen=True)
class PendingNboRelock:
  """Immutable snapshot authorizing verified ``relock-nbo-remediation`` for one pass.

  Attributes:
    source_round: Positive ``APPROVED`` critic review round number.
    source_tree_sha: Locked tree SHA verified by the ``APPROVED`` critic round.
    applied_nbo_ids: Ordered tuple of critic-recommended ``Apply`` NBO IDs.
    remaining_nbo_ids: Ordered tuple of unapplied NBO IDs to present at Target 45.
    recorded_at: UTC ISO-8601 timestamp when the snapshot was created.
  """

  source_round: int
  source_tree_sha: str
  applied_nbo_ids: Tuple[str, ...]
  remaining_nbo_ids: Tuple[str, ...] = ()
  recorded_at: str = ""

  @classmethod
  def from_dict(cls, data: Any) -> Optional["PendingNboRelock"]:
    """Deserializes and validates ``PendingNboRelock`` fail-closed.

    Args:
      data: Candidate mapping loaded from ``pendingNboRelock``.

    Returns:
      Validated ``PendingNboRelock``, or None when invalid.
    """
    if not isinstance(data, Mapping):
      return None
    raw_round = data.get("sourceRound")
    if (
        isinstance(raw_round, bool)
        or not isinstance(raw_round, int)
        or raw_round < 1
    ):
      return None
    tree_sha = _clean_str(data.get("sourceTreeSha"))
    applied = _clean_str_tuple(data.get("appliedNboIds"))
    if not applied:
      return None
    return cls(
        source_round=raw_round,
        source_tree_sha=tree_sha,
        applied_nbo_ids=applied,
        remaining_nbo_ids=_clean_str_tuple(data.get("remainingNboIds")),
        recorded_at=_clean_str(data.get("recordedAt")),
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this pending re-lock snapshot into camelCase JSON fields.

    Returns:
      JSON-compatible dictionary representation.
    """
    return {
        "appliedNboIds": list(self.applied_nbo_ids),
        "recordedAt": self.recorded_at,
        "remainingNboIds": list(self.remaining_nbo_ids),
        "sourceRound": self.source_round,
        "sourceTreeSha": self.source_tree_sha,
    }


@dataclass(frozen=True)
class AutoRemediateState:
  """Immutable aggregate persisted in ``.workflow/state/40_auto_remediate_state.json``.

  Attributes:
    rounds_used: Total supervisor auto-remediation passes consumed in this ticket.
    blocker_fingerprints: Deduplicated tuple of all previously auto-remediated
      blocker fingerprints.
    applied_records: Ordered tuple of recorded auto-remediation passes.
    pending_nbo_relock: Optional active ``PendingNboRelock`` authorizing
      ``relock-nbo-remediation`` when ``skipCriticReauditForNboOnly`` is True.
    corrupt: True when an existing ``40_auto_remediate_state.json`` file on
      disk could not be read or parsed as a JSON object.
  """

  rounds_used: int = 0
  blocker_fingerprints: Tuple[str, ...] = ()
  applied_records: Tuple[AutoRemediateRoundRecord, ...] = ()
  pending_nbo_relock: Optional[PendingNboRelock] = None
  corrupt: bool = False

  @classmethod
  def from_dict(cls, data: Any) -> "AutoRemediateState":
    """Deserializes ``AutoRemediateState`` fail-closed from a JSON mapping.

    Args:
      data: Parsed JSON object from ``40_auto_remediate_state.json``.

    Returns:
      Normalized immutable ``AutoRemediateState`` instance.
    """
    if not isinstance(data, Mapping):
      return cls(corrupt=True)
    raw_records = data.get("appliedRecords")
    records: List[AutoRemediateRoundRecord] = []
    if isinstance(raw_records, list):
      for item in raw_records:
        rec = AutoRemediateRoundRecord.from_dict(item)
        if rec is not None:
          records.append(rec)
    return cls(
        rounds_used=_clean_non_neg_int(data.get("roundsUsed")),
        blocker_fingerprints=_clean_str_tuple(data.get("blockerFingerprints")),
        applied_records=tuple(records),
        pending_nbo_relock=PendingNboRelock.from_dict(
            data.get("pendingNboRelock")
        ),
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this state into camelCase JSON fields.

    Returns:
      JSON-compatible dictionary representation.
    """
    return {
        "appliedRecords": [rec.to_dict() for rec in self.applied_records],
        "blockerFingerprints": list(self.blocker_fingerprints),
        "pendingNboRelock": (
            self.pending_nbo_relock.to_dict()
            if self.pending_nbo_relock is not None
            else None
        ),
        "roundsUsed": self.rounds_used,
    }

  def format_summary_line(self) -> str:
    """Formats a concise single-line summary for ``99_next_action.md``.

    Returns:
      Human-readable summary text, or empty string when no passes were recorded.
    """
    if self.rounds_used == 0 and not self.applied_records:
      return ""
    parts: List[str] = []
    for rec in self.applied_records:
      items = ", ".join(rec.item_ids) if rec.item_ids else rec.kind
      suffix = " (NBO-only re-lock)" if rec.skip_reaudit_applied else ""
      parts.append(f"Round {rec.round_number} {rec.kind} [{items}]{suffix}")
    detail = "; ".join(parts) if parts else f"{self.rounds_used} pass(es)"
    return f"{self.rounds_used} pass(es) applied ({detail})"


class AutoRemediateStateStore:
  """Atomic repository for ``.workflow/state/40_auto_remediate_state.json``.

  Attributes:
    state_dir: Path to the ``.workflow/state`` directory.
  """

  def __init__(self, state_dir: str) -> None:
    """Initializes the auto-remediation state store for ``state_dir``.

    Args:
      state_dir: Path to ``.workflow/state``.
    """
    self.state_dir: str = state_dir

  @property
  def path(self) -> str:
    """Returns the full path to ``40_auto_remediate_state.json``.

    Returns:
      Full filesystem path to the state file.
    """
    return os.path.join(self.state_dir, AUTO_REMEDIATE_STATE_FILENAME)

  def exists(self) -> bool:
    """Returns True when ``40_auto_remediate_state.json`` exists on disk.

    Returns:
      True if the file exists, otherwise False.
    """
    return bool(self.state_dir) and os.path.isfile(self.path)

  def load(self) -> AutoRemediateState:
    """Loads ``AutoRemediateState`` fail-closed, flagging corrupt existing JSON.

    Returns:
      Normalized immutable ``AutoRemediateState`` instance (with
      ``corrupt=True`` when an on-disk file exists but is unreadable or
      malformed).
    """
    if not self.exists():
      return AutoRemediateState()
    try:
      with open(self.path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
      return AutoRemediateState(corrupt=True)
    return AutoRemediateState.from_dict(raw)

  def save(self, state: AutoRemediateState) -> str:
    """Atomically persists ``AutoRemediateState`` to disk.

    Args:
      state: Immutable ``AutoRemediateState`` to persist.

    Returns:
      Filesystem path to the persisted JSON file.

    Raises:
      TypeError: If ``state`` is not an ``AutoRemediateState``.
      OSError: If atomic persistence fails.
    """
    if not isinstance(state, AutoRemediateState):
      raise TypeError("AutoRemediateStateStore.save expects AutoRemediateState.")
    serialized = json.dumps(state.to_dict(), indent=2, sort_keys=True) + "\n"
    return atomic_write_text(
        self.path,
        serialized,
        prefix=".tmp_auto_remediate_",
        suffix=".json",
    )

  def clear_pending_nbo_relock(self) -> AutoRemediateState:
    """Clears ``pending_nbo_relock`` while preserving round counts and fingerprints.

    Returns:
      Updated ``AutoRemediateState`` instance.
    """
    current = self.load()
    if current.corrupt or current.pending_nbo_relock is None:
      return current
    updated = AutoRemediateState(
        rounds_used=current.rounds_used,
        blocker_fingerprints=current.blocker_fingerprints,
        applied_records=current.applied_records,
        pending_nbo_relock=None,
    )
    self.save(updated)
    return updated

  def clear(self) -> bool:
    """Removes ``40_auto_remediate_state.json`` when present.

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


@dataclass(frozen=True)
class AutoRemediateDecision:
  """Policy decision returned when evaluating ``T40 -> T30`` auto-remediation.

  Attributes:
    allowed: True when bounded auto-remediation is permitted for this review.
    kind: Remediation kind (``"blockers"`` or ``"recommended_nbos"``), or empty
      string when denied.
    item_ids: Ordered tuple of targeted blocker or ``Apply`` NBO IDs.
    remaining_nbo_ids: Ordered tuple of unapplied NBO IDs (for NBO passes).
    fingerprints: Ordered tuple of canonical blocker fingerprints captured.
    skip_reaudit_eligible: True when ``skipCriticReauditForNboOnly`` applies.
    failure: Populated ``GateFailure`` when ``allowed`` is False; None on allow.
  """

  allowed: bool
  kind: str = ""
  item_ids: Tuple[str, ...] = ()
  remaining_nbo_ids: Tuple[str, ...] = ()
  fingerprints: Tuple[str, ...] = ()
  skip_reaudit_eligible: bool = False
  failure: Optional[GateFailure] = None


def _resolve_review_auto_remediate_settings(
    workspace_dir: str,
) -> Tuple[str, int, bool]:
  """Loads ``(mode, effective_max_rounds, skip_reaudit)`` from cascaded config."""
  ws = workspace_dir if workspace_dir and os.path.isdir(workspace_dir) else None
  cfg = resolve_workflow_config(workspace_dir=ws)
  rev = cfg.get("review") if isinstance(cfg, dict) else {}
  if not isinstance(rev, dict):
    rev = {}
  mode = _clean_str(rev.get("autoRemediate") or "off").lower()
  if mode not in ("off", "blockers", "blockers_and_recommended_nbos"):
    mode = "off"
  raw_max = rev.get("maxReviewRounds", 3)
  max_review = (
      raw_max
      if isinstance(raw_max, int) and not isinstance(raw_max, bool) and raw_max >= 1
      else 3
  )
  raw_auto_max = rev.get("autoRemediateMaxRounds", 1)
  auto_max = (
      raw_auto_max
      if isinstance(raw_auto_max, int)
      and not isinstance(raw_auto_max, bool)
      and raw_auto_max >= 1
      else 1
  )
  effective_max = min(auto_max, max_review)
  skip_reaudit = rev.get("skipCriticReauditForNboOnly") is True
  return mode, effective_max, skip_reaudit


def evaluate_t40_auto_remediate_entry(
    state_dir: str,
    workspace_dir: str,
    review_data: Mapping[str, Any],
) -> AutoRemediateDecision:
  """Evaluates whether ``T40 -> T30`` auto-remediation is permitted for ``review_data``.

  Enforces opt-in configuration, bounded ``autoRemediateMaxRounds``, repeated
  blocker detection, and recommended ``Apply`` NBO presence. Fails closed with
  a structured ``GateFailure`` whenever Target 42 or Target 45 must pause for
  human direction (SCAR-PROC-0102).

  Args:
    state_dir: Path to ``.workflow/state``.
    workspace_dir: Workspace Git repository root directory.
    review_data: Validated canonical ``40_critic_review.json`` dictionary.

  Returns:
    Immutable ``AutoRemediateDecision`` capturing allowance or ``GateFailure``.
  """
  mode, max_rounds, skip_reaudit = _resolve_review_auto_remediate_settings(
      workspace_dir
  )
  verdict = _clean_str(review_data.get("verdict")).upper()
  blockers = review_data.get("blockers") or []
  current_state = (
      AutoRemediateStateStore(state_dir).load()
      if state_dir and os.path.isdir(state_dir)
      else AutoRemediateState()
  )
  if current_state.corrupt:
    msg = (
        "BLOCKED: [SCAR-PROC-0102] AUTO_REMEDIATE_STATE_CORRUPT on transition"
        f" T40 -> T30: existing {AUTO_REMEDIATE_STATE_FILENAME} is malformed"
        " or unreadable."
    )
    return AutoRemediateDecision(
        allowed=False,
        failure=GateFailure(
            scar_id="PROC-0102",
            code="AUTO_REMEDIATE_STATE_CORRUPT",
            trigger=msg,
            rejected=(
                "Resetting autoRemediateMaxRounds accounting to 0 when"
                " 40_auto_remediate_state.json is corrupted."
            ),
            reflex=(
                "Halt fail-closed at Target 42 via 'make -f"
                " .workflow/state/Makefile triaged-blockers"
                f" BLOCKERS={len(blockers)}' or inspect"
                f" .workflow/state/{AUTO_REMEDIATE_STATE_FILENAME} with the"
                " operator."
            ),
            target="T42",
        ),
    )

  if verdict == "REJECTED" or len(blockers) > 0:
    if mode == "off":
      msg = (
          "BLOCKED: [SCAR-PROC-0102] AUTO_REMEDIATE_DISABLED on transition"
          " T40 -> T30: review.autoRemediate is 'off' while canonical"
          f" 40_critic_review.json has {len(blockers)} blocker(s)."
      )
      return AutoRemediateDecision(
          allowed=False,
          failure=GateFailure(
              scar_id="PROC-0102",
              code="AUTO_REMEDIATE_DISABLED",
              trigger=msg,
              rejected=(
                  "Bypassing Target 42 blocker triage while review.autoRemediate"
                  " is set to 'off'."
              ),
              reflex=(
                  "Route T40 -> T42 via 'make -f .workflow/state/Makefile"
                  f" triaged-blockers BLOCKERS={len(blockers)}', present the"
                  " Blocker Digest, and stop tool calls for human triage."
              ),
              target="T42",
          ),
      )

    if current_state.rounds_used >= max_rounds:
      msg = (
          "BLOCKED: [SCAR-PROC-0102] AUTO_REMEDIATE_ROUNDS_EXHAUSTED on"
          f" transition T40 -> T30: consumed {current_state.rounds_used} of"
          f" {max_rounds} autoRemediateMaxRounds."
      )
      return AutoRemediateDecision(
          allowed=False,
          failure=GateFailure(
              scar_id="PROC-0102",
              code="AUTO_REMEDIATE_ROUNDS_EXHAUSTED",
              trigger=msg,
              rejected=(
                  "Continuing supervisor auto-remediation after exhausting"
                  " review.autoRemediateMaxRounds."
              ),
              reflex=(
                  "Halt fail-closed at Target 42 via 'make -f"
                  " .workflow/state/Makefile triaged-blockers"
                  f" BLOCKERS={len(blockers)}' and pause for human direction."
              ),
              target="T42",
          ),
      )

    repeated = find_repeated_blockers(
        blockers, current_state.blocker_fingerprints
    )
    if repeated:
      rep_str = ", ".join(repeated)
      msg = (
          "BLOCKED: [SCAR-PROC-0102] AUTO_REMEDIATE_REPEATED_BLOCKER on"
          f" transition T40 -> T30: blocker(s) [{rep_str}] repeated a"
          " previously auto-remediated finding."
      )
      return AutoRemediateDecision(
          allowed=False,
          failure=GateFailure(
              scar_id="PROC-0102",
              code="AUTO_REMEDIATE_REPEATED_BLOCKER",
              trigger=msg,
              rejected=(
                  "Looping auto-remediation on a blocker that repeated across"
                  " review rounds."
              ),
              reflex=(
                  "Halt fail-closed at Target 42 via 'make -f"
                  " .workflow/state/Makefile triaged-blockers"
                  f" BLOCKERS={len(blockers)}' and pause for human direction"
                  " or a Target 20 plan revision."
              ),
              target="T42",
          ),
      )

    blocker_ids: List[str] = []
    fps: List[str] = []
    for idx, blocker in enumerate(blockers):
      bid = _clean_str(blocker.get("id")) or f"BLOCKER-{idx + 1}"
      if bid not in blocker_ids:
        blocker_ids.append(bid)
      for fp in compute_blocker_fingerprints(blocker):
        if fp not in fps:
          fps.append(fp)

    return AutoRemediateDecision(
        allowed=True,
        kind="blockers",
        item_ids=tuple(blocker_ids),
        fingerprints=tuple(fps),
        skip_reaudit_eligible=False,
    )

  # verdict == "APPROVED" with 0 blockers
  if mode != "blockers_and_recommended_nbos":
    msg = (
        "BLOCKED: [SCAR-PROC-0102] AUTO_REMEDIATE_NBO_DISABLED on transition"
        f" T40 -> T30: review.autoRemediate is '{mode}', which does not enable"
        " recommended NBO auto-remediation on an APPROVED review."
    )
    return AutoRemediateDecision(
        allowed=False,
        failure=GateFailure(
            scar_id="PROC-0102",
            code="AUTO_REMEDIATE_NBO_DISABLED",
            trigger=msg,
            rejected=(
                "Entering Target 30 NBO auto-remediation after an APPROVED"
                " review without review.autoRemediate='blockers_and_recommended_nbos'."
            ),
            reflex=(
                "Advance T40 -> T45 via 'make -f .workflow/state/Makefile"
                " approved-review BLOCKERS=0' and pause for explicit human"
                " review approval."
            ),
            target="T45",
        ),
    )

  apply_nbos = extract_recommended_apply_nbos(review_data)
  if not apply_nbos:
    msg = (
        "BLOCKED: [SCAR-PROC-0102] AUTO_REMEDIATE_NO_APPLY_NBOS on transition"
        " T40 -> T30: canonical APPROVED 40_critic_review.json contains zero"
        " critic-recommended 'Apply' NBOs."
    )
    return AutoRemediateDecision(
        allowed=False,
        failure=GateFailure(
            scar_id="PROC-0102",
            code="AUTO_REMEDIATE_NO_APPLY_NBOS",
            trigger=msg,
            rejected=(
                "Entering Target 30 NBO auto-remediation when no NBO carries"
                " disposition 'Apply'."
            ),
            reflex=(
                "Advance T40 -> T45 via 'make -f .workflow/state/Makefile"
                " approved-review BLOCKERS=0' and present remaining NBOs for"
                " human approval."
            ),
            target="T45",
        ),
    )

  if current_state.rounds_used >= max_rounds:
    msg = (
        "BLOCKED: [SCAR-PROC-0102] AUTO_REMEDIATE_ROUNDS_EXHAUSTED on"
        f" transition T40 -> T30: consumed {current_state.rounds_used} of"
        f" {max_rounds} autoRemediateMaxRounds."
    )
    return AutoRemediateDecision(
        allowed=False,
        failure=GateFailure(
            scar_id="PROC-0102",
            code="AUTO_REMEDIATE_ROUNDS_EXHAUSTED",
            trigger=msg,
            rejected=(
                "Starting an NBO auto-remediation pass after exhausting"
                " review.autoRemediateMaxRounds."
            ),
            reflex=(
                "Advance T40 -> T45 via 'make -f .workflow/state/Makefile"
                " approved-review BLOCKERS=0' and present NBOs for human"
                " approval."
            ),
            target="T45",
        ),
    )

  applied_ids = tuple(
      _clean_str(item.get("id")) or f"NBO-{idx + 1}"
      for idx, item in enumerate(apply_nbos)
  )
  remaining_ids = _extract_unapplied_nbo_ids(review_data)
  return AutoRemediateDecision(
      allowed=True,
      kind="recommended_nbos",
      item_ids=applied_ids,
      remaining_nbo_ids=remaining_ids,
      fingerprints=(),
      skip_reaudit_eligible=skip_reaudit,
  )


def _read_approved_tree_sha(state_dir: str) -> str:
  """Reads ``approved_tree.txt`` from ``state_dir`` if present and valid."""
  path = os.path.join(state_dir, APPROVED_TREE_FILENAME)
  if not os.path.isfile(path):
    return ""
  try:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
      token = fh.read().strip()
  except OSError:
    return ""
  return token if _HEX_SHA_RE.match(token) else ""


def record_t40_auto_remediate_transition(
    state_dir: str,
    workspace_dir: str,
    review_data: Mapping[str, Any],
    decision: AutoRemediateDecision,
) -> AutoRemediateState:
  """Persists an allowed ``T40 -> T30`` auto-remediation pass atomically.

  Args:
    state_dir: Path to ``.workflow/state``.
    workspace_dir: Workspace repository root directory.
    review_data: Validated canonical ``40_critic_review.json`` dictionary.
    decision: Allowed ``AutoRemediateDecision`` returned by
      ``evaluate_t40_auto_remediate_entry``.

  Returns:
    Persisted immutable ``AutoRemediateState``.
  """
  del workspace_dir
  store = AutoRemediateStateStore(state_dir)
  current = store.load()
  round_num = _clean_non_neg_int(review_data.get("round")) or 1
  source_tree = _read_approved_tree_sha(state_dir)
  now = _utc_now_iso()

  merged_fps = list(current.blocker_fingerprints)
  for fp in decision.fingerprints:
    if fp not in merged_fps:
      merged_fps.append(fp)

  record = AutoRemediateRoundRecord(
      round_number=round_num,
      kind=decision.kind or "blockers",
      item_ids=decision.item_ids,
      fingerprints=decision.fingerprints,
      source_tree_sha=source_tree,
      remediated_tree_sha="",
      skip_reaudit_applied=False,
      recorded_at=now,
  )
  pending_relock: Optional[PendingNboRelock] = None
  if decision.kind == "recommended_nbos" and decision.skip_reaudit_eligible:
    pending_relock = PendingNboRelock(
        source_round=round_num,
        source_tree_sha=source_tree,
        applied_nbo_ids=decision.item_ids,
        remaining_nbo_ids=decision.remaining_nbo_ids,
        recorded_at=now,
    )

  updated = AutoRemediateState(
      rounds_used=current.rounds_used + 1,
      blocker_fingerprints=tuple(merged_fps),
      applied_records=(*current.applied_records, record),
      pending_nbo_relock=pending_relock,
  )
  store.save(updated)
  return updated


@dataclass(frozen=True)
class NboRelockRequest:
  """Typed request payload for ``run_relock_nbo_remediation_gate``.

  Attributes:
    repo_root: Workspace Git repository root directory.
    regression_cmd: Optional explicit regression command override.
    subproject: Optional relative subproject directory for ``verify-regression``.
    timeout_seconds: Optional timeout override in seconds.
    transcript_path: Optional active transcript JSONL path recorded in
      ``gate_entry.json`` for Target 45.
  """

  repo_root: str
  regression_cmd: str = ""
  subproject: str = ""
  timeout_seconds: Optional[float] = None
  transcript_path: str = ""


@dataclass(frozen=True)
class NboRelockOutcome:
  """Structured outcome returned by ``run_relock_nbo_remediation_gate``.

  Attributes:
    ok: True when verification passed, ``approved_tree.txt`` re-locked, and
      Target 45 (``AWAITING_DECLARATION``) was entered; False on denial.
    json_payload: Structured JSON dictionary emitted when ``--json`` is set.
    text_output: Human-readable success summary emitted in text mode.
    failure: Populated ``GateFailure`` when ``ok`` is False; None otherwise.
  """

  ok: bool
  json_payload: Dict[str, Any] = field(default_factory=dict)
  text_output: str = ""
  failure: Optional[GateFailure] = None


def _default_git_runner(
    repo_root: str,
    *git_args: str,
    timeout: int = 30,
    env: Optional[Dict[str, str]] = None,
) -> subprocess.CompletedProcess:
  """Runs a Git command inside ``repo_root`` without raising on error."""
  try:
    return subprocess.run(
        ["git", *git_args],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=timeout,
    )
  except (subprocess.SubprocessError, OSError) as exc:
    return subprocess.CompletedProcess(
        args=["git", *git_args], returncode=128, stdout="", stderr=str(exc)
    )


def _compute_working_tree_sha(
    repo_root: str,
    git_runner: Callable[..., subprocess.CompletedProcess],
) -> Optional[str]:
  """Computes the exact live working-tree Merkle SHA using an ephemeral index."""
  try:
    with ephemeral_git_index(repo_root) as env:
      add_proc = git_runner(
          repo_root, "-c", "core.splitIndex=false", "add", "-A", env=env
      )
      if add_proc.returncode != 0:
        return None
      tree_proc = git_runner(
          repo_root, "-c", "core.splitIndex=false", "write-tree", env=env
      )
      if tree_proc.returncode != 0:
        return None
      sha = (tree_proc.stdout or "").strip()
      return sha if _HEX_SHA_RE.match(sha) else None
  except (RuntimeError, OSError):
    return None


def _validate_timeout_seconds(
    timeout_seconds: Any,
) -> Tuple[bool, Optional[float], str]:
  """Validates optional timeout_seconds as a positive finite non-boolean number.

  Enforces SCAR-ARCH-0024 and SCAR-LANG-PYTHON-MATH-0001 so zero, negative,
  boolean, NaN, or infinite values fail closed instead of coercing to a default
  or raising an uncaught ValueError inside subprocess.run.

  Args:
    timeout_seconds: Optional timeout value in seconds.

  Returns:
    Tuple ``(valid, normalized_float_or_none, error_message)``.
  """
  if timeout_seconds is None:
    return True, None, ""
  if isinstance(timeout_seconds, bool) or not isinstance(
      timeout_seconds, (int, float)
  ):
    return (
        False,
        None,
        f"Invalid timeout_seconds {timeout_seconds!r}: expected a positive"
        " finite number.",
    )
  val = float(timeout_seconds)
  if not math.isfinite(val) or val <= 0.0:
    return (
        False,
        None,
        f"Invalid timeout_seconds {timeout_seconds!r}: expected a positive"
        " finite number.",
    )
  return True, val, ""


def _default_static_check_runner(
    repo_root: str,
    timeout_seconds: Optional[float] = None,
) -> Tuple[bool, str]:
  """Runs ast_scrub and semgrep_check static verification against ``repo_root``."""
  timeout_ok, validated_timeout, timeout_err = _validate_timeout_seconds(
      timeout_seconds
  )
  if not timeout_ok:
    return False, timeout_err
  env = sanitize_make_subprocess_env(os.environ)
  scripts_dir = os.path.join(PLUGIN_ROOT, "scripts")
  timeout = 300.0 if validated_timeout is None else validated_timeout
  checks = (
      (
          "ast-lint",
          [
              sys.executable,
              os.path.join(scripts_dir, "ast_scrub.py"),
              "--repo-root",
              repo_root,
              "--strict",
          ],
      ),
      (
          "semgrep-check",
          [
              sys.executable,
              os.path.join(scripts_dir, "semgrep_check.py"),
              "--repo-root",
              repo_root,
              "--strict",
          ],
      ),
  )
  for label, argv in checks:
    try:
      proc = subprocess.run(
          argv,
          cwd=repo_root,
          env=env,
          capture_output=True,
          text=True,
          errors="replace",
          check=False,
          timeout=timeout,
      )
    except (subprocess.SubprocessError, OSError) as exc:
      return False, f"{label} execution failed: {exc}"
    if proc.returncode != 0:
      detail = (proc.stderr or proc.stdout or "").strip()
      return False, f"{label} failed (exit {proc.returncode}): {detail[:300]}"
  return True, "ast-lint and semgrep-check passed"


def _fail_nbo_relock(
    scar_id: str,
    code: str,
    trigger: str,
    rejected: str,
    reflex: str,
    *,
    target: str = "T40",
) -> NboRelockOutcome:
  """Builds a fail-closed ``NboRelockOutcome`` wrapping a ``GateFailure``."""
  return NboRelockOutcome(
      ok=False,
      failure=GateFailure(
          scar_id=scar_id,
          code=code,
          trigger=trigger,
          rejected=rejected,
          reflex=reflex,
          target=target,
      ),
  )


def run_relock_nbo_remediation_gate(
    req: NboRelockRequest,
    *,
    git_runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
    regression_runner: Optional[Callable[..., Tuple[bool, Dict[str, Any]]]] = None,
    static_check_runner: Optional[Callable[..., Tuple[bool, str]]] = None,
) -> NboRelockOutcome:
  """Verifies NBO-only auto-remediation and lands directly on Target 45 pause gate.

  Enforces fail-closed invariants:
  1. Optional ``timeout_seconds`` is a positive finite non-boolean number
     (SCAR-ARCH-0024, SCAR-LANG-PYTHON-MATH-0001).
  2. Config sets ``review.autoRemediate == "blockers_and_recommended_nbos"``
     and ``review.skipCriticReauditForNboOnly == true``.
  3. No active pre-Target-50 sync checkpoint (``SYNC_IN_PROGRESS``,
     SCAR-GIT-0020) and no Target 20 plan drift (``PLAN_APPROVAL_DRIFT``,
     SCAR-PROC-0102) exist.
  4. Active target is ``T30`` with an uncorrupted ``pending_nbo_relock``
     snapshot in ``40_auto_remediate_state.json``.
  5. Canonical ``40_critic_review.json`` is valid, has ``verdict == "APPROVED"``
     with ``0`` blockers, and matches ``pending_nbo_relock.source_round``.
  6. Full subproject regression (``verify-regression``) passes against the live
     tree, and static analysis (``ast-lint`` and ``semgrep-check``) passes
     unless ``verify-regression`` already sealed ``static_checks_included``
     with a verified ``tree_hash``.
  7. Stages changes, computes live tree SHA, verifies parity against any
     ``tree_hash`` sealed by ``verify-regression``, atomically writes
     ``approved_tree.txt``, updates ``active_target.json`` to ``T45`` with the
     new ``reviewTreeSha``, records ``gate_entry.json`` for ``T45`` so human
     approval remains mandatory (SCAR-PROC-0102), clears ``pending_nbo_relock``,
     and renders ``99_next_action.md``.

  Args:
    req: Immutable ``NboRelockRequest`` targeting the workspace repository.
    git_runner: Optional injectable Git command runner for hermetic testing.
    regression_runner: Optional injectable ``run_verify_regression`` callable.
    static_check_runner: Optional injectable static-check callable returning
      ``(ok, detail)``.

  Returns:
    ``NboRelockOutcome`` reporting success or a fail-closed ``GateFailure``.
  """
  repo_root = os.path.abspath(req.repo_root)
  state_dir = os.path.join(repo_root, ".workflow", "state")
  run_git = git_runner or _default_git_runner

  timeout_ok, validated_timeout, timeout_err = _validate_timeout_seconds(
      req.timeout_seconds
  )
  if not timeout_ok:
    return _fail_nbo_relock(
        "ARCH-0024",
        "NBO_RELOCK_INVALID_TIMEOUT",
        timeout_err,
        "Running relock-nbo-remediation with a non-positive, boolean, or"
        " non-finite timeout.",
        "Pass a positive finite --timeout value (in seconds) or omit --timeout"
        " to use the default.",
        target="T30",
    )

  mode, _, skip_reaudit = _resolve_review_auto_remediate_settings(repo_root)
  if mode != "blockers_and_recommended_nbos" or not skip_reaudit:
    return _fail_nbo_relock(
        "PROC-0102",
        "NBO_RELOCK_NOT_ENABLED",
        (
            "relock-nbo-remediation requires"
            " review.autoRemediate='blockers_and_recommended_nbos' and"
            f" review.skipCriticReauditForNboOnly=true (got mode='{mode}',"
            f" skipCriticReauditForNboOnly={skip_reaudit})."
        ),
        "Skipping Target 40 critic re-audit when opt-in NBO-only re-lock is disabled.",
        (
            "Run verify-regression, re-lock approved_tree.txt, and advance"
            " T30 -> T40 via 'make -f .workflow/state/Makefile adversarial-review'"
            " for a fresh adversarial-critic round."
        ),
        target="T40",
    )

  if not os.path.isdir(state_dir):
    return _fail_nbo_relock(
        "PROC-0102",
        "NBO_RELOCK_NO_PENDING_STATE",
        f"Workflow state directory not found: {state_dir}",
        "Running relock-nbo-remediation outside an active Target 30 NBO pass.",
        "Follow the standard Target 30 -> Target 40 adversarial review flow.",
        target="T40",
    )

  from lib.approval_state import ApprovalStateStore
  from lib.sync_state import SyncStateStore

  active_sync = SyncStateStore(state_dir).load()
  if active_sync is not None and active_sync.active:
    return _fail_nbo_relock(
        "GIT-0020",
        "SYNC_IN_PROGRESS",
        (
            "BLOCKED: [SCAR-GIT-0020] SYNC_IN_PROGRESS during"
            " relock-nbo-remediation: pre-Target-50 sync checkpoint in"
            " pending_review_actions.json is still active."
        ),
        "Entering Target 45 via relock-nbo-remediation while a pre-Target-50"
        " rebase sync is unfinished.",
        "Finish resolving rebase conflicts and run 'make -f"
        " .workflow/state/Makefile complete-sync' before continuing.",
        target="T30",
    )

  plan_approval = ApprovalStateStore(state_dir).load().plan
  plan_path = os.path.join(state_dir, "20_plan.md")
  if (
      plan_approval is not None
      and os.path.isfile(plan_path)
      and not plan_approval.matches_plan_file(plan_path)
  ):
    return _fail_nbo_relock(
        "PROC-0102",
        "PLAN_APPROVAL_DRIFT",
        (
            "BLOCKED: [SCAR-PROC-0102] PLAN_APPROVAL_DRIFT during"
            " relock-nbo-remediation: .workflow/state/20_plan.md changed after"
            " human approval was recorded in approvals.json."
        ),
        "Advancing past Target 30 via relock-nbo-remediation after modifying"
        " 20_plan.md without renewed human approval.",
        "Return to Target 20 (approved-plan) for fresh human approval of the"
        " updated 20_plan.md before advancing.",
        target="T20",
    )

  active_state = ActiveStateStore(state_dir).load()
  if active_state is None or active_state.is_terminal() or active_state.target != "T30":
    curr = active_state.target if active_state is not None else "UNKNOWN"
    return _fail_nbo_relock(
        "PROC-0102",
        "NBO_RELOCK_INVALID_TARGET",
        f"relock-nbo-remediation requires active target T30, got '{curr}'.",
        "Running NBO-only re-lock outside Target 30 implementation.",
        "Return to Target 30 or run standard Target 40 adversarial review.",
        target="T40",
    )

  auto_store = AutoRemediateStateStore(state_dir)
  auto_state = auto_store.load()
  if auto_state.corrupt:
    return _fail_nbo_relock(
        "PROC-0102",
        "AUTO_REMEDIATE_STATE_CORRUPT",
        f"Existing {AUTO_REMEDIATE_STATE_FILENAME} is malformed or unreadable.",
        "Re-locking NBO remediation with corrupted auto-remediation state.",
        "Run a full Target 40 adversarial-critic review.",
        target="T40",
    )
  pending = auto_state.pending_nbo_relock
  if pending is None:
    return _fail_nbo_relock(
        "PROC-0102",
        "NBO_RELOCK_NO_PENDING_STATE",
        "No pending NBO-only auto-remediation snapshot exists in 40_auto_remediate_state.json.",
        "Skipping Target 40 critic re-audit after a blocker pass or manual edit.",
        (
            "Blocker fixes and general edits require a fresh Target 40"
            " adversarial-critic re-audit via 'make -f .workflow/state/Makefile"
            " adversarial-review'."
        ),
        target="T40",
    )

  review_val = validate_stage_report_file(state_dir, "critic_review")
  if not review_val.valid or review_val.normalized_payload is None:
    details = "; ".join(review_val.errors)
    return _fail_nbo_relock(
        "PROC-0162",
        "NBO_RELOCK_INVALID_REVIEW",
        f"Canonical {CRITIC_REVIEW_JSON_FILENAME} is invalid or missing: {details}",
        "Re-locking NBO remediation without a valid prior APPROVED review.",
        "Run a full Target 40 adversarial-critic review.",
        target="T40",
    )

  review_data = review_val.normalized_payload
  verdict = _clean_str(review_data.get("verdict")).upper()
  blockers = review_data.get("blockers") or []
  rev_round = _clean_non_neg_int(review_data.get("round"))
  if verdict != "APPROVED" or len(blockers) != 0 or rev_round != pending.source_round:
    return _fail_nbo_relock(
        "PROC-0102",
        "NBO_RELOCK_NOT_APPROVED",
        (
            f"Canonical 40_critic_review.json has verdict={verdict},"
            f" blockers={len(blockers)}, round={rev_round}; expected APPROVED"
            f" with 0 blockers at round {pending.source_round}."
        ),
        "Bypassing critic re-audit when the prior review was not APPROVED with 0 blockers.",
        "Run a full Target 40 adversarial-critic review.",
        target="T40",
    )

  if regression_runner is None:
    from lib.guards.regression_gate import run_verify_regression

    reg_ok, reg_payload = run_verify_regression(
        repo_root,
        explicit_cmd=req.regression_cmd,
        subproject=req.subproject or ".",
        timeout_seconds=validated_timeout,
    )
  else:
    reg_ok, reg_payload = regression_runner(
        repo_root,
        explicit_cmd=req.regression_cmd,
        subproject=req.subproject or ".",
        timeout_seconds=validated_timeout,
    )
  if not reg_ok:
    return _fail_nbo_relock(
        str(reg_payload.get("scar_id") or "TEST-0012"),
        str(reg_payload.get("code") or "NBO_RELOCK_REGRESSION_FAILED"),
        str(reg_payload.get("trigger") or "verify-regression failed during NBO re-lock."),
        "Re-locking NBO remediation when regression tests fail.",
        str(
            reg_payload.get("reflex")
            or "Fix failing tests in Target 30 and re-run relock-nbo-remediation."
        ),
        target="T30",
    )

  req_sub_norm = os.path.normpath(_clean_str(req.subproject) or ".")
  raw_reg_sub = (
      _clean_str(reg_payload.get("subproject"))
      if isinstance(reg_payload, Mapping)
      else ""
  )
  reg_sub_norm = os.path.normpath(raw_reg_sub) if raw_reg_sub else "."
  covers_repo_root = (req_sub_norm == ".") and (reg_sub_norm == ".")
  static_already_verified = (
      isinstance(reg_payload, Mapping)
      and reg_payload.get("static_checks_included") is True
      and bool(_clean_str(reg_payload.get("tree_hash")))
      and covers_repo_root
  )
  if not static_already_verified:
    run_static = static_check_runner or _default_static_check_runner
    static_ok, static_detail = run_static(
        repo_root, timeout_seconds=validated_timeout
    )
    if not static_ok:
      return _fail_nbo_relock(
          "TEST-0010",
          "NBO_RELOCK_STATIC_CHECK_FAILED",
          f"Static analysis failed during NBO re-lock: {static_detail}",
          "Re-locking NBO remediation when make test-static fails.",
          "Fix reported static analysis issues in Target 30 and re-run relock-nbo-remediation.",
          target="T30",
      )

  add_proc = run_git(repo_root, "add", "-A")
  if add_proc.returncode != 0:
    return _fail_nbo_relock(
        "GIT-0023",
        "NBO_RELOCK_STAGE_FAILED",
        f"git add -A failed (exit {add_proc.returncode}): {(add_proc.stderr or '').strip()}",
        "Re-locking approved_tree.txt when staging fails.",
        "Inspect git status and re-run relock-nbo-remediation.",
        target="T30",
    )

  new_tree_sha = _compute_working_tree_sha(repo_root, run_git)
  if not new_tree_sha:
    return _fail_nbo_relock(
        "GIT-0023",
        "NBO_RELOCK_TREE_HASH_FAILED",
        "Could not compute live Git tree SHA for approved_tree.txt.",
        "Entering Target 45 without a cryptographically locked Merkle tree hash.",
        "Inspect Git index health and re-run relock-nbo-remediation.",
        target="T30",
    )

  reg_tree_hash = (
      _clean_str(reg_payload.get("tree_hash"))
      if isinstance(reg_payload, Mapping)
      else ""
  )
  if reg_tree_hash and reg_tree_hash != new_tree_sha:
    return _fail_nbo_relock(
        "GIT-0023",
        "NBO_RELOCK_TREE_HASH_MISMATCH",
        (
            f"Live staged tree SHA ({new_tree_sha}) does not match"
            f" verify-regression tree_hash ({reg_tree_hash})."
        ),
        "Locking approved_tree.txt with a tree that differs from the tree"
        " verified by verify-regression.",
        "Re-run relock-nbo-remediation cleanly after stopping any tool or"
        " static-check mutations.",
        target="T30",
    )

  atomic_write_text(
      os.path.join(state_dir, APPROVED_TREE_FILENAME),
      new_tree_sha + "\n",
      prefix=".tmp_approved_tree_",
      suffix=".txt",
  )

  # Update last applied record with remediated tree SHA and clear pending relock
  updated_records = list(auto_state.applied_records)
  if updated_records:
    last_rec = updated_records[-1]
    updated_records[-1] = AutoRemediateRoundRecord(
        round_number=last_rec.round_number,
        kind=last_rec.kind,
        item_ids=last_rec.item_ids,
        fingerprints=last_rec.fingerprints,
        source_tree_sha=last_rec.source_tree_sha,
        remediated_tree_sha=new_tree_sha,
        skip_reaudit_applied=True,
        recorded_at=last_rec.recorded_at,
    )
  auto_store.save(
      AutoRemediateState(
          rounds_used=auto_state.rounds_used,
          blocker_fingerprints=auto_state.blocker_fingerprints,
          applied_records=tuple(updated_records),
          pending_nbo_relock=None,
      )
  )

  # Land strictly on Target 45 pause gate (AWAITING_DECLARATION)
  from lib.gates.state_machine import (
      RenderCardSpec,
      _resolve_review_chat_template_block,
      render_next_action_card,
  )
  from lib.guards.turn_boundary import record_gate_entry

  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target="T45",
          target_name="approved-review",
          previous_target="T40",
          status="ACTIVE",
          complete=False,
          ticket_id=active_state.ticket_id,
          branch=active_state.branch,
          skipped_targets=active_state.skipped_targets,
          min_review_round=pending.source_round,
          review_tree_sha=new_tree_sha,
          retracted_premise_bounces=active_state.retracted_premise_bounces,
          supervisor_conversation_id=active_state.supervisor_conversation_id,
          t70_remediation_bounces=active_state.t70_remediation_bounces,
      )
  )
  record_gate_entry(
      state_dir,
      "T40",
      "T45",
      transcript_path=req.transcript_path,
  )
  render_next_action_card(
      RenderCardSpec(
          state_dir=state_dir,
          active_target="T45",
          previous_target="T40",
          workspace_dir=repo_root,
          skipped_targets=active_state.skipped_targets,
      )
  )

  template_block = _resolve_review_chat_template_block(
      "T45", state_dir=state_dir, workspace_dir=repo_root
  )
  template_suffix = f"\n\n{template_block}" if template_block else ""
  cfg = resolve_workflow_config(
      workspace_dir=repo_root if os.path.isdir(repo_root) else None
  )
  review_cfg = cfg.get("review") if isinstance(cfg, dict) else {}
  nbo_fmt = (
      str(review_cfg.get("nboDisplayFormat") or "list").strip().lower()
      if isinstance(review_cfg, dict)
      else "list"
  )
  if nbo_fmt not in ("list", "table"):
    nbo_fmt = "list"
  raw_mirror = (
      review_cfg.get("mirrorArtifact") if isinstance(review_cfg, dict) else True
  )
  mirror_artifact = raw_mirror if isinstance(raw_mirror, bool) else True
  mirror_note = (
      "mirror .workflow/state/40_critic_review.md to <brain>/critic_review.md"
      if mirror_artifact
      else "skip <brain>/critic_review.md mirroring (review.mirrorArtifact=false)"
  )
  payload = {
      "ok": True,
      "target": "T45",
      "sourceRound": pending.source_round,
      "approvedTreeSha": new_tree_sha,
      "appliedNboIds": list(pending.applied_nbo_ids),
      "remainingNboIds": list(pending.remaining_nbo_ids),
      "skipCriticReauditApplied": True,
  }
  applied_str = ", ".join(pending.applied_nbo_ids)
  remaining_str = (
      ", ".join(pending.remaining_nbo_ids) if pending.remaining_nbo_ids else "none"
  )
  text_output = (
      f"SUCCESS: Verified NBO-only auto-remediation [{applied_str}] (regression"
      f" and static checks passed), re-locked approved_tree.txt ({new_tree_sha[:12]}),"
      " and entered Target 45 (AWAITING_DECLARATION). Present the full Target 45"
      " Six Pillars summary in chat, link .workflow/state/40_critic_review.md,"
      f" {mirror_note}, format the Non-Blocking Observations section per"
      f" review.nboDisplayFormat={nbo_fmt} annotating auto-applied NBOs"
      f" [{applied_str}] versus remaining NBOs [{remaining_str}], append the"
      " Auto-Remediation Applied summary below, and stop tool calls for explicit"
      f" human approval (SCAR-PROC-0102).{template_suffix}\n"
  )
  return NboRelockOutcome(
      ok=True,
      json_payload=payload,
      text_output=text_output,
  )


def dispatch_nbo_relock_gate(script: Any) -> int:
  """Dispatches ``relock-nbo-remediation`` from ``WorkflowGatesScript``.

  Args:
    script: Active ``WorkflowGatesScript`` instance holding parsed CLI state.

  Returns:
    Process exit code (0 on pass, 2 on fail-closed Vector 4 Reflex error).
  """
  req = NboRelockRequest(
      repo_root=script.repo_root,
      regression_cmd=getattr(script, "regression_cmd", ""),
      subproject=getattr(script, "subproject", ""),
      timeout_seconds=getattr(script, "regression_timeout", None),
      transcript_path=getattr(script, "adv_transcript", ""),
  )
  outcome = run_relock_nbo_remediation_gate(req)
  if not outcome.ok:
    if outcome.failure is not None:
      return script._fail_from(outcome.failure, default_target="T40")
    return script._fail(
        "PROC-0102",
        "NBO_RELOCK_FAILED",
        "relock-nbo-remediation failed without a structured GateFailure payload.",
        "Returning exit 0 when relock-nbo-remediation reported ok=False.",
        "Inspect .workflow/state/40_auto_remediate_state.json and run Target 40 adversarial review.",
        target="T40",
    )
  if script.as_json:
    script.stdout.write(json.dumps(outcome.json_payload) + "\n")
  elif outcome.text_output:
    script.stdout.write(outcome.text_output)
  return 0

"""Incremental tree-SHA delta auditing for Round 2+ adversarial reviews (GH-661).

Persists validated Round N review baselines in
``.workflow/state/40_review_rounds.json``, pins each round's Git tree object
under ``refs/makeflow/review/<ticket-slug>/round-<N>`` with zero WIP commits,
zero extra branches, and zero index mutations, cleans up ephemeral review refs
on ``make finish`` and intake release, and evaluates deterministic fail-closed
incremental eligibility on ``T30 -> T40`` transitions.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
import re
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.active_state import ActiveStateStore, atomic_write_text
from lib.approval_state import compute_file_sha256
from lib.config import (
    DEFAULT_REVIEW_INCREMENTAL_MAX_DELTA_RATIO,
    DEFAULT_REVIEW_INCREMENTAL_REAUDIT,
    resolve_workflow_config,
)
from lib.gates.autopilot_gates import resolve_active_ticket_id
from lib.state_reports import load_critic_review_validation

REVIEW_ROUNDS_FILENAME = "40_review_rounds.json"
REVIEW_REF_PREFIX = "refs/makeflow/review/"
FILE_RATIO_MIN_FULL_FILES = 4

_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_VALID_VERDICTS = frozenset({"APPROVED", "REJECTED"})

GitRunner = Callable[..., subprocess.CompletedProcess]


def _utc_now_iso() -> str:
  """Returns the current UTC timestamp formatted as ISO-8601 ending in Z."""
  return (
      datetime.now(timezone.utc)
      .replace(microsecond=0)
      .isoformat()
      .replace("+00:00", "Z")
  )


def _default_git_runner(
    repo_root: str, *git_args: str, timeout: int = 10
) -> subprocess.CompletedProcess:
  """Executes a read-only or ref-plumbing Git command with ``shell=False``."""
  try:
    return subprocess.run(
        ["git", "-C", os.path.abspath(repo_root), *git_args],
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


def _clean_sha(value: Any) -> str:
  """Validates and normalizes a Git hex SHA string, returning empty on error."""
  if not isinstance(value, str):
    return ""
  cleaned = value.strip().lower()
  if not _HEX_SHA_RE.match(cleaned):
    return ""
  return cleaned


def _clean_non_neg_int(value: Any) -> Optional[int]:
  """Returns a non-boolean non-negative integer, or ``None`` if invalid."""
  if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
    return value
  return None


def _clean_str_tuple(raw: Any) -> Tuple[str, ...]:
  """Normalizes an iterable of non-empty strings into an immutable tuple."""
  if not isinstance(raw, (list, tuple)):
    return ()
  items: List[str] = []
  for entry in raw:
    if isinstance(entry, str) and entry.strip():
      items.append(entry.strip())
  return tuple(items)


def normalize_ticket_slug(ticket_id: str) -> str:
  """Converts a ticket identifier into a safe lowercase Git ref component.

  Args:
    ticket_id: Canonical or raw ticket identifier (for example ``GH-661`` or
      ``LOCAL-12``).

  Returns:
    Lowercase Git-ref-safe slug matching ``^[a-z0-9][a-z0-9._-]*$``, or
    ``"active"`` when ``ticket_id`` is empty or contains no safe characters.
  """
  if not isinstance(ticket_id, str):
    return "active"
  cleaned = re.sub(r"[^a-z0-9._-]+", "-", ticket_id.strip().lower())
  cleaned = re.sub(r"\.{2,}", "-", cleaned)
  cleaned = re.sub(r"-{2,}", "-", cleaned).strip(".-_")
  if not cleaned or not _SAFE_SLUG_RE.match(cleaned):
    return "active"
  return cleaned


def review_round_ref_name(ticket_slug: str, round_number: int) -> str:
  """Builds the canonical ephemeral local Git ref for a review round.

  Args:
    ticket_slug: Safe ticket slug component.
    round_number: Positive review round integer (``>= 1``).

  Returns:
    Canonical ref string ``refs/makeflow/review/<ticket-slug>/round-<N>``.

  Raises:
    ValueError: If ``round_number`` is not a positive integer.
  """
  if (
      not isinstance(round_number, int)
      or isinstance(round_number, bool)
      or round_number < 1
  ):
    raise ValueError(
        f"round_number must be a positive integer, got {round_number!r}."
    )
  slug = normalize_ticket_slug(ticket_slug)
  return f"{REVIEW_REF_PREFIX}{slug}/round-{round_number}"


@dataclass(frozen=True)
class DiffStats:
  """Immutable diff statistics parsed from ``git diff --numstat``.

  Attributes:
    file_count: Total number of changed files (including binary files).
    changed_lines: Sum of added and deleted text lines across changed files.
    binary_file_count: Count of binary files reported as ``-\t-`` by numstat.
  """

  file_count: int
  changed_lines: int
  binary_file_count: int = 0


@dataclass(frozen=True)
class ReviewRoundBaseline:
  """Immutable Round N baseline metadata persisted in ``40_review_rounds.json``.

  Attributes:
    round_number: Positive review round integer (``>= 1``).
    tree_sha: Locked Git tree SHA reviewed in Round N.
    head_sha: Git ``HEAD`` commit SHA at Round N promotion time.
    plan_sha256: Lowercase 64-hex SHA-256 of ``.workflow/state/20_plan.md``.
    diff_file_count: Files changed between ``head_sha`` and ``tree_sha``.
    diff_changed_lines: Lines changed between ``head_sha`` and ``tree_sha``.
    verdict: Binary Round N critic verdict (``"APPROVED"`` or ``"REJECTED"``).
    blocker_ids: Immutable tuple of Round N blocker IDs.
    nbo_ids: Immutable tuple of Round N non-blocking observation IDs.
    ticket_slug: Safe lowercase ticket slug for ephemeral ref scoping.
    ref_name: Pinned local Git ref name for ``tree_sha``.
    recorded_at: UTC ISO-8601 timestamp when baseline was persisted.
  """

  round_number: int
  tree_sha: str
  head_sha: str
  plan_sha256: str
  diff_file_count: int
  diff_changed_lines: int
  verdict: str
  blocker_ids: Tuple[str, ...] = ()
  nbo_ids: Tuple[str, ...] = ()
  ticket_slug: str = ""
  ref_name: str = ""
  recorded_at: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this round baseline into canonical camelCase JSON fields.

    Returns:
      JSON-serializable dictionary matching the ``40_review_rounds.json`` schema.
    """
    return {
        "roundNumber": self.round_number,
        "treeSha": self.tree_sha,
        "headSha": self.head_sha,
        "planSha256": self.plan_sha256,
        "diffFileCount": self.diff_file_count,
        "diffChangedLines": self.diff_changed_lines,
        "verdict": self.verdict,
        "blockerIds": list(self.blocker_ids),
        "nboIds": list(self.nbo_ids),
        "ticketSlug": self.ticket_slug,
        "refName": self.ref_name,
        "recordedAt": self.recorded_at,
    }

  @classmethod
  def from_dict(cls, data: Any) -> Optional["ReviewRoundBaseline"]:
    """Deserializes and validates a ``ReviewRoundBaseline`` from JSON.

    Args:
      data: Candidate mapping loaded from ``40_review_rounds.json["rounds"]``.

    Returns:
      Validated ``ReviewRoundBaseline``, or ``None`` if any required field is
      missing or malformed.
    """
    if not isinstance(data, Mapping):
      return None
    round_num = _clean_non_neg_int(data.get("roundNumber"))
    if round_num is None or round_num < 1:
      return None
    tree_sha = _clean_sha(data.get("treeSha"))
    head_sha = _clean_sha(data.get("headSha"))
    if not tree_sha or not head_sha:
      return None
    raw_plan = data.get("planSha256")
    plan_sha = (
        raw_plan.strip().lower()
        if isinstance(raw_plan, str) and raw_plan.strip()
        else ""
    )
    if plan_sha and not _SHA256_HEX_RE.match(plan_sha):
      return None
    diff_files = _clean_non_neg_int(data.get("diffFileCount"))
    diff_lines = _clean_non_neg_int(data.get("diffChangedLines"))
    if diff_files is None or diff_lines is None:
      return None
    verdict = str(data.get("verdict") or "").strip()
    if verdict not in _VALID_VERDICTS:
      return None
    raw_slug = data.get("ticketSlug")
    ticket_slug = (
        normalize_ticket_slug(raw_slug)
        if isinstance(raw_slug, str) and raw_slug.strip()
        else ""
    )
    raw_ref = data.get("refName")
    ref_name = (
        raw_ref.strip()
        if isinstance(raw_ref, str)
        and raw_ref.strip().startswith(REVIEW_REF_PREFIX)
        else ""
    )
    raw_recorded = data.get("recordedAt")
    recorded_at = raw_recorded.strip() if isinstance(raw_recorded, str) else ""
    return cls(
        round_number=round_num,
        tree_sha=tree_sha,
        head_sha=head_sha,
        plan_sha256=plan_sha,
        diff_file_count=diff_files,
        diff_changed_lines=diff_lines,
        verdict=verdict,
        blocker_ids=_clean_str_tuple(data.get("blockerIds")),
        nbo_ids=_clean_str_tuple(data.get("nboIds")),
        ticket_slug=ticket_slug,
        ref_name=ref_name,
        recorded_at=recorded_at,
    )


@dataclass(frozen=True)
class IncrementalReviewDecision:
  """Deterministic Target 40 incremental versus full audit decision (GH-661).

  Attributes:
    mode: Selected audit scope (``"incremental"`` or ``"full"``).
    fallback_reason: Machine-readable fallback code when ``mode == "full"``, or
      empty string when ``mode == "incremental"``.
    fallback_detail: Human-readable explanation for fallback to full audit.
    current_round: Active Target 40 review round integer.
    previous_round: Prior validated baseline round number, if available.
    previous_tree_sha: Prior round Git tree SHA, if available.
    current_tree_sha: Current locked Git tree SHA, if available.
    full_file_count: File count for ``HEAD..current_tree_sha``.
    full_changed_lines: Changed line count for ``HEAD..current_tree_sha``.
    delta_file_count: File count for ``previous_tree_sha..current_tree_sha``.
    delta_changed_lines: Changed lines for ``previous_tree_sha..current_tree_sha``.
    line_delta_ratio: Ratio ``delta_changed_lines / full_changed_lines`` when
      defined, otherwise ``None``.
    file_delta_ratio: Ratio ``delta_file_count / full_file_count`` when
      defined, otherwise ``None``.
    max_delta_ratio: Active ``review.incrementalMaxDeltaRatio`` threshold.
    previous_report_path: Repo-relative path to Round N report JSON.
    diff_stat_command: Exact ``git diff --stat`` command for the delta.
    diff_command: Exact ``git diff`` command for the delta.
  """

  mode: str
  fallback_reason: str = ""
  fallback_detail: str = ""
  current_round: int = 1
  previous_round: Optional[int] = None
  previous_tree_sha: str = ""
  current_tree_sha: str = ""
  full_file_count: int = 0
  full_changed_lines: int = 0
  delta_file_count: int = 0
  delta_changed_lines: int = 0
  line_delta_ratio: Optional[float] = None
  file_delta_ratio: Optional[float] = None
  max_delta_ratio: float = 0.5
  previous_report_path: str = ""
  diff_stat_command: str = ""
  diff_command: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this decision into a JSON-compatible dictionary.

    Returns:
      Dictionary capturing audit mode, fallback info, stats, and diff commands.
    """
    return {
        "mode": self.mode,
        "fallbackReason": self.fallback_reason,
        "fallbackDetail": self.fallback_detail,
        "currentRound": self.current_round,
        "previousRound": self.previous_round,
        "previousTreeSha": self.previous_tree_sha,
        "currentTreeSha": self.current_tree_sha,
        "fullFileCount": self.full_file_count,
        "fullChangedLines": self.full_changed_lines,
        "deltaFileCount": self.delta_file_count,
        "deltaChangedLines": self.delta_changed_lines,
        "lineDeltaRatio": self.line_delta_ratio,
        "fileDeltaRatio": self.file_delta_ratio,
        "maxDeltaRatio": self.max_delta_ratio,
        "previousReportPath": self.previous_report_path,
        "diffStatCommand": self.diff_stat_command,
        "diffCommand": self.diff_command,
    }


@dataclass(frozen=True)
class ReviewRoundsRecord:
  """Immutable snapshot of ``.workflow/state/40_review_rounds.json``.

  Attributes:
    ticket_slug: Normalized ticket slug owning the recorded review rounds.
    rounds: Sorted tuple of validated ``ReviewRoundBaseline`` entries.
    active_scope: Optional serialized ``IncrementalReviewDecision`` for the
      active Target 40 round.
    corrupt: True when the on-disk file could not be parsed or failed schema
      validation, causing eligibility checks to fail closed.
  """

  ticket_slug: str = ""
  rounds: Tuple[ReviewRoundBaseline, ...] = ()
  active_scope: Optional[Tuple[Tuple[str, Any], ...]] = None
  corrupt: bool = False

  def active_scope_dict(self) -> Optional[Dict[str, Any]]:
    """Returns a fresh dictionary copy of ``active_scope``, if set.

    Returns:
      Fresh dictionary copy of active scope metadata, or ``None``.
    """
    if self.active_scope is None:
      return None
    return dict(self.active_scope)

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this record into a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``ticketSlug``, sorted ``rounds`` list, and
      optional ``activeScope``.
    """
    out: Dict[str, Any] = {
        "ticketSlug": self.ticket_slug,
        "rounds": [item.to_dict() for item in self.rounds],
    }
    scope = self.active_scope_dict()
    if scope is not None:
      out["activeScope"] = scope
    return out

  def format_active_scope_summary_line(self) -> str:
    """Formats a single-line readerboard summary of ``active_scope``.

    Returns:
      Concise readerboard text for ``99_next_action.md``, or empty string when
      no active Round 2+ scope is recorded.
    """
    if self.corrupt or self.active_scope is None:
      return ""
    scope = dict(self.active_scope)
    mode = str(scope.get("mode") or "").strip()
    if mode == "incremental":
      prev_r = scope.get("previousRound")
      curr_r = scope.get("currentRound")
      diff_cmd = str(scope.get("diffCommand") or "").strip()
      prev_rep = str(scope.get("previousReportPath") or "").strip()
      return (
          f"incremental (Round {prev_r} -> Round {curr_r};"
          f" prior report `{prev_rep}`; delta `{diff_cmd}`)"
      )
    curr_round = _clean_non_neg_int(scope.get("currentRound"))
    if mode == "full" and curr_round is not None and curr_round >= 2:
      reason = str(scope.get("fallbackReason") or "fallback").strip()
      return f"full (Round {curr_round} fallback: {reason})"
    return ""

  def latest_prior_round(
      self, current_round: int
  ) -> Optional[ReviewRoundBaseline]:
    """Returns the highest validated baseline strictly earlier than ``current_round``.

    Args:
      current_round: Active Target 40 review round integer.

    Returns:
      Most recent prior ``ReviewRoundBaseline``, or ``None`` if none exist.
    """
    prior = [r for r in self.rounds if r.round_number < current_round]
    if not prior:
      return None
    return max(prior, key=lambda r: r.round_number)


class ReviewRoundsStore:
  """Atomic JSON repository for ``.workflow/state/40_review_rounds.json``."""

  def __init__(self, state_dir: str) -> None:
    """Initializes the review rounds store rooted at ``state_dir``.

    Args:
      state_dir: Path to ``.workflow/state``.
    """
    self.state_dir = state_dir

  @property
  def path(self) -> str:
    """Returns the canonical filesystem path to ``40_review_rounds.json``.

    Returns:
      Absolute or state-relative path to ``40_review_rounds.json``.
    """
    return os.path.join(self.state_dir, REVIEW_ROUNDS_FILENAME)

  def load(self) -> Optional[ReviewRoundsRecord]:
    """Loads and validates ``40_review_rounds.json`` from disk.

    Returns:
      ``None`` if the file does not exist, a valid ``ReviewRoundsRecord`` on
      success, or a ``ReviewRoundsRecord(corrupt=True)`` on parse/schema error.
    """
    if not self.state_dir or not os.path.isfile(self.path):
      return None
    try:
      with open(self.path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
      return ReviewRoundsRecord(corrupt=True)
    if not isinstance(raw, dict):
      return ReviewRoundsRecord(corrupt=True)
    raw_rounds = raw.get("rounds")
    if not isinstance(raw_rounds, list):
      return ReviewRoundsRecord(corrupt=True)
    parsed: List[ReviewRoundBaseline] = []
    for entry in raw_rounds:
      item = ReviewRoundBaseline.from_dict(entry)
      if item is None:
        return ReviewRoundsRecord(corrupt=True)
      parsed.append(item)
    parsed.sort(key=lambda r: r.round_number)
    raw_slug = raw.get("ticketSlug")
    ticket_slug = (
        normalize_ticket_slug(raw_slug)
        if isinstance(raw_slug, str) and raw_slug.strip()
        else (parsed[-1].ticket_slug if parsed else "")
    )
    raw_scope = raw.get("activeScope")
    active_scope = (
        tuple(sorted(raw_scope.items()))
        if isinstance(raw_scope, dict)
        else None
    )
    return ReviewRoundsRecord(
        ticket_slug=ticket_slug,
        rounds=tuple(parsed),
        active_scope=active_scope,
        corrupt=False,
    )

  def save(self, record: ReviewRoundsRecord) -> None:
    """Atomically writes ``record`` to ``40_review_rounds.json``.

    Args:
      record: Validated ``ReviewRoundsRecord`` to persist.
    """
    os.makedirs(self.state_dir, exist_ok=True)
    rendered = json.dumps(record.to_dict(), indent=2, sort_keys=True) + "\n"
    atomic_write_text(
        self.path, rendered, prefix=".tmp_review_rounds_", suffix=".json"
    )

  def record_round(self, baseline: ReviewRoundBaseline) -> ReviewRoundsRecord:
    """Upserts ``baseline`` by ``round_number`` and persists atomically.

    Args:
      baseline: Validated Round N baseline record.

    Returns:
      Updated immutable ``ReviewRoundsRecord``.
    """
    existing = self.load()
    by_round: Dict[int, ReviewRoundBaseline] = {}
    if existing is not None and not existing.corrupt:
      for item in existing.rounds:
        by_round[item.round_number] = item
    by_round[baseline.round_number] = baseline
    ordered = tuple(by_round[k] for k in sorted(by_round))
    slug = baseline.ticket_slug or (
        existing.ticket_slug
        if existing is not None and not existing.corrupt
        else "active"
    )
    updated = ReviewRoundsRecord(
        ticket_slug=slug, rounds=ordered, active_scope=None, corrupt=False
    )
    self.save(updated)
    return updated

  def set_active_scope(
      self, decision: Optional[IncrementalReviewDecision]
  ) -> None:
    """Persists or clears the active Target 40 scope metadata when appropriate.

    Args:
      decision: Computed ``IncrementalReviewDecision`` to store, or ``None`` to
        clear any previously stored active scope.
    """
    existing = self.load()
    if existing is None:
      if decision is None or (
          decision.mode != "incremental" and decision.current_round < 2
      ):
        return
      record = ReviewRoundsRecord(
          ticket_slug=normalize_ticket_slug(
              resolve_active_ticket_id(self.state_dir)
          ),
          rounds=(),
          active_scope=tuple(sorted(decision.to_dict().items())),
          corrupt=False,
      )
      self.save(record)
      return
    if existing.corrupt:
      return
    scope_items = (
        tuple(sorted(decision.to_dict().items()))
        if decision is not None
        else None
    )
    updated = ReviewRoundsRecord(
        ticket_slug=existing.ticket_slug,
        rounds=existing.rounds,
        active_scope=scope_items,
        corrupt=False,
    )
    self.save(updated)

  def clear(self) -> None:
    """Unlinks ``40_review_rounds.json`` if present."""
    try:
      os.unlink(self.path)
    except FileNotFoundError:
      pass


def pin_review_round_ref(
    repo_root: str,
    ticket_slug: str,
    round_number: int,
    tree_sha: str,
    *,
    git_runner: Optional[GitRunner] = None,
) -> str:
  """Pins a Git tree object under ``refs/makeflow/review/<slug>/round-<N>``.

  Creates zero commits, zero branches, and zero index mutations. Verifies that
  ``tree_sha`` resolves to a real Git ``tree`` object before updating the ref.

  Args:
    repo_root: Git repository root directory.
    ticket_slug: Safe ticket slug component.
    round_number: Positive review round integer.
    tree_sha: Hexadecimal Git tree SHA to pin.
    git_runner: Optional injectable Git runner callable for testing.

  Returns:
    Canonical pinned ref name ``refs/makeflow/review/<slug>/round-<N>``.

  Raises:
    ValueError: If ``tree_sha`` or ``round_number`` is invalid.
    RuntimeError: If ``tree_sha`` is not a Git tree object or ``git update-ref``
      fails.
  """
  clean_tree = _clean_sha(tree_sha)
  if not clean_tree:
    raise ValueError(f"Invalid Git tree SHA: {tree_sha!r}")
  ref_name = review_round_ref_name(ticket_slug, round_number)
  runner = git_runner or _default_git_runner

  cat_proc = runner(repo_root, "cat-file", "-t", clean_tree)
  obj_type = (cat_proc.stdout or "").strip()
  if cat_proc.returncode != 0 or obj_type != "tree":
    err = (cat_proc.stderr or cat_proc.stdout or "not a tree object").strip()
    raise RuntimeError(
        f"Cannot pin {ref_name}: {clean_tree} is not a Git tree object ({err})."
    )

  upd_proc = runner(repo_root, "update-ref", ref_name, clean_tree)
  if upd_proc.returncode != 0:
    err = (upd_proc.stderr or upd_proc.stdout or "git update-ref failed").strip()
    raise RuntimeError(f"Failed to pin {ref_name}: {err}")
  return ref_name


def list_review_round_refs(
    repo_root: str,
    ticket_slug: str = "",
    *,
    git_runner: Optional[GitRunner] = None,
) -> Tuple[str, ...]:
  """Lists ephemeral review round refs under ``refs/makeflow/review/``.

  Args:
    repo_root: Git repository root directory.
    ticket_slug: Optional ticket slug to scope listing to
      ``refs/makeflow/review/<slug>/``. When empty, lists all refs under
      ``refs/makeflow/review/``.
    git_runner: Optional injectable Git runner callable for testing.

  Returns:
    Sorted tuple of matching canonical ref names.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return ()
  prefix = (
      f"{REVIEW_REF_PREFIX}{normalize_ticket_slug(ticket_slug)}/"
      if ticket_slug
      else REVIEW_REF_PREFIX
  )
  runner = git_runner or _default_git_runner
  proc = runner(repo_root, "for-each-ref", "--format=%(refname)", prefix)
  if proc.returncode != 0:
    return ()
  refs = sorted(
      line.strip()
      for line in (proc.stdout or "").splitlines()
      if line.strip().startswith(prefix)
  )
  return tuple(refs)


def cleanup_review_round_refs(
    repo_root: str,
    ticket_id: str = "",
    *,
    state_dir: str = "",
    git_runner: Optional[GitRunner] = None,
) -> Tuple[str, ...]:
  """Deletes ephemeral ``refs/makeflow/review/<ticket-slug>/*`` refs for a ticket.

  Inspects both ``ticket_id`` and any persisted ``40_review_rounds.json`` in
  ``state_dir`` so refs pinned under the ticket's slug are always removed while
  unrelated tickets' refs remain untouched.

  Args:
    repo_root: Git repository root directory.
    ticket_id: Optional ticket ID or slug whose review refs should be deleted.
    state_dir: Optional ``.workflow/state`` path to inspect recorded round refs.
    git_runner: Optional injectable Git runner callable for testing.

  Returns:
    Sorted tuple of ref names successfully deleted.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return ()
  runner = git_runner or _default_git_runner
  slugs: List[str] = []
  explicit_refs: List[str] = []

  if isinstance(ticket_id, str) and ticket_id.strip():
    slug = normalize_ticket_slug(ticket_id)
    if slug not in slugs:
      slugs.append(slug)

  if state_dir and os.path.isdir(state_dir):
    record = ReviewRoundsStore(state_dir).load()
    if record is not None and not record.corrupt:
      if record.ticket_slug and record.ticket_slug not in slugs:
        slugs.append(record.ticket_slug)
      for baseline in record.rounds:
        if baseline.ticket_slug and baseline.ticket_slug not in slugs:
          slugs.append(baseline.ticket_slug)
        if baseline.ref_name and baseline.ref_name.startswith(REVIEW_REF_PREFIX):
          explicit_refs.append(baseline.ref_name)

  targets: List[str] = []
  seen = set()
  for slug in slugs:
    for ref in list_review_round_refs(repo_root, slug, git_runner=runner):
      if ref not in seen:
        seen.add(ref)
        targets.append(ref)
  for ref in explicit_refs:
    if ref not in seen:
      seen.add(ref)
      targets.append(ref)

  deleted: List[str] = []
  for ref in sorted(targets):
    if not ref.startswith(REVIEW_REF_PREFIX):
      continue
    proc = runner(repo_root, "update-ref", "-d", ref)
    if proc.returncode == 0:
      deleted.append(ref)
  return tuple(deleted)


def compute_tree_diff_stats(
    repo_root: str,
    base_ref: str,
    target_ref: str,
    *,
    git_runner: Optional[GitRunner] = None,
) -> Optional[DiffStats]:
  """Computes file and changed-line counts between two Git SHAs via ``--numstat``.

  Args:
    repo_root: Git repository root directory.
    base_ref: Base commit or tree SHA.
    target_ref: Target tree or commit SHA.
    git_runner: Optional injectable Git runner callable for testing.

  Returns:
    Immutable ``DiffStats`` on success, or ``None`` if inputs are invalid or
    ``git diff --numstat`` fails.
  """
  clean_base = _clean_sha(base_ref)
  clean_target = _clean_sha(target_ref)
  if not clean_base or not clean_target:
    return None
  if not repo_root or not os.path.isdir(repo_root):
    return None
  runner = git_runner or _default_git_runner
  proc = runner(repo_root, "diff", "--numstat", clean_base, clean_target)
  if proc.returncode != 0:
    return None

  file_count = 0
  changed_lines = 0
  binary_count = 0
  for raw_line in (proc.stdout or "").splitlines():
    if not raw_line.strip():
      continue
    parts = raw_line.split("\t", 2)
    if len(parts) < 3:
      continue
    added_str, deleted_str = parts[0].strip(), parts[1].strip()
    file_count += 1
    if added_str == "-" or deleted_str == "-":
      binary_count += 1
      continue
    try:
      added = int(added_str)
      deleted = int(deleted_str)
    except ValueError:
      return None
    if added < 0 or deleted < 0:
      return None
    changed_lines += added + deleted

  return DiffStats(
      file_count=file_count,
      changed_lines=changed_lines,
      binary_file_count=binary_count,
  )


def _read_approved_tree_sha(state_dir: str) -> str:
  """Reads the active review tree SHA from ``active_target.json`` or ``approved_tree.txt``."""
  if not state_dir or not os.path.isdir(state_dir):
    return ""
  active = ActiveStateStore(state_dir).load()
  if active is not None and not active.is_complete() and active.review_tree_sha:
    sha = _clean_sha(active.review_tree_sha)
    if sha:
      return sha
  tree_path = os.path.join(state_dir, "approved_tree.txt")
  if os.path.isfile(tree_path):
    try:
      with open(tree_path, "r", encoding="utf-8", errors="replace") as fh:
        return _clean_sha(fh.read())
    except OSError:
      return ""
  return ""


def _resolve_head_sha(
    repo_root: str, *, git_runner: Optional[GitRunner] = None
) -> str:
  """Resolves current ``HEAD`` commit SHA, returning empty string on error."""
  if not repo_root or not os.path.isdir(repo_root):
    return ""
  runner = git_runner or _default_git_runner
  proc = runner(repo_root, "rev-parse", "--verify", "HEAD")
  if proc.returncode != 0:
    return ""
  return _clean_sha(proc.stdout)


def record_review_round_baseline(
    repo_root: str,
    state_dir: str,
    review_payload: Mapping[str, Any],
    *,
    git_runner: Optional[GitRunner] = None,
) -> Optional[ReviewRoundBaseline]:
  """Persists Round N baseline metadata and pins its ephemeral Git tree ref.

  Invoked after ``promote_review_round`` validates and promotes a canonical
  ``40_critic_review_round<N>.json`` report. Returns ``None`` cleanly when
  ``repo_root`` has no Git ``HEAD`` or no locked ``approved_tree.txt``.

  Args:
    repo_root: Git repository root directory.
    state_dir: Path to ``.workflow/state``.
    review_payload: Validated canonical Target 40 critic review dictionary.
    git_runner: Optional injectable Git runner callable for testing.

  Returns:
    Persisted ``ReviewRoundBaseline``, or ``None`` if Git baseline anchors are
    unavailable.
  """
  if not repo_root or not state_dir or not isinstance(review_payload, Mapping):
    return None
  round_num = _clean_non_neg_int(review_payload.get("round"))
  verdict = str(review_payload.get("verdict") or "").strip()
  if round_num is None or round_num < 1 or verdict not in _VALID_VERDICTS:
    return None

  tree_sha = _read_approved_tree_sha(state_dir)
  head_sha = _resolve_head_sha(repo_root, git_runner=git_runner)
  if not tree_sha or not head_sha:
    return None

  stats = compute_tree_diff_stats(
      repo_root, head_sha, tree_sha, git_runner=git_runner
  )
  if stats is None:
    return None

  ticket_id = resolve_active_ticket_id(state_dir)
  ticket_slug = normalize_ticket_slug(ticket_id)
  try:
    ref_name = pin_review_round_ref(
        repo_root,
        ticket_slug,
        round_num,
        tree_sha,
        git_runner=git_runner,
    )
  except (ValueError, RuntimeError):
    return None

  plan_sha256 = compute_file_sha256(os.path.join(state_dir, "20_plan.md"))
  raw_blockers = review_payload.get("blockers")
  blocker_ids = tuple(
      str(item.get("id")).strip()
      for item in (raw_blockers if isinstance(raw_blockers, Sequence) else ())
      if isinstance(item, Mapping) and str(item.get("id") or "").strip()
  )
  raw_nbos = review_payload.get("non_blocking_observations")
  nbo_ids = tuple(
      str(item.get("id")).strip()
      for item in (raw_nbos if isinstance(raw_nbos, Sequence) else ())
      if isinstance(item, Mapping) and str(item.get("id") or "").strip()
  )

  baseline = ReviewRoundBaseline(
      round_number=round_num,
      tree_sha=tree_sha,
      head_sha=head_sha,
      plan_sha256=plan_sha256,
      diff_file_count=stats.file_count,
      diff_changed_lines=stats.changed_lines,
      verdict=verdict,
      blocker_ids=blocker_ids,
      nbo_ids=nbo_ids,
      ticket_slug=ticket_slug,
      ref_name=ref_name,
      recorded_at=_utc_now_iso(),
  )
  ReviewRoundsStore(state_dir).record_round(baseline)
  return baseline


def _extract_incremental_config(
    repo_root: str, review_config: Optional[Mapping[str, Any]]
) -> Tuple[bool, float]:
  """Resolves ``(incremental_enabled, max_delta_ratio)`` with finite bounds."""
  if review_config is None:
    ws = repo_root if repo_root and os.path.isdir(repo_root) else None
    cfg = resolve_workflow_config(workspace_dir=ws)
    rev = cfg.get("review") if isinstance(cfg, Mapping) else {}
  else:
    rev = review_config
  raw_inc = rev.get("incrementalReaudit") if isinstance(rev, Mapping) else None
  enabled = (
      raw_inc
      if isinstance(raw_inc, bool)
      else DEFAULT_REVIEW_INCREMENTAL_REAUDIT
  )
  raw_ratio = (
      rev.get("incrementalMaxDeltaRatio")
      if isinstance(rev, Mapping)
      else DEFAULT_REVIEW_INCREMENTAL_MAX_DELTA_RATIO
  )
  if (
      not isinstance(raw_ratio, bool)
      and isinstance(raw_ratio, (int, float))
      and math.isfinite(float(raw_ratio))
      and 0.0 < float(raw_ratio) <= 1.0
  ):
    max_ratio = float(raw_ratio)
  else:
    max_ratio = DEFAULT_REVIEW_INCREMENTAL_MAX_DELTA_RATIO
  return enabled, max_ratio


def _git_tree_exists(
    repo_root: str, tree_sha: str, *, git_runner: GitRunner
) -> bool:
  """Checks ``git cat-file -e`` and verifies the object is a Git ``tree``."""
  clean_tree = _clean_sha(tree_sha)
  if not clean_tree or not repo_root or not os.path.isdir(repo_root):
    return False
  exists_proc = git_runner(repo_root, "cat-file", "-e", clean_tree)
  if exists_proc.returncode != 0:
    return False
  type_proc = git_runner(repo_root, "cat-file", "-t", clean_tree)
  return (
      type_proc.returncode == 0
      and (type_proc.stdout or "").strip() == "tree"
  )


def evaluate_incremental_review_scope(
    state_dir: str,
    repo_root: str,
    current_round: int,
    current_tree_sha: str,
    *,
    review_config: Optional[Mapping[str, Any]] = None,
    git_runner: Optional[GitRunner] = None,
) -> IncrementalReviewDecision:
  """Evaluates deterministic incremental tree-SHA audit eligibility fail-closed.

  Automatically falls back to a full ``HEAD..working-tree`` audit whenever any
  of six safety preconditions fail:

  1. ``review.incrementalReaudit`` is ``false``.
  2. ``current_round < 2`` or no valid prior round baseline exists.
  3. ``HEAD`` changed since Round N.
  4. ``.workflow/state/20_plan.md`` changed since Round N.
  5. ``git cat-file -e <prev_tree_sha>`` fails (or is not a tree) or the prior
     Round N report ``40_critic_review_round<N>.json`` is missing or invalid.
  6. The remediation delta exceeds ``review.incrementalMaxDeltaRatio`` of the
     full feature diff (on changed lines, and on file ratio when the full diff
     touches 4 or more files).

  Args:
    state_dir: Path to ``.workflow/state``.
    repo_root: Git repository root directory.
    current_round: Active Target 40 review round integer (``minReviewRound``).
    current_tree_sha: Current locked working tree SHA from ``approved_tree.txt``.
    review_config: Optional explicit ``review`` config mapping override.
    git_runner: Optional injectable Git runner callable for testing.

  Returns:
    Immutable ``IncrementalReviewDecision`` specifying ``"incremental"`` or
    ``"full"`` along with fallback reason, diff stats, and diff commands.
  """
  enabled, max_ratio = _extract_incremental_config(repo_root, review_config)
  clean_current_tree = _clean_sha(current_tree_sha)
  runner = git_runner or _default_git_runner

  def _fallback(
      reason: str,
      detail: str,
      *,
      prev_round: Optional[int] = None,
      prev_tree: str = "",
      full_stats: Optional[DiffStats] = None,
      delta_stats: Optional[DiffStats] = None,
      line_ratio: Optional[float] = None,
      file_ratio: Optional[float] = None,
  ) -> IncrementalReviewDecision:
    return IncrementalReviewDecision(
        mode="full",
        fallback_reason=reason,
        fallback_detail=detail,
        current_round=current_round,
        previous_round=prev_round,
        previous_tree_sha=prev_tree,
        current_tree_sha=clean_current_tree,
        full_file_count=full_stats.file_count if full_stats else 0,
        full_changed_lines=full_stats.changed_lines if full_stats else 0,
        delta_file_count=delta_stats.file_count if delta_stats else 0,
        delta_changed_lines=delta_stats.changed_lines if delta_stats else 0,
        line_delta_ratio=line_ratio,
        file_delta_ratio=file_ratio,
        max_delta_ratio=max_ratio,
    )

  # Precondition 1: Config opt-out.
  if not enabled:
    return _fallback(
        "config_disabled",
        "review.incrementalReaudit is false.",
    )

  # Precondition 2: Round >= 2 and valid prior baseline exists.
  if (
      not isinstance(current_round, int)
      or isinstance(current_round, bool)
      or current_round < 2
  ):
    return _fallback(
        "first_round_or_no_baseline",
        f"minReviewRound is {current_round} (< 2).",
    )
  record = ReviewRoundsStore(state_dir).load() if state_dir else None
  if record is None or record.corrupt:
    return _fallback(
        "first_round_or_no_baseline",
        "No valid prior review round baseline exists in 40_review_rounds.json.",
    )
  prev = record.latest_prior_round(current_round)
  if prev is None:
    return _fallback(
        "first_round_or_no_baseline",
        f"No recorded baseline earlier than round {current_round}.",
    )

  # Precondition 3: HEAD unchanged since Round N.
  current_head = _resolve_head_sha(repo_root, git_runner=runner)
  if not current_head or current_head != prev.head_sha:
    return _fallback(
        "head_changed",
        f"HEAD changed since round {prev.round_number} ({prev.head_sha[:12]} -> {current_head[:12] or 'missing'}).",
        prev_round=prev.round_number,
        prev_tree=prev.tree_sha,
    )

  # Precondition 4: 20_plan.md unchanged since Round N.
  current_plan_sha = compute_file_sha256(os.path.join(state_dir, "20_plan.md"))
  if (
      not current_plan_sha
      or not prev.plan_sha256
      or current_plan_sha != prev.plan_sha256
  ):
    return _fallback(
        "plan_changed",
        f".workflow/state/20_plan.md changed since round {prev.round_number}.",
        prev_round=prev.round_number,
        prev_tree=prev.tree_sha,
    )

  # Precondition 5: Prior tree object reachable and Round N report valid.
  if not clean_current_tree or not _git_tree_exists(
      repo_root, prev.tree_sha, git_runner=runner
  ):
    return _fallback(
        "missing_prior_tree_or_report",
        f"Prior round {prev.round_number} tree object {prev.tree_sha} is unreachable or current tree SHA is invalid.",
        prev_round=prev.round_number,
        prev_tree=prev.tree_sha,
    )
  prior_val = load_critic_review_validation(
      state_dir, round_number=prev.round_number
  )
  if prior_val is None or not prior_val.valid:
    return _fallback(
        "missing_prior_tree_or_report",
        f"Prior round report .workflow/state/40_critic_review_round{prev.round_number}.json is missing or invalid.",
        prev_round=prev.round_number,
        prev_tree=prev.tree_sha,
    )

  # Precondition 6: Delta ratio within review.incrementalMaxDeltaRatio.
  full_stats = compute_tree_diff_stats(
      repo_root, current_head, clean_current_tree, git_runner=runner
  )
  delta_stats = compute_tree_diff_stats(
      repo_root, prev.tree_sha, clean_current_tree, git_runner=runner
  )
  if full_stats is None or delta_stats is None:
    return _fallback(
        "diff_stat_error",
        "Could not compute git diff --numstat for full diff or remediation delta.",
        prev_round=prev.round_number,
        prev_tree=prev.tree_sha,
    )

  file_ratio: Optional[float] = (
      (delta_stats.file_count / full_stats.file_count)
      if full_stats.file_count > 0
      else None
  )
  line_ratio: Optional[float] = (
      (delta_stats.changed_lines / full_stats.changed_lines)
      if full_stats.changed_lines > 0
      else None
  )

  if full_stats.changed_lines == 0:
    if delta_stats.changed_lines > 0 or full_stats.file_count == 0:
      return _fallback(
          "delta_ratio_exceeded",
          "Full feature diff has 0 changed text lines; failing closed to full audit.",
          prev_round=prev.round_number,
          prev_tree=prev.tree_sha,
          full_stats=full_stats,
          delta_stats=delta_stats,
          line_ratio=line_ratio,
          file_ratio=file_ratio,
      )
    if file_ratio is not None and file_ratio > max_ratio:
      return _fallback(
          "delta_ratio_exceeded",
          f"Binary-only file delta ratio {file_ratio:.2f} exceeds review.incrementalMaxDeltaRatio ({max_ratio:.2f}).",
          prev_round=prev.round_number,
          prev_tree=prev.tree_sha,
          full_stats=full_stats,
          delta_stats=delta_stats,
          line_ratio=line_ratio,
          file_ratio=file_ratio,
      )
  elif line_ratio is not None and line_ratio > max_ratio:
    return _fallback(
        "delta_ratio_exceeded",
        f"Changed-line delta ratio {line_ratio:.2f} ({delta_stats.changed_lines}/{full_stats.changed_lines}) exceeds review.incrementalMaxDeltaRatio ({max_ratio:.2f}).",
        prev_round=prev.round_number,
        prev_tree=prev.tree_sha,
        full_stats=full_stats,
        delta_stats=delta_stats,
        line_ratio=line_ratio,
        file_ratio=file_ratio,
    )

  if (
      full_stats.file_count >= FILE_RATIO_MIN_FULL_FILES
      and file_ratio is not None
      and file_ratio > max_ratio
  ):
    return _fallback(
        "delta_ratio_exceeded",
        f"File delta ratio {file_ratio:.2f} ({delta_stats.file_count}/{full_stats.file_count}) exceeds review.incrementalMaxDeltaRatio ({max_ratio:.2f}).",
        prev_round=prev.round_number,
        prev_tree=prev.tree_sha,
        full_stats=full_stats,
        delta_stats=delta_stats,
        line_ratio=line_ratio,
        file_ratio=file_ratio,
    )

  prev_report_rel = (
      f".workflow/state/40_critic_review_round{prev.round_number}.json"
  )
  return IncrementalReviewDecision(
      mode="incremental",
      fallback_reason="",
      fallback_detail="",
      current_round=current_round,
      previous_round=prev.round_number,
      previous_tree_sha=prev.tree_sha,
      current_tree_sha=clean_current_tree,
      full_file_count=full_stats.file_count,
      full_changed_lines=full_stats.changed_lines,
      delta_file_count=delta_stats.file_count,
      delta_changed_lines=delta_stats.changed_lines,
      line_delta_ratio=line_ratio,
      file_delta_ratio=file_ratio,
      max_delta_ratio=max_ratio,
      previous_report_path=prev_report_rel,
      diff_stat_command=f"git diff --stat {prev.tree_sha} {clean_current_tree}",
      diff_command=f"git diff {prev.tree_sha} {clean_current_tree}",
  )


def format_incremental_scope_notice(
    decision: IncrementalReviewDecision,
) -> str:
  """Formats Target 40 gate output for incremental or Round 2+ fallback scopes.

  Args:
    decision: Computed ``IncrementalReviewDecision`` for Target 40 entry.

  Returns:
    Formatted multiline ``INCREMENTAL_REVIEW_SCOPE`` block when eligible, a
    single-line fallback notice on Round 2+ full fallbacks, or empty string on
    Round 1 full audits.
  """
  if decision.mode == "incremental":
    line_ratio_str = (
        f"{decision.line_delta_ratio:.2f}"
        if decision.line_delta_ratio is not None
        else "n/a"
    )
    file_ratio_str = (
        f"{decision.file_delta_ratio:.2f}"
        if decision.file_delta_ratio is not None
        else "n/a"
    )
    return "\n".join([
        "INCREMENTAL_REVIEW_SCOPE:",
        "  auditScope: incremental",
        f"  previousRound: {decision.previous_round}",
        f"  currentRound: {decision.current_round}",
        f"  previousTreeSha: {decision.previous_tree_sha}",
        f"  currentTreeSha: {decision.current_tree_sha}",
        f"  previousReport: {decision.previous_report_path}",
        (
            f"  deltaStats: {decision.delta_file_count} file(s),"
            f" {decision.delta_changed_lines} changed line(s) vs full diff"
            f" {decision.full_file_count} file(s),"
            f" {decision.full_changed_lines} changed line(s)"
            f" (lineRatio={line_ratio_str}, fileRatio={file_ratio_str},"
            f" maxDeltaRatio={decision.max_delta_ratio:.2f})"
        ),
        f"  diffStatCommand: {decision.diff_stat_command}",
        f"  diffCommand: {decision.diff_command}",
    ])
  if decision.current_round >= 2:
    return (
        f"REVIEW_SCOPE: full (fallback: {decision.fallback_reason}"
        f" - {decision.fallback_detail})"
    )
  return ""

"""Shared Makefile workflow DAG state machine and readerboard renderer (GH-219).

Provides canonical target identifiers, transition tables, active target
persistence, deterministic 99_next_action.md rendering, and GNU Make subprocess
delegation shared by CLI gates, hooks, and the MCP server.
"""

from dataclasses import dataclass, replace
import json
import math
import os
import re
import signal
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from lib.active_state import (
    ACTIVE_TARGET_FILENAME,
    COMPACTION_CURSOR_FILENAME,
    ActiveStateStore,
    ActiveTargetState,
)
from lib.approval_state import (
    APPROVAL_STATE_FILENAME,
    ApprovalStateStore,
    compute_file_sha256,
)
from lib.commit_msg import validate_head_commit
from lib.config import (
    is_ticket_active,
    resolve_workflow_config,
    sanitize_make_subprocess_env,
)
from lib.forges.registry import get_forge_provider_class
from lib.gnu_make import format_missing_gnu_make_guidance, resolve_gnu_make
from lib.safe_copy import safe_copy_file
from lib.parking_state import (
    ParkingState,
    ParkingStateStore,
    format_parking_status_label,
)
from lib.gates.incremental_review import (
    IncrementalReviewDecision,
    ReviewRoundsStore,
    cleanup_review_round_refs,
    evaluate_incremental_review_scope,
    format_incremental_scope_notice,
)
from lib.gates.plan_validation import (
    build_plan_spec_failure,
    extract_planned_edit_paths,
    validate_plan_file,
)
from lib.reflex import GateFailure
from lib.reference_manuals import (
    ManualBreadcrumbs,
    extract_critic_mode,
    resolve_target_breadcrumbs,
)
from lib.review_chat_template import (
    render_review_gate_template,
    render_t40_auto_remediate_chat_guidance,
)
from lib.state_reports import (
    ARCHAEOLOGY_JSON_FILENAME,
    BOT_TRIAGE_JSON_FILENAME,
    CRITIC_REVIEW_JSON_FILENAME,
    CRITIC_REVIEW_MD_FILENAME,
    TDD_REPORT_JSON_FILENAME,
    build_report_spec_failure,
    load_archaeology_hosting_mode,
    load_critic_review,
    load_json_report,
    validate_bot_triage_ready_for_landing,
    validate_stage_report_file,
)
from lib.ticket_state import (
    TICKET_JSON_FILENAME,
    TicketStateStore,
    canonicalize_ticket_id,
)
from lib.sync_state import (
    PENDING_REVIEW_ACTIONS_FILENAME,
    SyncStateStore,
    find_wip_sync_commits,
    format_wip_squash_guidance,
)
from lib.guards.turn_boundary import (
    ACTIVE_SUBAGENT_FILENAME,
    GATE_EVIDENCE_KEYS,
    PAUSE_GATE_TARGETS,
    TARGETS_CONFIG,
    VALID_TRANSITIONS,
    clear_gate_entry,
    read_gate_entry,
    record_gate_entry,
    record_t90_entry,
    verify_mcp_gate_exit,
)
from lib.gates.artifact_relock import (
    ARTIFACT_SYNC_STATE_FILENAME,
    ArtifactSyncStateStore,
    record_artifact_sync_snapshot,
)
from lib.gates.autopilot_gates import (
    check_bot_triage_autopilot_halt,
    disarm_autopilot_if_armed,
    resolve_active_ticket_id,
)
from lib.gates.auto_remediate import (
    AUTO_REMEDIATE_STATE_FILENAME,
    AutoRemediateStateStore,
    evaluate_t40_auto_remediate_entry,
    record_t40_auto_remediate_transition,
)
from lib.gates.main_sync import (
    _run_repo_git,
    classify_artifact_only_conflicts,
    classify_autopilot_rebase_conflicts,
    fetch_and_inspect_main_sync,
    format_artifact_conflict_reflex,
    format_upstream_conflict_reflex,
    inspect_main_sync,
    load_configured_deterministic_artifacts,
)
from lib.gates.pr_comments import evaluate_pre_merge_pr_comments
from lib.gates.trial_merge import ensure_trial_merge_verified
from lib.workspace_mutex import WorkspaceMutex

NEXT_ACTION_FILENAME = "99_next_action.md"

ALL_TARGETS = set(TARGETS_CONFIG.keys())

TARGET_ID_TO_NAME: Dict[str, str] = {
    "T00": "read-init-d",
    "T10": "ticket-assigned",
    "T15": "archaeology-verified",
    "T20": "approved-plan",
    "T30": "implementation-diff",
    "T40": "adversarial-review",
    "T42": "triaged-blockers",
    "T45": "approved-review",
    "T50": "commit",
    "T60": "push",
    "T70": "bot-quiescence",
    "T75": "ready-to-land",
    "T80": "land",
    "T90": "codified-scars-consolidated",
}

TARGET_NAME_TO_ID: Dict[str, str] = {
    name: tid for tid, name in TARGET_ID_TO_NAME.items()
}
TARGET_NAME_TO_ID["finish"] = "T90"

REQUIRED_STATE_CARDS = {
    ("T10", "T15"): "10_ticket.md",
    ("T15", "T20"): ARCHAEOLOGY_JSON_FILENAME,
    ("T20", "T30"): "20_plan.md",
    ("T40", "T45"): CRITIC_REVIEW_JSON_FILENAME,
    ("T40", "T42"): CRITIC_REVIEW_JSON_FILENAME,
    ("T70", "T75"): BOT_TRIAGE_JSON_FILENAME,
}

ALT_STATE_CARDS = {
    ("T10", "T15"): (TICKET_JSON_FILENAME,),
}

_STAGE_REPORT_TRANSITIONS: Dict[Tuple[str, str], str] = {
    ("T15", "T20"): "archaeology",
    ("T30", "T40"): "tdd_report",
    ("T40", "T42"): "critic_review",
    ("T40", "T45"): "critic_review",
    ("T70", "T75"): "bot_triage",
}

_STAGE_REPORT_FILENAMES = frozenset({
    ARCHAEOLOGY_JSON_FILENAME,
    TDD_REPORT_JSON_FILENAME,
    CRITIC_REVIEW_JSON_FILENAME,
    BOT_TRIAGE_JSON_FILENAME,
})

_MILESTONE_ORDER: Tuple[Tuple[str, str, str], ...] = (
    ("T00", "read-init-d", ""),
    ("T10", "ticket-assigned", ""),
    ("T15", "archaeology-verified", ""),
    ("T20", "approved-plan", "Human Pause Gate"),
    ("T30", "implementation-diff", "Red-Green TDD"),
    ("T40", "adversarial-review", "Six Pillars"),
    ("T42", "triaged-blockers", "Human Pause Gate"),
    ("T45", "approved-review", "Human Pause Gate"),
    ("T50", "commit", "Human Pause Gate"),
    ("T60", "push", "Human Pause Gate"),
    ("T70", "bot-quiescence", "CI and Bot Poll"),
    ("T75", "ready-to-land", "Human Pause Gate"),
    ("T80", "land", "Merge and Cleanup"),
    ("T90", "finish", "History Ledger"),
)

_NEXT_ACTION_SUMMARIES: Dict[str, str] = {
    "T00": "Inspect existing state cards or start Target 10 intake",
    "T10": "Run Target 15 repository archaeology via archaeology-worker",
    "T15": "Draft Target 20 implementation plan and pause for human approval",
    "T20": "Await explicit human plan approval before Target 30 TDD",
    "T30": "Execute Red-Green-Refactor TDD via tdd-worker",
    "T40": "Run Six Pillars adversarial review via adversarial-critic",
    "T42": "Await human blocker triage decision before returning to TDD",
    "T45": "Await explicit human review approval before Target 50 commit",
    "T50": "Await explicit human commit approval before git commit",
    "T60": "Await explicit human push approval before git push",
    "T70": "Poll CI checks and bot comments until quiescence window passes",
    "T75": "Await explicit human landing approval before merging",
    "T80": "Merge approved branch, sync main, and enter Target 90",
    "T90": "Update history ledger and ./CHANGELOG.md before running make finish",
}

_ACTIVE_TARGET_LINE_RE = re.compile(
    r"(?im)^-\s*Active Target:\s*(?:Target\s*(\d{2})|(T\d{2}))\b"
)
_LAST_COMPLETED_LINE_RE = re.compile(
    r"(?im)^-\s*Last Completed Step:\s*Target\s*(\d{2})\b"
)
_NA_BRANCH_RE = re.compile(r"(?m)^-\s*Branch:\s*`?([^`\n]+)`?\s*$")
_LEFTOVER_CARD_RE = re.compile(
    r"^(?:[1-8][0-9]_.*|approved_tree\.txt|approvals\.json)$"
)
_HOSTING_MODE_FORGE_RE = re.compile(
    r"(?im)^(?:[-*]\s+)?(?:\*\*)?HOSTING_MODE(?:\*\*)?:\s*`?(?!PURE_GIT\b)([A-Z][A-Z0-9_]*)`?\b"
)
_HOSTING_MODE_GITHUB_RE = _HOSTING_MODE_FORGE_RE
_ROUND_REVIEW_FILE_RE = re.compile(
    r"^40_critic_review_round([1-9][0-9]*)\.(?:json|md)$"
)
_TARGET_ORDER_INDEX: Dict[str, int] = {
    tid: idx for idx, (tid, _, _) in enumerate(_MILESTONE_ORDER)
}


def list_git_remotes(repo_root: str) -> List[str]:
  """Lists configured Git remote names for repo_root.

  Args:
    repo_root: Git repository root directory.

  Returns:
    List of configured remote names, or empty list when none exist.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return []
  proc = _run_repo_git(repo_root, "remote", timeout=5)
  if proc.returncode != 0:
    return []
  return [
      line.strip() for line in (proc.stdout or "").splitlines() if line.strip()
  ]


def has_git_remote(repo_root: str) -> bool:
  """Returns True when repo_root has one or more configured Git remotes.

  Args:
    repo_root: Git repository root directory.

  Returns:
    True if at least one remote is configured, otherwise False.
  """
  return bool(list_git_remotes(repo_root))


def _resolve_effective_workspace(
    workspace_dir: str,
    state_dir: str = "",
    *,
    require_git: bool = True,
) -> str:
  """Resolves the effective workspace root from explicit path or state_dir.

  Args:
    workspace_dir: Explicit repository root directory, or empty string.
    state_dir: Optional .workflow/state directory path.
    require_git: When True, requires .git existence on state_dir ancestor.

  Returns:
    Resolved workspace directory path, or empty string when unavailable.
  """
  if workspace_dir:
    return workspace_dir
  if not state_dir:
    return ""
  cand_ws = os.path.dirname(os.path.dirname(os.path.abspath(state_dir)))
  if not require_git or os.path.exists(os.path.join(cand_ws, ".git")):
    return cand_ws
  return ""


def _hosted_forge_receipt_source(
    state_dir: str,
) -> Optional[Tuple[str, str]]:
  """Returns ``(filename, hosting_mode)`` when an archaeology receipt declares a hosted forge.

  Reads canonical ``15_archaeology_receipt.json`` first via
  ``load_archaeology_hosting_mode`` (SCAR-ARCH-0010), falling back to legacy
  ``15_archaeology_receipt.md`` only when canonical JSON does not supply a
  valid hosting mode. Accepts ``GITHUB`` and any non-``PURE_GIT`` hosted forge
  mode token while keeping ``PURE_GIT`` receipts returning ``None``.

  Args:
    state_dir: Path to ``.workflow/state`` directory.

  Returns:
    Tuple ``(filename, uppercase_mode)`` when a hosted forge mode is declared,
    otherwise ``None``.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return None
  json_mode = load_archaeology_hosting_mode(state_dir)
  if json_mode is not None:
    clean = json_mode.strip().upper()
    return (ARCHAEOLOGY_JSON_FILENAME, clean) if clean and clean != "PURE_GIT" else None
  receipt_path = os.path.join(state_dir, "15_archaeology_receipt.md")
  if not os.path.isfile(receipt_path):
    return None
  try:
    with open(receipt_path, "r", encoding="utf-8", errors="replace") as f:
      content = f.read()
  except OSError:
    return None
  match = _HOSTING_MODE_FORGE_RE.search(content)
  if match:
    return "15_archaeology_receipt.md", match.group(1).strip().upper()
  return None


def _github_mode_receipt_source(state_dir: str) -> Optional[str]:
  """Backward-compatible wrapper returning the hosted-forge receipt filename, or None.

  Args:
    state_dir: Path to .workflow/state directory.

  Returns:
    ``"15_archaeology_receipt.json"`` or ``"15_archaeology_receipt.md"`` when
    the resolved receipt declares a hosted forge mode, otherwise ``None``.
  """
  resolved = _hosted_forge_receipt_source(state_dir)
  return resolved[0] if resolved is not None else None


@dataclass(frozen=True)
class TransitionOutcome:
  """Structured outcome returned by workflow DAG target transitions (GH-349).

  Attributes:
    ok: True when the target transition passed and persisted state.
    message: Canonical ``SUCCESS:`` or ``BLOCKED:`` transition status message.
    failure: Populated ``GateFailure`` when ``ok`` is False; ``None`` on pass.
  """

  ok: bool
  message: str
  failure: Optional[GateFailure] = None


def _invalid_transition_outcome(
    message: str,
    *,
    scar_id: str = "ARCH-0006",
    code: str = "INVALID_TARGET_TRANSITION",
    rejected: str = (
        "Executing an out-of-order or unapproved transition in"
        " .workflow/state/Makefile."
    ),
    reflex: str = (
        "Inspect .workflow/state/99_next_action.md and run a valid target"
        " transition with required approvals."
    ),
    target: str = "",
) -> TransitionOutcome:
  """Constructs a blocked ``TransitionOutcome`` with a structured ``GateFailure``."""
  return TransitionOutcome(
      ok=False,
      message=message,
      failure=GateFailure(
          scar_id=scar_id,
          code=code,
          trigger=message,
          rejected=rejected,
          reflex=reflex,
          target=target,
      ),
  )


def _post_commit_gate_failure(post_res: Any, message: str) -> GateFailure:
  """Constructs a structured ``GateFailure`` from a failed HEAD validation."""
  code = str(post_res.violation_code or "INVALID_COMMIT_MESSAGE_CONTRACT")
  if code == "UNAPPROVED_TREE_DRIFT":
    return GateFailure(
        scar_id=post_res.scar_id or "GIT-0025",
        code=code,
        trigger=message,
        rejected=(
            "Advancing past Target 50 when committed HEAD^{tree} does not"
            " match approved_tree.txt."
        ),
        reflex=(
            "Verify committed files against approved_tree.txt or return to"
            " Target 40 for a fresh review."
        ),
        target="T50",
    )
  if code == "UNSQUASHED_WIP_SYNC_COMMIT":
    return GateFailure(
        scar_id=post_res.scar_id or "GIT-0020",
        code=code,
        trigger=message,
        rejected=(
            "Advancing past Target 50 while temporary wip(sync): checkpoint"
            " commits remain unamended in branch history."
        ),
        reflex=(
            "Amend or soft-reset squash temporary wip(sync): checkpoint"
            " commits into one reviewed commit with '-F"
            " .workflow/state/50_commit_msg.txt', verify approved_tree.txt,"
            " and re-run check-post-commit."
        ),
        target="T50",
    )
  if code == "COMMIT_MESSAGE_DRIFT":
    return GateFailure(
        scar_id=post_res.scar_id or "GIT-0020",
        code=code,
        trigger=message,
        rejected=(
            "Advancing past Target 50 when HEAD commit message differs from"
            " .workflow/state/50_commit_msg.txt."
        ),
        reflex=(
            "Amend HEAD with 'git commit --amend -F"
            " .workflow/state/50_commit_msg.txt' and retry."
        ),
        target="T50",
    )
  return GateFailure(
      scar_id=post_res.scar_id or "GIT-0020",
      code=code,
      trigger=message,
      rejected=(
          "Advancing past Target 50 when HEAD commit message violates"
          " Conventional Commits 1.0.0 or trailer rules."
      ),
      reflex=(
          "Fix .workflow/state/50_commit_msg.txt per 05_pre_commit_hygiene.md,"
          " amend HEAD with -F, and retry."
      ),
      target="T50",
  )


@dataclass(frozen=True)
class RenderCardSpec:
  """Configuration for deterministic 99_next_action.md rendering.

  Attributes:
    state_dir: Path to .workflow/state directory.
    active_target: Canonical target ID (T00..T90).
    previous_target: Prior target ID before transition.
    workspace_dir: Optional Git repository root directory.
    complete: True when rendering final Target 90 completion state.
    skipped_targets: Tuple of skipped target IDs (such as T60 in Pure Git Mode).
    canceled: True when rendering terminal CANCELED state from ``make cancel``.
    cancel_reason: Optional human-readable cancellation reason.
  """

  state_dir: str
  active_target: str
  previous_target: str = ""
  workspace_dir: str = ""
  complete: bool = False
  skipped_targets: Tuple[str, ...] = ()
  canceled: bool = False
  cancel_reason: str = ""


def _sanitize_active_text(value: str) -> str:
  """Sanitizes text so uppercase COMPLETE never appears before finish.

  Args:
    value: Raw single-line metadata text.

  Returns:
    Cleaned single-line text without uppercase COMPLETE.
  """
  cleaned = re.sub(r"[\r\n\t]+", " ", value or "").strip()
  return cleaned.replace("COMPLETE", "Complete")


def read_active_target(state_dir: str) -> Optional[Dict[str, Any]]:
  """Reads .workflow/state/active_target.json if present and valid.

  Args:
    state_dir: Path to the workflow state directory.

  Returns:
    Parsed active target dictionary, or None when absent or unreadable.
  """
  if not state_dir or not isinstance(state_dir, str):
    return None
  return ActiveStateStore(state_dir).load_raw()


def write_active_target(state_dir: str, payload: Dict[str, Any]) -> None:
  """Writes .workflow/state/active_target.json atomically via ActiveStateStore.

  Args:
    state_dir: Path to the workflow state directory.
    payload: Serializable dictionary containing active target metadata.
  """
  if not state_dir or not isinstance(state_dir, str):
    return
  ActiveStateStore(state_dir).save(payload)


_PREREQ_CARDS_FOR_TARGET: Dict[str, Tuple[str, ...]] = {
    "T10": ("10_ticket.md", TICKET_JSON_FILENAME),
    "T15": ("15_archaeology_receipt.md", ARCHAEOLOGY_JSON_FILENAME),
    "T20": ("20_plan.md",),
    "T40": ("40_critic_review.md", CRITIC_REVIEW_JSON_FILENAME),
    "T50": ("50_commit_msg.txt",),
    "T70": ("70_bot_triage.md", BOT_TRIAGE_JSON_FILENAME),
}


def _infer_t30_source_from_cards(
    filtered: set, has_review_approval: bool = False
) -> str:
  """Infers the source target preceding T30 from remaining state cards and approvals."""
  for card_name, target_id in (
      (BOT_TRIAGE_JSON_FILENAME, "T70"),
      ("70_bot_triage.md", "T70"),
      ("50_commit_msg.txt", "T50"),
  ):
    if card_name in filtered:
      return target_id
  if has_review_approval:
    return "T45"
  if CRITIC_REVIEW_JSON_FILENAME in filtered or "40_critic_review.md" in filtered:
    return "T42"
  if "20_plan.md" in filtered:
    return "T20"
  if (
      ARCHAEOLOGY_JSON_FILENAME in filtered
      or "15_archaeology_receipt.md" in filtered
  ):
    return "T15"
  return (
      "T10"
      if ("10_ticket.md" in filtered or TICKET_JSON_FILENAME in filtered)
      else "T00"
  )


def _infer_target_from_cards(state_dir: str, next_target: str = "") -> str:
  """Infers current target from state card filenames and canonical approvals.json.

  Args:
    state_dir: Existing .workflow/state directory path.
    next_target: Optional destination target ID to avoid prerequisite collision.

  Returns:
    Canonical target ID from T00 through T80.
  """
  try:
    names = set(os.listdir(state_dir))
  except OSError:
    return "T00"
  if next_target != "T80" and any(n.startswith("80_") for n in names):
    return "T80"

  approvals = ApprovalStateStore(state_dir).load()
  filtered = names - set(_PREREQ_CARDS_FOR_TARGET.get(next_target, ()))
  if next_target == "T30":
    return _infer_t30_source_from_cards(
        filtered, has_review_approval=approvals.has_review_approval()
    )
  if next_target == "T45" and (
      CRITIC_REVIEW_JSON_FILENAME in names
      or "40_critic_review.md" in names
      or approvals.has_review_approval()
  ):
    return "T40"
  if next_target == "T50":
    review_data = load_critic_review(state_dir)
    if (
        approvals.has_review_approval()
        or (review_data is not None and review_data.get("verdict") == "APPROVED")
    ):
      return "T45"

  for card_name, target_id in (
      (BOT_TRIAGE_JSON_FILENAME, "T70"),
      ("70_bot_triage.md", "T70"),
      ("50_commit_msg.txt", "T50"),
  ):
    if card_name in filtered:
      return target_id
  if approvals.has_review_approval():
    return "T45"
  if CRITIC_REVIEW_JSON_FILENAME in filtered or "40_critic_review.md" in filtered:
    return "T40"
  if approvals.has_plan_approval():
    return "T30"
  for card_name, target_id in (
      ("20_plan.md", "T20"),
      (ARCHAEOLOGY_JSON_FILENAME, "T15"),
      ("15_archaeology_receipt.md", "T15"),
      ("10_ticket.md", "T10"),
      (TICKET_JSON_FILENAME, "T10"),
  ):
    if card_name in filtered:
      return target_id
  return "T00"


def infer_current_target(state_dir: str, next_target: str = "") -> str:
  """Infers active workflow target from active_target.json, readerboard, or cards.

  Args:
    state_dir: Path to .workflow/state directory.
    next_target: Optional destination target ID when inferring a transition source.

  Returns:
    Canonical target identifier (T00..T90).
  """
  if not state_dir or not os.path.isdir(state_dir):
    return "T00"
  active_state = ActiveStateStore(state_dir).load()
  if active_state is not None:
    if active_state.is_terminal():
      return "T00"
    if active_state.target in ALL_TARGETS:
      return active_state.target

  na_path = os.path.join(state_dir, NEXT_ACTION_FILENAME)
  if os.path.isfile(na_path):
    if not is_ticket_active(state_dir):
      return "T00"
    try:
      with open(na_path, "r", encoding="utf-8") as f:
        na_text = f.read()
      match = _ACTIVE_TARGET_LINE_RE.search(na_text)
      if match:
        candidate = f"T{match.group(1)}" if match.group(1) else match.group(2)
        if candidate in ALL_TARGETS:
          return candidate
    except (OSError, UnicodeDecodeError):
      pass

  entry = read_gate_entry(state_dir)
  if entry:
    gate_id = str(entry.get("gate") or "").strip()
    from_id = str(entry.get("fromTarget") or "").strip()
    if next_target and gate_id == next_target and from_id in ALL_TARGETS:
      return from_id
    if gate_id in ALL_TARGETS and gate_id != next_target:
      return gate_id

  return _infer_target_from_cards(state_dir, next_target=next_target)


def _detect_git_branch(workspace_dir: str) -> str:
  """Detects current Git branch name in workspace_dir when available.

  Args:
    workspace_dir: Repository root directory.

  Returns:
    Branch name string, or empty string if unavailable.
  """
  if not workspace_dir or not os.path.isdir(workspace_dir):
    return ""
  try:
    proc = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=workspace_dir,
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    if proc.returncode == 0:
      return (proc.stdout or "").strip()
  except (OSError, subprocess.SubprocessError):
    return ""
  return ""


def _parse_metadata_from_files(
    state_dir: str, workspace_dir: str = ""
) -> Dict[str, str]:
  """Loads ticket ID, title, URL, and branch from 10_ticket.json with Git fallback.

  Args:
    state_dir: Path to .workflow/state directory.
    workspace_dir: Optional repository root directory for Git branch fallback.

  Returns:
    Dictionary with keys ticket_id, title, url, and branch.
  """
  meta = {"ticket_id": "", "title": "", "url": "", "branch": ""}
  ticket = TicketStateStore(state_dir).load()
  if ticket is not None:
    meta["ticket_id"] = ticket.ticket_id
    meta["title"] = ticket.title
    meta["url"] = ticket.url
    meta["branch"] = ticket.branch

  eff_ws = _resolve_effective_workspace(workspace_dir, state_dir)
  git_branch = _detect_git_branch(eff_ws) if eff_ws else ""
  if not meta["branch"] and git_branch:
    meta["branch"] = git_branch

  if not meta["branch"]:
    na_path = os.path.join(state_dir, NEXT_ACTION_FILENAME)
    if os.path.isfile(na_path) and is_ticket_active(state_dir):
      try:
        with open(na_path, "r", encoding="utf-8") as f:
          na_text = f.read()
        br_m = _NA_BRANCH_RE.search(na_text)
        if br_m:
          meta["branch"] = br_m.group(1).strip()
      except (OSError, UnicodeDecodeError):
        pass

  if not meta["ticket_id"] and meta["branch"]:
    try:
      from lib.terminal_title import detect_ticket_id

      meta["ticket_id"] = detect_ticket_id(
          repo_root=eff_ws or state_dir, branch=meta["branch"]
      )
    except (ImportError, OSError):
      pass

  return meta


def _format_ticket_bullet(
    meta: Dict[str, str], complete: bool, canceled: bool = False
) -> str:
  """Formats the ticket metadata bullet for 99_next_action.md.

  Args:
    meta: Ticket metadata dictionary.
    complete: True when ticket execution has finished.
    canceled: True when ticket execution ended via ``make cancel``.

  Returns:
    Formatted markdown bullet string without repeating ticket_id as title.
  """
  ticket_id = _sanitize_active_text(meta.get("ticket_id", ""))
  raw_title = meta.get("title") or ""
  title = (
      re.sub(r"[\r\n\t]+", " ", raw_title).strip()
      if complete
      else _sanitize_active_text(raw_title)
  )
  has_distinct_title = bool(title) and title.lower() != ticket_id.lower()
  url = _sanitize_active_text(meta.get("url", ""))
  if complete:
    if not ticket_id:
      return "- Completed Ticket: Unassigned (Completed)"
    label = f"{ticket_id}: {title}" if has_distinct_title else ticket_id
    if url:
      return f"- Completed Ticket: [{label}]({url}) (Completed)"
    return f"- Completed Ticket: [{label}] (Completed)"
  if canceled:
    if not ticket_id:
      return "- Canceled Ticket: Unassigned (Canceled)"
    label = f"{ticket_id}: {title}" if has_distinct_title else ticket_id
    if url:
      return f"- Canceled Ticket: [{label}]({url}) (Canceled)"
    return f"- Canceled Ticket: [{label}] (Canceled)"
  if not ticket_id:
    return "- Ticket: Unassigned (Ready for Intake)"
  label = f"{ticket_id}: {title}" if has_distinct_title else ticket_id
  if url:
    return f"- Ticket: [{label}]({url}) (In Progress)"
  return f"- Ticket: [{label}] (In Progress)"


def _resolve_skipped_targets(
    state_dir: str,
    active_target: str,
    previous_target: str = "",
) -> Tuple[str, ...]:
  """Computes persisted skipped target IDs for a transition or state restore.

  Args:
    state_dir: Path to .workflow/state directory.
    active_target: Current or destination canonical target ID.
    previous_target: Optional prior target ID.

  Returns:
    Ordered tuple of skipped canonical target IDs.
  """
  if (previous_target, active_target) == ("T50", "T70"):
    return ("T60",)
  t60_idx = _TARGET_ORDER_INDEX.get("T60", 9)
  active_idx = _TARGET_ORDER_INDEX.get(active_target, -1)
  if 0 <= active_idx <= t60_idx:
    return ()

  existing_state = ActiveStateStore(state_dir).load() if state_dir else None
  if (
      existing_state is not None
      and not existing_state.is_terminal()
      and existing_state.skipped_targets
  ):
    seen: List[str] = []
    for item in existing_state.skipped_targets:
      if item in ALL_TARGETS and item not in seen:
        seen.append(item)
    return tuple(seen)
  if existing_state is not None and existing_state.is_terminal():
    return ()

  na_path = (
      os.path.join(state_dir, NEXT_ACTION_FILENAME) if state_dir else ""
  )
  if na_path and os.path.isfile(na_path):
    try:
      with open(na_path, "r", encoding="utf-8", errors="replace") as f:
        if "- [-] T60:" in f.read():
          return ("T60",)
    except OSError:
      pass
  return ()


def _build_milestone_lines(
    active_target: str,
    previous_target: str,
    complete: bool,
    skipped_targets: Tuple[str, ...] = (),
) -> List[str]:
  """Builds ordered milestone checklist lines for 99_next_action.md.

  Args:
    active_target: Canonical target ID (T00..T90).
    previous_target: Prior target ID.
    complete: True when all milestones are complete.
    skipped_targets: Optional tuple of skipped target IDs.

  Returns:
    List of formatted markdown checklist lines.
  """
  include_t42 = active_target == "T42" or previous_target == "T42"
  items = [
      item
      for item in _MILESTONE_ORDER
      if item[0] != "T42" or include_t42
  ]
  active_idx = next(
      (i for i, item in enumerate(items) if item[0] == active_target), 0
  )
  skipped_set = set(skipped_targets or ())
  lines: List[str] = []
  for idx, (tid, label, note) in enumerate(items):
    if tid in skipped_set:
      lines.append(f"- [-] {tid}: {label} (Skipped in Pure Git Mode)")
      continue
    suffix = f" ({note})" if note else ""
    if complete or idx < active_idx:
      mark = "x"
    elif idx == active_idx:
      mark = ">"
    else:
      mark = " "
    lines.append(f"- [{mark}] {tid}: {label}{suffix}")
  return lines


def _resolve_state_breadcrumbs(
    target: str,
    state_dir: str = "",
    workspace_dir: str = "",
) -> ManualBreadcrumbs:
  """Resolves PLUGIN_ROOT reference breadcrumbs using active workspace config and archaeology."""
  critic_mode: Optional[str] = None
  pack_critic_rubrics: Tuple[str, ...] = ()
  if target == "T40":
    eff_ws = _resolve_effective_workspace(
        workspace_dir, state_dir, require_git=False
    )
    cfg = resolve_workflow_config(
        workspace_dir=eff_ws if eff_ws and os.path.isdir(eff_ws) else None
    )
    critic_mode = extract_critic_mode(cfg)
    if eff_ws and os.path.isdir(eff_ws):
      try:
        from lib.packs.manifest import PackValidationError
        from lib.packs.mounting import resolve_active_pack_critic_rubrics

        pack_critic_rubrics = resolve_active_pack_critic_rubrics(
            workspace_dir=eff_ws,
            state_dir=state_dir or None,
            config=cfg,
            phase="diff",
        )
      except (PackValidationError, OSError, ValueError):
        pack_critic_rubrics = ()

  detected_languages: List[str] = []
  if target == "T15" and state_dir and os.path.isdir(state_dir):
    arch = load_json_report(state_dir, ARCHAEOLOGY_JSON_FILENAME)
    if isinstance(arch, dict) and isinstance(arch.get("subprojects"), list):
      detected_languages = [
          str(item) for item in arch["subprojects"] if isinstance(item, str)
      ]

  return resolve_target_breadcrumbs(
      target,
      critic_mode=critic_mode,
      detected_languages=detected_languages,
      pack_critic_rubrics=pack_critic_rubrics,
  )


def _resolve_review_chat_template_block(
    target: str,
    state_dir: str = "",
    workspace_dir: str = "",
    *,
    previous_target: str = "",
) -> str:
  """Resolves Target 42/45 chat templates or T40 -> T30 auto-remediation guidance."""
  is_t40_to_t30 = (previous_target, target) == ("T40", "T30")
  if target not in ("T42", "T45") and not is_t40_to_t30:
    return ""
  eff_ws = _resolve_effective_workspace(
      workspace_dir, state_dir, require_git=False
  )
  cfg = resolve_workflow_config(
      workspace_dir=eff_ws if eff_ws and os.path.isdir(eff_ws) else None
  )
  review_cfg = cfg.get("review") if isinstance(cfg, dict) else None
  nbo_fmt = (
      str(review_cfg.get("nboDisplayFormat") or "list")
      if isinstance(review_cfg, dict)
      else "list"
  )
  raw_mirror = (
      review_cfg.get("mirrorArtifact") if isinstance(review_cfg, dict) else True
  )
  mirror_artifact = raw_mirror if isinstance(raw_mirror, bool) else True
  review_data = (
      load_critic_review(state_dir)
      if state_dir and os.path.isdir(state_dir)
      else None
  )
  ar_state = (
      AutoRemediateStateStore(state_dir).load()
      if state_dir and os.path.isdir(state_dir)
      else None
  )
  if is_t40_to_t30:
    if (
        not isinstance(review_data, dict)
        or ar_state is None
        or ar_state.corrupt
        or not ar_state.applied_records
    ):
      return ""
    last_rec = ar_state.applied_records[-1]
    if last_rec.round_number != review_data.get("round"):
      return ""
    rendered = render_t40_auto_remediate_chat_guidance(
        nbo_fmt,
        review_data=review_data,
        remediation_record=last_rec.to_dict(),
    )
    return rendered.replace("COMPLETE", "Complete") if rendered else ""

  auto_records = (
      [rec.to_dict() for rec in ar_state.applied_records]
      if (
          target == "T45"
          and ar_state is not None
          and not ar_state.corrupt
          and ar_state.applied_records
      )
      else None
  )
  rendered = render_review_gate_template(
      target,
      nbo_fmt,
      review_data=review_data,
      mirror_artifact=mirror_artifact,
      auto_remediate_records=auto_records,
  )
  return rendered.replace("COMPLETE", "Complete") if rendered else ""


def _resolve_t30_static_check_note(workspace_dir: str) -> str:
  """Returns a brief note when the default regression command includes test-static."""
  if not workspace_dir or not os.path.isdir(workspace_dir):
    return ""
  try:
    from lib.guards.regression_gate import (
        _command_includes_static_checks,
        resolve_regression_command,
    )

    abs_sub, _rel_sub, resolved_cmd = resolve_regression_command(workspace_dir)
    if not resolved_cmd:
      return ""
    if _command_includes_static_checks(abs_sub, resolved_cmd):
      return (
          "verify-regression already runs test-static on this repository. "
          "Skip duplicate standalone make test-static runs before verify-regression."
      )
  except (ImportError, OSError, ValueError):
    return ""
  return ""


def _render_active_lines(
    spec: RenderCardSpec,
    meta: Dict[str, str],
    branch: str,
    t_label: str,
) -> List[str]:
  """Builds markdown lines for an active (non-completed) 99_next_action.md."""
  prev_id = spec.previous_target if spec.previous_target in ALL_TARGETS else "T00"
  prev_label = TARGET_ID_TO_NAME.get(prev_id, prev_id)
  parking_state = (
      ParkingStateStore(spec.state_dir).load()
      if spec.active_target == "T70" and spec.state_dir
      else None
  )
  is_parked = parking_state is not None and parking_state.parked
  lines = [
      "# 99_next_action: Live Memento Readerboard",
      "",
      _format_ticket_bullet(meta, complete=False),
      f"- Branch: `{branch}`",
      f"- Active Target: Target {spec.active_target[1:]} (`{t_label}`)",
      f"- Last Completed Step: Target {prev_id[1:]} (`{prev_label}`)",
  ]
  if is_parked and parking_state is not None:
    lines.append(
        "- Session Status:"
        f" {_sanitize_active_text(format_parking_status_label(parking_state))}"
    )
  autopilot_state = (
      ApprovalStateStore(spec.state_dir).load().autopilot
      if spec.state_dir
      else None
  )
  autopilot_armed = bool(
      autopilot_state is not None and autopilot_state.armed
  )
  if autopilot_armed:
    lines.append(
        "- Autopilot: ARMED (Post-Commit T50 -> T90 make finish)"
    )
  elif (
      autopilot_state is not None
      and not autopilot_state.armed
      and autopilot_state.disarmed_reason
  ):
    lines.append(
        "- Autopilot: DISARMED"
        f" ({_sanitize_active_text(autopilot_state.disarmed_reason)})"
    )
  if spec.state_dir:
    auto_rem_line = AutoRemediateStateStore(spec.state_dir).load().format_summary_line()
    if auto_rem_line:
      lines.append(
          f"- Auto-Remediation: {_sanitize_active_text(auto_rem_line)}"
      )
    if spec.active_target == "T40":
      rounds_rec = ReviewRoundsStore(spec.state_dir).load()
      scope_line = (
          rounds_rec.format_active_scope_summary_line()
          if rounds_rec is not None
          else ""
      )
      if scope_line:
        lines.append(f"- Review Scope: {_sanitize_active_text(scope_line)}")
  if spec.active_target in PAUSE_GATE_TARGETS and not (
      autopilot_armed and spec.active_target in ("T60", "T75")
  ):
    lines.append(
        "- Gate Status: AWAITING_DECLARATION"
        " (Stop tool calls and wait for explicit human approval)"
    )
  is_pure_git_t70 = spec.active_target == "T70" and (
      "T60" in (spec.skipped_targets or ())
      or (
          bool(spec.workspace_dir)
          and os.path.exists(os.path.join(spec.workspace_dir, ".git"))
          and not has_git_remote(spec.workspace_dir)
      )
  )
  if is_parked:
    next_summary = (
        "Session PARKED: run 'make -f .workflow/state/Makefile resume-parked'"
        " at Target 00 to re-check PR status"
    )
  elif is_pure_git_t70:
    next_summary = (
        "Run local verification suite (make all) and submit canonical"
        " 70_bot_triage.json via workflow_submit_report"
    )
  else:
    next_summary = _NEXT_ACTION_SUMMARIES.get(
        spec.active_target, "Continue workflow"
    )
  breadcrumbs = _resolve_state_breadcrumbs(
      spec.active_target,
      state_dir=spec.state_dir,
      workspace_dir=spec.workspace_dir,
  )
  lines.extend([
      f"- Next Action: {_sanitize_active_text(next_summary)}",
  ])
  if spec.active_target == "T30" and spec.workspace_dir:
    static_note = _resolve_t30_static_check_note(spec.workspace_dir)
    if static_note:
      lines.append(f"- Static Checks: {_sanitize_active_text(static_note)}")
  lines.extend([
      *breadcrumbs.format_markdown_lines(),
      "",
      "## Milestone Progress",
      *_build_milestone_lines(
          spec.active_target,
          spec.previous_target,
          complete=False,
          skipped_targets=spec.skipped_targets,
      ),
  ])
  template_block = _resolve_review_chat_template_block(
      spec.active_target,
      state_dir=spec.state_dir,
      workspace_dir=spec.workspace_dir,
  )
  if template_block:
    lines.extend([
        "",
        "## Required Chat Display Template",
        "",
        template_block,
    ])
  return lines


def render_next_action_card(
    spec: RenderCardSpec,
    ticket_meta: Optional[Dict[str, str]] = None,
) -> str:
  """Renders and writes .workflow/state/99_next_action.md deterministically.

  Args:
    spec: Rendering specification with target and directory context.
    ticket_meta: Optional pre-parsed ticket metadata dictionary.

  Returns:
    Rendered markdown content written to 99_next_action.md.
  """
  meta = dict(
      ticket_meta
      or _parse_metadata_from_files(spec.state_dir, workspace_dir=spec.workspace_dir)
  )
  git_branch = _detect_git_branch(spec.workspace_dir)
  branch = _sanitize_active_text(git_branch or meta.get("branch") or "HEAD")
  t_label = (
      "finish"
      if spec.active_target == "T90"
      else TARGET_ID_TO_NAME.get(spec.active_target, spec.active_target)
  )
  if spec.complete:
    lines = [
        "# Target 90 Finished: COMPLETE",
        "",
        "- Status: COMPLETE (make finish satisfied)",
        _format_ticket_bullet(meta, complete=True),
        f"- Branch: `{branch}`",
        "- Active Target: None (Ready for Target 10 intake)",
        "",
        "## Milestone Progress",
        *_build_milestone_lines(
            "T90",
            spec.previous_target,
            complete=True,
            skipped_targets=spec.skipped_targets,
        ),
    ]
  elif spec.canceled:
    prev_id = (
        spec.previous_target if spec.previous_target in ALL_TARGETS else "T10"
    )
    prev_label = TARGET_ID_TO_NAME.get(prev_id, prev_id)
    lines = [
        "# Ticket Canceled: CANCELED",
        "",
        "- Status: CANCELED (make cancel satisfied)",
        _format_ticket_bullet(meta, complete=False, canceled=True),
        f"- Branch: `{branch}`",
        f"- Canceled From: Target {prev_id[1:]} (`{prev_label}`)",
    ]
    clean_reason = _sanitize_active_text(spec.cancel_reason)
    if clean_reason:
      lines.append(f"- Cancel Reason: {clean_reason}")
    lines.append("- Active Target: None (Ready for Target 10 intake)")
  else:
    lines = _render_active_lines(spec, meta, branch, t_label)

  content = "\n".join(lines) + "\n"
  os.makedirs(spec.state_dir, exist_ok=True)
  with open(
      os.path.join(spec.state_dir, NEXT_ACTION_FILENAME), "w", encoding="utf-8"
  ) as f:
    f.write(content)
  return content


def _evaluate_upstream_sync(
    current: str,
    next_t: str,
    workspace_dir: str,
    evidence: Dict[str, Any],
    state_dir: str = "",
) -> TransitionOutcome:
  """Evaluates upstream origin/main sync status for a target transition.

  Args:
    current: Source target ID.
    next_t: Destination target ID.
    workspace_dir: Git repository root directory.
    evidence: Transition evidence dictionary.
    state_dir: Optional .workflow/state directory for the trial-merge receipt.

  Returns:
    ``TransitionOutcome`` carrying optional notice text on pass or a structured
    ``GateFailure`` when upstream conflicts or trial-merge checks block.
  """
  if not workspace_dir or not os.path.isdir(workspace_dir):
    return TransitionOutcome(ok=True, message="")
  sync = (
      inspect_main_sync(workspace_dir)
      if evidence.get("skipMainFetch")
      else fetch_and_inspect_main_sync(workspace_dir)
  )
  status = sync.get("status", "NO_REMOTE")
  upstream_ref = sync.get("upstream_ref") or "origin/main"
  behind = sync.get("behind_count", 0)
  conflicts = sync.get("conflicting_files") or []

  if status == "CONFLICT" and not evidence.get("allowMainConflict"):
    files_str = ", ".join(conflicts) or "unknown"
    integration_mode = (
        "merge"
        if (current in ("T70", "T75", "T80") or next_t in ("T70", "T75", "T80"))
        else "rebase"
    )
    configured_artifacts = load_configured_deterministic_artifacts(
        workspace_dir
    )
    classification = classify_artifact_only_conflicts(
        conflicts, configured_artifacts
    )
    autopilot_cls = classify_autopilot_rebase_conflicts(
        conflicts, configured_artifacts
    )
    eff_sync_state_dir = state_dir or (
        os.path.join(workspace_dir, ".workflow", "state")
        if workspace_dir
        else ""
    )
    if eff_sync_state_dir and not autopilot_cls.is_mechanical:
      disarm_autopilot_if_armed(
          eff_sync_state_dir,
          f"Complex merge conflict against {upstream_ref} in [{files_str}].",
      )
    elif eff_sync_state_dir and integration_mode == "merge":
      disarm_autopilot_if_armed(
          eff_sync_state_dir,
          f"Open-PR merge conflict against {upstream_ref} in [{files_str}].",
      )
    record_artifact_sync_snapshot(
        workspace_dir,
        sync,
        integration_mode=integration_mode,
        source_target=current or next_t,
        state_dir=state_dir or None,
        configured_artifacts=configured_artifacts,
    )
    if classification.artifact_only:
      guidance = format_artifact_conflict_reflex(
          upstream_ref,
          classification.matched_artifacts,
          integration_mode=integration_mode,
      )
    else:
      guidance = format_upstream_conflict_reflex(
          upstream_ref,
          conflicts,
          integration_mode=integration_mode,
          conflict_kind="textual",
      )
    msg = (
        f"BLOCKED: [SCAR-GIT-0020] UPSTREAM_MAIN_CONFLICT on transition"
        f" {current} -> {next_t}: branch is behind {upstream_ref} by"
        f" {behind} commit(s) with merge conflicts in [{files_str}]. {guidance}"
    )
    return TransitionOutcome(
        ok=False,
        message=msg,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="UPSTREAM_MAIN_CONFLICT",
            trigger=msg,
            rejected=(
                "Advancing a branch with unresolved 3-way merge conflicts"
                " against upstream main."
            ),
            reflex=guidance,
            target=next_t,
        ),
    )

  if status != "CONFLICT":
    if state_dir:
      ArtifactSyncStateStore(state_dir).clear()
    elif workspace_dir:
      ArtifactSyncStateStore.from_repo_root(workspace_dir).clear()
  if status != "BEHIND_CLEAN":
    return TransitionOutcome(ok=True, message="")
  notice = _format_behind_clean_notice(current, next_t, upstream_ref, behind)
  if (current, next_t) not in (("T70", "T75"), ("T75", "T80")):
    return TransitionOutcome(ok=True, message=notice)
  decision = ensure_trial_merge_verified(
      workspace_dir,
      explicit_cmd=str(evidence.get("regressionCmd") or "").strip(),
      subproject=str(evidence.get("subproject") or "").strip() or ".",
      state_dir=state_dir or None,
      sync=sync,
  )
  delta = f"\n{decision.upstream_delta}" if decision.upstream_delta else ""
  if decision.failure is not None:
    failure = decision.failure
    eff_tm_state = state_dir or (
        os.path.join(workspace_dir, ".workflow", "state")
        if workspace_dir
        else ""
    )
    if eff_tm_state:
      disarm_autopilot_if_armed(
          eff_tm_state,
          f"Trial-merge verification failed ({failure.code}): {failure.trigger}",
      )
    msg = (
        f"BLOCKED: [SCAR-{failure.scar_id}] {failure.code} on transition"
        f" {current} -> {next_t}: {failure.trigger} {failure.reflex}{delta}"
    )
    return TransitionOutcome(ok=False, message=msg, failure=failure)
  return TransitionOutcome(ok=True, message=f"{notice} {decision.notice}{delta}")


def _format_behind_clean_notice(
    current: str, next_t: str, upstream_ref: str, behind: int
) -> str:
  """Formats MAIN_SYNC_NOTICE guidance when branch is cleanly behind main.

  Args:
    current: Source target ID.
    next_t: Destination target ID.
    upstream_ref: Remote tracking branch name.
    behind: Number of upstream commits ahead of merge-base.

  Returns:
    Leading-space MAIN_SYNC_NOTICE message string.
  """
  prefix = (
      f" MAIN_SYNC_NOTICE: {upstream_ref} advanced by {behind}"
      " commit(s) with 0 conflicts (BEHIND_CLEAN)."
  )
  if next_t in ("T15", "T20", "T30", "T40"):
    return (
        f"{prefix} You may offer an operator-approved 'git rebase"
        f" {upstream_ref}' (SCAR-GIT-0025) now while in pre-review targets"
        f" ({current} -> {next_t}) before locking approved_tree.txt at T40."
        " For dirty overlapping trees, run 'make -f .workflow/state/Makefile"
        " prepare-sync' instead of blocked 'git stash push' (SCAR-GIT-0031)."
    )
  if next_t in ("T42", "T45", "T50"):
    return (
        f"{prefix} Preserve .workflow/state/approved_tree.txt (SCAR-GIT-0023);"
        " do not rebase during locked-tree gates unless returning to T40 for"
        " critic re-audit."
    )
  if next_t == "T60":
    return (
        f"{prefix} Branch merges cleanly; rebasing now would invalidate"
        " approved_tree.txt and require T60 -> T40 critic re-audit."
    )
  return (
      f"{prefix} Per SCAR-GIT-0018 and SCAR-GIT-0025, do not rebase or force-push"
      " an open pull request when mergeable is CLEAN. T75 and T80 verify the"
      " combined HEAD + upstream tree in an ephemeral trial-merge worktree."
  )


def _check_required_card(
    current: str, next_t: str, state_dir: str
) -> Optional[TransitionOutcome]:
  """Checks required or alternate non-report state cards on disk when state_dir exists."""
  if not state_dir or not os.path.isdir(state_dir):
    return None
  req_card = REQUIRED_STATE_CARDS.get((current, next_t))
  if not req_card or req_card in _STAGE_REPORT_FILENAMES:
    return None
  alt_cards = ALT_STATE_CARDS.get((current, next_t), ())
  if (
      not os.path.isfile(os.path.join(state_dir, req_card))
      and not any(
          os.path.isfile(os.path.join(state_dir, ac)) for ac in alt_cards
      )
  ):
    msg = (
        f"BLOCKED: Required state card '{req_card}' does not exist in"
        f" '{state_dir}' for transition {current} -> {next_t}."
    )
    return _invalid_transition_outcome(
        msg,
        scar_id="ARCH-0006",
        code="MISSING_REQUIRED_STATE_CARD",
        rejected=(
            "Advancing to the next Makefile target before writing its"
            " prerequisite state card."
        ),
        reflex=(
            "Write the required prerequisite state card in .workflow/state/"
            " and re-run the target."
        ),
        target=current,
    )
  return None


def _validate_stage_report_for_transition(
    current: str, next_t: str, state_dir: str
) -> Tuple[Optional[TransitionOutcome], Optional[Dict[str, Any]]]:
  """Enforces strict canonical JSON stage report validation on DAG transitions (GH-372)."""
  if not state_dir or not os.path.isdir(state_dir):
    return None, None
  report_type = _STAGE_REPORT_TRANSITIONS.get((current, next_t))
  if not report_type:
    return None, None
  if report_type == "bot_triage":
    res = validate_bot_triage_ready_for_landing(state_dir)
  else:
    res = validate_stage_report_file(state_dir, report_type)
  if not res.valid:
    details = "; ".join(res.errors)
    msg = (
        f"BLOCKED: [SCAR-PROC-0162] INVALID_STAGE_REPORT ({report_type}) on"
        f" transition {current} -> {next_t}: {details}"
    )
    return (
        TransitionOutcome(
            ok=False,
            message=msg,
            failure=replace(
                build_report_spec_failure(report_type, msg), target=current
            ),
        ),
        None,
    )
  return None, res.normalized_payload


def _validate_blockers_count_basic(
    current: str, next_t: str, ev: Dict[str, Any]
) -> Tuple[Optional[str], Optional[int]]:
  """Validates blockersCount type, range, and basic T40 routing without disk I/O."""
  needs_check = (current, next_t) in (
      ("T40", "T45"),
      ("T40", "T42"),
  ) or "blockersCount" in ev
  if not needs_check:
    return None, None
  raw = ev.get("blockersCount", 1)
  if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0:
    return (
        f"BLOCKED: Invalid blockersCount '{raw}'. Must be a non-negative"
        " integer."
    ), None
  if (current, next_t) == ("T40", "T45") and raw > 0:
    return (
        f"BLOCKED: Critic reported {raw} blocker(s). Route to T42"
        " (triaged-blockers) before T45."
    ), None
  if (current, next_t) == ("T40", "T42") and raw == 0:
    return (
        "BLOCKED: Critic reported 0 blockers. Route to T45"
        " (approved-review) instead of T42."
    ), None
  return None, raw


def _validate_critic_review_parity(
    current: str, next_t: str, raw: int, review_data: Dict[str, Any]
) -> Optional[str]:
  """Checks blockersCount and target routing against a validated 40_critic_review.json payload."""
  actual_blockers = len(review_data["blockers"])
  actual_verdict = str(review_data["verdict"])
  if raw != actual_blockers:
    return (
        f"BLOCKED: Claimed blockersCount ({raw}) does not match canonical"
        f" 40_critic_review.json ({actual_blockers} blocker(s),"
        f" verdict={actual_verdict})."
    )
  if (current, next_t) == ("T40", "T45") and (
      actual_verdict != "APPROVED" or actual_blockers > 0
  ):
    return (
        f"BLOCKED: Canonical 40_critic_review.json verdict is"
        f" {actual_verdict} ({actual_blockers} blocker(s)). Route to T42"
        " (triaged-blockers) before T45."
    )
  if (current, next_t) == ("T40", "T42") and (
      actual_verdict != "REJECTED" or actual_blockers == 0
  ):
    return (
        f"BLOCKED: Canonical 40_critic_review.json verdict is"
        f" {actual_verdict} ({actual_blockers} blocker(s)). Route to T45"
        " (approved-review) instead of T42."
    )
  return None


def _read_approved_tree_sha(state_dir: str) -> str:
  """Reads the locked Git tree SHA from ``approved_tree.txt`` when present.

  Args:
    state_dir: Path to ``.workflow/state``.

  Returns:
    Trimmed tree SHA string, or empty string when absent or unreadable.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return ""
  tree_path = os.path.join(state_dir, "approved_tree.txt")
  if not os.path.isfile(tree_path):
    return ""
  try:
    with open(tree_path, "r", encoding="utf-8", errors="replace") as fh:
      return fh.read().strip()
  except OSError:
    return ""


def _detect_max_critic_review_round(state_dir: str) -> int:
  """Returns the highest critic review round recorded on disk in ``state_dir``.

  Inspects promoted ``40_critic_review.json`` and historical
  ``40_critic_review_round<N>.{json,md}`` files before stale promotion cleanup
  runs on Target 40 entry (GH-396).

  Args:
    state_dir: Path to ``.workflow/state``.

  Returns:
    Highest positive review round found on disk, or ``0`` when none exist.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return 0
  max_round = 0
  promoted = load_critic_review(state_dir)
  if isinstance(promoted, dict):
    raw_round = promoted.get("round")
    if isinstance(raw_round, int) and not isinstance(raw_round, bool):
      max_round = max(max_round, raw_round)
  try:
    names = os.listdir(state_dir)
  except OSError:
    return max_round
  for fname in names:
    match = _ROUND_REVIEW_FILE_RE.match(fname)
    if match:
      max_round = max(max_round, int(match.group(1)))
  return max_round


def _resolve_review_binding(
    state_dir: str,
    previous_target: str,
    active_target: str,
    existing_state: Optional[ActiveTargetState],
) -> Tuple[int, str]:
  """Computes ``(min_review_round, review_tree_sha)`` for the next state record.

  Args:
    state_dir: Path to ``.workflow/state``.
    previous_target: Source target ID prior to transition.
    active_target: Destination target ID.
    existing_state: Loaded prior ``ActiveTargetState``, if any.

  Returns:
    Tuple ``(min_review_round, review_tree_sha)`` bound to the transition.
  """
  if active_target in ("T10", "T15", "T20"):
    return 0, ""
  prev_min = (
      existing_state.min_review_round
      if (existing_state is not None and not existing_state.is_terminal())
      else 0
  )
  prev_tree = (
      existing_state.review_tree_sha
      if (existing_state is not None and not existing_state.is_terminal())
      else ""
  )
  if active_target == "T40" and previous_target in (
      "T30",
      "T60",
      "T75",
      "T80",
  ):
    max_prior = _detect_max_critic_review_round(state_dir)
    min_round = max(max_prior + 1, prev_min, 1)
    return min_round, _read_approved_tree_sha(state_dir)
  if active_target in ("T40", "T42", "T45"):
    return prev_min, prev_tree
  return prev_min, ""


def _validate_active_review_binding(
    current: str,
    next_t: str,
    state_dir: str,
    review_data: Dict[str, Any],
) -> Optional[TransitionOutcome]:
  """Enforces Target 40 monotonic round floor and locked tree parity (GH-396)."""
  if not state_dir or not os.path.isdir(state_dir):
    return None
  active_state = ActiveStateStore(state_dir).load()
  if active_state is None or active_state.is_terminal():
    return None
  if active_state.min_review_round >= 1:
    actual_round = review_data.get("round")
    if (
        not isinstance(actual_round, int)
        or isinstance(actual_round, bool)
        or actual_round < active_state.min_review_round
    ):
      msg = (
          f"BLOCKED: [SCAR-PROC-0162] INVALID_STAGE_REPORT (critic_review) on"
          f" transition {current} -> {next_t}: canonical 40_critic_review.json"
          f" has stale round {actual_round}, expected round >="
          f" {active_state.min_review_round}."
      )
      return TransitionOutcome(
          ok=False,
          message=msg,
          failure=replace(
              build_report_spec_failure("critic_review", msg), target="T40"
          ),
      )
  if active_state.review_tree_sha:
    live_tree = _read_approved_tree_sha(state_dir)
    if not live_tree or live_tree != active_state.review_tree_sha:
      msg = (
          f"BLOCKED: [SCAR-GIT-0023] UNAPPROVED_TREE_DRIFT on transition"
          f" {current} -> {next_t}: approved_tree.txt ({live_tree or 'missing'})"
          f" does not match Target 40 reviewTreeSha"
          f" ({active_state.review_tree_sha})."
      )
      return _invalid_transition_outcome(
          msg,
          scar_id="GIT-0023",
          code="UNAPPROVED_TREE_DRIFT",
          rejected=(
              "Advancing past Target 40 after approved_tree.txt drifted from"
              " the reviewed tree."
          ),
          reflex=(
              "Re-run verify-regression, re-lock approved_tree.txt, and enter"
              " Target 40 for a fresh review."
          ),
          target="T40",
      )
  return None


def _validate_approval_for_transition(
    current: str, next_t: str, state_dir: str
) -> Optional[TransitionOutcome]:
  """Enforces canonical JSON approval invariants on T30->T40 and T45->T50 (GH-388)."""
  if not state_dir or not os.path.isdir(state_dir):
    return None
  if (current, next_t) == ("T30", "T40"):
    plan_approval = ApprovalStateStore(state_dir).load().plan
    if plan_approval is None:
      msg = (
          f"BLOCKED: [SCAR-PROC-0102] MISSING_PLAN_APPROVAL on transition"
          f" {current} -> {next_t}: canonical plan approval is absent from"
          f" '{os.path.join(state_dir, APPROVAL_STATE_FILENAME)}'."
      )
      return _invalid_transition_outcome(
          msg,
          scar_id="PROC-0102",
          code="MISSING_PLAN_APPROVAL",
          rejected=(
              "Advancing T30 -> T40 without a canonical Target 20 plan approval"
              " recorded in .workflow/state/approvals.json."
          ),
          reflex=(
              "Obtain explicit human plan approval and advance T20 -> T30 via"
              " 'make -f .workflow/state/Makefile implementation-diff APPROVED=1'"
              " before advancing to Target 40."
          ),
          target="T20",
      )
    plan_path = os.path.join(state_dir, "20_plan.md")
    if os.path.isfile(plan_path) and not plan_approval.matches_plan_file(
        plan_path
    ):
      msg = (
          f"BLOCKED: [SCAR-PROC-0102] PLAN_APPROVAL_DRIFT on transition"
          f" {current} -> {next_t}: .workflow/state/20_plan.md changed after"
          " human approval was recorded in approvals.json."
      )
      return _invalid_transition_outcome(
          msg,
          scar_id="PROC-0102",
          code="PLAN_APPROVAL_DRIFT",
          rejected=(
              "Advancing past Target 30 after modifying 20_plan.md without"
              " renewed human approval."
          ),
          reflex=(
              "Return to Target 20 (approved-plan) for fresh human approval of"
              " the updated 20_plan.md before advancing to Target 40."
          ),
          target="T20",
      )
  elif (current, next_t) == ("T45", "T50"):
    res = validate_stage_report_file(state_dir, "critic_review")
    if not res.valid or res.normalized_payload is None:
      details = "; ".join(res.errors)
      msg = (
          f"BLOCKED: [SCAR-PROC-0162] INVALID_STAGE_REPORT (critic_review) on"
          f" transition {current} -> {next_t}: {details}"
      )
      return TransitionOutcome(
          ok=False,
          message=msg,
          failure=replace(
              build_report_spec_failure("critic_review", msg), target="T40"
          ),
      )
    verdict = str(res.normalized_payload.get("verdict") or "")
    blockers = res.normalized_payload.get("blockers") or []
    if verdict != "APPROVED" or len(blockers) != 0:
      msg = (
          f"BLOCKED: [SCAR-PROC-0162] INVALID_STAGE_REPORT (critic_review) on"
          f" transition {current} -> {next_t}: canonical 40_critic_review.json"
          f" has verdict={verdict} ({len(blockers)} blocker(s)), expected"
          " APPROVED with 0 blockers."
      )
      return TransitionOutcome(
          ok=False,
          message=msg,
          failure=replace(
              build_report_spec_failure("critic_review", msg), target="T40"
          ),
      )
    binding_outcome = _validate_active_review_binding(
        current, next_t, state_dir, res.normalized_payload
    )
    if binding_outcome is not None:
      return binding_outcome
  return None


_CRITIC_ROUND_JSON_RE = re.compile(r"^40_critic_review_round(\d+)\.json$")


def _find_unpromoted_current_pass_critic_round(state_dir: str) -> Optional[int]:
  """Returns the highest unpromoted current-pass critic round JSON number, if any.

  Scans ``state_dir`` for ``40_critic_review_round<N>.json`` files where
  ``N >= max(active_state.min_review_round, 1)`` so ``T40 -> T30`` cannot bypass
  auto-remediation policy when ``40_critic_review.json`` has not been promoted
  yet (GH-597).

  Args:
    state_dir: Path to ``.workflow/state``.

  Returns:
    Highest matching round number, or ``None`` when no current-pass round report
    exists.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return None
  active_state = ActiveStateStore(state_dir).load()
  min_round = (
      max(active_state.min_review_round, 1)
      if active_state is not None and not active_state.is_terminal()
      else 1
  )
  highest: Optional[int] = None
  try:
    entries = os.listdir(state_dir)
  except OSError:
    return None
  for name in entries:
    match = _CRITIC_ROUND_JSON_RE.match(name)
    if not match:
      continue
    round_num = int(match.group(1))
    if round_num < min_round:
      continue
    if os.path.isfile(os.path.join(state_dir, name)):
      if highest is None or round_num > highest:
        highest = round_num
  return highest


def _validate_transition_inputs(
    current: str,
    next_t: str,
    ev: Dict[str, Any],
    state_dir: str,
    workspace_dir: str = "",
) -> Optional[TransitionOutcome]:
  """Validates target IDs, DAG edges, evidence keys, and required state cards.

  Args:
    current: Source target ID.
    next_t: Destination target ID.
    ev: Transition evidence dictionary.
    state_dir: Path to .workflow/state directory.
    workspace_dir: Optional repository root directory for Pure Git remote checks.

  Returns:
    Blocked ``TransitionOutcome`` when invalid, or ``None`` when valid.
  """
  if current not in VALID_TRANSITIONS:
    return _invalid_transition_outcome(
        f"BLOCKED: Unknown currentTarget '{current}'. Use T00 through T90."
    )
  if next_t not in ALL_TARGETS:
    return _invalid_transition_outcome(
        f"BLOCKED: Unknown nextTarget '{next_t}'. Use T00 through T90."
    )

  is_finish = (
      next_t == "T90"
      and bool(ev.get("complete"))
      and current in ("T80", "T90")
  )
  if not (is_finish or next_t in VALID_TRANSITIONS[current]):
    allowed = sorted(VALID_TRANSITIONS[current])
    return _invalid_transition_outcome(
        f"BLOCKED: Transition {current} -> {next_t} is not valid in the"
        f" Makefile DAG. Allowed next targets from {current}: {allowed}.",
        target=current,
    )

  if (
      state_dir
      and os.path.isdir(state_dir)
      and (
          next_t in ("T40", "T42", "T45", "T50", "T60", "T70")
          or (current, next_t) == ("T20", "T30")
      )
  ):
    active_sync = SyncStateStore(state_dir).load()
    if active_sync is not None and active_sync.active:
      msg = (
          f"BLOCKED: [SCAR-GIT-0020] SYNC_IN_PROGRESS on transition"
          f" {current} -> {next_t}: pre-Target-50 sync checkpoint in"
          " pending_review_actions.json is still active."
      )
      return TransitionOutcome(
          ok=False,
          message=msg,
          failure=GateFailure(
              scar_id="GIT-0020",
              code="SYNC_IN_PROGRESS",
              trigger=msg,
              rejected=(
                  "Advancing forward into Target 30 through Target 70 while a"
                  " pre-Target-50 checkpoint rebase sync is unfinished."
              ),
              reflex=(
                  "Finish resolving rebase conflicts and run 'make -f"
                  " .workflow/state/Makefile complete-sync' to route back to"
                  " Target 20 or Target 30 before continuing."
              ),
              target=current,
          ),
      )

  if (current, next_t) == ("T50", "T70"):
    eff_ws = _resolve_effective_workspace(workspace_dir, state_dir)
    eff_state = state_dir or (
        os.path.join(eff_ws, ".workflow", "state") if eff_ws else ""
    )
    if eff_ws and os.path.isdir(eff_ws):
      remotes = list_git_remotes(eff_ws)
      if remotes:
        remotes_str = ", ".join(remotes)
        return _invalid_transition_outcome(
            f"BLOCKED: [SCAR-GIT-0030] Transition T50 -> T70 is only allowed in"
            f" remote-less Pure Git Mode. Repository has configured Git"
            f" remote(s) [{remotes_str}]; advance T50 -> T60 (push) instead.",
            scar_id="GIT-0030",
            rejected=(
                "Skipping Target 60 (push) via T50 -> T70 when Git remotes are"
                " configured."
            ),
            reflex="Advance T50 -> T60 (push) instead of T50 -> T70.",
            target="T60",
        )
    hosted_receipt = _hosted_forge_receipt_source(eff_state)
    if hosted_receipt is not None:
      receipt_source, hosted_mode = hosted_receipt
      return _invalid_transition_outcome(
          f"BLOCKED: [SCAR-GIT-0030] Transition T50 -> T70 is blocked because"
          f" {receipt_source} declares HOSTING_MODE: {hosted_mode}. Advance"
          f" T50 -> T60 (push) instead.",
          scar_id="GIT-0030",
          rejected=(
              f"Skipping Target 60 (push) via T50 -> T70 when archaeology"
              f" declares HOSTING_MODE: {hosted_mode}."
          ),
          reflex="Advance T50 -> T60 (push) instead of T50 -> T70.",
          target="T60",
      )
    if eff_ws and os.path.isdir(eff_ws):
      cfg = resolve_workflow_config(workspace_dir=eff_ws)
      configured_forge = str(
          (cfg.get("forge") or {}).get("provider") or "auto"
      ).strip().lower()
      if configured_forge and configured_forge not in ("auto", "pure_git"):
        forge_cls = get_forge_provider_class(configured_forge)
        if forge_cls is not None and forge_cls.capabilities.supports_change_requests:
          return _invalid_transition_outcome(
              f"BLOCKED: [SCAR-GIT-0030] Transition T50 -> T70 is blocked because"
              f" forge.provider is configured as '{configured_forge}'. Advance"
              f" T50 -> T60 (push) instead.",
              scar_id="GIT-0030",
              rejected=(
                  f"Skipping Target 60 (push) via T50 -> T70 when forge.provider"
                  f" is configured as '{configured_forge}'."
              ),
              reflex="Advance T50 -> T60 (push) instead of T50 -> T70.",
              target="T60",
          )

  gate_key = GATE_EVIDENCE_KEYS.get((current, next_t))
  if gate_key and not ev.get(gate_key):
    return _invalid_transition_outcome(
        f"BLOCKED: Cannot move {current} -> {next_t} without {gate_key} = true.",
        target=next_t,
    )
  basic_blockers_err, raw_blockers = _validate_blockers_count_basic(
      current, next_t, ev
  )
  if basic_blockers_err is not None:
    return _invalid_transition_outcome(basic_blockers_err, target="T40")
  card_outcome = _check_required_card(current, next_t, state_dir)
  if card_outcome is not None:
    return card_outcome
  approval_outcome = _validate_approval_for_transition(
      current, next_t, state_dir
  )
  if approval_outcome is not None:
    return approval_outcome
  report_outcome, stage_payload = _validate_stage_report_for_transition(
      current, next_t, state_dir
  )
  if report_outcome is not None:
    return report_outcome
  if (
      (current, next_t) in (("T40", "T45"), ("T40", "T42"))
      and raw_blockers is not None
      and stage_payload is not None
  ):
    parity_err = _validate_critic_review_parity(
        current, next_t, raw_blockers, stage_payload
    )
    if parity_err is not None:
      return _invalid_transition_outcome(parity_err, target="T40")
    binding_outcome = _validate_active_review_binding(
        current, next_t, state_dir, stage_payload
    )
    if binding_outcome is not None:
      return binding_outcome
  if (current, next_t) == ("T40", "T30") and state_dir and os.path.isdir(state_dir):
    promoted_review_path = os.path.join(state_dir, CRITIC_REVIEW_JSON_FILENAME)
    if os.path.isfile(promoted_review_path):
      review_res = validate_stage_report_file(state_dir, "critic_review")
      if not review_res.valid or review_res.normalized_payload is None:
        details = "; ".join(review_res.errors)
        msg = (
            f"BLOCKED: [SCAR-PROC-0162] INVALID_STAGE_REPORT (critic_review) on"
            f" transition {current} -> {next_t}: {details}"
        )
        return TransitionOutcome(
            ok=False,
            message=msg,
            failure=replace(
                build_report_spec_failure("critic_review", msg), target="T40"
            ),
        )
      binding_t30 = _validate_active_review_binding(
          current, next_t, state_dir, review_res.normalized_payload
      )
      if binding_t30 is not None:
        return binding_t30
      eff_ws_ar = _resolve_effective_workspace(
          workspace_dir, state_dir, require_git=False
      )
      ar_decision = evaluate_t40_auto_remediate_entry(
          state_dir, eff_ws_ar, review_res.normalized_payload
      )
      if not ar_decision.allowed and ar_decision.failure is not None:
        return TransitionOutcome(
            ok=False,
            message=ar_decision.failure.trigger,
            failure=ar_decision.failure,
        )
    else:
      unpromoted_round = _find_unpromoted_current_pass_critic_round(state_dir)
      if unpromoted_round is not None:
        msg = (
            "BLOCKED: [SCAR-PROC-0162] UNPROMOTED_CRITIC_REVIEW_ROUND on"
            f" transition {current} -> {next_t}: unpromoted"
            f" 40_critic_review_round{unpromoted_round}.json exists while"
            f" canonical {CRITIC_REVIEW_JSON_FILENAME} is absent."
        )
        return TransitionOutcome(
            ok=False,
            message=msg,
            failure=GateFailure(
                scar_id="PROC-0162",
                code="UNPROMOTED_CRITIC_REVIEW_ROUND",
                trigger=msg,
                rejected=(
                    "Returning T40 -> T30 while an unpromoted current-pass"
                    " critic round report exists on disk, bypassing"
                    " review.autoRemediate policy and Target 42 pause gates."
                ),
                reflex=(
                    "Run 'make -f .workflow/state/Makefile promote-review"
                    f" ROUND={unpromoted_round}' to promote canonical"
                    f" {CRITIC_REVIEW_JSON_FILENAME} before routing"
                    " T40 -> T42, T40 -> T45, or opt-in T40 -> T30"
                    " auto-remediation."
                ),
                target="T40",
            ),
        )
  if (current, next_t) in (("T10", "T15"), ("T15", "T20")):
    pack_outcome = _validate_packs_for_target15(
        current, next_t, state_dir=state_dir, workspace_dir=workspace_dir
    )
    if pack_outcome is not None:
      return pack_outcome
  if next_t == "T20" and state_dir and os.path.isdir(state_dir):
    plan_path = os.path.join(state_dir, "20_plan.md")
    plan_res = validate_plan_file(plan_path)
    if not plan_res.valid:
      details = "; ".join(plan_res.errors)
      msg = (
          f"BLOCKED: [SCAR-PROC-0160] INVALID_PLAN_SPEC on transition"
          f" {current} -> {next_t}: {details}"
      )
      return TransitionOutcome(
          ok=False,
          message=msg,
          failure=replace(build_plan_spec_failure(msg), target="T20"),
      )
  return None


def _validate_packs_for_target15(
    current: str,
    next_t: str,
    *,
    state_dir: str,
    workspace_dir: str = "",
) -> Optional[TransitionOutcome]:
  """Validates configured Scar Pack manifests fail-fast during Target 15 (GH-680)."""
  eff_ws = _resolve_effective_workspace(
      workspace_dir, state_dir, require_git=False
  )
  if not eff_ws and not (state_dir and os.path.isdir(state_dir)):
    return None
  from lib.packs.manifest import PackValidationError
  from lib.packs.scoping import validate_configured_packs_for_target15

  try:
    validate_configured_packs_for_target15(
        workspace_dir=eff_ws or "",
        state_dir=state_dir if state_dir and os.path.isdir(state_dir) else None,
    )
  except PackValidationError as exc:
    msg = (
        f"BLOCKED: [SCAR-ARCH-0006] PACK_MANIFEST_VALIDATION_FAILED on"
        f" transition {current} -> {next_t}: {exc}"
    )
    return TransitionOutcome(
        ok=False,
        message=msg,
        failure=GateFailure(
            scar_id="ARCH-0006",
            code="PACK_MANIFEST_VALIDATION_FAILED",
            trigger=msg,
            rejected=(
                "Proceeding past Target 15 with missing Scar Pack files,"
                " unknown pack IDs, invalid manifest schema fields, or"
                " invalid watchlist entries."
            ),
            reflex=(
                "Fix the reported Scar Pack manifest, path, or pack ID in"
                " .workflow/config.json or .workflow/state/ticket_packs.json"
                " and retry."
            ),
            target="T15",
        ),
    )
  return None


def _check_git_stash_notice(workspace_dir: str) -> str:
  """Returns a non-blocking notice when ``git stash list`` is non-empty (GH-379)."""
  if (
      not workspace_dir
      or not os.path.isdir(workspace_dir)
      or not os.path.exists(os.path.join(workspace_dir, ".git"))
  ):
    return ""
  try:
    proc = subprocess.run(
        ["git", "stash", "list"],
        cwd=workspace_dir,
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
  except (OSError, subprocess.SubprocessError):
    return ""
  if proc.returncode != 0:
    return ""
  entries = [line for line in (proc.stdout or "").splitlines() if line.strip()]
  if not entries:
    return ""
  count = len(entries)
  label = "entry" if count == 1 else "entries"
  return (
      f" Notice: git stash list contains {count} {label}. "
      "Run 'git stash list' to review or clear orphaned stashes."
  )


def _run_target90_session_audit_notice(
    state_dir: str, transcript_path: str = ""
) -> str:
  """Runs scoped session transcript audit before Target 90 state cleanup (GH-419)."""
  if not state_dir or not os.path.isdir(state_dir):
    return ""
  try:
    from lib.transcript_audit import (
        audit_active_session,
        build_session_audit_summary,
        format_session_audit_summary,
    )

    summary: Optional[Dict[str, Any]] = None
    report = audit_active_session(state_dir, transcript_path=transcript_path)
    if report is not None:
      summary = build_session_audit_summary(report, include_path=True)
    else:
      from lib.scars.closeout import Target90CloseoutStore

      receipt = Target90CloseoutStore(state_dir).load()
      if receipt is not None and isinstance(receipt.session_audit, dict):
        summary = receipt.session_audit
    if isinstance(summary, dict):
      return " " + format_session_audit_summary(summary)
  except (ImportError, OSError, ValueError, TypeError):
    return ""
  return ""


def _run_target90_closing_telemetry_hint(state_dir: str) -> str:
  """Formats a non-blocking closing telemetry summary from ``90_scar_mining_receipt.json``."""
  if not state_dir or not os.path.isdir(state_dir):
    return ""
  try:
    from lib.scars.closeout import (
        Target90CloseoutStore,
        format_target90_closing_telemetry_hint,
    )

    receipt = Target90CloseoutStore(state_dir).load()
    hint = format_target90_closing_telemetry_hint(receipt)
    if hint:
      return "\n" + hint
  except (ImportError, OSError, ValueError, TypeError):
    return ""
  return ""


def _resolve_target15_pack_suggestion_notice(
    state_dir: str, workspace_dir: str
) -> str:
  """Returns non-blocking Target 15 guidance when ticket text names an installed pack."""
  eff_ws = _resolve_effective_workspace(
      workspace_dir, state_dir, require_git=False
  )
  if not eff_ws or not os.path.isdir(eff_ws):
    return ""
  ticket_meta = _parse_metadata_from_files(state_dir, workspace_dir=eff_ws)
  ticket_text = " ".join(
      str(ticket_meta.get(key) or "")
      for key in ("title", "issue_tag", "ticket_id")
  ).strip()
  ticket_md = os.path.join(state_dir, "10_ticket.md")
  if os.path.isfile(ticket_md):
    try:
      with open(ticket_md, "r", encoding="utf-8", errors="replace") as fh:
        ticket_text = (ticket_text + "\n" + fh.read()).strip()
    except OSError:
      pass
  if not ticket_text:
    return ""
  cfg = resolve_workflow_config(workspace_dir=eff_ws)
  packs_cfg = cfg.get("packs") if isinstance(cfg, dict) else None
  configured: List[str] = []
  if isinstance(packs_cfg, dict):
    configured.extend(
        str(x) for x in (packs_cfg.get("enabled") or ()) if isinstance(x, str)
    )
    configured.extend(
        str(x) for x in (packs_cfg.get("disabled") or ()) if isinstance(x, str)
    )
  try:
    from lib.packs.compliance import (
        format_target15_pack_activation_guidance,
        suggest_installed_packs_for_text,
    )
    from lib.packs.discovery import load_ticket_packs

    t_spec = load_ticket_packs(state_dir)
    configured.extend(t_spec.enabled)
    configured.extend(t_spec.disabled)
    suggested = suggest_installed_packs_for_text(
        ticket_text,
        configured_pack_ids=configured,
        workspace_dir=eff_ws,
    )
    guidance = format_target15_pack_activation_guidance(suggested)
    return f" {guidance}" if guidance else ""
  except (OSError, ValueError):
    return ""


def _finalize_completed_ticket(
    state_dir: str,
    workspace_dir: str,
    previous_target: str,
) -> None:
  """Archives or deletes intermediate state cards and releases locks on finish.

  Args:
    state_dir: Existing .workflow/state directory path.
    workspace_dir: Optional Git repository root directory.
    previous_target: Target preceding finish.
  """
  ws = _resolve_effective_workspace(
      workspace_dir, state_dir, require_git=False
  )
  skipped_targets = _resolve_skipped_targets(state_dir, "T90", previous_target)
  meta = _parse_metadata_from_files(state_dir, workspace_dir=ws)
  prior_active = ActiveStateStore(state_dir).load()
  raw_ticket_id = meta.get("ticket_id", "") or (
      prior_active.ticket_id if prior_active is not None else ""
  )
  ticket_id = canonicalize_ticket_id(raw_ticket_id)
  if ticket_id:
    meta["ticket_id"] = ticket_id
  cfg = resolve_workflow_config(workspace_dir=ws if os.path.isdir(ws) else None)
  action = cfg.get("state", {}).get("completedCardAction", "unlink")
  archive_slug = (
      re.sub(r"[^A-Za-z0-9._-]", "_", ticket_id).strip("._") or "unknown"
  )

  if os.path.isdir(ws):
    try:
      cleanup_review_round_refs(ws, ticket_id or "", state_dir=state_dir)
    except (OSError, subprocess.SubprocessError):
      pass

  removable = [
      fname
      for fname in os.listdir(state_dir)
      if _LEFTOVER_CARD_RE.match(fname)
      or fname
      in (
          "30_tdd_receipt.json",
          "30_static_receipt.json",
          "30_regression_receipt.json",
          "30_advisory_pack_report.md",
          "90_pack_feedback.json",
          "90_scar_mining_receipt.json",
          "loaded_scars.json",
          "ticket_packs.json",
      )
  ]
  for fname in sorted(removable):
    src = os.path.join(state_dir, fname)
    if not os.path.isfile(src):
      continue
    try:
      if action == "archive":
        dst = os.path.join(ws, ".workflow", "archive", archive_slug, fname)
        safe_copy_file(src, dst)
      os.unlink(src)
    except OSError:
      pass

  for transient in (
      "gate_entry.json",
      ACTIVE_SUBAGENT_FILENAME,
      ARTIFACT_SYNC_STATE_FILENAME,
      AUTO_REMEDIATE_STATE_FILENAME,
      COMPACTION_CURSOR_FILENAME,
      PENDING_REVIEW_ACTIONS_FILENAME,
  ):
    t_path = os.path.join(state_dir, transient)
    if os.path.isfile(t_path):
      try:
        os.unlink(t_path)
      except OSError:
        pass

  git_branch = _detect_git_branch(ws)
  branch = _sanitize_active_text(git_branch or meta.get("branch") or "HEAD")
  existing_before_finish = ActiveStateStore(state_dir).load()
  supervisor_cid = (
      existing_before_finish.supervisor_conversation_id
      if existing_before_finish is not None
      else ""
  )
  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target="T90",
          target_name="finish",
          previous_target=previous_target,
          status="COMPLETE",
          complete=True,
          ticket_id=ticket_id,
          branch=branch,
          skipped_targets=skipped_targets,
          supervisor_conversation_id=supervisor_cid,
      )
  )

  try:
    from lib.guards.alert_policy import write_finish_alert_marker

    write_finish_alert_marker(
        state_dir,
        ticket_id=ticket_id,
        supervisor_conversation_id=supervisor_cid,
    )
  except (ImportError, OSError):
    pass

  if os.path.isdir(ws):
    try:
      mutex = WorkspaceMutex(repo_root=ws)
      if ticket_id:
        mutex.release(ticket_id)
      mutex.release_workspace(ws)
    except OSError:
      pass

  render_next_action_card(
      RenderCardSpec(
          state_dir=state_dir,
          active_target="T90",
          previous_target=previous_target,
          workspace_dir=ws,
          complete=True,
          skipped_targets=skipped_targets,
      ),
      ticket_meta=meta,
  )

  if ws and os.path.isdir(ws):
    try:
      from lib.terminal_title import (
          detect_directory_name,
          format_terminal_title,
          is_temporary_directory_name,
          set_terminal_title,
      )

      if not is_temporary_directory_name(ws):
        dir_name = detect_directory_name(repo_root=ws)
        if dir_name and not is_temporary_directory_name(dir_name):
          final_title = format_terminal_title(
              ticket_id, dir_name, "DONE" if ticket_id else None
          )
          if final_title:
            set_terminal_title(title=final_title, repo_root=ws)
    except (ImportError, OSError):
      pass


def _validate_target90_closeout_prerequisites(
    state_dir: str, workspace_dir: str
) -> Optional[TransitionOutcome]:
  """Validates Target 90 scar-mining receipt and optional ledger/changelog entries."""
  ws = _resolve_effective_workspace(
      workspace_dir, state_dir, require_git=False
  )
  meta = _parse_metadata_from_files(state_dir, workspace_dir=ws)
  prior_active = ActiveStateStore(state_dir).load()
  raw_ticket_id = meta.get("ticket_id", "") or (
      prior_active.ticket_id if prior_active is not None else ""
  )
  ticket_id = canonicalize_ticket_id(raw_ticket_id)

  from lib.scars.closeout import validate_scar_mining_receipt

  receipt_ok, receipt_reason, receipt = validate_scar_mining_receipt(
      state_dir, expected_ticket_id=ticket_id
  )
  if not receipt_ok:
    msg = f"BLOCKED: {receipt_reason}"
    return TransitionOutcome(
        ok=False,
        message=msg,
        failure=GateFailure(
            scar_id="PROC-0162",
            code="SCAR_MINING_RECEIPT_REQUIRED",
            trigger=receipt_reason,
            rejected=(
                "Running make finish without a valid Target 90"
                " 90_scar_mining_receipt.json matching the active ticket."
            ),
            reflex=(
                "Run 'python3 scripts/scar_miner.py audit --workspace .' and"
                " seal 90_scar_mining_receipt.json via 'python3"
                " scripts/scar_miner.py closeout ...' before running make"
                " finish."
            ),
            target="T90",
        ),
    )

  effective_ticket_id = ticket_id or (
      canonicalize_ticket_id(receipt.ticket_id)
      if receipt is not None and receipt.ticket_id
      else ""
  )

  if ws and os.path.isdir(ws) and effective_ticket_id:
    history_path = os.path.join(ws, ".workflow", "history.json")
    if os.path.isfile(history_path):
      try:
        with open(history_path, "r", encoding="utf-8") as fh:
          history_data = json.load(fh)
      except (OSError, UnicodeDecodeError, ValueError):
        history_data = None
      found_in_history = isinstance(history_data, list) and any(
          isinstance(item, dict)
          and canonicalize_ticket_id(str(item.get("id") or "")).lower()
          == effective_ticket_id.lower()
          for item in history_data
      )
      if not found_in_history:
        reason = (
            f"Active ticket '{effective_ticket_id}' is missing from"
            " .workflow/history.json."
        )
        return TransitionOutcome(
            ok=False,
            message=f"BLOCKED: {reason}",
            failure=GateFailure(
                scar_id="PROC-0162",
                code="TARGET90_LEDGER_INCOMPLETE",
                trigger=reason,
                rejected=(
                    "Completing Target 90 while .workflow/history.json omits"
                    " the completed ticket."
                ),
                reflex=(
                    f"Record '{effective_ticket_id}' in .workflow/history.json"
                    " and .workflow/history.md before running make finish."
                ),
                target="T90",
            ),
        )

    changelog_path = os.path.join(ws, "CHANGELOG.md")
    if os.path.isfile(changelog_path):
      try:
        with open(changelog_path, "r", encoding="utf-8", errors="replace") as fh:
          changelog_text = fh.read()
      except OSError:
        changelog_text = ""
      if not re.search(
          rf"(?<![A-Za-z0-9_-]){re.escape(effective_ticket_id)}(?![A-Za-z0-9_-])",
          changelog_text,
          re.IGNORECASE,
      ):
        reason = (
            f"Active ticket '{effective_ticket_id}' is missing from"
            " CHANGELOG.md."
        )
        return TransitionOutcome(
            ok=False,
            message=f"BLOCKED: {reason}",
            failure=GateFailure(
                scar_id="PROC-0162",
                code="TARGET90_LEDGER_INCOMPLETE",
                trigger=reason,
                rejected=(
                    "Completing Target 90 while CHANGELOG.md omits a bullet for"
                    " the completed ticket."
                ),
                reflex=(
                    f"Add a '{effective_ticket_id}' bullet under ##"
                    " [Unreleased] in CHANGELOG.md via scripts/changelog.py add"
                    " before running make finish."
                ),
                target="T90",
            ),
        )

  return None


def _build_active_target_payload(
    previous_target: str,
    active_target: str,
    skipped_targets: Tuple[str, ...] = (),
    parking_state: Optional[ParkingState] = None,
    ticket_id: str = "",
    branch: str = "",
    min_review_round: int = 0,
    review_tree_sha: str = "",
    retracted_premise_bounces: int = 0,
    supervisor_conversation_id: str = "",
    t70_remediation_bounces: int = 0,
) -> Dict[str, Any]:
  """Builds the serialized payload written to active_target.json.

  Args:
    previous_target: Prior canonical target ID.
    active_target: Current canonical target ID.
    skipped_targets: Optional tuple of skipped canonical target IDs.
    parking_state: Optional ParkingState when active_target is T70.
    ticket_id: Optional canonical ticket identifier.
    branch: Optional active Git branch name.
    min_review_round: Optional minimum critic review round floor.
    review_tree_sha: Optional locked tree SHA bound to Target 40.
    retracted_premise_bounces: Count of recorded RETRACTED_PREMISE bounces.
    supervisor_conversation_id: Optional supervisor session conversation ID.
    t70_remediation_bounces: Count of recorded post-Target-70 remediation
      bounces.

  Returns:
    Dictionary ready for write_active_target.
  """
  is_parked = (
      active_target == "T70"
      and parking_state is not None
      and parking_state.parked
  )
  parking_reason = (
      _sanitize_active_text(format_parking_status_label(parking_state))
      if is_parked and parking_state is not None
      else ""
  )
  state = ActiveTargetState(
      target=active_target,
      target_name=TARGET_ID_TO_NAME[active_target],
      previous_target=previous_target,
      status="PARKED" if is_parked else "ACTIVE",
      complete=False,
      ticket_id=ticket_id,
      branch=branch,
      skipped_targets=skipped_targets,
      parked=is_parked,
      parking_reason=parking_reason,
      min_review_round=min_review_round,
      review_tree_sha=review_tree_sha,
      retracted_premise_bounces=retracted_premise_bounces,
      supervisor_conversation_id=supervisor_conversation_id,
      t70_remediation_bounces=t70_remediation_bounces,
  )
  return state.to_dict()


def _sync_transition_approvals(
    previous_target: str,
    active_target: str,
    state_dir: str,
    workspace_dir: str,
) -> None:
  """Records or clears canonical approvals in approvals.json on DAG transitions (GH-388)."""
  if not state_dir or not os.path.isdir(state_dir):
    return
  store = ApprovalStateStore(state_dir)
  if (previous_target, active_target) == ("T20", "T30"):
    plan_path = os.path.join(state_dir, "20_plan.md")
    plan_sha = compute_file_sha256(plan_path)
    if plan_sha:
      try:
        with open(plan_path, "r", encoding="utf-8", errors="replace") as fh:
          plan_text = fh.read()
      except OSError:
        plan_text = ""
      authorized = extract_planned_edit_paths(
          plan_text, plugin_root=workspace_dir or None
      )
      plan_pack_compliance: Optional[Dict[str, Any]] = None
      eff_ws = _resolve_effective_workspace(
          workspace_dir, state_dir, require_git=False
      )
      if eff_ws and os.path.isdir(eff_ws):
        try:
          from lib.packs.compliance import evaluate_pack_compliance

          plan_eval = evaluate_pack_compliance(
              ticket_files=authorized,
              phase="plan",
              run_gates=False,
              workspace_dir=eff_ws,
              state_dir=state_dir,
          )
          if not plan_eval.is_noop and plan_eval.payload:
            plan_pack_compliance = plan_eval.payload
        except (OSError, ValueError):
          plan_pack_compliance = None
      store.record_plan_approval(
          plan_sha, authorized, pack_compliance=plan_pack_compliance
      )
  elif (previous_target, active_target) == ("T45", "T50"):
    review_data = load_critic_review(state_dir)
    raw_review_round = (
        review_data.get("round") if isinstance(review_data, dict) else None
    )
    review_round = (
        int(raw_review_round)
        if isinstance(raw_review_round, int)
        and not isinstance(raw_review_round, bool)
        else 1
    )
    tree_path = os.path.join(state_dir, "approved_tree.txt")
    locked_tree_sha = ""
    if os.path.isfile(tree_path):
      try:
        with open(tree_path, "r", encoding="utf-8", errors="replace") as fh:
          locked_tree_sha = fh.read().strip()
      except OSError:
        locked_tree_sha = ""
    review_pack_compliance: Optional[Dict[str, Any]] = None
    reg_data = load_json_report(state_dir, "30_regression_receipt.json")
    if (
        isinstance(reg_data, dict)
        and isinstance(reg_data.get("packCompliance"), dict)
        and reg_data["packCompliance"]
    ):
      review_pack_compliance = reg_data["packCompliance"]
    elif (
        isinstance(review_data, dict)
        and isinstance(review_data.get("packCompliance"), dict)
        and review_data["packCompliance"]
    ):
      review_pack_compliance = review_data["packCompliance"]
    store.record_review_approval(
        review_round,
        locked_tree_sha,
        pack_compliance=review_pack_compliance,
    )
  elif active_target in ("T15", "T20"):
    store.clear_all()
  elif active_target == "T42":
    disarm_autopilot_if_armed(
        state_dir,
        "Target 40 adversarial critic review reported blocker(s) (routed to T42).",
    )
  elif active_target == "T30" and previous_target in (
      "T40",
      "T42",
      "T45",
      "T50",
      "T60",
      "T70",
      "T75",
      "T80",
  ):
    store.clear_review_approval()
    disarm_autopilot_if_armed(
        state_dir,
        f"Workflow returned to Target 30 ({previous_target} -> T30) for remediation.",
    )
  elif active_target == "T40" and previous_target in (
      "T40",
      "T42",
      "T45",
      "T50",
      "T60",
      "T70",
      "T75",
      "T80",
  ):
    store.clear_review_approval()
    if previous_target != "T60":
      disarm_autopilot_if_armed(
          state_dir,
          f"Workflow returned to Target 40 from {previous_target} outside post-rebase T60 -> T40.",
      )


def _clear_stale_promoted_critic_review(state_dir: str) -> None:
  """Removes stale promoted critic review files while keeping round audit files.

  Unlinks ``40_critic_review.json`` and ``40_critic_review.md`` on Target 40
  entry so prior promoted verdicts cannot replay across Round 2 edits (GH-396).
  Historical ``40_critic_review_round<N>.*`` files remain untouched.

  Args:
    state_dir: Path to ``.workflow/state``.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return
  for filename in (CRITIC_REVIEW_JSON_FILENAME, CRITIC_REVIEW_MD_FILENAME):
    target_path = os.path.join(state_dir, filename)
    if os.path.isfile(target_path):
      try:
        os.unlink(target_path)
      except FileNotFoundError:
        pass


def _persist_active_transition(
    spec: RenderCardSpec,
    gate_key: Optional[str],
    transcript_path: str,
) -> Optional[IncrementalReviewDecision]:
  """Persists approvals.json, gate_entry.json, active_target.json, and readerboard."""
  existing_state = (
      ActiveStateStore(spec.state_dir).load() if spec.state_dir else None
  )
  min_review_round, review_tree_sha = _resolve_review_binding(
      spec.state_dir,
      spec.previous_target,
      spec.active_target,
      existing_state,
  )
  _sync_transition_approvals(
      spec.previous_target,
      spec.active_target,
      spec.state_dir,
      spec.workspace_dir,
  )
  inc_decision: Optional[IncrementalReviewDecision] = None
  if spec.active_target == "T40" and spec.previous_target in (
      "T30",
      "T60",
      "T75",
      "T80",
  ):
    _clear_stale_promoted_critic_review(spec.state_dir)
    if spec.state_dir:
      eff_ws_inc = _resolve_effective_workspace(
          spec.workspace_dir, spec.state_dir, require_git=False
      )
      inc_decision = evaluate_incremental_review_scope(
          spec.state_dir,
          eff_ws_inc,
          min_review_round,
          review_tree_sha,
      )
      ReviewRoundsStore(spec.state_dir).set_active_scope(inc_decision)
  elif spec.state_dir and spec.active_target in ("T10", "T15", "T20", "T30"):
    ReviewRoundsStore(spec.state_dir).set_active_scope(None)
  if spec.state_dir:
    ar_store = AutoRemediateStateStore(spec.state_dir)
    if (
        (spec.previous_target, spec.active_target) == ("T40", "T30")
        and os.path.isfile(
            os.path.join(spec.state_dir, CRITIC_REVIEW_JSON_FILENAME)
        )
    ):
      ar_rev = validate_stage_report_file(spec.state_dir, "critic_review")
      if ar_rev.valid and ar_rev.normalized_payload is not None:
        eff_ws_ar = _resolve_effective_workspace(
            spec.workspace_dir, spec.state_dir, require_git=False
        )
        ar_dec = evaluate_t40_auto_remediate_entry(
            spec.state_dir, eff_ws_ar, ar_rev.normalized_payload
        )
        if ar_dec.allowed:
          record_t40_auto_remediate_transition(
              spec.state_dir,
              eff_ws_ar,
              ar_rev.normalized_payload,
              ar_dec,
          )
    elif spec.active_target in ("T10", "T15", "T20"):
      ar_store.clear()
    elif spec.active_target in ("T40", "T42", "T45"):
      ar_store.clear_pending_nbo_relock()
  if spec.active_target != "T70" and spec.state_dir:
    ParkingStateStore(spec.state_dir).clear()
  if spec.active_target in ("T15", "T20", "T30", "T40") and spec.state_dir:
    ArtifactSyncStateStore(spec.state_dir).clear()
  if spec.active_target in PAUSE_GATE_TARGETS:
    record_gate_entry(
        spec.state_dir,
        spec.previous_target,
        spec.active_target,
        transcript_path=transcript_path,
    )
  elif spec.active_target == "T90":
    record_t90_entry(
        spec.state_dir,
        spec.previous_target,
        transcript_path=transcript_path,
    )
  elif spec.previous_target in PAUSE_GATE_TARGETS or gate_key:
    clear_gate_entry(spec.state_dir, spec.previous_target)
  bounces = (
      existing_state.retracted_premise_bounces
      if existing_state is not None and spec.active_target != "T10"
      else 0
  )
  if (spec.previous_target, spec.active_target) in (
      ("T30", "T20"),
      ("T40", "T20"),
      ("T42", "T20"),
      ("T45", "T20"),
  ):
    bounces += 1
  t70_bounces = (
      existing_state.t70_remediation_bounces
      if existing_state is not None and spec.active_target != "T10"
      else 0
  )
  if spec.previous_target in ("T70", "T75", "T80") and spec.active_target in (
      "T30",
      "T40",
  ):
    t70_bounces += 1
  parking_state = (
      ParkingStateStore(spec.state_dir).load()
      if spec.active_target == "T70" and spec.state_dir
      else None
  )
  meta = _parse_metadata_from_files(
      spec.state_dir, workspace_dir=spec.workspace_dir
  )
  git_branch = _detect_git_branch(spec.workspace_dir)
  branch = _sanitize_active_text(git_branch or meta.get("branch") or "")
  preserved_supervisor_cid = (
      existing_state.supervisor_conversation_id
      if existing_state is not None and spec.active_target != "T10"
      else ""
  )
  write_active_target(
      spec.state_dir,
      _build_active_target_payload(
          spec.previous_target,
          spec.active_target,
          spec.skipped_targets,
          parking_state=parking_state,
          ticket_id=meta.get("ticket_id", ""),
          branch=branch,
          min_review_round=min_review_round,
          review_tree_sha=review_tree_sha,
          retracted_premise_bounces=bounces,
          supervisor_conversation_id=preserved_supervisor_cid,
          t70_remediation_bounces=t70_bounces,
      ),
  )
  render_next_action_card(spec, ticket_meta=meta)
  if (
      spec.active_target == "T10"
      and spec.workspace_dir
      and os.path.isdir(spec.workspace_dir)
  ):
    try:
      from lib.terminal_title import (
          is_temporary_directory_name,
          set_terminal_title,
      )

      if not is_temporary_directory_name(spec.workspace_dir):
        set_terminal_title(repo_root=spec.workspace_dir)
    except (ImportError, OSError):
      pass
  return inc_decision


def _restore_active_session_state(
    state_dir: str, current: str, workspace_dir: str
) -> None:
  """Reconciles active_target.json and 99_next_action.md without resetting T00."""
  prev_t = "T00"
  existing = read_active_target(state_dir)
  if (
      existing
      and existing.get("target") == current
      and existing.get("previousTarget") in ALL_TARGETS
  ):
    prev_t = str(existing["previousTarget"])
  else:
    entry = read_gate_entry(state_dir)
    if (
        entry
        and entry.get("gate") == current
        and entry.get("fromTarget") in ALL_TARGETS
    ):
      prev_t = str(entry["fromTarget"])
    else:
      na_path = os.path.join(state_dir, NEXT_ACTION_FILENAME)
      if os.path.isfile(na_path):
        try:
          with open(na_path, "r", encoding="utf-8") as f:
            m_prev = _LAST_COMPLETED_LINE_RE.search(f.read())
          if m_prev and f"T{m_prev.group(1)}" in ALL_TARGETS:
            prev_t = f"T{m_prev.group(1)}"
        except (OSError, UnicodeDecodeError):
          pass

  skipped_targets = _resolve_skipped_targets(state_dir, current, prev_t)
  parking_state = (
      ParkingStateStore(state_dir).load() if current == "T70" else None
  )
  meta = _parse_metadata_from_files(state_dir, workspace_dir=workspace_dir)
  git_branch = _detect_git_branch(workspace_dir)
  branch = _sanitize_active_text(git_branch or meta.get("branch") or "")
  existing_active = ActiveStateStore(state_dir).load()
  restored_min_round = (
      existing_active.min_review_round
      if (existing_active is not None and not existing_active.is_terminal())
      else 0
  )
  restored_review_tree = (
      existing_active.review_tree_sha
      if (existing_active is not None and not existing_active.is_terminal())
      else ""
  )
  restored_bounces = (
      existing_active.retracted_premise_bounces
      if (existing_active is not None and not existing_active.is_terminal())
      else 0
  )
  restored_supervisor_cid = (
      existing_active.supervisor_conversation_id
      if (existing_active is not None and not existing_active.is_terminal())
      else ""
  )
  restored_t70_bounces = (
      existing_active.t70_remediation_bounces
      if (existing_active is not None and not existing_active.is_terminal())
      else 0
  )
  write_active_target(
      state_dir,
      _build_active_target_payload(
          prev_t,
          current,
          skipped_targets,
          parking_state=parking_state,
          ticket_id=meta.get("ticket_id", ""),
          branch=branch,
          min_review_round=restored_min_round,
          review_tree_sha=restored_review_tree,
          retracted_premise_bounces=restored_bounces,
          supervisor_conversation_id=restored_supervisor_cid,
          t70_remediation_bounces=restored_t70_bounces,
      ),
  )
  render_next_action_card(
      RenderCardSpec(
          state_dir=state_dir,
          active_target=current,
          previous_target=prev_t,
          workspace_dir=workspace_dir,
          complete=False,
          skipped_targets=skipped_targets,
      ),
      ticket_meta=meta,
  )


def restore_session_state(
    state_dir: str, workspace_dir: str = ""
) -> Tuple[bool, str]:
  """Inspects and reconciles Target 00 (read-init-d) session state on disk.

  Leaves uninitialized (0-card) and completed (COMPLETE) workspaces completely
  untouched so is_ticket_active remains False, and reconciles active_target.json
  and 99_next_action.md when an active mid-flight ticket is present.

  Args:
    state_dir: Path to .workflow/state directory.
    workspace_dir: Optional Git repository root directory.

  Returns:
    Tuple of (True, status_message).
  """
  if not state_dir or not os.path.isdir(state_dir) or not is_ticket_active(
      state_dir
  ):
    if state_dir and os.path.isdir(state_dir):
      store = ActiveStateStore(state_dir)
      existing_state = store.load()
      if store.exists() and (
          existing_state is None or not existing_state.is_terminal()
      ):
        try:
          store.clear()
        except OSError:
          pass
    bc_t00 = _resolve_state_breadcrumbs(
        "T00", state_dir=state_dir, workspace_dir=workspace_dir
    )
    return (
        True,
        "SUCCESS: State directory is clean and ready for Target 10 intake."
        f" {bc_t00.format_inline()}",
    )

  current = infer_current_target(state_dir)
  if current == "T00":
    bc_t00 = _resolve_state_breadcrumbs(
        "T00", state_dir=state_dir, workspace_dir=workspace_dir
    )
    return (
        True,
        "SUCCESS: State directory is clean and ready for Target 10 intake."
        f" {bc_t00.format_inline()}",
    )

  eff_ws = _resolve_effective_workspace(workspace_dir, state_dir)
  _restore_active_session_state(state_dir, current, eff_ws)
  bc_curr = _resolve_state_breadcrumbs(
      current, state_dir=state_dir, workspace_dir=eff_ws
  )
  if current == "T70":
    parking_state = ParkingStateStore(state_dir).load()
    if parking_state is not None and parking_state.parked:
      label = format_parking_status_label(parking_state)
      pr_suffix = (
          f" for PR #{parking_state.pr_number}"
          if parking_state.pr_number
          else ""
      )
      return (
          True,
          f"SUCCESS: Target 00 (read-init-d) restored active target T70"
          f" ({label}). Run 'make -f .workflow/state/Makefile resume-parked'"
          f" to re-check status{pr_suffix}. {bc_curr.format_inline()}",
      )
  return (
      True,
      f"SUCCESS: Target 00 (read-init-d) restored active target {current}."
      f" {bc_curr.format_inline()}",
  )


def advance_workflow_target_outcome(
    current: str,
    next_t: str,
    evidence: Optional[Dict[str, Any]] = None,
    workspace_dir: str = "",
    state_dir: str = "",
) -> TransitionOutcome:
  """Validates and executes a Makefile DAG target transition with structured failure data.

  Args:
    current: Current canonical target ID (T00..T90).
    next_t: Requested next canonical target ID (T10..T90).
    evidence: Optional dictionary of gate approvals, blocker counts, and flags.
    workspace_dir: Optional repository root directory for git/sync checks.
    state_dir: Optional .workflow/state directory for persistence.

  Returns:
    ``TransitionOutcome`` containing ``ok``, canonical status or blocked
    ``message``, and structured ``failure`` when blocked.
  """
  ev = dict(evidence) if isinstance(evidence, dict) else {}
  if bool(ev.get("autopilotApproved")):
    return _invalid_transition_outcome(
        "BLOCKED: [SCAR-PROC-0102] Late autopilot arming via"
        " autopilotApproved/AUTOPILOT=1 on target transitions has been"
        " removed. Run 'make -f .workflow/state/Makefile arm-autopilot' at"
        " Target 50 before git commit.",
        scar_id="PROC-0102",
        code="AUTOPILOT_LATE_ARM_REMOVED",
        target=current,
    )
  err_outcome = _validate_transition_inputs(
      current, next_t, ev, state_dir, workspace_dir=workspace_dir
  )
  if err_outcome is not None:
    return err_outcome

  eff_ws = _resolve_effective_workspace(workspace_dir, state_dir)

  sync_outcome = _evaluate_upstream_sync(
      current, next_t, eff_ws, ev, state_dir=state_dir
  )
  if not sync_outcome.ok:
    return sync_outcome
  sync_msg = sync_outcome.message

  transcript_path = str(ev.get("transcriptPath") or "").strip()

  gate_key = GATE_EVIDENCE_KEYS.get((current, next_t))
  if gate_key:
    gate_ok, gate_reason = verify_mcp_gate_exit(
        state_dir, current, next_t, transcript_path=transcript_path
    )
    if not gate_ok:
      return TransitionOutcome(
          ok=False,
          message=gate_reason,
          failure=GateFailure(
              scar_id="PROC-0102",
              code="PAUSE_GATE_TURN_BOUNDARY_VIOLATION",
              trigger=gate_reason,
              rejected=(
                  "Advancing past a human pause gate without explicit human"
                  " approval in a new turn."
              ),
              reflex=(
                  "Stop tool calls, present the proposal in chat, and wait for"
                  " a human USER_INPUT turn."
              ),
              target=current,
          ),
      )

  if (
      current == "T50"
      and next_t in ("T60", "T70")
      and state_dir
      and os.path.isdir(state_dir)
      and eff_ws
      and os.path.isdir(eff_ws)
      and os.path.exists(os.path.join(eff_ws, ".git"))
  ):
    post_res = validate_head_commit(eff_ws, state_dir=state_dir)
    if not post_res.ok:
      disarm_autopilot_if_armed(
          state_dir,
          f"Post-commit verification failed ({post_res.violation_code or 'COMMIT_GATE_FAILED'}): {post_res.reason}",
      )
      msg = (
          f"BLOCKED: [SCAR-{post_res.scar_id}] {post_res.violation_code} on"
          f" transition {current} -> {next_t}: {post_res.reason}"
      )
      return TransitionOutcome(
          ok=False,
          message=msg,
          failure=_post_commit_gate_failure(post_res, msg),
      )

  wip_squash_notice = ""
  if (
      (current, next_t) == ("T45", "T50")
      and eff_ws
      and os.path.isdir(eff_ws)
      and os.path.exists(os.path.join(eff_ws, ".git"))
  ):
    sync_state_t50 = (
        SyncStateStore(state_dir).load()
        if state_dir and os.path.isdir(state_dir)
        else None
    )
    base_ref_t50 = sync_state_t50.upstream_ref if sync_state_t50 else None
    wip_t50 = find_wip_sync_commits(
        eff_ws,
        base_ref=base_ref_t50,
        recorded_shas=(
            sync_state_t50.checkpoint_commits if sync_state_t50 else ()
        ),
    )
    if wip_t50:
      guidance_t50 = format_wip_squash_guidance(
          eff_ws, wip_t50, base_ref=base_ref_t50
      )
      wip_squash_notice = (
          f" WIP_SYNC_SQUASH_NOTICE: Found {len(wip_t50)} temporary"
          f" wip(sync): checkpoint commit(s) on this branch. {guidance_t50}"
      )

  if (
      current == "T60"
      and next_t == "T70"
      and eff_ws
      and os.path.isdir(eff_ws)
      and os.path.exists(os.path.join(eff_ws, ".git"))
  ):
    sync_state_t60 = (
        SyncStateStore(state_dir).load()
        if state_dir and os.path.isdir(state_dir)
        else None
    )
    base_ref_t60 = sync_state_t60.upstream_ref if sync_state_t60 else None
    wip_t60 = find_wip_sync_commits(
        eff_ws,
        base_ref=base_ref_t60,
        recorded_shas=(
            sync_state_t60.checkpoint_commits if sync_state_t60 else ()
        ),
    )
    if wip_t60:
      summary_t60 = ", ".join(f"{sha[:7]} ({subj})" for sha, subj in wip_t60)
      guidance_t60 = format_wip_squash_guidance(
          eff_ws, wip_t60, base_ref=base_ref_t60
      )
      msg = (
          f"BLOCKED: [SCAR-GIT-0020] UNSQUASHED_WIP_SYNC_COMMIT on transition"
          f" {current} -> {next_t}: temporary checkpoint commit(s) remain in"
          f" branch history: {summary_t60}."
      )
      return TransitionOutcome(
          ok=False,
          message=msg,
          failure=GateFailure(
              scar_id="GIT-0020",
              code="UNSQUASHED_WIP_SYNC_COMMIT",
              trigger=msg,
              rejected=(
                  "Pushing or advancing past Target 60 with unamended"
                  " temporary wip(sync): checkpoint commits."
              ),
              reflex=guidance_t60,
              target="T60",
          ),
      )

  if (
      (current, next_t) == ("T70", "T75")
      and state_dir
      and os.path.isdir(state_dir)
  ):
    triage_data = load_json_report(state_dir, BOT_TRIAGE_JSON_FILENAME)
    if isinstance(triage_data, dict):
      check_bot_triage_autopilot_halt(state_dir, triage_data)

  pre_merge_comment_notice = ""
  if (
      (current, next_t) == ("T75", "T80")
      and state_dir
      and os.path.isdir(state_dir)
  ):
    comment_decision = evaluate_pre_merge_pr_comments(
        state_dir, eff_ws, evidence=ev
    )
    if not comment_decision.allowed and comment_decision.failure is not None:
      cf = comment_decision.failure
      msg = (
          f"BLOCKED: [SCAR-{cf.scar_id}] {cf.code} on transition"
          f" {current} -> {next_t}: {cf.trigger} {cf.reflex}"
      )
      return TransitionOutcome(ok=False, message=msg, failure=cf)
    pre_merge_comment_notice = comment_decision.notice

  stash_notice = ""
  audit_notice = ""
  incremental_notice = ""
  telemetry_hint = ""
  if state_dir and os.path.isdir(state_dir):
    if bool(ev.get("complete")) and next_t == "T90":
      closeout_err = _validate_target90_closeout_prerequisites(
          state_dir, eff_ws
      )
      if closeout_err is not None:
        return closeout_err
      audit_notice = _run_target90_session_audit_notice(
          state_dir, transcript_path=transcript_path
      )
      telemetry_hint = _run_target90_closing_telemetry_hint(state_dir)
      _finalize_completed_ticket(state_dir, eff_ws, current)
      stash_notice = _check_git_stash_notice(eff_ws)
    else:
      skipped_targets = _resolve_skipped_targets(state_dir, next_t, current)
      inc_dec = _persist_active_transition(
          RenderCardSpec(
              state_dir=state_dir,
              active_target=next_t,
              previous_target=current,
              workspace_dir=eff_ws,
              skipped_targets=skipped_targets,
          ),
          gate_key,
          transcript_path,
      )
      if inc_dec is not None:
        formatted_inc = format_incremental_scope_notice(inc_dec)
        if formatted_inc:
          incremental_notice = f"\n\n{formatted_inc}"

  breadcrumbs = _resolve_state_breadcrumbs(
      next_t, state_dir=state_dir, workspace_dir=eff_ws
  )
  template_block = _resolve_review_chat_template_block(
      next_t,
      state_dir=state_dir,
      workspace_dir=eff_ws,
      previous_target=current,
  )
  template_suffix = f"\n\n{template_block}" if template_block else ""
  pack_hint = (
      _resolve_target15_pack_suggestion_notice(state_dir, eff_ws)
      if next_t == "T15" and state_dir and os.path.isdir(state_dir)
      else ""
  )
  return TransitionOutcome(
      ok=True,
      message=(
          f"SUCCESS: Target transition {current} -> {next_t} passed."
          f" {breadcrumbs.format_inline()}{pack_hint}{sync_msg}{wip_squash_notice}"
          f"{pre_merge_comment_notice}"
          f"{audit_notice}{stash_notice}{telemetry_hint}{incremental_notice}{template_suffix}"
      ),
  )


def advance_workflow_target(
    current: str,
    next_t: str,
    evidence: Optional[Dict[str, Any]] = None,
    workspace_dir: str = "",
    state_dir: str = "",
) -> Tuple[bool, str]:
  """Validates and executes a Makefile DAG target transition.

  Preserves the backward-compatible ``(ok, message)`` tuple contract while
  delegating to ``advance_workflow_target_outcome`` (SCAR-API-0002).

  Args:
    current: Current canonical target ID (T00..T90).
    next_t: Requested next canonical target ID (T10..T90).
    evidence: Optional dictionary of gate approvals, blocker counts, and flags.
    workspace_dir: Optional repository root directory for git/sync checks.
    state_dir: Optional .workflow/state directory for persistence.

  Returns:
    Tuple of (ok, status_or_error_message).
  """
  outcome = advance_workflow_target_outcome(
      current,
      next_t,
      evidence=evidence,
      workspace_dir=workspace_dir,
      state_dir=state_dir,
  )
  return outcome.ok, outcome.message


def _build_make_advance_env(
    current: str,
    next_t: str,
    ev: Dict[str, Any],
) -> Dict[str, str]:
  """Builds sanitized process environment for GNU Make target execution.

  Args:
    current: Source target ID (T00..T90).
    next_t: Destination target ID (T00..T90).
    ev: Transition evidence dictionary.

  Returns:
    Copied environment stripped of Make recursion and stale Makeflow
    variables, populated with the active transition variables.
  """
  env = sanitize_make_subprocess_env(os.environ)

  gate_key = GATE_EVIDENCE_KEYS.get((current, next_t))
  env["PYTHON"] = sys.executable
  env["FROM"] = current
  env["TO"] = next_t
  env["APPROVED"] = "1" if (gate_key and ev.get(gate_key)) else "0"
  if (current, next_t) in (("T40", "T45"), ("T40", "T42")) or (
      "blockersCount" in ev
  ):
    env["BLOCKERS"] = str(ev.get("blockersCount", 1))
  if ev.get("allowMainConflict"):
    env["ALLOW_MAIN_CONFLICT"] = "1"
  if ev.get("skipMainFetch"):
    env["NO_FETCH"] = "1"
  transcript = str(ev.get("transcriptPath") or "").strip()
  if transcript:
    env["TRANSCRIPT"] = transcript
  reg_cmd = str(ev.get("regressionCmd") or "").strip()
  if reg_cmd:
    env["REGRESSION_CMD"] = reg_cmd
  subproject = str(ev.get("subproject") or "").strip()
  if subproject:
    env["SUBPROJECT"] = subproject
  return env


def _resolve_make_advance_timeout(
    next_t: str,
    ev: Dict[str, Any],
    workspace_dir: str,
) -> float:
  """Resolves GNU Make subprocess timeout aligned with regression and host lock config.

  Args:
    next_t: Destination target ID (T00..T90).
    ev: Transition evidence dictionary.
    workspace_dir: Repository root directory for loading workflow config.

  Returns:
    Timeout in seconds (30.0 by default, or ``regressionTimeoutSeconds + 5.0``
    plus ``testLockWaitSeconds`` when ``serializeHostTests`` is enabled for
    regression-capable transitions ``T30 -> T40`` with ``regressionCmd``,
    ``T70 -> T75``, and ``T75 -> T80``).
  """
  if next_t in ("T75", "T80") or (
      next_t == "T40" and str(ev.get("regressionCmd") or "").strip()
  ):
    from lib.concurrency_gate import extract_host_test_lock_settings

    ws = workspace_dir if workspace_dir and os.path.isdir(workspace_dir) else None
    cfg = resolve_workflow_config(workspace_dir=ws)
    testing_cfg = cfg.get("testing") if isinstance(cfg, dict) else None
    raw_to = (
        testing_cfg.get("regressionTimeoutSeconds")
        if isinstance(testing_cfg, dict)
        else None
    )
    if (
        not isinstance(raw_to, bool)
        and isinstance(raw_to, (int, float))
        and math.isfinite(float(raw_to))
        and float(raw_to) >= 1
    ):
      reg_timeout = float(raw_to)
    else:
      reg_timeout = 300.0
    serialize_enabled, lock_wait = extract_host_test_lock_settings(testing_cfg)
    lock_budget = lock_wait if serialize_enabled else 0.0
    return reg_timeout + lock_budget + 5.0
  return 30.0


def _terminate_make_process_group(proc: subprocess.Popen) -> None:
  """Terminates a GNU Make process group with SIGTERM then SIGKILL escalation.

  Args:
    proc: Running subprocess.Popen instance started in its own session.
  """
  if os.name != "nt":
    try:
      os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
      pass
    try:
      proc.wait(timeout=0.5)
      return
    except (subprocess.TimeoutExpired, OSError):
      pass
    try:
      os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
      pass
  try:
    proc.kill()
  except (ProcessLookupError, OSError):
    pass


def run_makefile_advance(
    current: str,
    next_t: str,
    evidence: Optional[Dict[str, Any]] = None,
    workspace_dir: str = "",
    state_dir: str = "",
) -> Tuple[bool, str]:
  """Executes a real GNU Make target transition against <state_dir>/Makefile.

  Args:
    current: Source target ID (T00..T90).
    next_t: Destination target ID (T00..T90).
    evidence: Optional dictionary of gate approvals, blocker counts, and flags.
    workspace_dir: Repository root working directory for make execution.
    state_dir: Directory containing the synthesized Makefile.

  Returns:
    Tuple of (ok, status_or_blocked_message).
  """
  ev = dict(evidence) if isinstance(evidence, dict) else {}
  err_outcome = _validate_transition_inputs(
      current, next_t, ev, state_dir, workspace_dir=workspace_dir
  )
  if err_outcome is not None:
    return False, err_outcome.message

  makefile_path = os.path.join(state_dir, "Makefile") if state_dir else ""
  if not state_dir or not os.path.isfile(makefile_path):
    return advance_workflow_target(
        current,
        next_t,
        evidence=ev,
        workspace_dir=workspace_dir,
        state_dir=state_dir,
    )

  ws = _resolve_effective_workspace(
      workspace_dir, state_dir, require_git=False
  )
  target_name = (
      "finish"
      if next_t == "T90" and ev.get("complete")
      else TARGET_ID_TO_NAME[next_t]
  )
  make_bin = resolve_gnu_make()
  if make_bin is None:
    return (
        False,
        f"BLOCKED: {format_missing_gnu_make_guidance('running .workflow/state/Makefile')}",
    )

  cmd = [
      make_bin,
      "-s",
      "-f",
      makefile_path,
      target_name,
      f"PYTHON={sys.executable}",
  ]
  env = _build_make_advance_env(current, next_t, ev)
  timeout_seconds = _resolve_make_advance_timeout(next_t, ev, ws)
  proc: Optional[subprocess.Popen] = None
  try:
    proc = subprocess.Popen(
        cmd,
        cwd=ws if os.path.isdir(ws) else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=(os.name != "nt"),
    )
    try:
      stdout_data, stderr_data = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
      _terminate_make_process_group(proc)
      try:
        proc.communicate(timeout=2)
      except (subprocess.SubprocessError, OSError):
        pass
      return (
          False,
          f"BLOCKED: GNU Make target '{target_name}' timed out after"
          f" {timeout_seconds:.1f}s.",
      )
  except (OSError, subprocess.SubprocessError) as exc:
    return False, f"BLOCKED: GNU Make execution failed: {exc}"
  finally:
    if proc is not None:
      if proc.poll() is None:
        _terminate_make_process_group(proc)
        try:
          proc.wait(timeout=2)
        except (subprocess.SubprocessError, OSError):
          pass
      for stream in (proc.stdout, proc.stderr):
        if stream is not None:
          try:
            stream.close()
          except OSError:
            pass

  if proc.returncode == 0:
    out_lines = (stdout_data or "").splitlines()
    for idx in range(len(out_lines) - 1, -1, -1):
      if out_lines[idx].strip().startswith("SUCCESS:"):
        return True, "\n".join(out_lines[idx:]).strip()
    breadcrumbs = _resolve_state_breadcrumbs(
        next_t, state_dir=state_dir, workspace_dir=ws
    )
    return (
        True,
        f"SUCCESS: Target transition {current} -> {next_t} passed."
        f" {breadcrumbs.format_inline()}",
    )

  combined = "\n".join(
      part.strip()
      for part in (stderr_data or "", stdout_data or "")
      if part and part.strip()
  )
  if not combined:
    combined = f"GNU Make target failed with exit code {proc.returncode}."
  if not combined.startswith("BLOCKED:"):
    combined = f"BLOCKED: {combined}"
  return False, combined

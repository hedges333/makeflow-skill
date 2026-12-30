"""Clean ticket cancellation gate helpers for ``make cancel`` (GH-784).

Provides immutable request, Git branch inspection, and outcome value objects,
plus ``run_cancel_ticket_gate`` and ``dispatch_cancel_gate`` to transition any
``ACTIVE`` or ``PARKED`` ticket cleanly to terminal ``CANCELED`` status without
destructive Git operations (SCAR-GIT-0025, SCAR-GIT-0031, SCAR-PROC-0106).
Top-level imports stay strictly inside ``CORE_GOVERNANCE_FILES`` to preserve
zero-allowlist AST import closure (SCAR-ARCH-0008).
"""

from dataclasses import dataclass, field
import json
import os
import re
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from lib.active_state import (
    ActiveStateStore,
    ActiveTargetState,
    COMPACTION_CURSOR_FILENAME,
    FINISH_ALERT_PENDING_FILENAME,
)
from lib.config import is_ticket_active, resolve_workflow_config
from lib.gates.intake_gates import _LEFTOVER_CARD_RE
from lib.gates.main_sync import _run_repo_git
from lib.reflex import GateFailure
from lib.ticket_state import canonicalize_ticket_id

_CANCEL_RECEIPT_FILES: Tuple[str, ...] = (
    "30_tdd_receipt.json",
    "30_static_receipt.json",
    "30_regression_receipt.json",
    "30_advisory_pack_report.md",
    "75_trial_merge_receipt.json",
    "90_pack_feedback.json",
    "90_scar_mining_receipt.json",
    "loaded_scars.json",
    "ticket_packs.json",
)

_CANCEL_TRANSIENT_FILES: Tuple[str, ...] = (
    "gate_entry.json",
    "active_subagent.json",
    "artifact_sync_state.json",
    "40_auto_remediate_state.json",
    "40_review_rounds.json",
    COMPACTION_CURSOR_FILENAME,
    "pending_review_actions.json",
    "70_parking_state.json",
    "approvals.json",
    FINISH_ALERT_PENDING_FILENAME,
)


@dataclass(frozen=True)
class CancelTicketRequest:
  """Typed request payload for ``run_cancel_ticket_gate``.

  Attributes:
    repo_root: Workspace Git repository root directory.
    reason: Optional human-readable cancellation reason.
    lock_dir: Optional override directory for ``WorkspaceMutex`` locks.
  """

  repo_root: str
  reason: str = ""
  lock_dir: Optional[str] = None


@dataclass(frozen=True)
class GitBranchInspection:
  """Read-only Git working-tree and branch summary for non-destructive cancel.

  Attributes:
    is_git_repo: True when ``repo_root`` is inside a Git work tree.
    current_branch: Active local branch name, or empty string on detached HEAD.
    default_branch: Detected local default branch (``main`` or ``master``).
    dirty_files: Tuple of porcelain status entries for uncommitted/untracked files.
    unique_commits: Count of commits unique to ``current_branch`` relative to
      ``default_branch`` (``-1`` when commit ancestry could not be determined).
    switched_to_default: True when ``make cancel`` safely checked out
      ``default_branch``.
  """

  is_git_repo: bool
  current_branch: str = ""
  default_branch: str = ""
  dirty_files: Tuple[str, ...] = ()
  unique_commits: int = 0
  switched_to_default: bool = False


@dataclass(frozen=True)
class CancelGateOutcome:
  """Structured outcome returned by ``run_cancel_ticket_gate``.

  Attributes:
    ok: True when cancellation succeeded (exit 0); False on fail-closed denial.
    json_payload: Structured dictionary emitted when ``--json`` is requested.
    text_output: Human-readable summary lines emitted in text mode.
    failure: Populated ``GateFailure`` when ``ok`` is False; ``None`` otherwise.
  """

  ok: bool
  json_payload: Dict[str, Any] = field(default_factory=dict)
  text_output: str = ""
  failure: Optional[GateFailure] = None


def _detect_local_default_branch(repo_root: str) -> str:
  """Resolves the local default branch name (for example ``main`` or ``master``)."""
  sym = _run_repo_git(
      repo_root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD"
  )
  if sym.returncode == 0:
    raw = (sym.stdout or "").strip()
    candidate = raw.split("/", 1)[1] if "/" in raw else raw
    if candidate:
      check = _run_repo_git(
          repo_root, "show-ref", "--verify", "--quiet", f"refs/heads/{candidate}"
      )
      if check.returncode == 0:
        return candidate

  for fallback in ("main", "master"):
    check = _run_repo_git(
        repo_root, "show-ref", "--verify", "--quiet", f"refs/heads/{fallback}"
    )
    if check.returncode == 0:
      return fallback
  return ""


def inspect_git_branch_state(repo_root: str) -> GitBranchInspection:
  """Inspects Git branch, dirty files, and unique commits read-only.

  Never runs destructive commands or creates Git stashes (SCAR-GIT-0025,
  SCAR-GIT-0031).

  Args:
    repo_root: Workspace directory path to inspect.

  Returns:
    Immutable ``GitBranchInspection`` capturing current branch state.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return GitBranchInspection(is_git_repo=False)

  inside = _run_repo_git(repo_root, "rev-parse", "--is-inside-work-tree")
  if inside.returncode != 0 or (inside.stdout or "").strip().lower() != "true":
    return GitBranchInspection(is_git_repo=False)

  branch_proc = _run_repo_git(repo_root, "branch", "--show-current")
  current_branch = (
      (branch_proc.stdout or "").strip() if branch_proc.returncode == 0 else ""
  )
  default_branch = _detect_local_default_branch(repo_root)

  status_proc = _run_repo_git(repo_root, "status", "--porcelain")
  dirty_files: Tuple[str, ...] = ()
  if status_proc.returncode == 0:
    dirty_files = tuple(
        line.rstrip("\r\n")
        for line in (status_proc.stdout or "").splitlines()
        if line.strip()
    )
  else:
    dirty_files = ("<git status unavailable>",)

  unique_commits = 0
  if current_branch and default_branch and current_branch != default_branch:
    rev_proc = _run_repo_git(
        repo_root, "rev-list", "--count", f"{default_branch}..HEAD"
    )
    raw_count = (rev_proc.stdout or "").strip()
    if rev_proc.returncode == 0 and raw_count.isdigit():
      unique_commits = int(raw_count)
    else:
      unique_commits = -1

  return GitBranchInspection(
      is_git_repo=True,
      current_branch=current_branch,
      default_branch=default_branch,
      dirty_files=dirty_files,
      unique_commits=unique_commits,
      switched_to_default=False,
  )


def _maybe_switch_clean_branch_to_default(
    repo_root: str, inspection: GitBranchInspection
) -> GitBranchInspection:
  """Switches to the default branch only when clean with zero unique commits."""
  if (
      not inspection.is_git_repo
      or not inspection.current_branch
      or not inspection.default_branch
      or inspection.current_branch == inspection.default_branch
      or inspection.dirty_files
      or inspection.unique_commits != 0
  ):
    return inspection

  proc = _run_repo_git(repo_root, "checkout", inspection.default_branch)
  if proc.returncode != 0:
    return inspection

  return GitBranchInspection(
      is_git_repo=True,
      current_branch=inspection.default_branch,
      default_branch=inspection.default_branch,
      dirty_files=(),
      unique_commits=0,
      switched_to_default=True,
  )


def _cleanup_state_artifacts(
    state_dir: str,
    repo_root: str,
    ticket_id: str,
    action: str,
) -> Tuple[List[str], List[str]]:
  """Cleans cards, receipts, and transient files per ``completedCardAction``."""
  from lib.safe_copy import safe_copy_file

  archive_slug = (
      re.sub(r"[^A-Za-z0-9._-]", "_", ticket_id).strip("._") or "unknown"
  )
  removed_files: List[str] = []
  archived_files: List[str] = []

  entries = sorted(os.listdir(state_dir)) if os.path.isdir(state_dir) else []
  card_candidates = [
      fname
      for fname in entries
      if _LEFTOVER_CARD_RE.match(fname) or fname in _CANCEL_RECEIPT_FILES
  ]
  for fname in card_candidates:
    src = os.path.join(state_dir, fname)
    if not os.path.isfile(src):
      continue
    try:
      if action == "archive":
        dst = os.path.join(
            repo_root, ".workflow", "archive", archive_slug, fname
        )
        safe_copy_file(src, dst)
        archived_files.append(fname)
      os.unlink(src)
      removed_files.append(fname)
    except OSError:
      pass

  for transient in _CANCEL_TRANSIENT_FILES:
    t_path = os.path.join(state_dir, transient)
    if os.path.isfile(t_path):
      try:
        os.unlink(t_path)
        if transient not in removed_files:
          removed_files.append(transient)
      except OSError:
        pass

  return removed_files, archived_files


def _release_locks_and_remote_claims(
    repo_root: str,
    ticket_id: str,
    lock_dir: Optional[str],
    cfg: Dict[str, Any],
) -> List[str]:
  """Releases WorkspaceMutex locks and optional Pure Git remote claims."""
  released_tickets: List[str] = []
  if not repo_root or not os.path.isdir(repo_root):
    return released_tickets

  try:
    from lib.workspace_mutex import WorkspaceMutex

    mutex = WorkspaceMutex(repo_root=repo_root, lock_dir=lock_dir)
    if ticket_id and mutex.release(ticket_id):
      released_tickets.append(ticket_id)
    for ws_ticket in mutex.release_workspace(repo_root):
      norm = canonicalize_ticket_id(ws_ticket)
      if norm and norm not in released_tickets:
        released_tickets.append(norm)
  except (ImportError, OSError):
    pass

  try:
    if bool((cfg.get("tracker") or {}).get("enableRemoteClaims", False)):
      from lib.forges.pure_git import PureGitForgeProvider

      forge = PureGitForgeProvider(repo_root=repo_root)
      for candidate_tid in released_tickets or ([ticket_id] if ticket_id else []):
        norm_tid = canonicalize_ticket_id(candidate_tid)
        if norm_tid and forge.remote_claim_ref(norm_tid):
          forge.delete_remote_claim(norm_tid)
  except (ImportError, OSError, subprocess.SubprocessError):
    pass

  return released_tickets


def _reset_idle_terminal_title(repo_root: str) -> None:
  """Resets the terminal title to the idle workspace directory title."""
  if not repo_root or not os.path.isdir(repo_root):
    return
  try:
    from lib.terminal_title import (
        detect_directory_name,
        format_terminal_title,
        is_temporary_directory_name,
        set_terminal_title,
    )

    if is_temporary_directory_name(repo_root):
      return
    dir_name = detect_directory_name(repo_root=repo_root)
    if dir_name and not is_temporary_directory_name(dir_name):
      idle_title = format_terminal_title("", dir_name)
      if idle_title:
        set_terminal_title(title=idle_title, repo_root=repo_root)
  except (ImportError, OSError):
    pass


def _format_cancel_text(
    ticket_id: str,
    previous_target: str,
    reason: str,
    original_branch: str,
    inspection: GitBranchInspection,
    action: str,
    removed_count: int,
) -> str:
  """Builds concise human-readable output lines for ``make cancel``."""
  label = ticket_id or "active ticket"
  lines = [
      f"SUCCESS: Canceled {label} from {previous_target} (status: CANCELED)."
  ]
  if reason:
    lines.append(f"Reason: {reason}")
  lines.append(
      f"Cleaned {removed_count} state artifact(s) (completedCardAction={action}); "
      "CHANGELOG.md and .workflow/history.* left untouched."
  )
  if inspection.is_git_repo:
    if inspection.switched_to_default:
      lines.append(
          f"Git branch: switched from clean zero-commit branch '{original_branch}' "
          f"back to '{inspection.current_branch}'. "
          f"Delete '{original_branch}' manually when no longer needed."
      )
    else:
      branch_name = inspection.current_branch or "HEAD (detached)"
      dirty_count = len(inspection.dirty_files)
      commits_desc = (
          str(inspection.unique_commits)
          if inspection.unique_commits >= 0
          else "unknown"
      )
      lines.append(
          f"Git branch preserved: '{branch_name}' "
          f"(uncommitted changes: {dirty_count}, unique commits: {commits_desc}). "
          "No files or branches were reset or deleted."
      )
  return "\n".join(lines) + "\n"


def run_cancel_ticket_gate(request: CancelTicketRequest) -> CancelGateOutcome:
  """Cancels an active or parked ticket cleanly and restores idle workspace state.

  Args:
    request: Frozen ``CancelTicketRequest`` specifying workspace root, optional
      cancellation reason, and optional lock directory.

  Returns:
    ``CancelGateOutcome`` indicating success with JSON/text summaries or a
    fail-closed ``GateFailure`` when no active or parked ticket exists.
  """
  from lib.gates.incremental_review import cleanup_review_round_refs
  from lib.gates.state_machine import (
      RenderCardSpec,
      _parse_metadata_from_files,
      _resolve_skipped_targets,
      infer_current_target,
      render_next_action_card,
  )

  ws = os.path.abspath(request.repo_root)
  state_dir = os.path.join(ws, ".workflow", "state")
  if not os.path.isdir(state_dir) or not is_ticket_active(state_dir):
    return CancelGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="PROC-0106",
            code="NO_ACTIVE_TICKET_TO_CANCEL",
            trigger="No active or parked ticket exists in .workflow/state/.",
            rejected=(
                "Running make cancel on a clean, completed, or already canceled"
                " workspace."
            ),
            reflex=(
                "Call workflow_get_state to inspect workspace status; start a"
                " new ticket at Target 10 check-intake when ready."
            ),
            target="T00",
        ),
    )

  prior_active = ActiveStateStore(state_dir).load()
  previous_target = (
      prior_active.target
      if prior_active is not None and prior_active.target
      else infer_current_target(state_dir)
  )
  if not previous_target or previous_target == "T00":
    previous_target = "T10"

  meta = _parse_metadata_from_files(state_dir, workspace_dir=ws)
  raw_ticket_id = meta.get("ticket_id", "") or (
      prior_active.ticket_id if prior_active is not None else ""
  )
  ticket_id = canonicalize_ticket_id(raw_ticket_id)
  if ticket_id:
    meta["ticket_id"] = ticket_id

  skipped_targets = (
      prior_active.skipped_targets
      if prior_active is not None and prior_active.skipped_targets
      else _resolve_skipped_targets(state_dir, previous_target, previous_target)
  )
  supervisor_cid = (
      prior_active.supervisor_conversation_id
      if prior_active is not None
      else ""
  )
  clean_reason = " ".join((request.reason or "").split()).strip()

  cfg = resolve_workflow_config(workspace_dir=ws if os.path.isdir(ws) else None)
  action = cfg.get("state", {}).get("completedCardAction", "unlink")

  cleaned_refs: Tuple[str, ...] = ()
  if os.path.isdir(ws):
    try:
      cleaned_refs = cleanup_review_round_refs(
          ws, ticket_id or "", state_dir=state_dir
      )
    except (OSError, subprocess.SubprocessError):
      cleaned_refs = ()

  removed_files, archived_files = _cleanup_state_artifacts(
      state_dir, ws, ticket_id, action
  )

  initial_git = inspect_git_branch_state(ws)
  original_branch = initial_git.current_branch
  final_git = _maybe_switch_clean_branch_to_default(ws, initial_git)
  final_branch = (
      final_git.current_branch
      or meta.get("branch", "")
      or (prior_active.branch if prior_active is not None else "")
      or "HEAD"
  )

  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target=previous_target,
          target_name="cancel",
          previous_target=previous_target,
          status="CANCELED",
          complete=False,
          ticket_id=ticket_id,
          branch=final_branch,
          skipped_targets=skipped_targets,
          cancel_reason=clean_reason,
          supervisor_conversation_id=supervisor_cid,
      )
  )

  released_locks = _release_locks_and_remote_claims(
      ws, ticket_id, request.lock_dir, cfg
  )

  render_next_action_card(
      RenderCardSpec(
          state_dir=state_dir,
          active_target=previous_target,
          previous_target=previous_target,
          workspace_dir=ws,
          complete=False,
          skipped_targets=skipped_targets,
          canceled=True,
          cancel_reason=clean_reason,
      ),
      ticket_meta=meta,
  )

  _reset_idle_terminal_title(ws)

  payload: Dict[str, Any] = {
      "status": "CANCELED",
      "ticketId": ticket_id,
      "previousTarget": previous_target,
      "cancelReason": clean_reason,
      "cardAction": action,
      "removedFiles": removed_files,
      "archivedFiles": archived_files,
      "reviewRefsCleaned": list(cleaned_refs),
      "locksReleased": released_locks,
      "isGitRepo": final_git.is_git_repo,
      "originalBranch": original_branch,
      "branch": final_git.current_branch,
      "defaultBranch": final_git.default_branch,
      "dirtyFiles": list(final_git.dirty_files),
      "dirtyCount": len(final_git.dirty_files),
      "uniqueCommits": final_git.unique_commits,
      "switchedToDefault": final_git.switched_to_default,
  }
  text_output = _format_cancel_text(
      ticket_id=ticket_id,
      previous_target=previous_target,
      reason=clean_reason,
      original_branch=original_branch,
      inspection=final_git,
      action=action,
      removed_count=len(removed_files),
  )
  return CancelGateOutcome(
      ok=True,
      json_payload=payload,
      text_output=text_output,
  )


def dispatch_cancel_gate(script: Any) -> int:
  """Dispatches the ``cancel`` gate subcommand from ``WorkflowGatesScript``.

  Args:
    script: Active ``WorkflowGatesScript`` instance holding parsed CLI state.

  Returns:
    Process exit code (``0`` on success, ``2`` on Vector 4 Reflex failure).
  """
  req = getattr(script, "cancel_request", None) or CancelTicketRequest(
      repo_root=script.repo_root,
      reason=getattr(script, "cancel_reason", ""),
      lock_dir=getattr(script, "lock_dir", None),
  )
  outcome = run_cancel_ticket_gate(req)
  if not outcome.ok and outcome.failure is not None:
    return script._fail_from(outcome.failure, default_target="T00")
  if script.as_json:
    script.stdout.write(json.dumps(outcome.json_payload) + "\n")
  elif outcome.text_output:
    script.stdout.write(outcome.text_output)
  return 0

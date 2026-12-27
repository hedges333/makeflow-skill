"""Pre-Target-50 commit-and-rebase sync gate orchestration (GH-425).

Coordinates ``prepare-sync`` and ``complete-sync`` transitions so agents
encountering ``UPSTREAM_MAIN_CONFLICT`` or overlapping dirty trees at Target 20,
Target 30, Target 40, Target 42, or Target 45 can persist pending blocker or
NBO actions, authorize an operator-approved ``wip(sync):`` checkpoint commit
and native Git rebase, verify clean conflict resolution, and route cleanly back
to Target 20 or Target 30.
"""

from dataclasses import dataclass, field
import json
import os
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from lib.approval_state import ApprovalStateStore
from lib.gates.main_sync import (
    _run_repo_git,
    fetch_and_inspect_main_sync,
    inspect_main_sync,
)
from lib.reflex import GateFailure
from lib.state_reports import load_critic_review
from lib.sync_state import (
    PRE_T50_SYNC_TARGETS,
    VALID_RETURN_TARGETS,
    PendingReviewAction,
    SyncCheckpointState,
    SyncStateStore,
    _utc_now_iso,
    find_wip_sync_commits,
    format_default_checkpoint_message,
)

GitRunner = Callable[..., subprocess.CompletedProcess]

_UNMERGED_STATUS_CODES = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})


@dataclass(frozen=True)
class PrepareSyncRequest:
  """Inputs for ``run_prepare_sync_gate``.

  Attributes:
    repo_root: Workspace Git repository root directory.
    return_target: Requested post-sync target (``"T20"``, ``"T30"``, or target
      goal name; defaults to ``"T30"``).
    actions_json: Optional JSON array string of pending review action objects.
    actions_file: Optional path to a JSON file containing pending review
      actions.
    upstream_ref: Optional explicit upstream ref override.
    no_fetch: When True, inspects local remote-tracking refs without running
      ``git fetch``.
  """

  repo_root: str
  return_target: str = ""
  actions_json: str = ""
  actions_file: str = ""
  upstream_ref: str = ""
  no_fetch: bool = False


@dataclass(frozen=True)
class CompleteSyncRequest:
  """Inputs for ``run_complete_sync_gate``.

  Attributes:
    repo_root: Workspace Git repository root directory.
    return_target: Optional override for post-sync target (``"T20"`` or
      ``"T30"``; defaults to the stored ``return_target``).
    approved: True when the operator passed ``APPROVED=1`` (required when
      exiting pause gate ``T42 -> T30``).
    no_fetch: When True, skips ``git fetch`` during target transition sync
      checks.
    transcript_path: Optional transcript JSONL path forwarded to turn-boundary
      verification when exiting a pause gate.
  """

  repo_root: str
  return_target: str = ""
  approved: bool = False
  no_fetch: bool = False
  transcript_path: str = ""


@dataclass(frozen=True)
class SyncGateOutcome:
  """Structured outcome returned by ``prepare-sync`` and ``complete-sync`` gates.

  Attributes:
    ok: True when the sync gate succeeded; False when blocked.
    text_output: Human-readable status summary for CLI text output.
    json_payload: Structured dictionary emitted when ``--json`` is set.
    failure: Populated ``GateFailure`` when ``ok`` is False, otherwise None.
  """

  ok: bool
  text_output: str = ""
  json_payload: Dict[str, Any] = field(default_factory=dict)
  failure: Optional[GateFailure] = None


def _normalize_return_target(raw_target: str, default: str = "T30") -> str:
  """Normalizes a return target identifier or goal name to ``T20`` or ``T30``."""
  from lib.gates.state_machine import TARGET_NAME_TO_ID

  cleaned = (raw_target or "").strip()
  if not cleaned:
    return default
  mapped = TARGET_NAME_TO_ID.get(cleaned.lower(), cleaned.upper())
  return mapped


def _parse_explicit_actions(
    actions_json: str, actions_file: str, repo_root: str
) -> Tuple[Optional[Tuple[PendingReviewAction, ...]], Optional[str]]:
  """Parses explicit pending actions from JSON string or file path."""
  raw_text = (actions_json or "").strip()
  if not raw_text and (actions_file or "").strip():
    file_path = actions_file.strip()
    abs_path = (
        file_path
        if os.path.isabs(file_path)
        else os.path.join(repo_root, file_path)
    )
    if not os.path.isfile(abs_path):
      return None, f"Actions file not found: '{actions_file}'."
    try:
      with open(abs_path, "r", encoding="utf-8") as fh:
        raw_text = fh.read().strip()
    except OSError as exc:
      return None, f"Failed to read actions file '{actions_file}': {exc}"

  if not raw_text:
    return None, None

  try:
    parsed = json.loads(raw_text)
  except (json.JSONDecodeError, ValueError) as exc:
    return None, f"Invalid pending actions JSON: {exc}"

  if not isinstance(parsed, list):
    return None, "Pending actions JSON must be a JSON list of action objects."

  actions: List[PendingReviewAction] = []
  for idx, item in enumerate(parsed, start=1):
    if isinstance(item, str) and item.strip():
      actions.append(
          PendingReviewAction(
              id=f"ACTION-{idx}", kind="nbo", summary=item.strip()
          )
      )
      continue
    action = PendingReviewAction.from_dict(item)
    if action is None:
      return (
          None,
          f"Invalid pending action entry at index {idx - 1}: requires non-empty 'summary'.",
      )
    actions.append(action)
  return tuple(actions), None


def _extract_actions_from_critic_review(
    state_dir: str,
) -> Tuple[PendingReviewAction, ...]:
  """Extracts active blockers and non-dismissed NBOs from ``40_critic_review.json``."""
  review = load_critic_review(state_dir)
  if not isinstance(review, dict):
    return ()
  raw_round = review.get("round")
  round_num = (
      raw_round
      if isinstance(raw_round, int) and not isinstance(raw_round, bool) and raw_round > 0
      else 0
  )
  actions: List[PendingReviewAction] = []
  for idx, blocker in enumerate(review.get("blockers") or (), start=1):
    if not isinstance(blocker, dict):
      continue
    bid = str(blocker.get("id") or f"BLOCKER-{idx}").strip()
    summary = str(
        blocker.get("wound")
        or blocker.get("summary")
        or blocker.get("diagnostic_invariant")
        or ""
    ).strip()
    recommended = str(blocker.get("diagnostic_invariant") or "").strip()
    if summary:
      actions.append(
          PendingReviewAction(
              id=bid,
              kind="blocker",
              summary=summary,
              recommended_action=recommended,
              source_round=round_num,
          )
      )
  for idx, nbo in enumerate(
      review.get("non_blocking_observations") or (), start=1
  ):
    if not isinstance(nbo, dict):
      continue
    disposition = str(nbo.get("disposition") or "").strip().lower()
    if disposition in ("dismissed", "skip", "skipped"):
      continue
    nid = str(nbo.get("id") or f"NBO-{idx}").strip()
    summary = str(nbo.get("summary") or "").strip()
    recommended = str(nbo.get("recommended_action") or "").strip()
    if summary:
      actions.append(
          PendingReviewAction(
              id=nid,
              kind="nbo",
              summary=summary,
              recommended_action=recommended,
              source_round=round_num,
          )
      )
  return tuple(actions)


def _check_git_rebase_or_merge_in_progress(
    repo_root: str, run_git: GitRunner
) -> Optional[str]:
  """Returns an in-progress Git state label if rebase or merge markers exist."""
  for git_subpath, label in (
      ("rebase-merge", "git rebase"),
      ("rebase-apply", "git rebase"),
      ("MERGE_HEAD", "git merge"),
  ):
    proc = run_git("rev-parse", "--git-path", git_subpath)
    if proc.returncode != 0:
      continue
    raw_path = (proc.stdout or "").strip()
    if not raw_path:
      continue
    abs_path = (
        raw_path
        if os.path.isabs(raw_path)
        else os.path.join(repo_root, raw_path)
    )
    if os.path.exists(abs_path):
      return label
  return None


def _list_unmerged_conflict_paths(
    run_git: GitRunner,
) -> Tuple[List[str], Optional[str]]:
  """Returns ``(unmerged_paths, error_message)`` from ``git status --porcelain``."""
  proc = run_git("status", "--porcelain")
  if proc.returncode != 0:
    detail = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
    return [], f"git status --porcelain failed: {detail}"
  unmerged: List[str] = []
  for line in (proc.stdout or "").splitlines():
    if len(line) < 4:
      continue
    code = line[:2]
    if code in _UNMERGED_STATUS_CODES or "U" in code:
      unmerged.append(line[3:].strip())
  return sorted(unmerged), None


def run_prepare_sync_gate(
    req: PrepareSyncRequest,
) -> SyncGateOutcome:
  """Persists pending review actions and primes pre-Target-50 checkpoint sync mode.

  Verifies the active target is one of ``T20``, ``T30``, ``T40``, ``T42``, or
  ``T45``, captures explicit or review-derived pending blocker/NBO actions,
  inspects upstream sync conflicts, and writes
  ``.workflow/state/pending_review_actions.json`` with ``active=True`` so
  ``PreToolUse`` permits operator-approved ``wip(sync):`` checkpoint commits
  under ``force_ask``.

  Args:
    req: ``PrepareSyncRequest`` describing workspace, return target, and
      optional pending action inputs.

  Returns:
    ``SyncGateOutcome`` indicating pass with instructions or structured
    ``GateFailure``.
  """
  from lib.gates.state_machine import infer_current_target

  state_dir = os.path.join(req.repo_root, ".workflow", "state")
  current = infer_current_target(state_dir)
  if current not in PRE_T50_SYNC_TARGETS:
    allowed = ", ".join(sorted(PRE_T50_SYNC_TARGETS))
    return SyncGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="SYNC_PREPARE_INVALID_TARGET",
            trigger=(
                f"Cannot prepare pre-Target-50 sync checkpoint from active"
                f" target '{current}'."
            ),
            rejected=(
                "Enabling pre-Target-50 wip(sync): checkpoint commits outside"
                f" pre-Target-50 targets ({allowed})."
            ),
            reflex=(
                f"Run prepare-sync only at {allowed}. For Target 60 rebase or"
                " open-PR forward merge, follow 06_clean_commit_and_pr.md."
            ),
            target=current or "T30",
        ),
    )

  default_return = "T20" if current == "T20" else "T30"
  return_target = _normalize_return_target(
      req.return_target, default=default_return
  )
  if return_target not in VALID_RETURN_TARGETS:
    return SyncGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="INVALID_SYNC_RETURN_TARGET",
            trigger=f"Unsupported sync return target '{req.return_target}'.",
            rejected=(
                "Routing pre-Target-50 conflict sync to a target other than"
                " T20 or T30."
            ),
            reflex="Pass RETURN_TO=T20 (plan revision) or RETURN_TO=T30 (TDD remediation).",
            target=current,
        ),
    )

  explicit_actions, action_err = _parse_explicit_actions(
      req.actions_json, req.actions_file, req.repo_root
  )
  if action_err is not None:
    return SyncGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="ARCH-0010",
            code="INVALID_PENDING_REVIEW_ACTIONS",
            trigger=action_err,
            rejected="Persisting malformed pending review actions JSON.",
            reflex=(
                "Pass a valid JSON list of action objects via --actions-json /"
                " ACTIONS_JSON or --actions-file / ACTIONS_FILE."
            ),
            target=current,
        ),
    )

  store = SyncStateStore(state_dir)
  existing = store.load()
  if explicit_actions is not None:
    actions = explicit_actions
  else:
    review_actions = _extract_actions_from_critic_review(state_dir)
    if review_actions:
      actions = review_actions
    elif existing is not None and existing.pending_actions:
      actions = existing.pending_actions
    else:
      actions = ()

  sync_info = (
      inspect_main_sync(req.repo_root)
      if req.no_fetch
      else fetch_and_inspect_main_sync(req.repo_root)
  )
  upstream_ref = (
      (req.upstream_ref or "").strip()
      or str(sync_info.get("upstream_ref") or "").strip()
      or "origin/main"
  )
  conflicting_files = tuple(sync_info.get("conflicting_files") or ())
  prior_commits = existing.checkpoint_commits if existing is not None else ()

  record = SyncCheckpointState(
      active=True,
      source_target=current,
      return_target=return_target,
      upstream_ref=upstream_ref,
      conflicting_files=conflicting_files,
      checkpoint_commits=prior_commits,
      pending_actions=actions,
      prepared_at=_utc_now_iso(),
      completed_at="",
  )
  store.save(record)

  default_msg = format_default_checkpoint_message(
      current, return_target, upstream_ref
  )
  payload = {
      "ok": True,
      "stateFile": store.path,
      "checkpointMessage": default_msg,
      **record.summary_dict(),
  }
  approval_arg = (
      " APPROVED=1"
      if (current, return_target) in (("T20", "T30"), ("T42", "T30"))
      else ""
  )
  text = (
      f"SUCCESS: Pre-Target-50 sync prepared from {current} (returning to"
      f" {return_target}; {len(actions)} pending action(s) saved to"
      f" {store.path}). Next: stage edits, run operator-approved"
      f" 'git commit -m \"{default_msg}\"', run operator-approved"
      f" 'git rebase {upstream_ref}', resolve conflicts natively, and run"
      f" 'make -f .workflow/state/Makefile complete-sync"
      f" RETURN_TO={return_target}{approval_arg}'.\n"
  )
  return SyncGateOutcome(ok=True, text_output=text, json_payload=payload)


def run_complete_sync_gate(
    req: CompleteSyncRequest,
    *,
    git_runner: Optional[GitRunner] = None,
) -> SyncGateOutcome:
  """Verifies completed native rebase and routes back to Target 20 or Target 30.

  Requires an active ``pending_review_actions.json`` checkpoint, verifies no
  Git rebase or unmerged conflict remains, records detected ``wip(sync):``
  commit SHAs, clears the active checkpoint flag while preserving pending
  review actions, and transitions the workflow state machine cleanly to
  ``T20`` or ``T30``.

  Args:
    req: ``CompleteSyncRequest`` describing workspace, optional return target
      override, approval flag, and fetch behavior.
    git_runner: Optional injectable Git runner for hermetic testing.

  Returns:
    ``SyncGateOutcome`` indicating pass with summary or structured
    ``GateFailure``.
  """
  state_dir = os.path.join(req.repo_root, ".workflow", "state")
  store = SyncStateStore(state_dir)
  existing = store.load()
  if existing is None or not existing.active:
    return SyncGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="SYNC_NOT_ACTIVE",
            trigger="No active pre-Target-50 sync checkpoint exists in pending_review_actions.json.",
            rejected="Completing a pre-Target-50 sync without first running prepare-sync.",
            reflex="Run 'make -f .workflow/state/Makefile prepare-sync' before checkpointing and rebasing.",
            target="T30",
        ),
    )

  dest_target = _normalize_return_target(
      req.return_target, default=existing.return_target or "T30"
  )
  if dest_target not in VALID_RETURN_TARGETS:
    return SyncGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="INVALID_SYNC_RETURN_TARGET",
            trigger=f"Unsupported sync return target '{req.return_target}'.",
            rejected="Routing completed sync to a target other than T20 or T30.",
            reflex="Pass RETURN_TO=T20 or RETURN_TO=T30 to complete-sync.",
            target=existing.source_target or "T30",
        ),
    )

  run_git = (
      git_runner
      if git_runner is not None
      else (lambda *args: _run_repo_git(req.repo_root, *args, timeout=15))
  )

  in_progress = _check_git_rebase_or_merge_in_progress(req.repo_root, run_git)
  if in_progress is not None:
    return SyncGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="REBASE_IN_PROGRESS",
            trigger=f"An unfinished {in_progress} operation is still active in {req.repo_root}.",
            rejected="Completing pre-Target-50 sync before native Git rebase finishes.",
            reflex=(
                "Resolve all conflict markers, stage resolved files with"
                " 'git add', run 'git rebase --continue', and re-run"
                " 'make -f .workflow/state/Makefile complete-sync'."
            ),
            target=existing.source_target or "T30",
        ),
    )

  unmerged, status_err = _list_unmerged_conflict_paths(run_git)
  if status_err is not None:
    return SyncGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="GIT_STATUS_CHECK_FAILED",
            trigger=status_err,
            rejected="Completing pre-Target-50 sync when Git working-tree status cannot be inspected.",
            reflex=(
                "Verify the Git repository and index state, resolve any Git"
                " errors, and re-run complete-sync."
            ),
            target=existing.source_target or "T30",
        ),
    )
  if unmerged:
    return SyncGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="UNRESOLVED_MERGE_CONFLICTS",
            trigger=f"Unmerged conflict paths remain: {', '.join(unmerged)}.",
            rejected="Completing pre-Target-50 sync while unmerged Git conflict entries exist.",
            reflex=(
                "Resolve all conflict markers in the listed files, stage them"
                " with 'git add', and re-run complete-sync."
            ),
            target=existing.source_target or "T30",
        ),
    )

  detected_wip = find_wip_sync_commits(
      req.repo_root,
      base_ref=existing.upstream_ref,
      recorded_shas=existing.checkpoint_commits,
      git_runner=run_git,
  )
  merged_shas: List[str] = list(existing.checkpoint_commits)
  for sha, _ in detected_wip:
    if sha not in merged_shas:
      merged_shas.append(sha)

  completed_state = SyncCheckpointState(
      active=False,
      source_target=existing.source_target,
      return_target=dest_target,
      upstream_ref=existing.upstream_ref,
      conflicting_files=existing.conflicting_files,
      checkpoint_commits=tuple(merged_shas),
      pending_actions=existing.pending_actions,
      prepared_at=existing.prepared_at,
      completed_at=_utc_now_iso(),
  )
  store.save(completed_state)

  from lib.gates.state_machine import (
      advance_workflow_target_outcome,
      infer_current_target,
      restore_session_state,
  )

  current = infer_current_target(state_dir)
  if current == dest_target:
    ApprovalStateStore(state_dir).clear_review_approval()
    restore_session_state(state_dir, workspace_dir=req.repo_root)
    transition_msg = f"Remained at {dest_target} with stale review approval cleared."
  else:
    ev: Dict[str, Any] = {}
    if req.no_fetch:
      ev["skipMainFetch"] = True
    if req.transcript_path:
      ev["transcriptPath"] = req.transcript_path
    if (current, dest_target) == ("T42", "T30") and req.approved:
      ev["humanBlockerTriageApproved"] = True
    elif (current, dest_target) == ("T20", "T30") and req.approved:
      ev["humanPlanApproved"] = True
    outcome = advance_workflow_target_outcome(
        current,
        dest_target,
        evidence=ev,
        workspace_dir=req.repo_root,
        state_dir=state_dir,
    )
    if not outcome.ok:
      # Roll back active=True so the operator can retry complete-sync cleanly.
      store.save(existing)
      return SyncGateOutcome(
          ok=False,
          failure=outcome.failure
          or GateFailure(
              scar_id="ARCH-0006",
              code="SYNC_ROUTE_TRANSITION_FAILED",
              trigger=outcome.message,
              rejected=f"Routing completed sync from {current} to {dest_target}.",
              reflex=(
                  "Resolve the reported transition prerequisite and re-run"
                  " 'make -f .workflow/state/Makefile complete-sync'."
              ),
              target=dest_target,
          ),
      )
    transition_msg = outcome.message

  wip_note = (
      f" Detected {len(detected_wip)} temporary wip(sync): checkpoint commit(s)"
      " that must be amended or soft-reset squashed at Target 50 before push."
      if detected_wip
      else ""
  )
  actions_note = (
      f" Preserved {len(completed_state.pending_actions)} pending review"
      " action(s) in .workflow/state/pending_review_actions.json."
      if completed_state.pending_actions
      else ""
  )
  payload = {
      "ok": True,
      "previousTarget": current,
      "activeTarget": dest_target,
      "transitionMessage": transition_msg,
      "wipCommitsDetected": [
          {"sha": sha, "subject": subj} for sha, subj in detected_wip
      ],
      **completed_state.summary_dict(),
  }
  text = (
      f"SUCCESS: Pre-Target-50 sync completed ({current} -> {dest_target})."
      f"{actions_note}{wip_note} After finishing edits, run verify-regression,"
      " re-lock approved_tree.txt, and run a fresh Target 40 review.\n"
  )
  return SyncGateOutcome(ok=True, text_output=text, json_payload=payload)


def emit_sync_gate_outcome(
    script: Any,
    outcome: SyncGateOutcome,
    *,
    gate_name: str,
    default_target: str,
) -> int:
  """Emits JSON or text output for a sync gate outcome via a WorkflowGatesScript facade.

  Args:
    script: ``WorkflowGatesScript`` instance providing ``_fail_from``,
      ``_fail``, ``as_json``, and ``stdout``.
    outcome: ``SyncGateOutcome`` returned by ``run_prepare_sync_gate`` or
      ``run_complete_sync_gate``.
    gate_name: Canonical gate name for reference manual breadcrumbs.
    default_target: Default target ID used when failing closed.

  Returns:
    Process exit code (0 on success, 2 on Vector 4 Reflex failure).
  """
  from lib.reference_manuals import resolve_gate_breadcrumbs

  if not outcome.ok:
    if outcome.failure is not None:
      return script._fail_from(outcome.failure, default_target=default_target)
    return script._fail(
        "GIT-0020",
        "SYNC_GATE_FAILED",
        f"Sync gate '{gate_name}' failed without a structured GateFailure.",
        f"Returning exit 0 when sync gate '{gate_name}' reported ok=False.",
        "Inspect .workflow/state/pending_review_actions.json and retry.",
        target=default_target,
    )
  bc = resolve_gate_breadcrumbs(gate_name)
  if script.as_json:
    script.stdout.write(
        json.dumps({**outcome.json_payload, **bc.to_dict()}) + "\n"
    )
  else:
    line = outcome.text_output.rstrip("\n")
    script.stdout.write(f"{line} {bc.format_inline()}\n")
  return 0


def dispatch_sync_gate(script: Any) -> int:
  """Dispatches ``prepare-sync`` or ``complete-sync`` from a WorkflowGatesScript facade.

  Args:
    script: ``WorkflowGatesScript`` instance with ``gate`` set to
      ``"prepare-sync"`` or ``"complete-sync"``.

  Returns:
    Process exit code (0 on pass, 2 on Vector 4 Reflex failure).
  """
  if script.gate == "prepare-sync":
    req = script.prepare_sync_request or PrepareSyncRequest(
        repo_root=script.repo_root, no_fetch=script.no_fetch
    )
    return emit_sync_gate_outcome(
        script,
        run_prepare_sync_gate(req),
        gate_name="prepare-sync",
        default_target="T60",
    )
  req = script.complete_sync_request or CompleteSyncRequest(
      repo_root=script.repo_root, no_fetch=script.no_fetch
  )
  return emit_sync_gate_outcome(
      script,
      run_complete_sync_gate(req),
      gate_name="complete-sync",
      default_target="T30",
  )

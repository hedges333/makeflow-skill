"""Per-ticket Target 50 Post-Commit Autopilot gate helpers (GH-590).

Provides immutable request and outcome value objects, CLI gate handlers for
``arm-autopilot`` and ``disarm-autopilot``, and fail-closed disarm helpers
shared across commit, upstream sync, review promotion, CI polling, and stage
report gates. Top-level imports stay strictly inside ``CORE_GOVERNANCE_FILES``
to preserve zero-allowlist AST import closure (SCAR-ARCH-0008).
"""

from dataclasses import dataclass, field
import json
import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

from lib.active_state import ActiveStateStore
from lib.approval_state import ApprovalStateStore
from lib.config.defaults import (
    DEFAULT_CI_HUMAN_COMMENT_POLICY,
    PLUGIN_ROOT,
    VALID_CI_HUMAN_COMMENT_POLICIES,
)
from lib.reflex import GateFailure
from lib.ticket_state import TicketStateStore, canonicalize_ticket_id

_FAILING_CHECK_STATUSES = frozenset({
    "FAIL",
    "FAILED",
    "FAILING",
    "FAILURE",
    "ERROR",
    "TIMED_OUT",
    "CANCELLED",
})


@dataclass(frozen=True)
class ArmAutopilotRequest:
  """Typed request payload for ``run_arm_autopilot_gate``.

  Attributes:
    repo_root: Workspace Git repository root directory.
    transcript_path: Optional explicit session transcript JSONL path.
  """

  repo_root: str
  transcript_path: str = ""


@dataclass(frozen=True)
class DisarmAutopilotRequest:
  """Typed request payload for ``run_disarm_autopilot_gate``.

  Attributes:
    repo_root: Workspace Git repository root directory.
    reason: Human-readable reason explaining why autopilot was disarmed.
  """

  repo_root: str
  reason: str = "Autopilot disarmed by operator or fail-closed guard."


@dataclass(frozen=True)
class AutopilotCommitPushRequest:
  """Typed request payload for ``autopilot-commit-push`` (GH-914).

  Attributes:
    repo_root: Workspace Git repository root directory.
    commit_msg_file: Optional override path for the approved commit message.
    no_fetch: When True, skip remote fetch during upstream sync check.
    transcript_path: Optional active session transcript JSONL path.
  """

  repo_root: str
  commit_msg_file: Optional[str] = None
  no_fetch: bool = False
  transcript_path: str = ""


@dataclass(frozen=True)
class AutopilotLandRequest:
  """Typed request payload for ``autopilot-land`` (GH-914).

  Attributes:
    repo_root: Workspace Git repository root directory.
    pr_number: Optional explicit pull request or merge request number.
    branch: Optional explicit feature branch override.
    no_fetch: When True, skip upstream fetch on state transitions.
    transcript_path: Optional active session transcript JSONL path.
  """

  repo_root: str
  pr_number: Optional[int] = None
  branch: str = ""
  no_fetch: bool = False
  transcript_path: str = ""


@dataclass(frozen=True)
class AutopilotFinalizeRequest:
  """Typed request payload for ``autopilot-finalize`` (GH-914).

  Attributes:
    repo_root: Workspace Git repository root directory.
    ticket: Optional explicit ticket identifier override.
    lock_dir: Optional override directory for ``WorkspaceMutex`` locks.
    transcript_path: Optional active session transcript JSONL path.
  """

  repo_root: str
  ticket: Optional[str] = None
  lock_dir: Optional[str] = None
  transcript_path: str = ""


def format_autopilot_runbook(
    ticket_id: str = "", plugin_root: str = ""
) -> str:
  """Builds the compact 17-line Post-Commit Autopilot runbook printed on arm.

  Args:
    ticket_id: Optional active canonical ticket identifier.
    plugin_root: Optional plugin installation root path for Makeflow CLI scripts.

  Returns:
    Compact multi-line runbook string sufficient to drive ``T50`` through
    ``T90`` after ``/compact`` without reloading full reference manuals.
  """
  eff_ticket = (ticket_id or "").strip() or "<ID>"
  eff_plugin = (plugin_root or PLUGIN_ROOT).rstrip("/")
  return "\n".join([
      f"Post-Commit Autopilot Runbook ({eff_ticket}, T50 -> T90):",
      "1. Commit and push (T50 -> T60/T70): make -f .workflow/state/Makefile autopilot-commit-push",
      "2. Open PR (hosted only): gh pr create --title \"<title>\" --body-file <file> (GitLab: glab mr create)",
      "3. Advance to T70: make -f .workflow/state/Makefile bot-quiescence APPROVED=1",
      f"4. Watch CI async and yield: python3 {eff_plugin}/scripts/wait_ci.py --pr <PR> --repo-root . --expected-branch <branch> --max-wait-seconds 900",
      "5. Persist triage: MCP workflow_submit_report(reportType=\"bot_triage\", payload=...) with ready_to_land: true",
      "6. Land, sync HEAD, enter T90: make -f .workflow/state/Makefile autopilot-land PR=<PR>",
      "7. Update history ledger (omit --issue-url/--pr-*/--closes-issue for LOCAL-<N>):",
      f"   python3 {eff_plugin}/scripts/history_ledger.py add --id {eff_ticket} --issue-url <URL> --title \"<title>\" --request \"<req>\" --branch <branch> --subprojects <subs> --started-at <ISO> --completed-at <ISO> --commit-sha <SHA> --pr-number <PR> --pr-url <URL> --closes-issue --tests-added <N>",
      "8. Update changelog under Unreleased:",
      f"   python3 {eff_plugin}/scripts/changelog.py add --file CHANGELOG.md --ticket {eff_ticket} --section <Added|Changed|Fixed> --summary \"<summary>\"",
      "9. Seal Target 90 closeout (updates session_audit in history.json):",
      f"   python3 {eff_plugin}/scripts/scar_miner.py closeout --workspace . --autopilot --update-history",
      "10. Post ticket closure comment BEFORE finalize cleans .workflow/state/:",
      f"    GitHub: gh issue comment <number> --body-file <file> | Local: python3 {eff_plugin}/scripts/local_tickets.py close --ticket {eff_ticket} --comment-file <file>",
      "11. Validate, push ledger, release lock, finish: make -f .workflow/state/Makefile autopilot-finalize",
      "12. Any sub-step failure disarms autopilot fail-closed and prints the exact recovery command.",
  ])


@dataclass(frozen=True)
class AutopilotGateOutcome:
  """Structured outcome returned by ``arm-autopilot`` and ``disarm-autopilot``.

  Attributes:
    ok: True when the gate succeeded (exit 0); False on fail-closed denial.
    json_payload: Structured dictionary emitted when ``--json`` is requested.
    text_output: Human-readable summary line emitted in text mode.
    failure: Populated ``GateFailure`` when ``ok`` is False; ``None`` otherwise.
  """

  ok: bool
  json_payload: Dict[str, Any] = field(default_factory=dict)
  text_output: str = ""
  failure: Optional[GateFailure] = None


def resolve_active_ticket_id(state_dir: str) -> str:
  """Resolves the canonical active ticket identifier from ``state_dir``.

  Args:
    state_dir: Path to ``.workflow/state``.

  Returns:
    Canonical ticket ID string (for example ``"GH-590"``), or empty string when
    absent.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return ""
  ticket = TicketStateStore(state_dir).load()
  if ticket is not None and ticket.ticket_id:
    return canonicalize_ticket_id(ticket.ticket_id)
  active = ActiveStateStore(state_dir).load()
  if active is not None and not active.is_terminal() and active.ticket_id:
    return canonicalize_ticket_id(active.ticket_id)
  return ""


def disarm_autopilot_if_armed(state_dir: str, reason: str) -> bool:
  """Atomically disarms post-commit autopilot when currently armed.

  Acts as a safe no-op when ``state_dir`` does not exist or autopilot is not
  currently armed.

  Args:
    state_dir: Path to ``.workflow/state``.
    reason: Concrete fail-closed halt reason to persist in ``approvals.json``.

  Returns:
    True if an armed autopilot record was disarmed, otherwise False.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return False
  store = ApprovalStateStore(state_dir)
  current = store.load()
  if not current.has_armed_autopilot():
    return False
  store.disarm_autopilot(reason)
  return True


def disarm_autopilot_on_sync_conflict(
    repo_root: str,
    sync: Mapping[str, Any],
    integration_mode: str = "rebase",
) -> bool:
  """Disarms armed autopilot fail-closed when an upstream sync conflict is non-mechanical.

  Args:
    repo_root: Workspace Git repository root directory.
    sync: Upstream sync inspection payload from ``inspect_main_sync``.
    integration_mode: Target Git integration mode (``"rebase"`` or ``"merge"``).

  Returns:
    True when an armed autopilot record was disarmed, otherwise False.
  """
  if not isinstance(sync, Mapping) or sync.get("status") != "CONFLICT":
    return False
  from lib.gates.main_sync import (
      classify_autopilot_rebase_conflicts,
      load_configured_deterministic_artifacts,
  )

  conflicts = sync.get("conflicting_files") or ()
  auto_cls = classify_autopilot_rebase_conflicts(
      conflicts, load_configured_deterministic_artifacts(repo_root)
  )
  if not auto_cls.is_mechanical or integration_mode == "merge":
    files_list = list(auto_cls.complex_files or conflicts)
    return disarm_autopilot_if_armed(
        os.path.join(os.path.abspath(repo_root), ".workflow", "state"),
        f"Upstream conflict in {files_list}.",
    )
  return False


def _has_verified_t70_remediation(state_dir: str) -> bool:
  """Returns True when ``active_target.json`` proves a prior post-T70 remediation.

  Fails closed (returns False) when ``state_dir`` is missing, unreadable,
  completed, or records zero post-Target-70 remediation bounces.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return False
  active = ActiveStateStore(state_dir).load()
  if active is None or active.is_terminal():
    return False
  return active.t70_remediation_bounces >= 1


def check_bot_triage_autopilot_halt(
    state_dir: str,
    payload: Mapping[str, Any],
    *,
    persist_disarm: bool = True,
) -> Optional[str]:
  """Evaluates a normalized ``bot_triage`` payload for autopilot halt triggers.

  Disarms autopilot fail-closed if CI failed, any check reported a failing
  status, ``session_status == "REMEDIATION_REQUIRED"``, reviewer changes were
  requested, any unresolved non-``Acknowledge`` finding exists, or any
  ``action == "Accept"`` finding exists without verified post-Target-70
  remediation (``resolved is True``, ``ci_status == "PASSING"``,
  ``quiescence_satisfied is True``, ``ready_to_land is True``, and
  ``t70RemediationBounces >= 1`` in ``active_target.json``).

  Args:
    state_dir: Path to ``.workflow/state``.
    payload: Validated ``70_bot_triage.json`` payload mapping.
    persist_disarm: When True (default), persists disarm state to
      ``approvals.json``. Pass False for speculative ``readOnly`` probes.

  Returns:
    Concrete halt reason string when a halt trigger fires, or ``None`` when
    clean.
  """
  if not isinstance(payload, Mapping):
    return None
  reason: Optional[str] = None
  ci_status = str(payload.get("ci_status") or "").strip().upper()
  session_status = str(payload.get("session_status") or "").strip().upper()
  if ci_status == "FAILING":
    reason = "CI check failed at Target 70 (ci_status=FAILING)."
  elif session_status == "REMEDIATION_REQUIRED":
    reason = "Target 70 reported REMEDIATION_REQUIRED."

  if reason is None:
    checks = payload.get("checks") or ()
    for chk in checks:
      if not isinstance(chk, Mapping):
        continue
      chk_status = str(chk.get("status") or "").strip().upper()
      if chk_status in _FAILING_CHECK_STATUSES:
        chk_name = str(chk.get("name") or "check").strip()
        reason = f"CI check '{chk_name}' failed at Target 70 ({chk_status})."
        break

  if reason is None:
    parking = payload.get("parking")
    if isinstance(parking, Mapping):
      rev_dec = str(parking.get("review_decision") or "").strip().upper()
      changes_by = parking.get("changes_requested_by") or ()
      if rev_dec == "CHANGES_REQUESTED" or bool(changes_by):
        reason = "Reviewer requested changes at Target 70 (CHANGES_REQUESTED)."

  if reason is None:
    findings = payload.get("findings") or ()
    quiescence_ok = payload.get("quiescence_satisfied") is True
    ready_to_land = payload.get("ready_to_land") is True
    verified_remediation: Optional[bool] = None
    for item in findings:
      if not isinstance(item, Mapping):
        continue
      action = str(item.get("action") or "").strip()
      resolved = item.get("resolved") is True
      if action == "Accept":
        summary = str(item.get("summary") or "actionable finding").strip()
        if not resolved:
          reason = (
              f"Review bot posted actionable finding at Target 70: {summary}"
          )
          break
        if verified_remediation is None:
          verified_remediation = _has_verified_t70_remediation(state_dir)
        if not verified_remediation:
          reason = (
              "Review bot posted actionable finding at Target 70 without"
              f" verified prior remediation: {summary}"
          )
          break
        if ci_status != "PASSING":
          reason = (
              "Review bot posted resolved Accept finding while CI is not"
              f" PASSING ({ci_status or 'UNKNOWN'}): {summary}"
          )
          break
        if not quiescence_ok:
          reason = (
              "Review bot posted resolved Accept finding before quiescence"
              f" completed: {summary}"
          )
          break
        if not ready_to_land:
          reason = (
              "Review bot posted resolved Accept finding with ready_to_land"
              f" false: {summary}"
          )
          break
        continue
      if action != "Acknowledge" and not resolved:
        summary = str(item.get("summary") or "unresolved finding").strip()
        reason = f"Unresolved review finding at Target 70 ({action}): {summary}"
        break

  if reason is not None and state_dir and persist_disarm:
    disarm_autopilot_if_armed(state_dir, reason)
  return reason


def check_poll_ci_autopilot_halt(
    state_dir: str,
    poll_result: Mapping[str, Any],
    *,
    persist_disarm: bool = True,
) -> Optional[str]:
  """Evaluates a ``poll_ci_status`` result for autopilot halt triggers.

  Disarms autopilot fail-closed when CI fails, GitHub API polling errors,
  ``sessionStatus`` is ``REMEDIATION_REQUIRED``, ``PR_CLOSED``, or ``ERROR``,
  reviewers request changes, or unreviewed human PR comments exist under
  ``humanCommentPolicy="triage"`` (including unrecognized policy values).

  Args:
    state_dir: Path to ``.workflow/state``.
    poll_result: Dictionary returned by ``poll_ci_status()``.
    persist_disarm: When True (default), persists disarm state to
      ``approvals.json``.

  Returns:
    Concrete halt reason string when a halt trigger fires, or ``None`` when
    polling is clean or still pending.
  """
  if not isinstance(poll_result, Mapping):
    return None
  reason: Optional[str] = None
  ci_status = str(poll_result.get("ciStatus") or "").strip().upper()
  session_status = str(poll_result.get("sessionStatus") or "").strip().upper()
  review_decision = str(poll_result.get("reviewDecision") or "").strip().upper()
  changes_by = poll_result.get("changesRequestedBy") or ()

  if ci_status == "FAILURE":
    failed = poll_result.get("failedChecks") or ()
    reason = f"CI check failed at Target 70: {list(failed) or 'FAILURE'}."
  elif ci_status == "ERROR" or session_status == "ERROR":
    detail = str(poll_result.get("message") or "GitHub API error").strip()
    reason = f"Target 70 CI polling error: {detail}"
  elif session_status == "REMEDIATION_REQUIRED":
    detail = str(poll_result.get("message") or "REMEDIATION_REQUIRED").strip()
    reason = f"Target 70 requires remediation: {detail}"
  elif session_status == "PR_CLOSED":
    detail = str(
        poll_result.get("message") or "Pull request closed without merging."
    ).strip()
    reason = f"Pull request closed without merging at Target 70 (PR_CLOSED): {detail}"
  elif review_decision == "CHANGES_REQUESTED" or bool(changes_by):
    reason = (
        f"Reviewer requested changes at Target 70: {list(changes_by) or 'CHANGES_REQUESTED'}."
    )
  else:
    raw_human_policy = (
        str(poll_result.get("humanCommentPolicy") or "").strip().lower()
    )
    human_policy = (
        raw_human_policy
        if raw_human_policy in VALID_CI_HUMAN_COMMENT_POLICIES
        else DEFAULT_CI_HUMAN_COMMENT_POLICY
    )
    if human_policy == "triage":
      raw_human = poll_result.get("humanComments") or ()
      human_list = [c for c in raw_human if isinstance(c, Mapping)]
      raw_count = poll_result.get("humanCommentsCount")
      human_count = (
          raw_count
          if isinstance(raw_count, int) and not isinstance(raw_count, bool)
          else len(human_list)
      )
      if human_count > 0 or bool(human_list):
        authors: List[str] = []
        for item in human_list:
          login = str(item.get("author") or "").strip()
          if login and login not in authors:
            authors.append(login)
        author_desc = ", ".join(authors) if authors else f"{human_count} comment(s)"
        reason = (
            f"Human PR comment(s) require triage at Target 70 ({author_desc})."
        )

  if reason is not None and state_dir and persist_disarm:
    disarm_autopilot_if_armed(state_dir, reason)
  return reason


def run_arm_autopilot_gate(req: ArmAutopilotRequest) -> AutopilotGateOutcome:
  """Verifies human Target 50 authorization and arms per-ticket autopilot.

  Fails closed with ``SCAR-PROC-0102`` when Target 50 is not active, no active
  ticket exists, no readable transcript exists, or no post-Target-50 human
  ``USER_INPUT`` turn or completed Target 50 ``ask_question`` response
  explicitly authorized autopilot.

  Args:
    req: Immutable ``ArmAutopilotRequest`` specifying repository root and
      optional transcript path.

  Returns:
    ``AutopilotGateOutcome`` with armed approval summary or structured
    ``GateFailure``.
  """
  state_dir = os.path.join(os.path.abspath(req.repo_root), ".workflow", "state")
  if not os.path.isdir(state_dir):
    return AutopilotGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="PROC-0102",
            code="AUTOPILOT_SELF_ARM_BLOCKED",
            trigger=f"Workflow state directory not found at '{state_dir}'.",
            rejected=(
                "Arming Post-Commit Autopilot outside an active Target 50"
                " ticket session."
            ),
            reflex=(
                "Reach Target 50 on an active ticket and wait for explicit"
                " human autopilot authorization via Target 50 ask_question or"
                " chat reply."
            ),
            target="T50",
        ),
    )

  from lib.guards.turn_boundary import verify_human_autopilot_authorization

  ok, reason, step_idx, eff_transcript = verify_human_autopilot_authorization(
      state_dir, transcript_path=req.transcript_path
  )
  if not ok or step_idx is None:
    return AutopilotGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="PROC-0102",
            code="AUTOPILOT_SELF_ARM_BLOCKED",
            trigger=reason,
            rejected=(
                "Self-arming Post-Commit Autopilot without explicit human"
                " authorization via Target 50 ask_question or USER_INPUT turn."
            ),
            reflex=(
                "Present the Target 50 commit proposal and call ask_question"
                " (or wait for an explicit human USER_INPUT reply) authorizing"
                " autopilot to make finish."
            ),
            target="T50",
        ),
    )

  ticket_id = resolve_active_ticket_id(state_dir)
  if not ticket_id:
    return AutopilotGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="PROC-0102",
            code="AUTOPILOT_SELF_ARM_BLOCKED",
            trigger="Active ticket ID is missing in .workflow/state/.",
            rejected="Arming autopilot without a scoped active ticket session.",
            reflex="Ensure 10_ticket.json or active_target.json records ticketId.",
            target="T50",
        ),
    )

  state = ApprovalStateStore(state_dir).arm_autopilot(
      ticket_id=ticket_id,
      human_turn_step_index=step_idx,
      transcript_path=eff_transcript,
  )
  runbook = format_autopilot_runbook(ticket_id=ticket_id)
  payload = {
      "ok": True,
      "autopilotArmed": True,
      "ticketId": ticket_id,
      "humanTurnStepIndex": step_idx,
      "approvals": state.summary_dict(),
      "runbook": runbook,
  }
  return AutopilotGateOutcome(
      ok=True,
      json_payload=payload,
      text_output=(
          f"SUCCESS: Post-Commit Autopilot armed for {ticket_id}"
          f" (T50 -> T90, verified human turn step {step_idx}).\n"
          f"{runbook}\n"
      ),
  )


def run_disarm_autopilot_gate(
    req: DisarmAutopilotRequest,
) -> AutopilotGateOutcome:
  """Atomically disarms Post-Commit Autopilot in ``.workflow/state/approvals.json``.

  Args:
    req: Immutable ``DisarmAutopilotRequest`` specifying repository root and
      disarm reason.

  Returns:
    ``AutopilotGateOutcome`` summarizing the disarmed state.
  """
  state_dir = os.path.join(os.path.abspath(req.repo_root), ".workflow", "state")
  clean_reason = (
      (req.reason or "").strip()
      or "Autopilot disarmed by operator or fail-closed guard."
  )
  was_armed = disarm_autopilot_if_armed(state_dir, clean_reason)
  approvals = (
      ApprovalStateStore(state_dir).load().summary_dict()
      if os.path.isdir(state_dir)
      else {}
  )
  payload = {
      "ok": True,
      "wasArmed": was_armed,
      "autopilotArmed": False,
      "reason": clean_reason,
      "approvals": approvals,
  }
  status_msg = (
      f"SUCCESS: Post-Commit Autopilot disarmed: {clean_reason}\n"
      if was_armed
      else "SUCCESS: Post-Commit Autopilot was already disarmed.\n"
  )
  return AutopilotGateOutcome(
      ok=True,
      json_payload=payload,
      text_output=status_msg,
  )


def dispatch_autopilot_gate(script: Any) -> int:
  """Dispatches autopilot arm, disarm, and composite gates from ``WorkflowGatesScript``.

  Args:
    script: Active ``WorkflowGatesScript`` instance holding parsed CLI state.

  Returns:
    Process exit code (0 on success, 2 on fail-closed Vector 4 Reflex error).
  """
  if script.gate in (
      "autopilot-commit-push",
      "autopilot-land",
      "autopilot-finalize",
  ):
    from lib.gates.autopilot_composite import dispatch_autopilot_composite_gate

    return dispatch_autopilot_composite_gate(script)
  if script.gate == "arm-autopilot":
    req = getattr(script, "arm_autopilot_request", None) or ArmAutopilotRequest(
        repo_root=script.repo_root,
        transcript_path=getattr(script, "adv_transcript", ""),
    )
    outcome = run_arm_autopilot_gate(req)
  else:
    req_d = getattr(
        script, "disarm_autopilot_request", None
    ) or DisarmAutopilotRequest(
        repo_root=script.repo_root,
        reason=getattr(script, "autopilot_reason", ""),
    )
    outcome = run_disarm_autopilot_gate(req_d)

  if not outcome.ok:
    if outcome.failure is not None:
      return script._fail_from(outcome.failure, default_target="T50")
    return script._fail(
        "PROC-0102",
        "AUTOPILOT_GATE_FAILED",
        "Autopilot gate failed without a structured GateFailure payload.",
        "Returning exit 0 when an autopilot gate reported ok=False.",
        "Inspect .workflow/state/approvals.json and retry.",
        target="T50",
    )
  if script.as_json:
    script.stdout.write(json.dumps(outcome.json_payload) + "\n")
  elif outcome.text_output:
    script.stdout.write(outcome.text_output)
  return 0

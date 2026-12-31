"""Deterministic workflow gate facade emitting Vector 4 Reflexes (GH-57, GH-274, SCAR-ARCH-0006).

Coordinates all 20 workflow gate subcommands via ``WorkflowGatesScript`` while
delegating domain logic to cohesive modules under ``lib/`` and preserving
canonical backward-compatible re-exports and monkeypatch targets (SCAR-API-0002).
"""

import json
import os
import re
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from lib.base_script import BaseScript
from lib.config import resolve_workflow_config
from lib.gates.commit_gates import (
    _BARE_ISSUE_RE as _BARE_ISSUE_RE, _GH_CLOSE_RE as _GH_CLOSE_RE,
    check_approved_tree, check_commit_msg, check_post_commit,
)
from lib.git_ancestry import GitAncestryRequest, run_git_ancestry_gate
from lib.git_index import ephemeral_git_index
from lib.gnu_make import GNU_MAKE_INSTALL_HINTS, resolve_gnu_make
from lib.gates.intake_gates import (
    _LEFTOVER_CARD_RE as _LEFTOVER_CARD_RE, IntakeGateRequest,
    ReleaseIntakeRequest, cleanup_tdd_receipt, run_intake_gate,
    run_release_intake_gate,
)
from lib.gates.main_sync import (
    _MERGE_TREE_HEADER_RE as _MERGE_TREE_HEADER_RE,
    _MERGE_TREE_STAGE_RE as _MERGE_TREE_STAGE_RE,
    _no_remote_sync_result as _no_remote_sync_result,
    _parse_merge_tree_conflicts as _parse_merge_tree_conflicts,
    _resolve_upstream_main_branch as _resolve_upstream_main_branch,
    _run_repo_git as _run_repo_git, evaluate_main_sync_gate,
    fetch_and_inspect_main_sync as _main_sync_fetch_and_inspect,
    inspect_main_sync as _main_sync_inspect,
)
from lib.gates.parking_gates import (
    ParkSessionRequest, ParkingGateOutcome, ResumeParkedRequest,
    run_park_session_gate, run_resume_parked_gate,
)
from lib.gates.artifact_relock import (
    dispatch_artifact_gate, infer_sync_integration_mode, record_artifact_sync_snapshot,
)
from lib.gates.autopilot_gates import (
    ArmAutopilotRequest, DisarmAutopilotRequest, disarm_autopilot_if_armed,
    disarm_autopilot_on_sync_conflict, dispatch_autopilot_gate,
)
from lib.gates.cancel_gates import dispatch_cancel_gate
from lib.gates.auto_remediate import dispatch_nbo_relock_gate
from lib.gates.sync_gates import CompleteSyncRequest, PrepareSyncRequest, dispatch_sync_gate
from lib.gates.plan_validation import build_plan_spec_failure, dispatch_sync_plan_gate, validate_plan_file
from lib.gates.plugin_gates import (
    DEFAULT_AGENTS_MAX_BYTES as DEFAULT_AGENTS_MAX_BYTES,
    DEFAULT_SKILL_MAX_BYTES as DEFAULT_SKILL_MAX_BYTES,
    REQUIRED_PLUGIN_FILES as REQUIRED_PLUGIN_FILES,
    check_agents_budget, check_plugin_files, check_skill_budget,
)
from lib.reflex import GateFailure, emit_reflex
from lib.reference_manuals import extract_critic_mode, resolve_gate_breadcrumbs
from lib.repo_tree import RepoTreeCollector, RepoTreeError
from lib.gates.state_makefile import (
    _DEFAULT_REPO_ROOT as _DEFAULT_REPO_ROOT, _SCRIPTS_DIR as _SCRIPTS_DIR,
    _workflow_target_recipes as _workflow_target_recipes,
    ensure_git_exclude_workflow_dirs as ensure_git_exclude_workflow_dirs,
    generate_state_makefile as generate_state_makefile,
    refresh_state_makefile_if_ignored as refresh_state_makefile_if_ignored,
)
from lib.state_reports import build_report_spec_failure, run_check_report_gate
from lib.gates.trial_merge import verify_trial_merge_gate
from lib.guards.static_receipt import dispatch_run_test_static_gate
from lib.gates.workflow_gates_cli import (
    _env_truthy as _env_truthy, hydrate_from_make_env, parse_workflow_gates_args,
)

__all__ = [
    "_BARE_ISSUE_RE", "_DEFAULT_REPO_ROOT", "_GH_CLOSE_RE",
    "_LEFTOVER_CARD_RE", "_MERGE_TREE_HEADER_RE", "_MERGE_TREE_STAGE_RE",
    "_SCRIPTS_DIR", "_env_truthy", "_no_remote_sync_result",
    "_parse_merge_tree_conflicts", "_resolve_upstream_main_branch",
    "_run_repo_git", "_workflow_target_recipes", "DEFAULT_AGENTS_MAX_BYTES",
    "DEFAULT_SKILL_MAX_BYTES", "GateFailure", "REQUIRED_PLUGIN_FILES",
    "WorkflowGatesScript", "ensure_git_exclude_workflow_dirs",
    "ephemeral_git_index", "fetch_and_inspect_main_sync",
    "generate_state_makefile", "inspect_main_sync",
    "refresh_state_makefile_if_ignored",
]


_REPORT_TYPE_TARGET = {"archaeology": "T15", "tdd_report": "T30", "critic_review": "T40", "bot_triage": "T70"}


def inspect_main_sync(repo_root: str) -> Dict[str, Any]:
  """Inspects local upstream origin/main divergence and 3-way merge conflicts without fetching.

  Forwards ``ephemeral_git_index`` from this module so callers patching
  ``lib.gates.workflow_gates.ephemeral_git_index`` continue to intercept calls
  (SCAR-API-0002).

  Args:
    repo_root: Workspace Git repository root directory.

  Returns:
    Upstream sync status dictionary from ``lib.gates.main_sync.inspect_main_sync``.
  """
  return _main_sync_inspect(repo_root, ephemeral_index_fn=ephemeral_git_index)


def fetch_and_inspect_main_sync(repo_root: str) -> Dict[str, Any]:
  """Fetches origin's default branch and inspects upstream divergence and conflicts.

  Args:
    repo_root: Workspace Git repository root directory.

  Returns:
    Upstream sync status dictionary from ``inspect_main_sync``.
  """
  return _main_sync_fetch_and_inspect(repo_root, inspect_fn=inspect_main_sync)


class WorkflowGatesScript(BaseScript):
  """BaseScript orchestration facade for deterministic Makefile workflow gates."""

  def __init__(self) -> None:
    """Initializes default workflow gate CLI attributes."""
    super().__init__()
    self.repo_root: str = _DEFAULT_REPO_ROOT
    self.lock_dir: Optional[str] = None
    self.as_json: bool = False
    self.gate: str = ""
    self.max_bytes: int = DEFAULT_SKILL_MAX_BYTES
    self.commit_msg_file: Optional[str] = None
    self.ticket: Optional[str] = None
    self.directory: Optional[str] = None
    self.title: Optional[str] = None
    self.issue_tag: Optional[str] = None
    self.allow_blocked: bool = False
    self.no_fetch: bool = False
    self.fail_on_behind: bool = False
    self.allow_conflict: bool = False
    self.adv_from: str = ""
    self.adv_to: str = ""
    self.adv_approved: Optional[str] = None
    self.autopilot_reason: str = ""
    self.adv_blockers: Optional[Any] = None
    self.allow_main_conflict: bool = False
    self.adv_transcript: str = ""
    self.adv_complete: bool = False
    self.make_env: bool = False
    self.regression_cmd: str = ""
    self.subproject: str = ""
    self.regression_timeout: Optional[float] = None
    self.tree_prefix: str = ""
    self.tree_approved_limit: Optional[int] = None
    self.tree_count_only: bool = False
    self.ancestry_request: Optional[GitAncestryRequest] = None
    self.review_round: str = ""
    self.plan_src: str = ""
    self.report_type: str = ""
    self.park_request: Optional[ParkSessionRequest] = None
    self.resume_request: Optional[ResumeParkedRequest] = None
    self.prepare_sync_request: Optional[PrepareSyncRequest] = None
    self.complete_sync_request: Optional[CompleteSyncRequest] = None
    self.arm_autopilot_request: Optional[ArmAutopilotRequest] = None
    self.disarm_autopilot_request: Optional[DisarmAutopilotRequest] = None

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI arguments and hydrates Make environment variables.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parse_workflow_gates_args(self, self.raw_args, _DEFAULT_REPO_ROOT)

  def _hydrate_from_make_env(self) -> None:
    """Populates unset gate fields from exported GNU Make environment variables."""
    hydrate_from_make_env(self)

  def _fail(
      self, scar_id: str, code: str, trigger: str, rejected: str, reflex: str,
      *, target: str = "", phase_manual: str = "",
  ) -> int:
    return emit_reflex(
        stderr=self.stderr, scar_id=scar_id, violation_code=code,
        trigger=trigger, rejected=rejected, reflex=reflex, as_json=self.as_json,
        target=target or None, phase_manual=phase_manual or None,
    )

  def _fail_from(self, failure: GateFailure, *, default_target: str = "") -> int:
    return self._fail(
        failure.scar_id, failure.code, failure.trigger, failure.rejected,
        failure.reflex, target=failure.target or default_target,
        phase_manual=failure.phase_manual,
    )

  def _emit_gate_success(
      self, gate_name: str, summary: str, json_payload: Dict[str, Any],
      *, critic_mode: Optional[str] = None, pack_critic_rubrics: Tuple[str, ...] = (),
  ) -> int:
    bc = resolve_gate_breadcrumbs(gate_name, critic_mode=critic_mode, pack_critic_rubrics=pack_critic_rubrics)
    if self.as_json:
      self.stdout.write(json.dumps({**json_payload, **bc.to_dict()}) + "\n")
    else:
      self.stdout.write(f"SUCCESS: {summary} {bc.format_inline()}\n")
    return 0

  def _git(self, *git_args: str) -> subprocess.CompletedProcess:
    try:
      return subprocess.run(
          ["git", *git_args], cwd=self.repo_root,
          capture_output=True, text=True, check=False, timeout=15,
      )
    except (subprocess.SubprocessError, OSError) as exc:
      return subprocess.CompletedProcess(
          args=["git", *git_args], returncode=128, stdout="", stderr=str(exc),
      )

  def _resolve_critic_mode(self) -> str:
    """Returns configured adversarial-critic mode for repo_root, defaulting to subagent."""
    ws = self.repo_root if os.path.isdir(self.repo_root) else None
    return extract_critic_mode(resolve_workflow_config(workspace_dir=ws))

  def _init_makefile(self) -> int:
    if not os.path.isdir(self.repo_root):
      return self._fail(
          "GIT-0025", "INVALID_WORKSPACE_ROOT",
          f"Workspace directory does not exist: {self.repo_root}",
          "Synthesizing .workflow/state/Makefile outside an existing workspace directory.",
          "Pass an existing Git repository path via --repo-root before running init-makefile.",
          target="T00",
      )

    if resolve_gnu_make() is None:
      return self._fail(
          "SYS-0006", "MISSING_GNU_MAKE",
          "No verified GNU Make 3.81+ executable found in MAKE, make, or gmake.",
          "Synthesizing .workflow/state/Makefile without GNU Make 3.81+ installed.",
          GNU_MAKE_INSTALL_HINTS,
          target="T00",
      )

    ensure_git_exclude_workflow_dirs(self.repo_root)
    state_dir = os.path.join(self.repo_root, ".workflow", "state")
    mk_path = os.path.join(state_dir, "Makefile")
    content = generate_state_makefile(self.repo_root)
    try:
      os.makedirs(state_dir, exist_ok=True)
      with open(mk_path, "w", encoding="utf-8") as f:
        f.write(content)
    except OSError as exc:
      return self._fail(
          "GIT-0025", "STATE_MAKEFILE_WRITE_FAILED", f"Could not write {mk_path}: {exc}",
          "Proceeding without deterministic .workflow/state/Makefile gates.",
          "Check filesystem permissions on .workflow/state/ and re-run init-makefile.",
          target="T00",
      )
    return self._emit_gate_success(
        "init-makefile", f"Synthesized {mk_path}.", {"ok": True, "makefile": mk_path}
    )

  def _check_plugin_files(self) -> int:
    failure = check_plugin_files(self.repo_root)
    return self._fail_from(failure) if failure is not None else 0

  def _check_skill_budget(self) -> int:
    failure = check_skill_budget(self.repo_root, max_bytes=self.max_bytes)
    return self._fail_from(failure) if failure is not None else 0

  def _check_agents_budget(self) -> int:
    failure = check_agents_budget(self.repo_root, max_bytes=self.max_bytes)
    return self._fail_from(failure) if failure is not None else 0

  def _check_intake(self) -> int:
    req = IntakeGateRequest(self.repo_root, self.ticket, self.lock_dir, self.allow_blocked)
    failure = run_intake_gate(req, git_runner=self._git)
    return self._fail_from(failure, default_target="T10") if failure is not None else 0

  def _release_intake(self) -> int:
    req = ReleaseIntakeRequest(
        self.repo_root, self.ticket, self.lock_dir, self.directory, getattr(self, "stderr", None)
    )
    return run_release_intake_gate(req)

  def _cleanup_tdd_receipt(self, ticket_id: str) -> None:
    cleanup_tdd_receipt(self.repo_root, ticket_id, stderr=getattr(self, "stderr", None))

  def _check_approved_tree(self, *, default_target: str = "T40") -> int:
    failure = check_approved_tree(self.repo_root, git_runner=self._git)
    return self._fail_from(failure, default_target=default_target) if failure is not None else 0

  def _check_commit_msg(self, *, default_target: str = "T50") -> int:
    failure = check_commit_msg(self.repo_root, commit_msg_file=self.commit_msg_file)
    return self._fail_from(failure, default_target=default_target) if failure is not None else 0

  def _check_post_commit(self) -> int:
    res = check_post_commit(self.repo_root, commit_msg_file=self.commit_msg_file)
    if not res.ok:
      if res.failure is not None:
        return self._fail_from(res.failure, default_target="T60")
      return self._fail(
          "GIT-0020", "POST_COMMIT_GATE_FAILED",
          "Post-commit validation failed without a structured GateFailure payload.",
          "Returning exit 0 when post-commit validation reported ok=False.",
          "Inspect HEAD commit message and tree against .workflow/state/approved_tree.txt and re-run check-post-commit.",
          target="T60",
      )
    return self._emit_gate_success(
        "check-post-commit",
        "Post-commit verified.",
        {"valid": True, "head_tree": res.head_tree, "expected_tree": res.expected_tree},
    )

  def _gate_terminal_title(self) -> int:
    try:
      from lib.terminal_title import TerminalTitleScript
      sub_args = ["set", "--repo-root", self.repo_root]
      if self.ticket:
        sub_args.extend(["--ticket", self.ticket])
      if self.directory is not None:
        sub_args.extend(["--directory", self.directory])
      if self.title:
        sub_args.extend(["--title", self.title])
      if self.issue_tag:
        sub_args.extend(["--issue-tag", self.issue_tag])
      if self.as_json:
        sub_args.append("--json")
      return TerminalTitleScript().execute(
          args=sub_args,
          stdout=self.stdout,
          stderr=self.stderr,
      )
    except (ImportError, OSError, ValueError):
      return 1

  def _check_main_sync(self) -> int:
    sync = inspect_main_sync(self.repo_root) if self.no_fetch else fetch_and_inspect_main_sync(self.repo_root)
    mode, src_target = infer_sync_integration_mode(self.repo_root)
    record_artifact_sync_snapshot(self.repo_root, sync, integration_mode=mode, source_target=src_target)
    decision = evaluate_main_sync_gate(
        sync, fail_on_behind=self.fail_on_behind, allow_conflict=self.allow_conflict, integration_mode=mode,
    )
    if not decision.ok:
      disarm_autopilot_on_sync_conflict(self.repo_root, decision.sync, mode)
      if decision.failure is not None:
        return self._fail_from(decision.failure, default_target="T60")
      return self._fail(
          "GIT-0020", "MAIN_SYNC_GATE_FAILED",
          "Main sync gate failed without a structured GateFailure payload.",
          "Returning exit 0 when main sync gate reported ok=False.",
          "Inspect upstream origin/main sync state and re-run check-main-sync.",
          target="T60",
      )
    if self.as_json:
      self.stdout.write(json.dumps(decision.sync) + "\n")
    elif decision.notice:
      self.stdout.write(decision.notice + "\n")
    return 0

  def _emit_advance_reflex(
      self, msg: str, failure: Optional[GateFailure] = None, *, target: str = ""
  ) -> int:
    """Emits a Vector 4 Reflex with exit code 2 for a blocked transition."""
    if not target and self.gate in ("park-session", "resume-parked"):
      target = "T70"
    if failure is not None:
      return self._fail_from(failure, default_target=target)
    if "INVALID_PLAN_SPEC" in msg or "SCAR-PROC-0160" in msg:
      return self._fail_from(build_plan_spec_failure(msg), default_target=target or "T20")
    if "INVALID_STAGE_REPORT" in msg or "SCAR-PROC-0162" in msg:
      m_type = re.search(r"INVALID_STAGE_REPORT\s+\(([a-z_]+)\)", msg)
      rtype = m_type.group(1) if m_type else ""
      return self._fail_from(build_report_spec_failure(rtype, msg), default_target=target)
    rules = (
        ("SCAR-PROC-0102", "PROC-0102", "PAUSE_GATE_TURN_BOUNDARY_VIOLATION",
         "Advancing past a human pause gate without explicit human approval in a new turn.",
         "Stop tool calls, present the proposal in chat, and wait for a human USER_INPUT turn."),
        ("UNAPPROVED_TREE_DRIFT", "GIT-0025", "UNAPPROVED_TREE_DRIFT",
         "Advancing past Target 50 when committed HEAD^{tree} does not match approved_tree.txt.",
         "Verify committed files against approved_tree.txt or return to Target 40 for a fresh review."),
        ("COMMIT_MESSAGE_DRIFT", "GIT-0020", "COMMIT_MESSAGE_DRIFT",
         "Advancing past Target 50 when HEAD commit message differs from .workflow/state/50_commit_msg.txt.",
         "Amend HEAD with 'git commit --amend -F .workflow/state/50_commit_msg.txt' and retry."),
        ("INVALID_COMMIT_MESSAGE_CONTRACT", "GIT-0020", "INVALID_COMMIT_MESSAGE_CONTRACT",
         "Advancing past Target 50 when HEAD commit message violates Conventional Commits 1.0.0 or trailer rules.",
         "Fix .workflow/state/50_commit_msg.txt per 05_pre_commit_hygiene.md, amend HEAD with -F, and retry."),
        ("Required state card", "ARCH-0006", "MISSING_REQUIRED_STATE_CARD",
         "Advancing to the next Makefile target before writing its prerequisite state card.",
         "Write the required prerequisite state card in .workflow/state/ and re-run the target."),
    )
    for token, scar_id, code, rejected, reflex in rules:
      if token in msg:
        return self._fail(scar_id, code, msg, rejected, reflex, target=target)
    return self._fail(
        "ARCH-0006", "INVALID_TARGET_TRANSITION", msg,
        "Executing an out-of-order or unapproved transition in .workflow/state/Makefile.",
        "Inspect .workflow/state/99_next_action.md and run a valid target transition with required approvals.",
        target=target,
    )

  def _build_advance_evidence(
      self, current: str, next_t: str, complete: bool
  ) -> Dict[str, Any]:
    """Constructs the transition evidence dictionary from CLI flags."""
    from lib.gates.state_machine import GATE_EVIDENCE_KEYS

    ev: Dict[str, Any] = {}
    if complete:
      ev["complete"] = True
    gate_key = GATE_EVIDENCE_KEYS.get((current, next_t))
    approved_str = (self.adv_approved or "").strip().lower()
    if gate_key and approved_str in ("1", "true", "yes"):
      ev[gate_key] = True
    if self.adv_blockers is not None:
      if isinstance(self.adv_blockers, str):
        raw_b = self.adv_blockers.strip()
        ev["blockersCount"] = (
            int(raw_b) if re.fullmatch(r"[+-]?\d+", raw_b) else raw_b
        )
      else:
        ev["blockersCount"] = self.adv_blockers
    if self.allow_main_conflict:
      ev["allowMainConflict"] = True
    if self.no_fetch:
      ev["skipMainFetch"] = True
    if self.adv_transcript:
      ev["transcriptPath"] = self.adv_transcript
    return ev

  def _verify_regression(self) -> int:
    """Runs the active subproject full regression suite and seals the receipt."""
    from lib.guards.regression_gate import format_regression_success_summary, run_verify_regression

    ok, payload = run_verify_regression(
        self.repo_root, explicit_cmd=self.regression_cmd,
        subproject=self.subproject or ".",
        timeout_seconds=self.regression_timeout, no_fetch=self.no_fetch,
    )
    if not ok:
      disarm_autopilot_if_armed(
          os.path.join(self.repo_root, ".workflow", "state"),
          f"verify-regression failed ({payload.get('code', 'REGRESSION_FAILED')}): {payload.get('trigger', '')}",
      )
      return self._fail(
          payload["scar_id"], payload["code"], payload["trigger"],
          payload["rejected"], payload["reflex"], target="T40",
      )
    from lib.packs.mounting import resolve_active_pack_critic_rubrics_safe
    return self._emit_gate_success(
        "verify-regression", format_regression_success_summary(payload), payload, critic_mode=self._resolve_critic_mode(),
        pack_critic_rubrics=resolve_active_pack_critic_rubrics_safe(self.repo_root),
    )

  def _verify_trial_merge(self) -> int:
    """Runs Target 75 ephemeral trial-merge verification (GH-343)."""
    gf = verify_trial_merge_gate(self)
    if gf is not None:
      disarm_autopilot_if_armed(
          os.path.join(self.repo_root, ".workflow", "state"),
          f"verify-trial-merge failed ({gf.code}): {gf.trigger}",
      )
      return self._fail_from(gf, default_target="T75")
    return 0

  def _check_regression(
      self, *, emit_stdout: bool = True, default_target: str = "T40"
  ) -> int:
    """Verifies 30_regression_receipt.json, running verify-regression on explicit command."""
    from lib.guards.regression_gate import (
        run_verify_regression,
        validate_subproject,
        verify_regression_receipt,
    )

    expected_sub: Optional[str] = None
    if self.subproject:
      try:
        _, expected_sub = validate_subproject(self.repo_root, self.subproject)
      except ValueError as exc:
        return self._fail(
            "TEST-0012", "INVALID_SUBPROJECT", str(exc),
            "Checking regression state against an invalid or escaping subproject path.",
            "Pass a valid subproject path inside the repository via SUBPROJECT or --subproject.",
            target=default_target,
        )

    if self.regression_cmd:
      target_sub = expected_sub if expected_sub is not None else "."
      existing_ok, existing_payload = verify_regression_receipt(
          self.repo_root,
          require_approved_tree_match=True,
          expected_subproject=target_sub,
      )
      if (
          existing_ok
          and existing_payload.get("regression_cmd") == self.regression_cmd
          and existing_payload.get("subproject") == target_sub
      ):
        if emit_stdout and self.as_json:
          self.stdout.write(json.dumps(existing_payload) + "\n")
        return 0
      ok_run, run_payload = run_verify_regression(
          self.repo_root, explicit_cmd=self.regression_cmd, subproject=target_sub,
          timeout_seconds=self.regression_timeout, no_fetch=self.no_fetch,
          allow_fast_forward=False,
      )
      if not ok_run:
        disarm_autopilot_if_armed(
            os.path.join(self.repo_root, ".workflow", "state"),
            f"check-regression failed ({run_payload.get('code', 'REGRESSION_FAILED')}): {run_payload.get('trigger', '')}",
        )
        return self._fail(
            run_payload["scar_id"], run_payload["code"], run_payload["trigger"],
            run_payload["rejected"], run_payload["reflex"], target=default_target,
        )

    ok, payload = verify_regression_receipt(
        self.repo_root,
        require_approved_tree_match=True,
        expected_subproject=expected_sub,
    )
    if not ok:
      disarm_autopilot_if_armed(
          os.path.join(self.repo_root, ".workflow", "state"),
          f"check-regression failed ({payload.get('code', 'REGRESSION_FAILED')}): {payload.get('trigger', '')}",
      )
      return self._fail(
          payload["scar_id"], payload["code"], payload["trigger"],
          payload["rejected"], payload["reflex"], target=default_target,
      )
    if emit_stdout and self.as_json:
      self.stdout.write(json.dumps(payload) + "\n")
    return 0

  def _advance(self) -> int:
    """Executes the advance subcommand and renders 99_next_action.md."""
    from lib.guards import turn_boundary as tb
    from lib.gates.state_machine import (
        TARGET_NAME_TO_ID,
        advance_workflow_target_outcome,
        infer_current_target,
    )

    state_dir = os.path.join(self.repo_root, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)

    raw_to = self.adv_to
    complete = self.adv_complete or (raw_to == "finish")
    next_t = TARGET_NAME_TO_ID.get(raw_to, raw_to)
    raw_from = self.adv_from
    current = (
        TARGET_NAME_TO_ID.get(raw_from, raw_from)
        if raw_from
        else infer_current_target(state_dir, next_target=next_t)
    )

    if tb.is_from_omitted_recovery_transition(current, next_t, not raw_from):
      msg = tb.format_missing_from_recovery_message(current, next_t)
      return self._emit_advance_reflex(msg, target=next_t)
    if next_t in ("T40", "T45", "T50"):
      rc_tree = self._check_approved_tree(default_target=next_t)
      if rc_tree != 0:
        return rc_tree
    if next_t == "T50":
      rc_msg = self._check_commit_msg(default_target=next_t)
      if rc_msg != 0:
        return rc_msg
    if next_t in ("T40", "T50"):
      rc_reg = self._check_regression(emit_stdout=False, default_target=next_t)
      if rc_reg != 0:
        return rc_reg

    ev = self._build_advance_evidence(current, next_t, complete)
    outcome = advance_workflow_target_outcome(
        current,
        next_t,
        evidence=ev,
        workspace_dir=self.repo_root,
        state_dir=state_dir,
    )
    if not outcome.ok:
      return self._emit_advance_reflex(
          outcome.message, failure=outcome.failure, target=next_t
      )
    self.stdout.write(outcome.message + "\n")
    return 0

  def _read_init_d(self) -> int:
    """Executes the Target 00 read-init-d inspection and reconciliation gate."""
    from lib.gates.state_machine import TARGET_NAME_TO_ID, restore_session_state

    if self.adv_from:
      src = TARGET_NAME_TO_ID.get(self.adv_from, self.adv_from)
      if src != "T00":
        return self._emit_advance_reflex(
            f"BLOCKED: Transition {src} -> T00 is not valid in the Makefile DAG.",
            target="T00",
        )
    state_dir = os.path.join(self.repo_root, ".workflow", "state")
    ok, msg = restore_session_state(state_dir, workspace_dir=self.repo_root)
    if not ok:
      return self._emit_advance_reflex(msg, target="T00")
    self.stdout.write(msg + "\n")
    return 0

  def _repo_tree(self) -> int:
    """Collects and formats the Git file tree index for on-demand exploration."""
    try:
      index = RepoTreeCollector(self.repo_root).collect(prefix=self.tree_prefix)
    except RepoTreeError as exc:
      return self._fail(
          "GIT-0025", "REPO_TREE_COLLECTION_FAILED", str(exc),
          "Collecting Git file tree index outside a valid Git repository or with an invalid path prefix.",
          "Run repo-tree inside a valid Git repository with a repository-relative PATH_PREFIX.",
          target="T15",
      )

    if self.as_json:
      payload = index.to_dict(
          approved_limit=self.tree_approved_limit,
          count_only=self.tree_count_only,
      )
      self.stdout.write(json.dumps(payload) + "\n")
      return 0

    if self.tree_count_only:
      self.stdout.write(index.format_count_summary() + "\n")
      return 0

    self.stdout.write(
        index.format_index(approved_limit=self.tree_approved_limit) + "\n"
    )
    return 0

  def _git_ancestry(self) -> int:
    """Collects bounded read-only Git commit or patch ancestry for Target 15."""
    req = self.ancestry_request or GitAncestryRequest(repo_root=self.repo_root)
    failure, result = run_git_ancestry_gate(req)
    if failure is not None:
      return self._fail_from(failure, default_target="T15")
    out = json.dumps(result.to_dict()) if self.as_json else result.format_text()
    self.stdout.write(out + "\n")
    return 0

  def _promote_review(self) -> int:
    """Validates and promotes a critic review round via lib/gates/review_promotion.py."""
    from lib.gates.review_promotion import promote_review_round

    try:
      outcome = promote_review_round(self.repo_root, self.review_round)
    except ValueError as exc:
      return self._fail(
          "PROC-0089", "INVALID_REVIEW_ROUND", str(exc),
          "Promoting a critic review round without a valid positive integer ROUND.",
          "Run make -f .workflow/state/Makefile promote-review ROUND=<N> with a positive integer N (>= 1).",
          target="T40",
      )
    except FileNotFoundError as exc:
      return self._fail(
          "PROC-0089", "MISSING_REVIEW_ROUND_FILE", str(exc),
          "Promoting a critic review round whose source file does not exist.",
          (
              "Submit round <N> via MCP workflow_submit_report "
              "(reportType='critic_review') to create .workflow/state/40_critic_review_round<N>.json, "
              "then re-run promote-review ROUND=<N>."
          ),
          target="T40",
      )
    except OSError as exc:
      return self._fail(
          "SYS-0005", "REVIEW_PROMOTION_IO_ERROR", str(exc),
          "Failed to read or copy the critic review artifact.",
          "Check file permissions in .workflow/state/ and re-run promote-review ROUND=<N>.",
          target="T40",
      )

    if not outcome.promoted:
      return self._fail(
          "PROC-0089", "INVALID_CRITIC_REVIEW", "; ".join(outcome.validation.errors),
          "Promoting a critic review missing canonical Six-Pillar headings, Simple English prose, or a valid binary VERDICT.",
          (
              "Ensure the critic review payload includes all six canonical "
              "pillars, Simple English prose (under 25 words per sentence, no "
              "contractions, semicolons, or em-dashes), and a valid binary "
              "verdict, resubmit via workflow_submit_report "
              "(reportType='critic_review'), then re-run promote-review ROUND=<N>."
          ),
          target="T40",
      )

    if self.as_json:
      self.stdout.write(json.dumps(outcome.to_dict()) + "\n")
    else:
      self.stdout.write(
          f"Promoted {outcome.source_path} -> {outcome.destination_path} "
          f"({outcome.validation.verdict}, {outcome.validation.blocker_count} blockers)\n"
      )
    return 0

  def _emit_parking_outcome(self, outcome: ParkingGateOutcome) -> int:
    """Emits JSON or text output for a parking gate outcome, failing closed on error."""
    if not outcome.ok:
      if outcome.failure is not None:
        return self._fail_from(outcome.failure, default_target="T70")
      if outcome.advance_error:
        return self._emit_advance_reflex(outcome.advance_error)
      return self._fail(
          "PROC-0102", "PARKING_GATE_FAILED",
          "Parking gate failed without a structured GateFailure payload.",
          "Returning exit 0 when parking gate reported ok=False.",
          "Inspect .workflow/state/70_parking_state.json and retry the parking gate.",
          target="T70",
      )
    if self.as_json:
      self.stdout.write(json.dumps(outcome.json_payload) + "\n")
    elif outcome.text_output:
      self.stdout.write(outcome.text_output)
    return 0

  def _run_sync_gate(self) -> int:
    """Delegates pre-Target-50 prepare-sync and complete-sync to lib/gates/sync_gates.py."""
    return dispatch_sync_gate(self)

  def _run_artifact_gate(self) -> int:
    """Delegates rebuild-artifacts and relock-artifacts to lib/gates/artifact_relock.py."""
    return dispatch_artifact_gate(self)

  def _run_autopilot_gate(self) -> int:
    """Delegates autopilot arm, disarm, and composite gates to autopilot_gates.py."""
    return dispatch_autopilot_gate(self)

  def _park_session(self) -> int:
    """Delegates Target 70 park-session execution to parking_gates.py."""
    return self._emit_parking_outcome(run_park_session_gate(self.park_request or ParkSessionRequest(repo_root=self.repo_root)))

  def _resume_parked(self) -> int:
    """Delegates Target 70 resume-parked execution to lib/gates/parking_gates.py."""
    return self._emit_parking_outcome(run_resume_parked_gate(self.resume_request or ResumeParkedRequest(repo_root=self.repo_root)))

  def _check_plan(self) -> int:
    """Validates .workflow/state/20_plan.md against the canonical 8-section spec."""
    plan_path = os.path.join(self.repo_root, ".workflow", "state", "20_plan.md")
    result = validate_plan_file(plan_path)
    if not result.valid:
      return self._fail_from(build_plan_spec_failure("; ".join(result.errors)), default_target="T20")
    if self.as_json:
      self.stdout.write(json.dumps(result.to_dict()) + "\n")
    else:
      self.stdout.write(f"Plan validated: {plan_path}\n")
      for warning in result.warnings:
        self.stdout.write(f"WARNING: {warning}\n")
    return 0

  def _pack_gates(self) -> int:
    from lib.packs.gates import dispatch_pack_gates_gate
    return dispatch_pack_gates_gate(self)

  def _check_report(self) -> int:
    """Validates a canonical JSON stage report in .workflow/state/ (GH-372)."""
    failure, payload = run_check_report_gate(self.repo_root, self.report_type)
    if failure is not None:
      return self._fail_from(failure, default_target=_REPORT_TYPE_TARGET.get((self.report_type or "").strip().lower(), ""))
    out = json.dumps(payload) if self.as_json else f"Report validated ({payload['report_type']}): {payload['path']}"
    self.stdout.write(out + "\n")
    return 0

  def run(self) -> int:
    """Dispatches the parsed workflow gate subcommand and returns exit code.

    Returns:
      Process exit code (0 on pass, 2 on Vector 4 Reflex failure).

    Raises:
      ValueError: If an unsupported gate subcommand is selected.
    """
    handlers = {
        "init-makefile": self._init_makefile, "plugin-files": self._check_plugin_files,
        "skill-budget": self._check_skill_budget, "agents-budget": self._check_agents_budget,
        "intake": self._check_intake, "approved-tree": self._check_approved_tree,
        "commit-msg": self._check_commit_msg, "post-commit": self._check_post_commit,
        "main-sync": self._check_main_sync, "prepare-sync": self._run_sync_gate,
        "complete-sync": self._run_sync_gate, "rebuild-artifacts": self._run_artifact_gate,
        "relock-artifacts": self._run_artifact_gate, "relock-nbo-remediation": lambda: dispatch_nbo_relock_gate(self),
        "arm-autopilot": self._run_autopilot_gate, "disarm-autopilot": self._run_autopilot_gate,
        "autopilot-commit-push": self._run_autopilot_gate, "autopilot-land": self._run_autopilot_gate, "autopilot-finalize": self._run_autopilot_gate,
        "cancel": lambda: dispatch_cancel_gate(self), "verify-regression": self._verify_regression, "check-regression": self._check_regression,
        "verify-trial-merge": self._verify_trial_merge, "repo-tree": self._repo_tree, "git-ancestry": self._git_ancestry,
        "promote-review": self._promote_review, "park-session": self._park_session, "resume-parked": self._resume_parked,
        "sync-plan": lambda: dispatch_sync_plan_gate(self), "check-plan": self._check_plan,
        "check-report": self._check_report, "pack-gates": self._pack_gates,
        "run-test-static": lambda: dispatch_run_test_static_gate(self),
        "terminal-title": self._gate_terminal_title, "release-intake": self._release_intake,
        "release-lock": self._release_intake, "read-init-d": self._read_init_d, "advance": self._advance,
    }
    handler = handlers.get(self.gate)
    if handler is None:
      raise ValueError(f"Unsupported gate: {self.gate}")
    return handler()

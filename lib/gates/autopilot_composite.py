"""Composite Post-Commit Autopilot gate runners (GH-914).

Provides deterministic, fail-closed runners for ``autopilot-commit-push``,
``autopilot-land``, and ``autopilot-finalize``. Kept as a dedicated non-core
gate module imported lazily by ``lib/gates/autopilot_gates.py`` so
``CORE_GOVERNANCE_FILES`` preserves zero-allowlist top-level AST import
closure (SCAR-ARCH-0008).
"""

import io
import json
import math
import os
import re
import subprocess
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.active_state import ActiveStateStore
from lib.approval_state import ApprovalStateStore
from lib.config import resolve_workflow_config, sanitize_make_subprocess_env
from lib.forges.registry import resolve_forge_provider
from lib.gates.autopilot_gates import (
    AutopilotCommitPushRequest,
    AutopilotFinalizeRequest,
    AutopilotGateOutcome,
    AutopilotLandRequest,
    check_bot_triage_autopilot_halt,
    disarm_autopilot_if_armed,
    resolve_active_ticket_id,
)
from lib.gates.commit_gates import (
    check_approved_tree,
    check_commit_msg,
    check_post_commit,
)
from lib.gates.state_machine import advance_workflow_target_outcome
from lib.gnu_make import resolve_gnu_make
from lib.guards.turn_boundary import is_verified_autopilot_armed
from lib.reflex import GateFailure
from lib.state_reports import (
    BOT_TRIAGE_JSON_FILENAME,
    load_json_report,
    run_check_report_gate,
    validate_bot_triage_ready_for_landing,
)
from lib.ticket_state import canonicalize_ticket_id

_PROTECTED_DEFAULT_BRANCHES = frozenset({"main", "master"})
_GH_TICKET_NUM_RE = re.compile(r"^GH-(\d+)$", re.IGNORECASE)
_MAKEFILE_CANDIDATES = ("GNUmakefile", "Makefile", "makefile")
DEFAULT_GIT_PUSH_TIMEOUT_SECONDS = 600.0
GIT_PUSH_TIMEOUT_BUFFER_SECONDS = 60.0


def resolve_git_push_timeout_seconds(repo_root: str) -> float:
  """Resolves the subprocess timeout for composite ``git push`` commands.

  Repositories with a ``pre-push`` test hook (such as ``make test``) can take
  several minutes during ``git push``, and serialized host locks can add queue
  wait time before the hook begins executing tests. Derives the base timeout
  from configured ``testing.regressionTimeoutSeconds`` plus
  ``GIT_PUSH_TIMEOUT_BUFFER_SECONDS`` while enforcing a minimum floor of
  ``DEFAULT_GIT_PUSH_TIMEOUT_SECONDS``. Adds ``testing.testLockWaitSeconds``
  when ``testing.serializeHostTests`` is enabled.

  Args:
    repo_root: Workspace Git repository root directory used for config lookup.

  Returns:
    Positive finite timeout in seconds (at least ``600.0``).
  """
  try:
    ws = repo_root if repo_root and os.path.isdir(repo_root) else None
    cfg = resolve_workflow_config(workspace_dir=ws)
  except (OSError, ValueError, RuntimeError):
    return DEFAULT_GIT_PUSH_TIMEOUT_SECONDS

  testing_cfg = cfg.get("testing") if isinstance(cfg, dict) else None
  if not isinstance(testing_cfg, dict):
    return DEFAULT_GIT_PUSH_TIMEOUT_SECONDS

  base_timeout = DEFAULT_GIT_PUSH_TIMEOUT_SECONDS
  raw_timeout = testing_cfg.get("regressionTimeoutSeconds")
  if (
      not isinstance(raw_timeout, bool)
      and isinstance(raw_timeout, (int, float))
      and math.isfinite(float(raw_timeout))
      and float(raw_timeout) >= 1.0
  ):
    base_timeout = max(
        DEFAULT_GIT_PUSH_TIMEOUT_SECONDS,
        float(raw_timeout) + GIT_PUSH_TIMEOUT_BUFFER_SECONDS,
    )

  serialize_host_tests = testing_cfg.get("serializeHostTests")
  raw_lock_wait = testing_cfg.get("testLockWaitSeconds")
  if (
      serialize_host_tests is True
      and not isinstance(raw_lock_wait, bool)
      and isinstance(raw_lock_wait, (int, float))
      and math.isfinite(float(raw_lock_wait))
      and float(raw_lock_wait) >= 0.0
  ):
    return base_timeout + float(raw_lock_wait)

  return base_timeout


def scrub_progress_text(raw: str) -> str:
  """Removes carriage-return progress-bar frames from captured CLI output.

  Args:
    raw: Raw stdout or stderr text captured from a subprocess.

  Returns:
    Clean text with zero carriage-return characters and only final line frames.
  """
  if not raw:
    return ""
  normalized = raw.replace("\r\n", "\n")
  cleaned_lines: List[str] = []
  for line in normalized.split("\n"):
    if "\r" in line:
      segments = [seg for seg in line.split("\r") if seg]
      line = segments[-1] if segments else ""
    stripped = line.rstrip()
    if stripped:
      cleaned_lines.append(stripped)
  return "\n".join(cleaned_lines)


def _non_tty_env(base_env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
  """Builds a non-interactive environment that suppresses PTY progress output.

  When ``base_env`` is provided (such as from ``sanitize_make_subprocess_env``),
  non-TTY defaults layer directly onto a copy of ``base_env`` without restoring
  stripped keys from ``os.environ``.
  """
  env = dict(os.environ) if base_env is None else dict(base_env)
  env["GIT_TERMINAL_PROMPT"] = "0"
  env["GH_PROMPT_DISABLED"] = "1"
  env["GCM_INTERACTIVE"] = "never"
  env["NO_COLOR"] = "1"
  env["TERM"] = "dumb"
  return env


def _run_non_tty(
    cmd: Sequence[str],
    cwd: str,
    *,
    timeout: float = 60.0,
    env: Optional[Mapping[str, str]] = None,
) -> subprocess.CompletedProcess:
  """Runs a subprocess with ``shell=False``, ``stdin=DEVNULL``, and non-TTY env."""
  eff_env = _non_tty_env(env)
  try:
    return subprocess.run(
        list(cmd),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=timeout,
        env=eff_env,
    )
  except (subprocess.SubprocessError, OSError) as exc:
    return subprocess.CompletedProcess(
        args=list(cmd),
        returncode=128,
        stdout="",
        stderr=str(exc),
    )


def _is_safe_branch_name(branch: str) -> bool:
  """Returns True when ``branch`` is a non-empty ref name not starting with '-'."""
  clean = (branch or "").strip()
  return bool(clean) and not clean.startswith("-") and " " not in clean


def _disarm_and_fail(
    state_dir: str,
    gate_name: str,
    step_name: str,
    *,
    scar_id: str,
    code: str,
    detail: str,
    rejected: str,
    reflex: str,
    target: str,
) -> AutopilotGateOutcome:
  """Disarms Post-Commit Autopilot immediately and returns a structured failure."""
  clean_detail = scrub_progress_text(detail) or "Sub-step failed."
  disarm_autopilot_if_armed(
      state_dir, f"{gate_name} failed at {step_name}: {clean_detail}"
  )
  return AutopilotGateOutcome(
      ok=False,
      failure=GateFailure(
          scar_id=scar_id,
          code=code,
          trigger=f"[{gate_name}:{step_name}] {clean_detail}",
          rejected=rejected,
          reflex=reflex,
          target=target,
      ),
  )


def _require_armed_autopilot(
    repo_root: str,
    gate_name: str,
    *,
    transcript_path: str = "",
    target: str = "T50",
) -> Optional[AutopilotGateOutcome]:
  """Verifies verified human-armed Post-Commit Autopilot before running a composite gate.

  Args:
    repo_root: Workspace Git repository root directory.
    gate_name: Canonical composite gate name for error messages.
    transcript_path: Optional active session transcript JSONL path.
    target: Workflow target ID for Vector 4 Reflex metadata.

  Returns:
    ``None`` when autopilot is validly armed, or a failing
    ``AutopilotGateOutcome`` with ``SCAR-PROC-0102`` when disarmed.
  """
  state_dir = os.path.join(os.path.abspath(repo_root), ".workflow", "state")
  if not os.path.isdir(state_dir) or not is_verified_autopilot_armed(
      state_dir, transcript_path=transcript_path
  ):
    return AutopilotGateOutcome(
        ok=False,
        failure=GateFailure(
            scar_id="PROC-0102",
            code="AUTOPILOT_NOT_ARMED",
            trigger=(
                f"Composite target '{gate_name}' requires verified human-armed"
                " Post-Commit Autopilot."
            ),
            rejected=(
                f"Executing '{gate_name}' while Post-Commit Autopilot is"
                " disarmed or unverified."
            ),
            reflex=(
                "Obtain explicit human Target 50 autopilot approval and run"
                " 'make -f .workflow/state/Makefile arm-autopilot' in its own"
                " shell call, or follow standard manual pause gates."
            ),
            target=target,
        ),
    )
  return None


def _list_git_remotes(repo_root: str) -> List[str]:
  """Returns configured Git remote names in repository order."""
  proc = _run_non_tty(["git", "remote"], repo_root, timeout=15.0)
  if proc.returncode != 0:
    return []
  return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]


def _resolve_default_branch(repo_root: str) -> str:
  """Resolves the repository default branch (for example ``main`` or ``master``)."""
  sym = _run_non_tty(
      ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
      repo_root,
      timeout=15.0,
  )
  if sym.returncode == 0:
    raw = (sym.stdout or "").strip()
    candidate = raw.split("/", 1)[1] if "/" in raw else raw
    if _is_safe_branch_name(candidate):
      return candidate
  for candidate in ("main", "master"):
    chk = _run_non_tty(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{candidate}"],
        repo_root,
        timeout=15.0,
    )
    if chk.returncode == 0:
      return candidate
    rem = _run_non_tty(
        [
            "git",
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/remotes/origin/{candidate}",
        ],
        repo_root,
        timeout=15.0,
    )
    if rem.returncode == 0:
      return candidate
  return "main"


def _is_branch_checked_out_in_sibling_worktree(
    repo_root: str, branch_name: str
) -> bool:
  """Returns True when ``branch_name`` is checked out in a sibling Git worktree."""
  if not _is_safe_branch_name(branch_name):
    return False
  top = _run_non_tty(
      ["git", "rev-parse", "--show-toplevel"], repo_root, timeout=15.0
  )
  current_real = os.path.realpath(
      (top.stdout or "").strip() if top.returncode == 0 else repo_root
  )
  wt = _run_non_tty(
      ["git", "worktree", "list", "--porcelain"], repo_root, timeout=15.0
  )
  if wt.returncode != 0:
    return False
  target_ref = f"refs/heads/{branch_name}"
  cur_wt_path = ""
  for line in (wt.stdout or "").splitlines():
    stripped = line.strip()
    if not stripped:
      cur_wt_path = ""
      continue
    if stripped.startswith("worktree "):
      cur_wt_path = stripped[len("worktree "):].strip()
    elif stripped.startswith("branch ") and cur_wt_path:
      ref = stripped[len("branch "):].strip()
      if ref == target_ref and os.path.realpath(cur_wt_path) != current_real:
        return True
  return False


def _query_issue_closure_state(
    repo_root: str, hosting_mode: str, ticket_id: str
) -> Tuple[str, Optional[bool]]:
  """Queries linked issue closure status after forge merge."""
  if hosting_mode == "PURE_GIT":
    return "LOCAL", None
  if hosting_mode == "GITHUB":
    match = _GH_TICKET_NUM_RE.match((ticket_id or "").strip())
    if not match:
      return "UNKNOWN", None
    proc = _run_non_tty(
        ["gh", "issue", "view", match.group(1), "--json", "state,closedAt"],
        repo_root,
        timeout=20.0,
    )
    if proc.returncode != 0:
      return "UNKNOWN", None
    try:
      data = json.loads(proc.stdout or "{}")
    except ValueError:
      return "UNKNOWN", None
    state = str(data.get("state") or "").strip().upper()
    if state == "CLOSED":
      return "CLOSED", True
    if state == "OPEN":
      return "OPEN", False
    return state or "UNKNOWN", None
  return "UNKNOWN", None


def run_autopilot_commit_push(
    req: AutopilotCommitPushRequest,
) -> AutopilotGateOutcome:
  """Commits staged changes, runs ``check-post-commit``, advances T50, and pushes non-TTY.

  Args:
    req: Frozen ``AutopilotCommitPushRequest`` payload.

  Returns:
    ``AutopilotGateOutcome`` with commit and push summary or fail-closed failure.
  """
  repo_root = os.path.abspath(req.repo_root)
  state_dir = os.path.join(repo_root, ".workflow", "state")
  denied = _require_armed_autopilot(
      repo_root,
      "autopilot-commit-push",
      transcript_path=req.transcript_path,
      target="T50",
  )
  if denied is not None:
    return denied

  active = ActiveStateStore(state_dir).load()
  if active is None or active.is_terminal() or active.target != "T50":
    curr_desc = active.target if active is not None else "UNKNOWN"
    return _disarm_and_fail(
        state_dir,
        "autopilot-commit-push",
        "check_active_target",
        scar_id="ARCH-0006",
        code="AUTOPILOT_WRONG_TARGET",
        detail=f"Expected active target T50, found '{curr_desc}'.",
        rejected="Running autopilot-commit-push outside active Target 50.",
        reflex="Inspect .workflow/state/99_next_action.md and follow the active target protocol.",
        target="T50",
    )

  tree_err = check_approved_tree(repo_root)
  if tree_err is not None:
    return _disarm_and_fail(
        state_dir,
        "autopilot-commit-push",
        "check_approved_tree",
        scar_id=tree_err.scar_id,
        code=tree_err.code,
        detail=tree_err.trigger,
        rejected=tree_err.rejected,
        reflex=tree_err.reflex,
        target="T50",
    )

  msg_err = check_commit_msg(repo_root, commit_msg_file=req.commit_msg_file)
  if msg_err is not None:
    return _disarm_and_fail(
        state_dir,
        "autopilot-commit-push",
        "check_commit_msg",
        scar_id=msg_err.scar_id,
        code=msg_err.code,
        detail=msg_err.trigger,
        rejected=msg_err.rejected,
        reflex=msg_err.reflex,
        target="T50",
    )

  msg_path = (
      req.commit_msg_file
      if req.commit_msg_file and os.path.isabs(req.commit_msg_file)
      else os.path.join(
          repo_root,
          req.commit_msg_file or os.path.join(".workflow", "state", "50_commit_msg.txt"),
      )
  )
  commit_proc = _run_non_tty(
      ["git", "commit", "-F", msg_path], repo_root, timeout=60.0
  )
  if commit_proc.returncode != 0:
    detail = scrub_progress_text(commit_proc.stderr or commit_proc.stdout)
    return _disarm_and_fail(
        state_dir,
        "autopilot-commit-push",
        "git_commit",
        scar_id="GIT-0020",
        code="AUTOPILOT_COMMIT_FAILED",
        detail=detail or f"git commit exited {commit_proc.returncode}.",
        rejected="Continuing Post-Commit Autopilot after git commit failed.",
        reflex=(
            "Fix the commit or hook failure, verify .workflow/state/50_commit_msg.txt,"
            " and run 'git commit -F .workflow/state/50_commit_msg.txt' manually."
        ),
        target="T50",
    )

  post_res = check_post_commit(repo_root, commit_msg_file=req.commit_msg_file)
  if not post_res.ok:
    pf = post_res.failure
    return _disarm_and_fail(
        state_dir,
        "autopilot-commit-push",
        "check_post_commit",
        scar_id=pf.scar_id if pf else "GIT-0020",
        code=pf.code if pf else "POST_COMMIT_GATE_FAILED",
        detail=pf.trigger if pf else "check-post-commit failed.",
        rejected=pf.rejected if pf else "Advancing past T50 with invalid HEAD commit.",
        reflex=pf.reflex if pf else "Run make -f .workflow/state/Makefile check-post-commit to inspect HEAD.",
        target="T50",
    )

  sha_proc = _run_non_tty(["git", "rev-parse", "HEAD"], repo_root, timeout=15.0)
  commit_sha = (sha_proc.stdout or "").strip() if sha_proc.returncode == 0 else ""
  br_proc = _run_non_tty(
      ["git", "branch", "--show-current"], repo_root, timeout=15.0
  )
  branch = (br_proc.stdout or "").strip() if br_proc.returncode == 0 else ""
  if not _is_safe_branch_name(branch) or branch in _PROTECTED_DEFAULT_BRANCHES:
    return _disarm_and_fail(
        state_dir,
        "autopilot-commit-push",
        "check_branch",
        scar_id="GIT-0025",
        code="INVALID_FEATURE_BRANCH",
        detail=f"Cannot push feature commit from branch '{branch or 'DETACHED'}'.",
        rejected="Pushing directly from detached HEAD or a protected default branch at Target 50.",
        reflex="Switch to the active ticket feature branch before pushing.",
        target="T60",
    )

  remotes = _list_git_remotes(repo_root)
  if not remotes:
    outcome = advance_workflow_target_outcome(
        "T50",
        "T70",
        evidence={
            "humanCommitApproved": True,
            "skipMainFetch": True,
            "transcriptPath": req.transcript_path,
        },
        workspace_dir=repo_root,
        state_dir=state_dir,
    )
    if not outcome.ok:
      of = outcome.failure
      return _disarm_and_fail(
          state_dir,
          "autopilot-commit-push",
          "advance_t50_to_t70",
          scar_id=of.scar_id if of else "ARCH-0006",
          code=of.code if of else "INVALID_TARGET_TRANSITION",
          detail=of.trigger if of else outcome.message,
          rejected=of.rejected if of else "Advancing local-only T50 to T70 failed.",
          reflex=of.reflex if of else "Run make -f .workflow/state/Makefile bot-quiescence APPROVED=1 after inspecting state.",
          target="T70",
      )
    payload = {
        "ok": True,
        "commitSha": commit_sha,
        "branch": branch,
        "pushStatus": "skipped_no_remote",
        "activeTarget": "T70",
    }
    return AutopilotGateOutcome(
        ok=True,
        json_payload=payload,
        text_output=(
            f"SUCCESS: Committed {commit_sha[:12]} on {branch}"
            " (local-only PURE_GIT; skipped T60 push, active target T70).\n"
        ),
    )

  remote_name = "origin" if "origin" in remotes else remotes[0]
  t60_outcome = advance_workflow_target_outcome(
      "T50",
      "T60",
      evidence={
          "humanCommitApproved": True,
          "skipMainFetch": bool(req.no_fetch),
          "transcriptPath": req.transcript_path,
      },
      workspace_dir=repo_root,
      state_dir=state_dir,
  )
  if not t60_outcome.ok:
    of = t60_outcome.failure
    if (
        of is not None
        and of.code == "UPSTREAM_MAIN_CONFLICT"
        and ApprovalStateStore(state_dir).load().has_armed_autopilot()
    ):
      return AutopilotGateOutcome(ok=False, failure=of)
    return _disarm_and_fail(
        state_dir,
        "autopilot-commit-push",
        "advance_t50_to_t60",
        scar_id=of.scar_id if of else "GIT-0020",
        code=of.code if of else "INVALID_TARGET_TRANSITION",
        detail=of.trigger if of else t60_outcome.message,
        rejected=of.rejected if of else "Advancing T50 to T60 failed.",
        reflex=of.reflex if of else "Inspect upstream sync state and run make -f .workflow/state/Makefile push APPROVED=1 manually.",
        target="T60",
    )

  push_proc = _run_non_tty(
      ["git", "push", "--no-progress", "-u", remote_name, branch],
      repo_root,
      timeout=resolve_git_push_timeout_seconds(repo_root),
      env=sanitize_make_subprocess_env(),
  )
  if push_proc.returncode != 0:
    detail = scrub_progress_text(push_proc.stderr or push_proc.stdout)
    return _disarm_and_fail(
        state_dir,
        "autopilot-commit-push",
        "git_push",
        scar_id="GIT-0020",
        code="AUTOPILOT_PUSH_FAILED",
        detail=detail or f"git push exited {push_proc.returncode}.",
        rejected="Continuing Post-Commit Autopilot after remote push failed.",
        reflex=(
            f"Resolve the remote push error and run 'git push --no-progress -u"
            f" {remote_name} {branch}' after operator confirmation."
        ),
        target="T60",
    )

  payload = {
      "ok": True,
      "commitSha": commit_sha,
      "branch": branch,
      "remote": remote_name,
      "pushStatus": "pushed",
      "activeTarget": "T60",
  }
  return AutopilotGateOutcome(
      ok=True,
      json_payload=payload,
      text_output=(
          f"SUCCESS: Committed {commit_sha[:12]} and pushed {branch} to"
          f" {remote_name} (active target T60).\n"
      ),
  )


def run_autopilot_land(req: AutopilotLandRequest) -> AutopilotGateOutcome:
  """Validates ``70_bot_triage.json``, lands PR/MR/local squash, syncs HEAD, and enters T90.

  Args:
    req: Frozen ``AutopilotLandRequest`` payload.

  Returns:
    ``AutopilotGateOutcome`` with merged HEAD SHA and issue state or failure.
  """
  repo_root = os.path.abspath(req.repo_root)
  state_dir = os.path.join(repo_root, ".workflow", "state")
  denied = _require_armed_autopilot(
      repo_root,
      "autopilot-land",
      transcript_path=req.transcript_path,
      target="T70",
  )
  if denied is not None:
    return denied

  rep_fail, _ = run_check_report_gate(repo_root, "bot_triage")
  if rep_fail is not None:
    return _disarm_and_fail(
        state_dir,
        "autopilot-land",
        "check_report_bot_triage",
        scar_id=rep_fail.scar_id,
        code=rep_fail.code,
        detail=rep_fail.trigger,
        rejected=rep_fail.rejected,
        reflex=rep_fail.reflex,
        target="T70",
    )

  triage_res = validate_bot_triage_ready_for_landing(state_dir)
  if not triage_res.valid:
    return _disarm_and_fail(
        state_dir,
        "autopilot-land",
        "validate_bot_triage",
        scar_id="PROC-0162",
        code="BOT_TRIAGE_NOT_READY",
        detail="; ".join(triage_res.errors) or "70_bot_triage.json is not ready_to_land.",
        rejected="Landing without a validated ready_to_land 70_bot_triage.json.",
        reflex="Resolve CI or bot findings, submit 70_bot_triage.json with ready_to_land: true, and follow Target 75 manually.",
        target="T70",
    )

  triage_data = load_json_report(state_dir, BOT_TRIAGE_JSON_FILENAME) or {}
  halt_reason = check_bot_triage_autopilot_halt(
      state_dir, triage_data, persist_disarm=True
  )
  if halt_reason is not None:
    return _disarm_and_fail(
        state_dir,
        "autopilot-land",
        "bot_triage_halt",
        scar_id="PROC-0102",
        code="AUTOPILOT_TRIAGE_HALT",
        detail=halt_reason,
        rejected="Landing under autopilot when blocking Target 70 findings exist.",
        reflex="Inspect .workflow/state/70_bot_triage.md and remediate blocking findings manually.",
        target="T70",
    )

  active = ActiveStateStore(state_dir).load()
  if active is None or active.is_terminal() or active.target not in ("T70", "T75"):
    curr_desc = active.target if active is not None else "UNKNOWN"
    return _disarm_and_fail(
        state_dir,
        "autopilot-land",
        "check_active_target",
        scar_id="ARCH-0006",
        code="AUTOPILOT_WRONG_TARGET",
        detail=f"Expected active target T70 or T75, found '{curr_desc}'.",
        rejected="Running autopilot-land outside Target 70 or Target 75.",
        reflex="Inspect .workflow/state/99_next_action.md and follow the active target protocol.",
        target="T70",
    )

  raw_mode = str(triage_data.get("hosting_mode") or "").strip().upper()
  if not raw_mode:
    cfg = resolve_workflow_config(workspace_dir=repo_root)
    raw_mode = resolve_forge_provider(repo_root=repo_root, config=cfg).provider_name.upper()
  hosting_mode = raw_mode
  pr_number = req.pr_number if req.pr_number is not None else triage_data.get("pr_number")
  if isinstance(pr_number, bool) or not isinstance(pr_number, int):
    pr_number = None

  br_proc = _run_non_tty(["git", "branch", "--show-current"], repo_root, timeout=15.0)
  current_branch = (br_proc.stdout or "").strip() if br_proc.returncode == 0 else ""
  feature_branch = (req.branch or "").strip() or current_branch or (active.branch or "").strip()
  default_branch = _resolve_default_branch(repo_root)
  ticket_id = resolve_active_ticket_id(state_dir)

  if active.target == "T70":
    t75_outcome = advance_workflow_target_outcome(
        "T70",
        "T75",
        evidence={
            "skipMainFetch": bool(req.no_fetch),
            "transcriptPath": req.transcript_path,
        },
        workspace_dir=repo_root,
        state_dir=state_dir,
    )
    if not t75_outcome.ok:
      of = t75_outcome.failure
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "advance_t70_to_t75",
          scar_id=of.scar_id if of else "ARCH-0006",
          code=of.code if of else "INVALID_TARGET_TRANSITION",
          detail=of.trigger if of else t75_outcome.message,
          rejected=of.rejected if of else "Advancing T70 to T75 failed.",
          reflex=of.reflex if of else "Run make -f .workflow/state/Makefile ready-to-land manually.",
          target="T75",
      )

  t80_outcome = advance_workflow_target_outcome(
      "T75",
      "T80",
      evidence={
          "humanLandingApproved": True,
          "skipMainFetch": bool(req.no_fetch),
          "transcriptPath": req.transcript_path,
      },
      workspace_dir=repo_root,
      state_dir=state_dir,
  )
  if not t80_outcome.ok:
    of = t80_outcome.failure
    return _disarm_and_fail(
        state_dir,
        "autopilot-land",
        "advance_t75_to_t80",
        scar_id=of.scar_id if of else "PROC-0102",
        code=of.code if of else "INVALID_TARGET_TRANSITION",
        detail=of.trigger if of else t80_outcome.message,
        rejected=of.rejected if of else "Advancing T75 to T80 failed.",
        reflex=of.reflex if of else "Inspect Target 75 blockers and run make -f .workflow/state/Makefile land APPROVED=1 manually.",
        target="T80",
    )

  remotes = _list_git_remotes(repo_root)
  remote_name = "origin" if "origin" in remotes else (remotes[0] if remotes else "")
  detached_head = False
  deleted_remote = False
  deleted_local = False

  if hosting_mode == "GITHUB":
    target_ref = str(pr_number) if pr_number else feature_branch
    if not target_ref or target_ref.startswith("-"):
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "forge_merge",
          scar_id="GIT-0030",
          code="MISSING_PR_REFERENCE",
          detail="Missing valid PR number or feature branch for gh pr merge.",
          rejected="Invoking gh pr merge without a valid target reference.",
          reflex="Pass PR=<number> to autopilot-land or run 'gh pr merge <PR> --squash' manually.",
          target="T80",
      )
    merge_proc = _run_non_tty(
        ["gh", "pr", "merge", target_ref, "--squash"],
        repo_root,
        timeout=120.0,
    )
    if merge_proc.returncode != 0:
      detail = scrub_progress_text(merge_proc.stderr or merge_proc.stdout)
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "forge_merge",
          scar_id="GIT-0020",
          code="AUTOPILOT_MERGE_FAILED",
          detail=detail or f"gh pr merge exited {merge_proc.returncode}.",
          rejected="Continuing Target 80 landing after gh pr merge failed.",
          reflex=f"Inspect PR #{target_ref} merge checks and run 'gh pr merge {target_ref} --squash' manually.",
          target="T80",
      )
  elif hosting_mode == "GITLAB":
    target_ref = str(pr_number) if pr_number else feature_branch
    if not target_ref or target_ref.startswith("-"):
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "forge_merge",
          scar_id="GIT-0030",
          code="MISSING_MR_REFERENCE",
          detail="Missing valid MR IID or feature branch for glab mr merge.",
          rejected="Invoking glab mr merge without a valid target reference.",
          reflex="Pass PR=<iid> to autopilot-land or run 'glab mr merge <IID> --squash --yes' manually.",
          target="T80",
      )
    merge_proc = _run_non_tty(
        ["glab", "mr", "merge", target_ref, "--squash", "--yes"],
        repo_root,
        timeout=120.0,
    )
    if merge_proc.returncode != 0:
      detail = scrub_progress_text(merge_proc.stderr or merge_proc.stdout)
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "forge_merge",
          scar_id="GIT-0020",
          code="AUTOPILOT_MERGE_FAILED",
          detail=detail or f"glab mr merge exited {merge_proc.returncode}.",
          rejected="Continuing Target 80 landing after glab mr merge failed.",
          reflex=f"Inspect MR !{target_ref} merge checks and run 'glab mr merge {target_ref} --squash --yes' manually.",
          target="T80",
      )
  elif hosting_mode == "PURE_GIT":
    if not _is_safe_branch_name(feature_branch) or feature_branch == default_branch:
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "pure_git_merge",
          scar_id="GIT-0025",
          code="INVALID_FEATURE_BRANCH",
          detail=f"Cannot squash-merge branch '{feature_branch}' into '{default_branch}'.",
          rejected="Running Pure Git squash-merge without a distinct feature branch.",
          reflex="Verify the active feature branch and perform local squash-merge manually.",
          target="T80",
      )
    msg_path = os.path.join(state_dir, "50_commit_msg.txt")
    if not os.path.isfile(msg_path):
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "pure_git_merge",
          scar_id="GIT-0020",
          code="MISSING_COMMIT_MSG",
          detail="Missing .workflow/state/50_commit_msg.txt for Pure Git squash commit.",
          rejected="Creating a local squash commit without the approved commit message file.",
          reflex="Restore .workflow/state/50_commit_msg.txt and run local squash-merge manually.",
          target="T80",
      )
    sibling_holds_default = _is_branch_checked_out_in_sibling_worktree(
        repo_root, default_branch
    )
    if sibling_holds_default:
      if not remote_name:
        return _disarm_and_fail(
            state_dir,
            "autopilot-land",
            "pure_git_merge",
            scar_id="GIT-0025",
            code="WORKTREE_DEFAULT_BRANCH_LOCKED",
            detail=f"Branch '{default_branch}' is checked out in a sibling worktree and no remote exists.",
            rejected="Mutating a sibling worktree branch without a shared remote.",
            reflex=f"Switch to the primary worktree holding '{default_branch}' and merge '{feature_branch}' manually.",
            target="T80",
        )
      fetch_pg = _run_non_tty(
          ["git", "fetch", "--no-progress", remote_name, default_branch],
          repo_root,
          timeout=60.0,
      )
      if fetch_pg.returncode != 0:
        return _disarm_and_fail(
            state_dir,
            "autopilot-land",
            "git_fetch_default",
            scar_id="GIT-0020",
            code="AUTOPILOT_FETCH_FAILED",
            detail=scrub_progress_text(fetch_pg.stderr or fetch_pg.stdout),
            rejected="Syncing detached default branch after git fetch failed.",
            reflex=f"Run 'git fetch {remote_name} {default_branch}' and merge manually.",
            target="T80",
        )
      co_pg = _run_non_tty(
          ["git", "checkout", "--detach", f"{remote_name}/{default_branch}"],
          repo_root,
          timeout=30.0,
      )
      detached_head = True
    else:
      co_pg = _run_non_tty(
          ["git", "checkout", default_branch], repo_root, timeout=30.0
      )
    if co_pg.returncode != 0:
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "git_checkout_default",
          scar_id="GIT-0025",
          code="AUTOPILOT_CHECKOUT_FAILED",
          detail=scrub_progress_text(co_pg.stderr or co_pg.stdout),
          rejected="Switching to default branch during Pure Git landing failed.",
          reflex=f"Inspect working tree and check out '{default_branch}' manually.",
          target="T80",
      )
    sq_proc = _run_non_tty(
        ["git", "merge", "--squash", feature_branch], repo_root, timeout=60.0
    )
    if sq_proc.returncode != 0:
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "pure_git_merge",
          scar_id="GIT-0020",
          code="AUTOPILOT_SQUASH_MERGE_FAILED",
          detail=scrub_progress_text(sq_proc.stderr or sq_proc.stdout),
          rejected="Squash-merging feature branch in Pure Git Mode failed.",
          reflex=f"Resolve merge conflicts between '{default_branch}' and '{feature_branch}' manually.",
          target="T80",
      )
    cm_proc = _run_non_tty(
        ["git", "commit", "-F", msg_path], repo_root, timeout=60.0
    )
    if cm_proc.returncode != 0:
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "pure_git_commit",
          scar_id="GIT-0020",
          code="AUTOPILOT_SQUASH_COMMIT_FAILED",
          detail=scrub_progress_text(cm_proc.stderr or cm_proc.stdout),
          rejected="Committing Pure Git squash-merge failed.",
          reflex="Run 'git commit -F .workflow/state/50_commit_msg.txt' manually.",
          target="T80",
      )
    if remote_name:
      push_ref = f"HEAD:{default_branch}" if detached_head else default_branch
      p_pg = _run_non_tty(
          ["git", "push", "--no-progress", remote_name, push_ref],
          repo_root,
          timeout=resolve_git_push_timeout_seconds(repo_root),
          env=sanitize_make_subprocess_env(),
      )
      if p_pg.returncode != 0:
        return _disarm_and_fail(
            state_dir,
            "autopilot-land",
            "pure_git_push",
            scar_id="GIT-0020",
            code="AUTOPILOT_PUSH_FAILED",
            detail=scrub_progress_text(p_pg.stderr or p_pg.stdout),
            rejected="Pushing merged default branch in Pure Git Mode failed.",
            reflex=f"Run 'git push --no-progress {remote_name} {push_ref}' manually.",
            target="T80",
        )
  else:
    return _disarm_and_fail(
        state_dir,
        "autopilot-land",
        "check_hosting_mode",
        scar_id="GIT-0030",
        code="UNSUPPORTED_HOSTING_MODE",
        detail=f"Unsupported hosting_mode '{hosting_mode}' for autopilot-land.",
        rejected="Falling through to local squash-merge for an unknown hosting mode.",
        reflex="Set hosting_mode to GITHUB, GITLAB, or PURE_GIT in 70_bot_triage.json and land manually.",
        target="T80",
    )

  if hosting_mode in ("GITHUB", "GITLAB"):
    eff_remote = remote_name or "origin"
    fetch_proc = _run_non_tty(
        ["git", "fetch", "--no-progress", eff_remote, default_branch],
        repo_root,
        timeout=60.0,
    )
    if fetch_proc.returncode != 0:
      return _disarm_and_fail(
          state_dir,
          "autopilot-land",
          "git_fetch_default",
          scar_id="GIT-0020",
          code="AUTOPILOT_FETCH_FAILED",
          detail=scrub_progress_text(fetch_proc.stderr or fetch_proc.stdout),
          rejected="Fetching merged default branch after forge merge failed.",
          reflex=f"Run 'git fetch {eff_remote} {default_branch}' and sync HEAD manually.",
          target="T80",
      )
    sibling_holds_default = _is_branch_checked_out_in_sibling_worktree(
        repo_root, default_branch
    )
    has_local_default = (
        _run_non_tty(
            ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{default_branch}"],
            repo_root,
            timeout=15.0,
        ).returncode
        == 0
    )
    if sibling_holds_default or not has_local_default:
      co_proc = _run_non_tty(
          ["git", "checkout", "--detach", f"{eff_remote}/{default_branch}"],
          repo_root,
          timeout=30.0,
      )
      if co_proc.returncode != 0:
        return _disarm_and_fail(
            state_dir,
            "autopilot-land",
            "git_checkout_default",
            scar_id="GIT-0025",
            code="AUTOPILOT_CHECKOUT_FAILED",
            detail=scrub_progress_text(co_proc.stderr or co_proc.stdout),
            rejected="Checking out detached default branch after forge merge failed.",
            reflex=f"Run 'git checkout --detach {eff_remote}/{default_branch}' manually.",
            target="T80",
        )
      detached_head = True
    else:
      co_proc = _run_non_tty(
          ["git", "checkout", default_branch], repo_root, timeout=30.0
      )
      if co_proc.returncode != 0:
        det_proc = _run_non_tty(
            ["git", "checkout", "--detach", f"{eff_remote}/{default_branch}"],
            repo_root,
            timeout=30.0,
        )
        if det_proc.returncode != 0:
          return _disarm_and_fail(
              state_dir,
              "autopilot-land",
              "git_checkout_default",
              scar_id="GIT-0025",
              code="AUTOPILOT_CHECKOUT_FAILED",
              detail=scrub_progress_text(det_proc.stderr or co_proc.stderr),
              rejected="Checking out default branch after forge merge failed.",
              reflex=f"Run 'git checkout --detach {eff_remote}/{default_branch}' manually.",
              target="T80",
          )
        detached_head = True
      else:
        ff_proc = _run_non_tty(
            ["git", "merge", "--ff-only", f"{eff_remote}/{default_branch}"],
            repo_root,
            timeout=30.0,
        )
        if ff_proc.returncode != 0:
          return _disarm_and_fail(
              state_dir,
              "autopilot-land",
              "git_ff_default",
              scar_id="GIT-0020",
              code="AUTOPILOT_FF_FAILED",
              detail=scrub_progress_text(ff_proc.stderr or ff_proc.stdout),
              rejected="Fast-forwarding local default branch failed.",
              reflex=f"Run 'git merge --ff-only {eff_remote}/{default_branch}' manually.",
              target="T80",
          )
    if _is_safe_branch_name(feature_branch) and feature_branch != default_branch:
      ls_rem = _run_non_tty(
          [
              "git",
              "ls-remote",
              "--heads",
              eff_remote,
              f"refs/heads/{feature_branch}",
          ],
          repo_root,
          timeout=30.0,
      )
      if ls_rem.returncode != 0:
        deleted_remote = False
      elif (ls_rem.stdout or "").strip():
        del_rem = _run_non_tty(
            ["git", "push", "--no-progress", eff_remote, "--delete", feature_branch],
            repo_root,
            timeout=60.0,
        )
        deleted_remote = del_rem.returncode == 0
      else:
        deleted_remote = True

  if _is_safe_branch_name(feature_branch) and feature_branch != default_branch:
    has_local_feat = (
        _run_non_tty(
            ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{feature_branch}"],
            repo_root,
            timeout=15.0,
        ).returncode
        == 0
    )
    if has_local_feat:
      del_loc = _run_non_tty(
          ["git", "branch", "-D", "--", feature_branch], repo_root, timeout=15.0
      )
      deleted_local = del_loc.returncode == 0

  head_proc = _run_non_tty(["git", "rev-parse", "HEAD"], repo_root, timeout=15.0)
  head_sha = (head_proc.stdout or "").strip() if head_proc.returncode == 0 else ""
  issue_state, issue_closed = _query_issue_closure_state(
      repo_root, hosting_mode, ticket_id
  )

  t90_outcome = advance_workflow_target_outcome(
      "T80",
      "T90",
      evidence={
          "skipMainFetch": True,
          "transcriptPath": req.transcript_path,
      },
      workspace_dir=repo_root,
      state_dir=state_dir,
  )
  if not t90_outcome.ok:
    of = t90_outcome.failure
    return _disarm_and_fail(
        state_dir,
        "autopilot-land",
        "advance_t80_to_t90",
        scar_id=of.scar_id if of else "ARCH-0006",
        code=of.code if of else "INVALID_TARGET_TRANSITION",
        detail=of.trigger if of else t90_outcome.message,
        rejected=of.rejected if of else "Advancing T80 to T90 failed.",
        reflex=of.reflex if of else "Run make -f .workflow/state/Makefile codified-scars-consolidated manually.",
        target="T90",
    )

  payload = {
      "ok": True,
      "hostingMode": hosting_mode,
      "prNumber": pr_number,
      "headSha": head_sha,
      "defaultBranch": default_branch,
      "detachedHead": detached_head,
      "deletedLocalBranch": deleted_local,
      "deletedRemoteBranch": deleted_remote,
      "issueState": issue_state,
      "issueClosed": issue_closed,
      "activeTarget": "T90",
  }
  mode_note = (
      f"detached {remote_name or 'origin'}/{default_branch}"
      if detached_head
      else default_branch
  )
  return AutopilotGateOutcome(
      ok=True,
      json_payload=payload,
      text_output=(
          f"SUCCESS: Landed {hosting_mode} onto {mode_note} at {head_sha[:12]}"
          f" (issue={issue_state}, active target T90).\n"
      ),
  )


def _release_post_finish_locks_and_claims(
    repo_root: str, *, ticket_id: str = "", lock_dir: Optional[str] = None
) -> None:
  """Idempotently releases custom lock_dir mutexes and optional remote claims after finish."""
  norm_tid = canonicalize_ticket_id(ticket_id)
  released_tickets: List[str] = []
  try:
    from lib.workspace_mutex import WorkspaceMutex

    mutex = WorkspaceMutex(repo_root=repo_root, lock_dir=lock_dir)
    if norm_tid:
      mutex.release(norm_tid)
    released_tickets = mutex.release_workspace(repo_root)
  except (ImportError, OSError):
    pass

  try:
    cfg = resolve_workflow_config(workspace_dir=repo_root)
    if bool((cfg.get("tracker") or {}).get("enableRemoteClaims", False)):
      from lib.forges.pure_git import PureGitForgeProvider

      forge = PureGitForgeProvider(repo_root=repo_root)
      candidate_ids: List[str] = []
      for raw_tid in [norm_tid, *released_tickets]:
        cand = canonicalize_ticket_id(raw_tid)
        if cand and cand not in candidate_ids:
          candidate_ids.append(cand)
      for cand in candidate_ids:
        if forge.remote_claim_ref(cand):
          forge.delete_remote_claim(cand)
  except (ImportError, OSError, subprocess.SubprocessError):
    pass


def _has_makefile_target(repo_root: str, target_name: str) -> bool:
  """Returns True when a root Makefile declares ``<target_name>:``."""
  pattern = re.compile(rf"(?m)^{re.escape(target_name)}\s*:")
  for fname in _MAKEFILE_CANDIDATES:
    mk_path = os.path.join(repo_root, fname)
    if not os.path.isfile(mk_path):
      continue
    try:
      with open(mk_path, "r", encoding="utf-8", errors="replace") as fh:
        if pattern.search(fh.read()):
          return True
    except OSError:
      continue
  return False


def run_autopilot_finalize(
    req: AutopilotFinalizeRequest,
) -> AutopilotGateOutcome:
  """Validates T90 ledger/docs, commits/pushes dirty ledger files, releases locks, and finishes.

  Args:
    req: Frozen ``AutopilotFinalizeRequest`` payload.

  Returns:
    ``AutopilotGateOutcome`` with finalization summary or fail-closed failure.
  """
  repo_root = os.path.abspath(req.repo_root)
  state_dir = os.path.join(repo_root, ".workflow", "state")
  denied = _require_armed_autopilot(
      repo_root,
      "autopilot-finalize",
      transcript_path=req.transcript_path,
      target="T90",
  )
  if denied is not None:
    return denied

  active = ActiveStateStore(state_dir).load()
  if active is None or active.is_terminal() or not active.is_target_90():
    curr_desc = active.target if active is not None else "UNKNOWN"
    return _disarm_and_fail(
        state_dir,
        "autopilot-finalize",
        "check_active_target",
        scar_id="ARCH-0006",
        code="AUTOPILOT_WRONG_TARGET",
        detail=f"Expected active target T90, found '{curr_desc}'.",
        rejected="Running autopilot-finalize outside active Target 90.",
        reflex="Inspect .workflow/state/99_next_action.md and advance to Target 90 first.",
        target="T90",
    )

  ticket_id = (req.ticket or "").strip() or resolve_active_ticket_id(state_dir)

  from lib.scars.closeout import validate_scar_mining_receipt

  receipt_ok, receipt_reason, _ = validate_scar_mining_receipt(
      state_dir, expected_ticket_id=ticket_id
  )
  if not receipt_ok:
    return _disarm_and_fail(
        state_dir,
        "autopilot-finalize",
        "validate_scar_mining_receipt",
        scar_id="PROC-0162",
        code="SCAR_MINING_RECEIPT_REQUIRED",
        detail=receipt_reason,
        rejected="Finalizing Target 90 without a valid 90_scar_mining_receipt.json.",
        reflex=(
            "Run 'python3 scripts/scar_miner.py closeout --workspace ."
            " --autopilot --update-history' and complete Target 90 manually."
        ),
        target="T90",
    )

  hist_json = os.path.join(repo_root, ".workflow", "history.json")
  hist_md = os.path.join(repo_root, ".workflow", "history.md")
  if os.path.isfile(hist_json):
    from lib.history_ledger import HistoryLedgerScript

    h_out, h_err = io.StringIO(), io.StringIO()
    h_rc = HistoryLedgerScript().execute(
        args=["validate", "--history-json", hist_json, "--history-md", hist_md],
        stdout=h_out,
        stderr=h_err,
    )
    if h_rc != 0:
      detail = scrub_progress_text(h_err.getvalue() or h_out.getvalue())
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "validate_history_ledger",
          scar_id="PROC-0162",
          code="HISTORY_LEDGER_INVALID",
          detail=detail or f"history_ledger.py validate exited {h_rc}.",
          rejected="Committing or finishing with an invalid .workflow/history.json or history.md.",
          reflex="Run 'python3 scripts/history_ledger.py validate' and repair ledger parity before committing.",
          target="T90",
      )

  changelog_path = os.path.join(repo_root, "CHANGELOG.md")
  if os.path.isfile(changelog_path):
    from lib.changelog import ChangelogScript

    c_out, c_err = io.StringIO(), io.StringIO()
    c_rc = ChangelogScript().execute(
        args=["validate", "--file", changelog_path],
        stdout=c_out,
        stderr=c_err,
    )
    if c_rc != 0:
      detail = scrub_progress_text(c_err.getvalue() or c_out.getvalue())
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "validate_changelog",
          scar_id="DOC-0016",
          code="CHANGELOG_INVALID",
          detail=detail or f"changelog.py validate exited {c_rc}.",
          rejected="Committing or finishing with an invalid CHANGELOG.md Unreleased section.",
          reflex="Run 'python3 scripts/changelog.py validate --file CHANGELOG.md' and fix the reported entries.",
          target="T90",
      )

  docs_check_status = "skipped"
  if _has_makefile_target(repo_root, "docs-check"):
    make_exe = resolve_gnu_make()
    if make_exe is None:
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "make_docs_check",
          scar_id="SYS-0006",
          code="MISSING_GNU_MAKE",
          detail="GNU Make executable not found for 'make docs-check'.",
          rejected="Skipping configured make docs-check without GNU Make.",
          reflex="Install GNU Make and run 'make docs-check' manually.",
          target="T90",
      )
    sanitized_env = sanitize_make_subprocess_env()
    docs_proc = _run_non_tty(
        [make_exe, "docs-check"],
        repo_root,
        timeout=180.0,
        env=sanitized_env,
    )
    if docs_proc.returncode != 0:
      detail = scrub_progress_text(docs_proc.stderr or docs_proc.stdout)
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "make_docs_check",
          scar_id="PROC-0159",
          code="DOCS_CHECK_FAILED",
          detail=detail or f"make docs-check exited {docs_proc.returncode}.",
          rejected="Committing ledger updates or finishing while make docs-check fails.",
          reflex="Fix reported docstring or link errors, run 'make docs && make docs-check', and finish Target 90 manually.",
          target="T90",
      )
    docs_check_status = "passed"

  default_branch = _resolve_default_branch(repo_root)
  br_proc = _run_non_tty(["git", "branch", "--show-current"], repo_root, timeout=15.0)
  current_branch = (br_proc.stdout or "").strip() if br_proc.returncode == 0 else ""
  detached_head = current_branch == ""

  ledger_candidates = [
      ".workflow/history.json",
      ".workflow/history.md",
      "CHANGELOG.md",
  ]
  if ticket_id.upper().startswith("LOCAL-"):
    local_ticket_rel = f".workflow/tickets/{ticket_id.upper()}.json"
    if os.path.isfile(os.path.join(repo_root, local_ticket_rel)):
      ledger_candidates.append(local_ticket_rel)
  existing_ledger_paths = [
      rel for rel in ledger_candidates if os.path.exists(os.path.join(repo_root, rel))
  ]

  dirty_ledger_paths: List[str] = []
  if existing_ledger_paths:
    st_proc = _run_non_tty(
        ["git", "status", "--porcelain", "--", *existing_ledger_paths],
        repo_root,
        timeout=15.0,
    )
    if st_proc.returncode != 0:
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "git_status_ledger",
          scar_id="GIT-0025",
          code="GIT_STATUS_FAILED",
          detail=scrub_progress_text(st_proc.stderr or st_proc.stdout),
          rejected="Finalizing Target 90 when git status failed.",
          reflex="Run 'git status --short' and commit/push ledger updates manually.",
          target="T90",
      )
    for line in (st_proc.stdout or "").splitlines():
      if len(line) >= 4:
        rel_entry = line[3:].strip().strip('"')
        if rel_entry in existing_ledger_paths and rel_entry not in dirty_ledger_paths:
          dirty_ledger_paths.append(rel_entry)

  ledger_commit_status = "skipped_clean"
  ledger_push_status = "skipped_clean"
  if dirty_ledger_paths:
    if not detached_head and current_branch != default_branch:
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "check_ledger_branch",
          scar_id="GIT-0025",
          code="UNEXPECTED_TARGET90_BRANCH",
          detail=(
              f"Expected '{default_branch}' or detached HEAD at Target 90,"
              f" found '{current_branch}'."
          ),
          rejected="Committing Target 90 ledger updates on a non-default branch.",
          reflex=f"Switch to '{default_branch}' or detached origin/{default_branch} and commit ledger updates manually.",
          target="T90",
      )
    staged_proc = _run_non_tty(
        ["git", "diff", "--cached", "--name-only"], repo_root, timeout=15.0
    )
    if staged_proc.returncode != 0:
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "check_staged_ledger",
          scar_id="GIT-0025",
          code="GIT_DIFF_CACHED_FAILED",
          detail=scrub_progress_text(staged_proc.stderr or staged_proc.stdout),
          rejected="Committing ledger updates when staged index could not be inspected.",
          reflex="Inspect 'git status --short' and commit ledger files manually.",
          target="T90",
      )
    allowed_set = set(ledger_candidates)
    unexpected_staged = [
        ln.strip()
        for ln in (staged_proc.stdout or "").splitlines()
        if ln.strip() and ln.strip() not in allowed_set
    ]
    if unexpected_staged:
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "check_staged_ledger",
          scar_id="GIT-0025",
          code="UNEXPECTED_STAGED_FILES",
          detail=(
              "Unrelated staged file(s) present in Git index:"
              f" {', '.join(unexpected_staged)}"
          ),
          rejected=(
              "Pushing unrelated staged files to the default branch under a"
              " Target 90 docs(history) commit."
          ),
          reflex=(
              "Unstage or inspect unrelated index changes with 'git status"
              " --short' before committing Target 90 ledger files manually."
          ),
          target="T90",
      )
    add_proc = _run_non_tty(
        ["git", "add", "--", *dirty_ledger_paths], repo_root, timeout=30.0
    )
    if add_proc.returncode != 0:
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "git_add_ledger",
          scar_id="GIT-0020",
          code="LEDGER_STAGE_FAILED",
          detail=scrub_progress_text(add_proc.stderr or add_proc.stdout),
          rejected="Staging Target 90 ledger files failed.",
          reflex="Stage .workflow/history.json, .workflow/history.md, and CHANGELOG.md manually.",
          target="T90",
      )
    commit_msg = f"docs(history): record {ticket_id or 'ticket'}"
    cm_proc = _run_non_tty(
        ["git", "commit", "--only", "-m", commit_msg, "--", *dirty_ledger_paths],
        repo_root,
        timeout=60.0,
    )
    if cm_proc.returncode != 0:
      return _disarm_and_fail(
          state_dir,
          "autopilot-finalize",
          "git_commit_ledger",
          scar_id="GIT-0020",
          code="LEDGER_COMMIT_FAILED",
          detail=scrub_progress_text(cm_proc.stderr or cm_proc.stdout),
          rejected="Committing Target 90 ledger updates failed.",
          reflex=f"Inspect git status and run 'git commit -m \"{commit_msg}\"' manually.",
          target="T90",
      )
    ledger_commit_status = "committed"

    remotes = _list_git_remotes(repo_root)
    if not remotes:
      ledger_push_status = "skipped_no_remote"
    else:
      remote_name = "origin" if "origin" in remotes else remotes[0]
      push_ref = f"HEAD:{default_branch}" if detached_head else default_branch
      push_proc = _run_non_tty(
          ["git", "push", "--no-progress", remote_name, push_ref],
          repo_root,
          timeout=resolve_git_push_timeout_seconds(repo_root),
          env=sanitize_make_subprocess_env(),
      )
      if push_proc.returncode != 0:
        detail = scrub_progress_text(push_proc.stderr or push_proc.stdout)
        return _disarm_and_fail(
            state_dir,
            "autopilot-finalize",
            "git_push_ledger",
            scar_id="GIT-0020",
            code="LEDGER_PUSH_FAILED",
            detail=detail or f"git push {remote_name} {push_ref} exited {push_proc.returncode}.",
            rejected=(
                "Continuing Target 90 finalize after direct push to default"
                " branch was rejected (branch protection or upstream divergence)."
            ),
            reflex=(
                "If branch protection forbids direct push, open a PR for the"
                " ledger commit; if upstream diverged, run 'git fetch"
                f" {remote_name} {default_branch} && git rebase"
                f" {remote_name}/{default_branch}' and push manually, then run"
                " 'make -f .workflow/state/Makefile finish'."
            ),
            target="T90",
        )
      ledger_push_status = "pushed"

  finish_outcome = advance_workflow_target_outcome(
      "T90",
      "T90",
      evidence={
          "complete": True,
          "transcriptPath": req.transcript_path,
      },
      workspace_dir=repo_root,
      state_dir=state_dir,
  )
  if not finish_outcome.ok:
    of = finish_outcome.failure
    return _disarm_and_fail(
        state_dir,
        "autopilot-finalize",
        "make_finish",
        scar_id=of.scar_id if of else "PROC-0162",
        code=of.code if of else "TARGET90_FINISH_FAILED",
        detail=of.trigger if of else finish_outcome.message,
        rejected=of.rejected if of else "Completing Target 90 make finish failed.",
        reflex=of.reflex if of else "Run 'make -f .workflow/state/Makefile finish' manually after fixing prerequisites.",
        target="T90",
    )

  _release_post_finish_locks_and_claims(
      repo_root, ticket_id=ticket_id, lock_dir=req.lock_dir
  )

  payload = {
      "ok": True,
      "ticketId": ticket_id,
      "docsCheckStatus": docs_check_status,
      "ledgerCommitStatus": ledger_commit_status,
      "ledgerPushStatus": ledger_push_status,
      "detachedHead": detached_head,
      "finished": True,
      "finishMessage": finish_outcome.message,
  }
  return AutopilotGateOutcome(
      ok=True,
      json_payload=payload,
      text_output=(
          f"SUCCESS: Finalized {ticket_id or 'ticket'} (docs-check={docs_check_status},"
          f" ledger={ledger_commit_status}/{ledger_push_status}).\n"
          f"{finish_outcome.message}\n"
      ),
  )


def dispatch_autopilot_composite_gate(script: Any) -> int:
  """Dispatches composite autopilot subcommands from ``WorkflowGatesScript``.

  Args:
    script: Active ``WorkflowGatesScript`` instance holding parsed CLI state.

  Returns:
    Process exit code (0 on success, 2 on fail-closed Vector 4 Reflex error).
  """
  gate = getattr(script, "gate", "")
  default_target = "T50"
  if gate == "autopilot-commit-push":
    req_cp = getattr(script, "autopilot_composite_request", None) or (
        AutopilotCommitPushRequest(
            repo_root=script.repo_root,
            commit_msg_file=getattr(script, "commit_msg_file", None),
            no_fetch=bool(getattr(script, "no_fetch", False)),
            transcript_path=getattr(script, "adv_transcript", ""),
        )
    )
    outcome = run_autopilot_commit_push(req_cp)
  elif gate == "autopilot-land":
    default_target = "T70"
    req_land = getattr(script, "autopilot_composite_request", None) or (
        AutopilotLandRequest(
            repo_root=script.repo_root,
            pr_number=getattr(script, "autopilot_pr", None),
            branch=getattr(script, "autopilot_branch", ""),
            no_fetch=bool(getattr(script, "no_fetch", False)),
            transcript_path=getattr(script, "adv_transcript", ""),
        )
    )
    outcome = run_autopilot_land(req_land)
  else:
    default_target = "T90"
    req_fin = getattr(script, "autopilot_composite_request", None) or (
        AutopilotFinalizeRequest(
            repo_root=script.repo_root,
            ticket=getattr(script, "ticket", None),
            lock_dir=getattr(script, "lock_dir", None),
            transcript_path=getattr(script, "adv_transcript", ""),
        )
    )
    outcome = run_autopilot_finalize(req_fin)

  if not outcome.ok:
    if outcome.failure is not None:
      return script._fail_from(outcome.failure, default_target=default_target)
    return script._fail(
        "PROC-0102",
        "AUTOPILOT_COMPOSITE_FAILED",
        f"Composite gate '{gate}' failed without a structured GateFailure.",
        "Returning exit 0 when a composite autopilot gate reported ok=False.",
        "Inspect .workflow/state/approvals.json and follow manual recovery.",
        target=default_target,
    )
  if script.as_json:
    script.stdout.write(json.dumps(outcome.json_payload) + "\n")
  elif outcome.text_output:
    script.stdout.write(outcome.text_output)
  return 0

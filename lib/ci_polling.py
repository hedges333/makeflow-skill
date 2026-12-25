"""Repository hosting mode discovery and CI quiescence polling facade (GH-213, GH-47, GH-314).

Backward-compatible facade delegating hosting detection and pull-request CI
polling to ``lib.forges.resolve_forge_provider`` while surfacing decoupled
``forgeMode`` and ``trackerMode`` fields alongside the existing response schema.
"""

from dataclasses import replace
import inspect
import json
import os
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence

from lib.approval_state import ApprovalStateStore
from lib.base_script import BaseScript, ScriptArgumentParser
from lib.config import (
    DEFAULT_CI_HUMAN_COMMENT_POLICY,
    PLUGIN_ROOT,
    VALID_CI_HUMAN_COMMENT_POLICIES,
    _parse_non_negative_int,
    _parse_positive_int,
    resolve_workflow_config,
)
from lib.config.agent_paths import PathContext
from lib.gates.autopilot_gates import check_poll_ci_autopilot_halt
from lib.signal_trap import SignalTrap
from lib.forges.github import (
    BranchProtectionPolicy,
    GitHubForgeProvider,
    PrReviewSummary,
    _BOT_AUTHOR_LOGINS,
    _DEFAULT_BRANCH_NAMES,
    _FAILURE_CONCLUSIONS,
    _PR_CORE_GRAPHQL_QUERY,
    _PR_STATUS_GRAPHQL_QUERY,
    _PR_WITH_PROTECTION_GRAPHQL_QUERY,
    _STATUS_CONTEXT_FAILURES,
    _build_parking_reason,
    _detect_workspace_branch,
    _evaluate_checks,
    _evaluate_pr_reviews,
    _extract_graphql_checks,
    _extract_pending_reviewers,
    _fetch_rest_branch_protection,
    _is_bot_author,
    _is_branch_protection_permission_error,
    _normalize_pr_payload,
    _parse_gh_graphql_result,
    _parse_iso_timestamp,
    _resolve_branch_protection_policy,
    _unwrap_nodes,
)
from lib.forges.pure_git import PureGitForgeProvider
from lib.forges.registry import resolve_forge_provider
from lib.trackers.registry import resolve_tracker_provider


def detect_hosting_mode(repo_dir: str = ".") -> str:
  """Detects the active Git forge provider name for ``repo_dir``.

  Delegates to ``resolve_forge_provider`` in ``"auto"`` mode, returning
  ``"github"`` when GitHub remote and ``gh`` CLI checks succeed, another
  registered forge provider name when detected, or ``"pure_git"`` otherwise.

  Args:
    repo_dir: Path to the Git repository directory to inspect.

  Returns:
    Lowercase forge provider identifier (for example ``"github"`` or
    ``"pure_git"``).
  """
  forge = resolve_forge_provider(
      repo_root=repo_dir, config={"forge": {"provider": "auto"}}
  )
  return forge.provider_name


def _resolve_tracker_mode_label(
    ws: str, cfg: Dict[str, Any], forge_provider: str
) -> str:
  """Resolves the active tracker provider name for poll output metadata."""
  try:
    return resolve_tracker_provider(
        repo_root=ws, config=cfg, forge_provider=forge_provider
    ).provider_name
  except ValueError:
    raw = str((cfg.get("tracker") or {}).get("provider") or "").strip().lower()
    return raw or "local"


def _build_optional_poll_callbacks(
    poll_method: Callable[..., Dict[str, Any]],
    wait_fn: Optional[Callable[[float], Any]],
    progress_fn: Optional[Callable[[Dict[str, Any]], None]],
    human_comment_policy: Optional[str] = None,
) -> Dict[str, Any]:
  """Filters optional kwargs to those supported by ``poll_method``."""
  extra: Dict[str, Any] = {}
  if wait_fn is None and progress_fn is None and human_comment_policy is None:
    return extra
  try:
    params = inspect.signature(poll_method).parameters
  except (TypeError, ValueError):
    params = {}
  has_var_kw = any(
      p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
  )
  if wait_fn is not None and (has_var_kw or "wait_fn" in params):
    extra["wait_fn"] = wait_fn
  if progress_fn is not None and (has_var_kw or "progress_fn" in params):
    extra["progress_fn"] = progress_fn
  if human_comment_policy is not None and (
      has_var_kw or "human_comment_policy" in params
  ):
    extra["human_comment_policy"] = human_comment_policy
  return extra


def poll_ci_status(
    pr_number: int,
    ws: str,
    quiescence_sec: Optional[int] = None,
    poll_interval_sec: Optional[int] = None,
    max_wait_sec: int = 600,
    hosting_mode: Optional[str] = None,
    expected_branch: Optional[str] = None,
    enable_peer_reviews: Optional[bool] = None,
    min_approvals: Optional[int] = None,
    require_code_owner_reviews: Optional[bool] = None,
    enable_session_parking: Optional[bool] = None,
    human_comment_policy: Optional[str] = None,
    *,
    context: Optional[PathContext] = None,
    wait_fn: Optional[Callable[[float], Any]] = None,
    progress_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
  """Polls change-request CI checks, bot comments, and opt-in peer reviews.

  Delegates execution to the resolved ``GitForgeProvider`` while preserving
  sole-developer zero-wait defaults, PR-branch firewalling, and backward
  compatibility with ``lib.ci_polling.detect_hosting_mode`` test seams.

  Args:
    pr_number: Pull or merge request number, or 0 for Pure Git fallback.
    ws: Workspace root directory path.
    quiescence_sec: Optional override for post-CI quiescence seconds (>= 0).
    poll_interval_sec: Optional override for polling sleep interval seconds (>= 1).
    max_wait_sec: Maximum total seconds before timeout.
    hosting_mode: Optional explicit forge provider override (for example
      ``"github"`` or ``"pure_git"``).
    expected_branch: Optional expected PR head branch name for firewalling.
    enable_peer_reviews: Optional override for ``ci.enablePeerReviews``.
    min_approvals: Optional override for ``ci.minApprovals``.
    require_code_owner_reviews: Optional override for ``ci.requireCodeOwnerReviews``.
    enable_session_parking: Optional override for ``ci.enableSessionParking``.
    human_comment_policy: Optional override for ``ci.humanCommentPolicy``
      (``"triage"``, ``"advisory"``, or ``"ignore"``).
    context: Optional immutable ``PathContext`` threaded into
      ``resolve_workflow_config``. When ``context.workspace_dir`` is ``None``,
      ``ws`` is bound as the effective workspace directory.
    wait_fn: Optional injectable wait callback passed through to
      ``poll_change_request``.
    progress_fn: Optional progress callback passed through to
      ``poll_change_request``.

  Returns:
    Dictionary describing CI completion, bot comments, human PR comments,
    peer review status, branch firewalling, session parking recommendation,
    landing readiness, polling timing metadata (``pollIntervalSeconds``,
    ``quiescenceSeconds``, and when pending ``quiescenceRemainingSeconds``
    and ``recommendedNextPollSeconds``), and decoupled ``forgeMode`` /
    ``trackerMode`` identifiers.

  Raises:
    TypeError: If ``context`` is not ``None`` and not a ``PathContext`` instance.
  """
  if context is not None:
    if not isinstance(context, PathContext):
      raise TypeError(
          f"context must be a PathContext instance, got {type(context).__name__}."
      )
    effective_ctx = (
        context
        if context.workspace_dir is not None
        else replace(context, workspace_dir=ws)
    )
    cfg = resolve_workflow_config(context=effective_ctx)
  else:
    cfg = resolve_workflow_config(ws)

  ci_cfg = cfg.get("ci", {})
  default_q = _parse_non_negative_int(ci_cfg.get("quiescenceSeconds"), 180)
  default_p = _parse_positive_int(ci_cfg.get("pollIntervalSeconds"), 30)
  q_sec = (
      _parse_non_negative_int(quiescence_sec, default_q)
      if quiescence_sec is not None
      else default_q
  )
  p_sec = (
      _parse_positive_int(poll_interval_sec, default_p)
      if poll_interval_sec is not None
      else default_p
  )
  eff_peer_reviews = (
      bool(enable_peer_reviews)
      if enable_peer_reviews is not None
      else bool(ci_cfg.get("enablePeerReviews", False))
  )
  eff_min_approvals = (
      _parse_non_negative_int(min_approvals, 0)
      if min_approvals is not None
      else _parse_non_negative_int(ci_cfg.get("minApprovals"), 0)
  )
  eff_codeowners = (
      bool(require_code_owner_reviews)
      if require_code_owner_reviews is not None
      else bool(ci_cfg.get("requireCodeOwnerReviews", False))
  )
  eff_parking = (
      bool(enable_session_parking)
      if enable_session_parking is not None
      else bool(ci_cfg.get("enableSessionParking", False))
  )
  raw_policy = (
      human_comment_policy
      if human_comment_policy is not None
      else ci_cfg.get("humanCommentPolicy", DEFAULT_CI_HUMAN_COMMENT_POLICY)
  )
  cleaned_policy = str(raw_policy or "").strip().lower()
  eff_human_policy = (
      cleaned_policy
      if cleaned_policy in VALID_CI_HUMAN_COMMENT_POLICIES
      else DEFAULT_CI_HUMAN_COMMENT_POLICY
  )

  configured_forge = str(
      (cfg.get("forge") or {}).get("provider") or "auto"
  ).strip().lower()
  if hosting_mode is not None:
    forge = resolve_forge_provider(
        repo_root=ws, config=cfg, explicit_provider=hosting_mode
    )
  elif configured_forge != "auto":
    forge = resolve_forge_provider(repo_root=ws, config=cfg)
  else:
    detected = detect_hosting_mode(ws)
    forge = resolve_forge_provider(
        repo_root=ws, config=cfg, explicit_provider=detected
    )

  tracker_mode = _resolve_tracker_mode_label(ws, cfg, forge.provider_name)

  if forge.provider_name == "pure_git" or pr_number <= 0:
    fallback_forge = (
        forge
        if forge.provider_name == "pure_git"
        else PureGitForgeProvider(repo_root=ws, config=cfg.get("forge"))
    )
    callback_kwargs = _build_optional_poll_callbacks(
        fallback_forge.poll_change_request,
        wait_fn,
        progress_fn,
        human_comment_policy=eff_human_policy,
    )
    result = fallback_forge.poll_change_request(
        pr_number=pr_number,
        ws=ws,
        quiescence_sec=q_sec,
        poll_interval_sec=p_sec,
        max_wait_sec=max_wait_sec,
        expected_branch=expected_branch,
        enable_peer_reviews=eff_peer_reviews,
        min_approvals=eff_min_approvals,
        require_code_owner_reviews=eff_codeowners,
        enable_session_parking=eff_parking,
        **callback_kwargs,
    )
  else:
    callback_kwargs = _build_optional_poll_callbacks(
        forge.poll_change_request,
        wait_fn,
        progress_fn,
        human_comment_policy=eff_human_policy,
    )
    result = forge.poll_change_request(
        pr_number=pr_number,
        ws=ws,
        quiescence_sec=q_sec,
        poll_interval_sec=p_sec,
        max_wait_sec=max_wait_sec,
        expected_branch=expected_branch,
        enable_peer_reviews=eff_peer_reviews,
        min_approvals=eff_min_approvals,
        require_code_owner_reviews=eff_codeowners,
        enable_session_parking=eff_parking,
        **callback_kwargs,
    )

  result.setdefault("forgeMode", forge.provider_name)
  result.setdefault("trackerMode", tracker_mode)
  result.setdefault("pollIntervalSeconds", p_sec)
  result.setdefault("quiescenceSeconds", q_sec)
  result.setdefault("humanCommentPolicy", eff_human_policy)
  result.setdefault("humanCommentsCount", 0)
  result.setdefault("humanComments", [])
  session_status = str(result.get("sessionStatus") or "").upper()
  ci_status = str(result.get("ciStatus") or "").upper()
  is_pending = (
      not bool(result.get("readyToLand"))
      and session_status
      not in ("REMEDIATION_REQUIRED", "ERROR", "PR_MERGED", "PR_CLOSED")
      and (
          session_status in ("PENDING", "WAITING_REVIEW", "PARKED")
          or ci_status in ("PENDING", "TIMEOUT")
      )
  )
  if is_pending:
    result.setdefault("quiescenceRemainingSeconds", q_sec)
    result.setdefault("recommendedNextPollSeconds", p_sec)
  return result


def _write_json_atomic(path: str, payload_text: str) -> None:
  """Writes serialized UTF-8 JSON text to ``path`` atomically."""
  abs_path = os.path.abspath(path)
  parent = os.path.dirname(abs_path)
  if parent:
    os.makedirs(parent, exist_ok=True)
  tmp_path = f"{abs_path}.tmp.{os.getpid()}"
  try:
    with open(tmp_path, "w", encoding="utf-8") as fh:
      fh.write(payload_text)
      fh.flush()
    os.replace(tmp_path, abs_path)
  except Exception:
    try:
      if os.path.exists(tmp_path):
        os.unlink(tmp_path)
    except OSError:
      pass
    raise


class WaitCiScript(BaseScript):
  """Background CI and review-bot quiescence watcher CLI (GH-593, SCAR-ARCH-0005)."""

  def __init__(
      self,
      *,
      poll_fn: Optional[Callable[..., Dict[str, Any]]] = None,
      wait_fn: Optional[Callable[[float], Any]] = None,
      signal_trap_factory: Callable[..., SignalTrap] = SignalTrap,
  ) -> None:
    """Initializes the watcher script with injectable polling and signal hooks.

    Args:
      poll_fn: Optional override for ``poll_ci_status`` (defaults to
        ``poll_ci_status``).
      wait_fn: Optional injectable wait callback for fast hermetic tests.
      signal_trap_factory: Callable constructing a ``SignalTrap`` instance.
    """
    super().__init__()
    self._poll_fn: Callable[..., Dict[str, Any]] = poll_fn or poll_ci_status
    self._wait_fn: Optional[Callable[[float], Any]] = wait_fn
    self._signal_trap_factory: Callable[..., SignalTrap] = signal_trap_factory
    self.pr_number: int = 0
    self.repo_root: str = "."
    self.expected_branch: Optional[str] = None
    self.poll_interval: Optional[int] = None
    self.quiescence: Optional[int] = None
    self.max_wait_seconds: int = 900
    self.output_json: Optional[str] = None
    self.quiet: bool = False

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses and validates background CI watcher CLI options.

    Args:
      args: Optional list of CLI argument strings.

    Raises:
      HelpExit: When ``--help`` or ``-h`` is requested.
      ScriptArgumentError: When required flags are missing or out of bounds.
    """
    super().parse_args(args)
    parser = ScriptArgumentParser(
        prog="wait_ci.py",
        description=(
            "Monitor pull request CI checks and bot quiescence in a bounded"
            " background process and emit structured JSON matching"
            " workflow_poll_ci (GH-593)."
        ),
    )
    parser.add_argument(
        "--pr",
        type=int,
        required=True,
        help="Pull request number to monitor (0 triggers Pure Git fallback).",
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Workspace Git repository root directory (default '.').",
    )
    parser.add_argument(
        "--expected-branch",
        default=None,
        help="Expected pull request head branch for branch firewalling.",
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=None,
        help="Optional override for polling interval seconds (>= 1).",
    )
    parser.add_argument(
        "--quiescence",
        type=int,
        default=None,
        help="Optional override for post-CI quiescence seconds (>= 0).",
    )
    parser.add_argument(
        "--max-wait-seconds",
        type=int,
        default=900,
        help="Hard ceiling in seconds before returning TIMEOUT (>= 1, default 900).",
    )
    parser.add_argument(
        "--output-json",
        default=None,
        help="Optional path to write the final JSON payload atomically.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress brief polling progress lines on stderr.",
    )
    parsed = parser.parse_args(self.raw_args)
    if parsed.pr < 0:
      parser.error("--pr must be an integer >= 0.")
    if parsed.poll_interval is not None and parsed.poll_interval < 1:
      parser.error("--poll-interval must be an integer >= 1.")
    if parsed.quiescence is not None and parsed.quiescence < 0:
      parser.error("--quiescence must be an integer >= 0.")
    if parsed.max_wait_seconds < 1:
      parser.error("--max-wait-seconds must be an integer >= 1.")

    self.pr_number = parsed.pr
    self.repo_root = os.path.abspath(os.path.expanduser(parsed.repo_root))
    self.expected_branch = parsed.expected_branch
    self.poll_interval = parsed.poll_interval
    self.quiescence = parsed.quiescence
    self.max_wait_seconds = parsed.max_wait_seconds
    self.output_json = (
        os.path.abspath(os.path.expanduser(parsed.output_json))
        if parsed.output_json
        else None
    )
    self.quiet = bool(parsed.quiet)

  def _emit_progress(self, snapshot: Dict[str, Any]) -> None:
    """Writes a concise one-line status update to stderr when not quiet."""
    if self.quiet:
      return
    iteration = snapshot.get("iteration", 0)
    ci_status = snapshot.get("ciStatus", "PENDING")
    elapsed = snapshot.get("elapsedSeconds", 0)
    q_rem = snapshot.get("quiescenceRemainingSeconds")
    q_note = f", quiescence_remaining={q_rem}s" if q_rem is not None else ""
    self.stderr.write(
        f"[wait_ci] poll #{iteration}: ciStatus={ci_status}, "
        f"elapsed={elapsed}s{q_note}\n"
    )
    self.stderr.flush()

  def run(self) -> int:
    """Runs bounded CI polling under SignalTrap and emits strict JSON output.

    Returns:
      ``0`` on normal poll completion (including ``FAILURE`` or ``TIMEOUT``
      payloads), or ``128 + sig`` when interrupted by ``SIGTERM`` or ``SIGINT``.
    """
    stop_event = threading.Event()
    with self._signal_trap_factory(exit_on_signal=False) as trap:
      trap.register_cleanup(stop_event.set)

      def _wait(seconds: float) -> bool:
        if stop_event.is_set():
          return True
        if self._wait_fn is not None:
          interrupted = bool(self._wait_fn(seconds))
          return interrupted or stop_event.is_set()
        return bool(stop_event.wait(timeout=seconds))

      ctx = PathContext(workspace_dir=self.repo_root, plugin_root=PLUGIN_ROOT)
      result = self._poll_fn(
          pr_number=self.pr_number,
          ws=self.repo_root,
          quiescence_sec=self.quiescence,
          poll_interval_sec=self.poll_interval,
          max_wait_sec=self.max_wait_seconds,
          expected_branch=self.expected_branch,
          context=ctx,
          wait_fn=_wait,
          progress_fn=None if self.quiet else self._emit_progress,
      )

      state_dir = os.path.join(self.repo_root, ".workflow", "state")
      if (
          isinstance(result, dict)
          and os.path.isdir(state_dir)
          and ApprovalStateStore(state_dir).load().has_armed_autopilot()
      ):
        halt_reason = check_poll_ci_autopilot_halt(state_dir, result)
        if halt_reason is not None:
          result = {
              **result,
              "autopilotDisarmed": True,
              "autopilotDisarmedReason": halt_reason,
          }

      exit_code = 0
      if trap.last_signal is not None:
        sig_num = int(trap.last_signal)
        if isinstance(result, dict):
          result = {
              **result,
              "interrupted": True,
              "signal": sig_num,
          }
        exit_code = 128 + sig_num
      elif isinstance(result, dict) and result.get("interrupted"):
        exit_code = 143

    payload_text = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if self.output_json:
      _write_json_atomic(self.output_json, payload_text)
    self.stdout.write(payload_text)
    self.stdout.flush()
    return exit_code


def main(argv: Optional[Sequence[str]] = None) -> int:
  """Executes the background CI watcher CLI entrypoint.

  Args:
    argv: Optional sequence of CLI argument strings.

  Returns:
    Process exit status code.
  """
  return WaitCiScript().execute(args=list(argv) if argv is not None else None)


__all__ = [
    "BranchProtectionPolicy",
    "GitHubForgeProvider",
    "PrReviewSummary",
    "PureGitForgeProvider",
    "WaitCiScript",
    "detect_hosting_mode",
    "main",
    "poll_ci_status",
]

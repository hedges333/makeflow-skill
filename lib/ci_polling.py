"""Repository hosting mode discovery and CI quiescence polling facade (GH-213, GH-47, GH-314).

Backward-compatible facade delegating hosting detection and pull-request CI
polling to ``lib.forges.resolve_forge_provider`` while surfacing decoupled
``forgeMode`` and ``trackerMode`` fields alongside the existing response schema.
"""

from dataclasses import replace
from typing import Any, Dict, Optional

from lib.config import (
    _parse_non_negative_int,
    _parse_positive_int,
    resolve_workflow_config,
)
from lib.config.agent_paths import PathContext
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
    *,
    context: Optional[PathContext] = None,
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
    context: Optional immutable ``PathContext`` threaded into
      ``resolve_workflow_config``. When ``context.workspace_dir`` is ``None``,
      ``ws`` is bound as the effective workspace directory.

  Returns:
    Dictionary describing CI completion, bot comments, peer review status,
    branch firewalling, session parking recommendation, landing readiness,
    polling timing metadata (``pollIntervalSeconds``, ``quiescenceSeconds``,
    and when pending ``quiescenceRemainingSeconds`` and
    ``recommendedNextPollSeconds``), and decoupled ``forgeMode`` /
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
    )
  else:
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
    )

  result.setdefault("forgeMode", forge.provider_name)
  result.setdefault("trackerMode", tracker_mode)
  result.setdefault("pollIntervalSeconds", p_sec)
  result.setdefault("quiescenceSeconds", q_sec)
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


__all__ = [
    "BranchProtectionPolicy",
    "GitHubForgeProvider",
    "PrReviewSummary",
    "PureGitForgeProvider",
    "detect_hosting_mode",
    "poll_ci_status",
]

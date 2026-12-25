"""GitHub forge provider encapsulating ``gh`` CLI detection, GraphQL/REST polling, and merges (GH-314).

Moves GitHub-specific remote detection, PR GraphQL/REST polling, peer review
evaluation, PR creation, PR merging, and Target 75 ``gh pr merge`` CLI command
declarations into one cohesive ``GitForgeProvider`` subclass.
"""

from dataclasses import dataclass
import datetime
import hashlib
import json
import math
import os
import shutil
import subprocess
import time
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple
import urllib.parse

from lib.config import (
    DEFAULT_CI_HUMAN_COMMENT_POLICY,
    VALID_CI_HUMAN_COMMENT_POLICIES,
    _parse_non_negative_int,
    _parse_positive_int,
)
from lib.forges.base import (
    ForgeCapabilities,
    GitForgeProvider,
    MergeCliPattern,
)

_BOT_AUTHOR_LOGINS: FrozenSet[str] = frozenset({
    "github-actions",
    "coderabbitai",
    "codecov",
    "sonarcloud",
    "gemini-code-assist",
    "copilot",
})

_FAILURE_CONCLUSIONS: FrozenSet[str] = frozenset({
    "FAILURE",
    "CANCELLED",
    "TIMED_OUT",
    "STARTUP_FAILURE",
    "ACTION_REQUIRED",
})

_STATUS_CONTEXT_FAILURES: FrozenSet[str] = frozenset({
    "FAILURE",
    "ERROR",
})

_DEFAULT_BRANCH_NAMES: FrozenSet[str] = frozenset({
    "",
    "HEAD",
    "main",
    "master",
})

_GH_GRAPHQL_TIMEOUT_SECONDS: float = 30.0
_GH_REST_TIMEOUT_SECONDS: float = 15.0
_MIN_GH_TIMEOUT_SECONDS: float = 1.0

_PR_GRAPHQL_QUERY_TEMPLATE = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      number
      url
      state
      updatedAt
      isDraft
      author { login }
      headRefName
      headRefOid
      baseRefName
      mergeable
      mergeStateStatus
      reviewDecision
__BRANCH_PROTECTION_FRAGMENT__
      commits(last: 1) {
        nodes {
          commit {
            oid
            statusCheckRollup {
              contexts(first: 100) {
                nodes {
                  __typename
                  ... on CheckRun {
                    name
                    status
                    conclusion
                    completedAt
                    startedAt
                  }
                  ... on StatusContext {
                    context
                    state
                    createdAt
                  }
                }
              }
            }
          }
        }
      }
      reviewRequests(first: 50) {
        nodes {
          requestedReviewer {
            __typename
            ... on User { login }
            ... on Team { slug combinedSlug name }
          }
        }
      }
      latestOpinionatedReviews(first: 50) {
        nodes {
          author { login }
          state
          body
          submittedAt
          commit { oid }
        }
      }
      reviews(last: 50) {
        nodes {
          id
          author { login }
          authorAssociation
          state
          body
          submittedAt
          url
          commit { oid }
        }
      }
      reviewThreads(first: 100) {
        nodes {
          id
          isResolved
          isOutdated
          path
          line
          comments(first: 20) {
            nodes {
              id
              author { login }
              authorAssociation
              body
              createdAt
              url
            }
          }
        }
      }
      comments(last: 100) {
        nodes {
          id
          author { login }
          authorAssociation
          body
          createdAt
          url
        }
      }
    }
  }
}
""".strip()

_BRANCH_PROTECTION_FRAGMENT = """      baseRef {
        branchProtectionRule {
          requiredApprovingReviewCount
          dismissesStaleReviews
          requiresCodeOwnerReviews
        }
      }"""

_PR_CORE_GRAPHQL_QUERY = _PR_GRAPHQL_QUERY_TEMPLATE.replace(
    "__BRANCH_PROTECTION_FRAGMENT__\n", ""
)
_PR_WITH_PROTECTION_GRAPHQL_QUERY = _PR_GRAPHQL_QUERY_TEMPLATE.replace(
    "__BRANCH_PROTECTION_FRAGMENT__", _BRANCH_PROTECTION_FRAGMENT
)
_PR_STATUS_GRAPHQL_QUERY = _PR_CORE_GRAPHQL_QUERY

GITHUB_MERGE_CLI_PATTERN = MergeCliPattern(
    tokens=("gh", "pr", "merge"),
    rule="gh_pr_merge",
    short_value_chars="R",
    long_value_flags=("--repo", "--hostname"),
)


@dataclass(frozen=True)
class BranchProtectionPolicy:
  """Immutable branch protection review rules resolved for a PR base branch.

  Attributes:
    required_approving_review_count: Minimum approvals required by GitHub.
    dismisses_stale_reviews: True when new commits dismiss prior approvals.
    requires_code_owner_reviews: True when CODEOWNERS reviews are required.
    source: Resolution source (``graphql``, ``rest``, ``fallback``, or ``none``).
  """

  required_approving_review_count: int = 0
  dismisses_stale_reviews: bool = False
  requires_code_owner_reviews: bool = False
  source: str = "none"


@dataclass(frozen=True)
class PrReviewSummary:
  """Immutable summary of human peer reviews, CODEOWNERS, and review threads.

  Attributes:
    review_decision: GitHub ``reviewDecision`` string (for example ``APPROVED``).
    approvals_count: Count of non-stale human ``APPROVED`` reviews.
    required_approvals: Effective approval threshold (GitHub + config floor).
    dismisses_stale_reviews: True when stale approvals were filtered by HEAD OID.
    require_code_owner_reviews: True when CODEOWNERS reviews are required.
    pending_reviewers: Tuple of pending requested reviewer logins or team slugs.
    changes_requested_by: Tuple of human reviewers requesting changes.
    unresolved_threads_count: Count of unresolved PR review threads.
    unresolved_threads: Tuple of passive metadata dicts for unresolved threads.
    policy_source: Branch protection policy resolution source.
  """

  review_decision: str = ""
  approvals_count: int = 0
  required_approvals: int = 0
  dismisses_stale_reviews: bool = False
  require_code_owner_reviews: bool = False
  pending_reviewers: Tuple[str, ...] = ()
  changes_requested_by: Tuple[str, ...] = ()
  unresolved_threads_count: int = 0
  unresolved_threads: Tuple[Dict[str, Any], ...] = ()
  policy_source: str = "none"

  def to_result_fields(self) -> Dict[str, Any]:
    """Serializes review fields into camelCase ``poll_ci_status`` response keys.

    Returns:
      Dictionary of review metadata keys suitable for merging into poll output.
    """
    return {
        "reviewDecision": self.review_decision,
        "approvalsCount": self.approvals_count,
        "requiredApprovals": self.required_approvals,
        "dismissesStaleReviews": self.dismisses_stale_reviews,
        "requireCodeOwnerReviews": self.require_code_owner_reviews,
        "pendingReviewers": list(self.pending_reviewers),
        "changesRequestedBy": list(self.changes_requested_by),
        "unresolvedThreadsCount": self.unresolved_threads_count,
        "unresolvedThreads": list(self.unresolved_threads),
        "policySource": self.policy_source,
    }


def _parse_iso_timestamp(ts_str: Optional[str]) -> Optional[float]:
  """Parses an ISO-8601 timestamp string into a POSIX epoch float."""
  if not ts_str:
    return None
  try:
    dt = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
    return dt.timestamp()
  except (ValueError, TypeError, OSError):
    return None


def _is_bot_author(author: str) -> bool:
  """Checks whether a GitHub login belongs to an automated review or CI bot."""
  lowered = (author or "").lower()
  return "[bot]" in lowered or lowered in _BOT_AUTHOR_LOGINS


def _build_comment_id(
    raw_id: Any,
    *,
    kind: str,
    author: str,
    timestamp: str,
    body: str,
    location: str = "",
) -> str:
  """Returns a stable comment identifier from GraphQL ``id`` or a SHA-256 fallback."""
  cleaned = str(raw_id or "").strip()
  if cleaned:
    return cleaned
  raw_key = f"{kind}|{author.strip().lower()}|{timestamp.strip()}|{location}|{body.strip()}"
  digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]
  return f"fp:{digest}"


def _extract_pr_comments(
    pr_data: Dict[str, Any],
    *,
    human_comment_policy: str = DEFAULT_CI_HUMAN_COMMENT_POLICY,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
  """Extracts bot comments and non-author human PR comments, reviews, and threads.

  Args:
    pr_data: Normalized pull request dictionary from ``_normalize_pr_payload``.
    human_comment_policy: Policy governing human comment collection
      (``"triage"``, ``"advisory"``, or ``"ignore"``).

  Returns:
    Tuple ``(bot_comments, human_comments)`` of normalized passive comment dicts.
  """
  cleaned_policy = str(human_comment_policy or "").strip().lower()
  eff_policy = (
      cleaned_policy
      if cleaned_policy in VALID_CI_HUMAN_COMMENT_POLICIES
      else DEFAULT_CI_HUMAN_COMMENT_POLICY
  )
  pr_author_lower = str(pr_data.get("author") or "").strip().lower()
  collect_humans = eff_policy != "ignore"

  raw_comments = pr_data.get("comments") or []
  raw_reviews = pr_data.get("reviews") or []
  raw_threads = pr_data.get("reviewThreads") or []

  bot_comments: List[Dict[str, Any]] = []
  human_comments: List[Dict[str, Any]] = []

  for cm in raw_comments:
    if not isinstance(cm, dict):
      continue
    author = str((cm.get("author") or {}).get("login") or "").strip()
    body = str(cm.get("body") or "")
    created_at = str(cm.get("createdAt") or "")
    author_assoc = str(cm.get("authorAssociation") or "").strip().upper()
    url = str(cm.get("url") or "").strip()
    cid = _build_comment_id(
        cm.get("id"),
        kind="comment",
        author=author,
        timestamp=created_at,
        body=body,
    )
    if _is_bot_author(author):
      bot_comments.append({
          "id": cid,
          "type": "comment",
          "author": author,
          "authorAssociation": author_assoc,
          "body": body,
          "createdAt": created_at,
          "url": url,
      })
    elif (
        collect_humans
        and author
        and author.lower() != pr_author_lower
        and body.strip()
    ):
      human_comments.append({
          "id": cid,
          "type": "comment",
          "author": author,
          "authorAssociation": author_assoc,
          "body": body,
          "createdAt": created_at,
          "url": url,
      })

  for rv in raw_reviews:
    if not isinstance(rv, dict):
      continue
    author = str((rv.get("author") or {}).get("login") or "").strip()
    state = str(rv.get("state") or "").strip().upper()
    body = str(rv.get("body") or "")
    submitted_at = str(rv.get("submittedAt") or "")
    author_assoc = str(rv.get("authorAssociation") or "").strip().upper()
    url = str(rv.get("url") or "").strip()
    cid = _build_comment_id(
        rv.get("id"),
        kind=f"review:{state}",
        author=author,
        timestamp=submitted_at,
        body=body,
    )
    if _is_bot_author(author):
      if state not in ("APPROVED", "DISMISSED"):
        bot_comments.append({
            "id": cid,
            "type": "review",
            "author": author,
            "authorAssociation": author_assoc,
            "body": body,
            "state": state,
            "submittedAt": submitted_at,
            "url": url,
        })
    elif (
        collect_humans
        and author
        and author.lower() != pr_author_lower
        and state not in ("DISMISSED", "PENDING")
        and (body.strip() or state == "CHANGES_REQUESTED")
    ):
      human_comments.append({
          "id": cid,
          "type": "review",
          "author": author,
          "authorAssociation": author_assoc,
          "state": state,
          "body": body,
          "submittedAt": submitted_at,
          "url": url,
      })

  if collect_humans:
    for thread in raw_threads:
      if not isinstance(thread, dict) or bool(thread.get("isResolved", False)):
        continue
      path = str(thread.get("path") or "")
      line = thread.get("line")
      is_outdated = bool(thread.get("isOutdated", False))
      thread_id = str(thread.get("id") or "").strip()
      for tcm in _unwrap_nodes(thread.get("comments")):
        author = str((tcm.get("author") or {}).get("login") or "").strip()
        body = str(tcm.get("body") or "")
        created_at = str(tcm.get("createdAt") or "")
        author_assoc = str(tcm.get("authorAssociation") or "").strip().upper()
        url = str(tcm.get("url") or "").strip()
        if (
            not author
            or _is_bot_author(author)
            or author.lower() == pr_author_lower
            or not body.strip()
        ):
          continue
        cid = _build_comment_id(
            tcm.get("id"),
            kind="review_thread",
            author=author,
            timestamp=created_at,
            body=body,
            location=f"{thread_id}:{path}:{line}",
        )
        human_comments.append({
            "id": cid,
            "type": "review_thread",
            "author": author,
            "authorAssociation": author_assoc,
            "path": path,
            "line": line,
            "isOutdated": is_outdated,
            "body": body,
            "createdAt": created_at,
            "url": url,
        })

  return bot_comments, human_comments


def _detect_workspace_branch(ws: str) -> str:
  """Reads the active Git branch from ``.git/HEAD`` without spawning subprocesses."""
  if not ws or not os.path.isdir(ws):
    return ""
  dot_git = os.path.join(ws, ".git")
  if not os.path.exists(dot_git):
    return ""
  head_path = ""
  try:
    if os.path.isdir(dot_git):
      head_path = os.path.join(dot_git, "HEAD")
    elif os.path.isfile(dot_git):
      with open(dot_git, "r", encoding="utf-8", errors="replace") as f:
        first_line = f.readline().strip()
      if first_line.startswith("gitdir:"):
        raw_dir = first_line[len("gitdir:") :].strip()
        git_dir = (
            raw_dir if os.path.isabs(raw_dir) else os.path.join(ws, raw_dir)
        )
        head_path = os.path.join(git_dir, "HEAD")
    if not head_path or not os.path.isfile(head_path):
      return ""
    with open(head_path, "r", encoding="utf-8", errors="replace") as f:
      head_line = f.readline().strip()
    prefix = "ref: refs/heads/"
    if head_line.startswith(prefix):
      return head_line[len(prefix) :].strip()
  except OSError:
    return ""
  return ""


def _unwrap_nodes(value: Any) -> List[Dict[str, Any]]:
  """Extracts node dictionaries from either a GraphQL connection or a plain list."""
  if isinstance(value, dict) and isinstance(value.get("nodes"), list):
    return [item for item in value["nodes"] if isinstance(item, dict)]
  if isinstance(value, list):
    return [item for item in value if isinstance(item, dict)]
  return []


def _extract_graphql_checks(pr_obj: Dict[str, Any]) -> List[Dict[str, Any]]:
  """Extracts CheckRun and StatusContext nodes for the PR HEAD commit."""
  commits = _unwrap_nodes(pr_obj.get("commits"))
  if commits:
    commit = commits[-1].get("commit")
    if isinstance(commit, dict):
      rollup = commit.get("statusCheckRollup")
      if isinstance(rollup, dict):
        return _unwrap_nodes(rollup.get("contexts"))
  return _unwrap_nodes(pr_obj.get("statusCheckRollup"))


def _normalize_pr_payload(raw_data: Any) -> Tuple[Dict[str, Any], bool]:
  """Normalizes GraphQL or legacy flat ``gh pr view`` JSON into one PR dict."""
  if not isinstance(raw_data, dict):
    raise ValueError("Expected JSON object from gh CLI output.")

  if "data" in raw_data and isinstance(raw_data.get("data"), dict):
    repo = raw_data["data"].get("repository")
    pr_obj = repo.get("pullRequest") if isinstance(repo, dict) else None
    if not isinstance(pr_obj, dict):
      raise ValueError("Pull request not found in GraphQL response.")
    checks = _extract_graphql_checks(pr_obj)
    base_ref = pr_obj.get("baseRef")
    bp_rule = (
        base_ref.get("branchProtectionRule")
        if isinstance(base_ref, dict)
        else None
    )
    return (
        {
            "number": pr_obj.get("number"),
            "url": pr_obj.get("url") or "",
            "state": pr_obj.get("state") or "",
            "updatedAt": pr_obj.get("updatedAt") or "",
            "isDraft": bool(pr_obj.get("isDraft", False)),
            "author": (
                ((pr_obj.get("author") or {}).get("login") or "")
                if isinstance(pr_obj.get("author"), dict)
                else str(pr_obj.get("author") or "")
            ),
            "headRefName": pr_obj.get("headRefName") or "",
            "headRefOid": pr_obj.get("headRefOid") or "",
            "baseRefName": pr_obj.get("baseRefName") or "",
            "mergeable": pr_obj.get("mergeable"),
            "mergeStateStatus": pr_obj.get("mergeStateStatus"),
            "reviewDecision": (pr_obj.get("reviewDecision") or "").upper(),
            "branchProtectionRule": (
                bp_rule if isinstance(bp_rule, dict) else None
            ),
            "checks": checks,
            "reviewRequests": _unwrap_nodes(pr_obj.get("reviewRequests")),
            "latestOpinionatedReviews": _unwrap_nodes(
                pr_obj.get("latestOpinionatedReviews")
            ),
            "reviews": _unwrap_nodes(pr_obj.get("reviews")),
            "reviewThreads": _unwrap_nodes(pr_obj.get("reviewThreads")),
            "comments": _unwrap_nodes(pr_obj.get("comments")),
        },
        True,
    )

  return (
      {
          "number": raw_data.get("number"),
          "url": raw_data.get("url") or "",
          "state": raw_data.get("state") or "",
          "updatedAt": raw_data.get("updatedAt") or "",
          "isDraft": bool(raw_data.get("isDraft", False)),
          "author": (
              ((raw_data.get("author") or {}).get("login") or "")
              if isinstance(raw_data.get("author"), dict)
              else str(raw_data.get("author") or "")
          ),
          "headRefName": raw_data.get("headRefName") or "",
          "headRefOid": raw_data.get("headRefOid") or "",
          "baseRefName": raw_data.get("baseRefName") or "",
          "mergeable": raw_data.get("mergeable"),
          "mergeStateStatus": raw_data.get("mergeStateStatus"),
          "reviewDecision": (raw_data.get("reviewDecision") or "").upper(),
          "branchProtectionRule": None,
          "checks": _unwrap_nodes(raw_data.get("statusCheckRollup")),
          "reviewRequests": _unwrap_nodes(raw_data.get("reviewRequests")),
          "latestOpinionatedReviews": _unwrap_nodes(
              raw_data.get("latestOpinionatedReviews")
          ),
          "reviews": _unwrap_nodes(raw_data.get("reviews")),
          "reviewThreads": _unwrap_nodes(raw_data.get("reviewThreads")),
          "comments": _unwrap_nodes(raw_data.get("comments")),
      },
      False,
  )


def _is_branch_protection_permission_error(errors: Any) -> bool:
  """Returns True when GraphQL errors are solely FORBIDDEN/branchProtectionRule denials."""
  if not isinstance(errors, list) or not errors:
    return False
  for err in errors:
    if not isinstance(err, dict):
      return False
    err_type = str(err.get("type") or "").upper()
    path = err.get("path")
    path_has_bp = isinstance(path, list) and any(
        str(seg) == "branchProtectionRule" for seg in path
    )
    msg = str(err.get("message") or "").lower()
    is_bp_denied = (
        err_type == "FORBIDDEN"
        or path_has_bp
        or "branchprotectionrule" in msg
        or "not accessible by" in msg
    )
    if not is_bp_denied:
      return False
  return True


def _parse_gh_graphql_result(
    res: subprocess.CompletedProcess,
) -> Tuple[Dict[str, Any], bool]:
  """Parses a ``gh api graphql`` CompletedProcess, allowing partial FORBIDDEN data."""
  if res.returncode == 0:
    raw_data = json.loads(res.stdout)
    return _normalize_pr_payload(raw_data)

  raw_stdout = (res.stdout or "").strip()
  if raw_stdout:
    try:
      partial = json.loads(raw_stdout)
    except (json.JSONDecodeError, ValueError, TypeError):
      partial = None
    if isinstance(partial, dict) and _is_branch_protection_permission_error(
        partial.get("errors")
    ):
      data_node = partial.get("data")
      repo_node = (
          data_node.get("repository") if isinstance(data_node, dict) else None
      )
      pr_node = (
          repo_node.get("pullRequest") if isinstance(repo_node, dict) else None
      )
      if isinstance(pr_node, dict):
        return _normalize_pr_payload(partial)

  raise subprocess.CalledProcessError(
      returncode=res.returncode,
      cmd=getattr(res, "args", ["gh", "api", "graphql"]),
      output=res.stdout,
      stderr=res.stderr,
  )


def _fetch_rest_branch_protection(
    base_ref: str,
    ws: str,
    *,
    timeout_sec: float = _GH_REST_TIMEOUT_SECONDS,
) -> BranchProtectionPolicy:
  """Queries GitHub REST branch protection rules with graceful 403/404 fallback."""
  if not base_ref:
    return BranchProtectionPolicy(source="fallback")
  encoded_ref = urllib.parse.quote(base_ref, safe="")
  try:
    res = subprocess.run(
        [
            "gh",
            "api",
            f"repos/{{owner}}/{{repo}}/branches/{encoded_ref}/protection",
        ],
        cwd=ws,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout_sec,
    )
    if res.returncode != 0:
      return BranchProtectionPolicy(source="fallback")
    parsed = json.loads(res.stdout or "{}")
    if not isinstance(parsed, dict):
      return BranchProtectionPolicy(source="fallback")
    pr_reviews = parsed.get("required_pull_request_reviews")
    if not isinstance(pr_reviews, dict):
      return BranchProtectionPolicy(source="rest")
    return BranchProtectionPolicy(
        required_approving_review_count=_parse_non_negative_int(
            pr_reviews.get("required_approving_review_count"), 0
        ),
        dismisses_stale_reviews=bool(
            pr_reviews.get("dismiss_stale_reviews", False)
        ),
        requires_code_owner_reviews=bool(
            pr_reviews.get("require_code_owner_reviews", False)
        ),
        source="rest",
    )
  except (subprocess.SubprocessError, OSError, json.JSONDecodeError, ValueError):
    return BranchProtectionPolicy(source="fallback")


def _resolve_branch_protection_policy(
    pr_data: Dict[str, Any],
    is_graphql: bool,
    enable_peer_reviews: bool,
    ws: str,
    *,
    timeout_sec: float = _GH_REST_TIMEOUT_SECONDS,
) -> BranchProtectionPolicy:
  """Resolves branch protection rules from GraphQL with optional REST fallback."""
  bp = pr_data.get("branchProtectionRule")
  if isinstance(bp, dict):
    return BranchProtectionPolicy(
        required_approving_review_count=_parse_non_negative_int(
            bp.get("requiredApprovingReviewCount"), 0
        ),
        dismisses_stale_reviews=bool(bp.get("dismissesStaleReviews", False)),
        requires_code_owner_reviews=bool(
            bp.get("requiresCodeOwnerReviews", False)
        ),
        source="graphql",
    )
  if enable_peer_reviews and is_graphql and pr_data.get("baseRefName"):
    return _fetch_rest_branch_protection(
        str(pr_data["baseRefName"]), ws, timeout_sec=timeout_sec
    )
  return BranchProtectionPolicy(source="none")


def _extract_pending_reviewers(
    raw_requests: List[Dict[str, Any]],
) -> Tuple[str, ...]:
  """Extracts requested human user logins and CODEOWNERS team slugs."""
  reviewers: List[str] = []
  for req in raw_requests:
    target = req.get("requestedReviewer") if "requestedReviewer" in req else req
    if not isinstance(target, dict):
      continue
    ident = (
        target.get("login")
        or target.get("combinedSlug")
        or target.get("slug")
        or target.get("name")
        or ""
    )
    cleaned = str(ident).strip()
    if cleaned and cleaned not in reviewers:
      reviewers.append(cleaned)
  return tuple(reviewers)


def _evaluate_pr_reviews(
    pr_data: Dict[str, Any],
    policy: BranchProtectionPolicy,
    min_approvals: int,
    require_code_owner_reviews: bool,
) -> PrReviewSummary:
  """Evaluates human peer approvals, stale reviews, CODEOWNERS, and threads."""
  effective_required = max(
      policy.required_approving_review_count, max(0, min_approvals)
  )
  effective_codeowners = bool(
      policy.requires_code_owner_reviews or require_code_owner_reviews
  )
  head_oid = str(pr_data.get("headRefOid") or "").strip()

  opinionated = pr_data.get("latestOpinionatedReviews") or []
  if not opinionated:
    by_author: Dict[str, Dict[str, Any]] = {}
    for rv in pr_data.get("reviews") or []:
      author = ((rv.get("author") or {}).get("login") or "").strip()
      state = (rv.get("state") or "").upper()
      if author and not _is_bot_author(author) and state in (
          "APPROVED",
          "CHANGES_REQUESTED",
          "DISMISSED",
      ):
        by_author[author] = rv
    opinionated = list(by_author.values())

  approvals_count = 0
  changes_requested: List[str] = []
  for rv in opinionated:
    author = ((rv.get("author") or {}).get("login") or "").strip()
    if not author or _is_bot_author(author):
      continue
    state = (rv.get("state") or "").upper()
    if state == "CHANGES_REQUESTED":
      if author not in changes_requested:
        changes_requested.append(author)
    elif state == "APPROVED":
      commit_obj = rv.get("commit")
      review_oid = (
          str(commit_obj.get("oid") or "").strip()
          if isinstance(commit_obj, dict)
          else ""
      )
      if (
          policy.dismisses_stale_reviews
          and head_oid
          and review_oid != head_oid
      ):
        continue
      approvals_count += 1

  pending_reviewers = _extract_pending_reviewers(
      pr_data.get("reviewRequests") or []
  )

  unresolved_threads: List[Dict[str, Any]] = []
  for thread in pr_data.get("reviewThreads") or []:
    if bool(thread.get("isResolved", False)):
      continue
    thread_comments = _unwrap_nodes(thread.get("comments"))
    first_cm = thread_comments[0] if thread_comments else {}
    author = ((first_cm.get("author") or {}).get("login") or "").strip()
    unresolved_threads.append({
        "path": str(thread.get("path") or ""),
        "line": thread.get("line"),
        "isOutdated": bool(thread.get("isOutdated", False)),
        "author": author,
        "body": str(first_cm.get("body") or ""),
    })

  return PrReviewSummary(
      review_decision=str(pr_data.get("reviewDecision") or "").upper(),
      approvals_count=approvals_count,
      required_approvals=effective_required,
      dismisses_stale_reviews=policy.dismisses_stale_reviews,
      require_code_owner_reviews=effective_codeowners,
      pending_reviewers=pending_reviewers,
      changes_requested_by=tuple(changes_requested),
      unresolved_threads_count=len(unresolved_threads),
      unresolved_threads=tuple(unresolved_threads),
      policy_source=policy.source,
  )


def _evaluate_checks(
    checks: List[Dict[str, Any]],
) -> Tuple[bool, bool, List[str], Optional[float]]:
  """Evaluates both CheckRun and legacy StatusContext items."""
  all_completed = True
  has_failure = False
  failed_checks: List[str] = []
  max_check_completed_at: Optional[float] = None

  for check in checks:
    is_status_context = check.get("__typename") == "StatusContext" or (
        "state" in check and "status" not in check
    )
    if is_status_context:
      state = (check.get("state") or "").upper()
      name = check.get("context") or check.get("name") or "status"
      if state in _STATUS_CONTEXT_FAILURES:
        has_failure = True
        failed_checks.append(name)
      elif state != "SUCCESS":
        all_completed = False
    else:
      status = (check.get("status") or "").upper()
      conclusion = (check.get("conclusion") or "").upper()
      name = check.get("name") or check.get("context") or "check"
      if status != "COMPLETED":
        all_completed = False
      elif conclusion in _FAILURE_CONCLUSIONS:
        has_failure = True
        failed_checks.append(name)

    completed_str = (
        check.get("completedAt")
        or check.get("updatedAt")
        or check.get("createdAt")
    )
    ts = _parse_iso_timestamp(completed_str)
    if ts is not None and (
        max_check_completed_at is None or ts > max_check_completed_at
    ):
      max_check_completed_at = ts

  return all_completed, has_failure, failed_checks, max_check_completed_at


def _build_parking_reason(
    ci_status: str,
    quiescence_ok: bool,
    review_summary: PrReviewSummary,
    is_draft: bool,
    merge_state: str,
) -> str:
  """Builds a concise human-readable parking reason for pending PR conditions."""
  if ci_status in ("PENDING", "TIMEOUT"):
    return "Awaiting long-running CI pipeline"
  if not quiescence_ok:
    return "Awaiting CI bot quiescence window"
  if is_draft:
    return "Pull request is still marked as draft"
  if (
      review_summary.required_approvals > 0
      and review_summary.approvals_count < review_summary.required_approvals
  ):
    return (
        f"Awaiting peer review approvals: "
        f"{review_summary.approvals_count}/{review_summary.required_approvals}"
    )
  if review_summary.require_code_owner_reviews and review_summary.pending_reviewers:
    return (
        "Awaiting CODEOWNERS review: "
        + ", ".join(review_summary.pending_reviewers)
    )
  if review_summary.unresolved_threads_count > 0:
    return (
        f"Awaiting resolution of {review_summary.unresolved_threads_count} "
        "review thread(s)"
    )
  if review_summary.review_decision == "REVIEW_REQUIRED":
    return "Awaiting required peer review approval"
  if merge_state == "BLOCKED":
    return "Pull request merge is blocked by repository protection rules"
  return "Awaiting external review or CI completion"


def _compute_gh_subprocess_timeout(
    default_timeout: float,
    max_wait_sec: int,
    elapsed_total: float,
) -> float:
  """Computes a finite positive subprocess timeout bounded by remaining budget."""
  if (
      not isinstance(max_wait_sec, (int, float))
      or isinstance(max_wait_sec, bool)
      or not math.isfinite(max_wait_sec)
      or max_wait_sec <= 1
  ):
    return float(default_timeout)
  safe_elapsed = (
      max(0.0, float(elapsed_total))
      if isinstance(elapsed_total, (int, float))
      and not isinstance(elapsed_total, bool)
      and math.isfinite(elapsed_total)
      else 0.0
  )
  remaining = float(max_wait_sec) - safe_elapsed
  if not math.isfinite(remaining):
    return float(default_timeout)
  return max(_MIN_GH_TIMEOUT_SECONDS, min(float(default_timeout), remaining))


def _format_timeout_seconds(timeout_val: Any, fallback: float) -> str:
  """Formats a subprocess timeout duration concisely for error messages."""
  val = (
      float(timeout_val)
      if isinstance(timeout_val, (int, float))
      and not isinstance(timeout_val, bool)
      and math.isfinite(timeout_val)
      else float(fallback)
  )
  if val.is_integer():
    return str(int(val))
  return f"{val:.2f}".rstrip("0").rstrip(".")


def _build_poll_timing_fields(
    poll_interval_sec: int,
    quiescence_sec: int,
    *,
    is_pending: bool,
    quiescence_remaining: Optional[int] = None,
) -> Dict[str, Any]:
  """Builds additive polling interval and quiescence timing response fields."""
  fields: Dict[str, Any] = {
      "pollIntervalSeconds": poll_interval_sec,
      "quiescenceSeconds": quiescence_sec,
  }
  if not is_pending:
    return fields
  if quiescence_remaining is None:
    fields["quiescenceRemainingSeconds"] = quiescence_sec
    fields["recommendedNextPollSeconds"] = poll_interval_sec
    return fields
  remaining = max(0, quiescence_remaining)
  recommended = (
      min(poll_interval_sec, remaining) if remaining > 0 else poll_interval_sec
  )
  fields["quiescenceRemainingSeconds"] = remaining
  fields["recommendedNextPollSeconds"] = max(1, recommended)
  return fields


class GitHubForgeProvider(GitForgeProvider):
  """GitHub hosted forge provider backed by the ``gh`` CLI and GraphQL API."""

  provider_name: str = "github"
  capabilities: ForgeCapabilities = ForgeCapabilities(
      supports_change_requests=True,
      supports_ci_polling=True,
      supports_peer_reviews=True,
      auto_closes_same_provider_issues=True,
      merge_cli_commands=(GITHUB_MERGE_CLI_PATTERN,),
  )

  @classmethod
  def matches_remote_url(cls, remote_url: str) -> bool:
    """Returns True when ``remote_url`` points to ``github.com``.

    Args:
      remote_url: Raw Git remote URL string.

    Returns:
      True when ``github.com`` appears in ``remote_url``, otherwise False.
    """
    return "github.com" in (remote_url or "").lower()

  @classmethod
  def detect(cls, repo_root: str) -> bool:
    """Detects GitHub hosting via ``origin`` URL, ``gh auth status``, and ``gh repo view``.

    Args:
      repo_root: Path to the Git repository directory to inspect.

    Returns:
      True when ``origin`` points to ``github.com``, ``gh`` is installed,
      authenticated, and resolves the repository; otherwise False.
    """
    try:
      res = subprocess.run(
          ["git", "remote", "get-url", "origin"],
          cwd=repo_root,
          capture_output=True,
          text=True,
          timeout=10,
      )
      if res.returncode != 0:
        return False
      remote_url = (res.stdout or "").strip()
      if not remote_url or not cls.matches_remote_url(remote_url):
        return False
      if not shutil.which("gh"):
        return False

      auth_res = subprocess.run(
          ["gh", "auth", "status"],
          cwd=repo_root,
          capture_output=True,
          text=True,
          timeout=10,
      )
      if auth_res.returncode != 0:
        return False

      repo_res = subprocess.run(
          ["gh", "repo", "view"],
          cwd=repo_root,
          capture_output=True,
          text=True,
          timeout=10,
      )
      return repo_res.returncode == 0
    except (subprocess.SubprocessError, OSError):
      return False

  def create_change_request(
      self,
      title: str,
      body: str = "",
      base_branch: str = "",
      head_branch: str = "",
      draft: bool = False,
  ) -> Dict[str, Any]:
    """Opens a GitHub pull request via ``gh pr create``.

    Args:
      title: Pull request title.
      body: Optional Markdown body text.
      base_branch: Optional base branch override.
      head_branch: Optional head branch override.
      draft: True to create a draft pull request.

    Returns:
      Dictionary with ``created`` boolean, ``mode``, and ``url`` or ``error``.
    """
    cmd = ["gh", "pr", "create", "--title", title, "--body", body or ""]
    if base_branch:
      cmd.extend(["--base", base_branch])
    if head_branch:
      cmd.extend(["--head", head_branch])
    if draft:
      cmd.append("--draft")
    try:
      proc = subprocess.run(
          cmd,
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=30,
      )
      if proc.returncode == 0:
        lines = (proc.stdout or "").strip().splitlines()
        url = lines[-1].strip() if lines else ""
        return {"created": True, "mode": "github", "url": url}
      return {
          "created": False,
          "mode": "github",
          "error": (proc.stderr or "").strip(),
      }
    except (subprocess.SubprocessError, OSError) as exc:
      return {"created": False, "mode": "github", "error": str(exc)}

  def poll_change_request(
      self,
      pr_number: int,
      ws: str,
      quiescence_sec: int = 180,
      poll_interval_sec: int = 30,
      max_wait_sec: int = 600,
      expected_branch: Optional[str] = None,
      enable_peer_reviews: bool = False,
      min_approvals: int = 0,
      require_code_owner_reviews: bool = False,
      enable_session_parking: bool = False,
      human_comment_policy: str = DEFAULT_CI_HUMAN_COMMENT_POLICY,
      *,
      wait_fn: Optional[Callable[[float], Any]] = None,
      progress_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
  ) -> Dict[str, Any]:
    """Polls GitHub PR checks, review bot comments, peer reviews, and parking state.

    Args:
      pr_number: Pull request number to monitor.
      ws: Workspace root directory path.
      quiescence_sec: Post-CI silence window in seconds (>= 0).
      poll_interval_sec: Sleep interval between poll iterations (>= 1).
      max_wait_sec: Maximum seconds to wait before timeout.
      expected_branch: Optional expected head branch name for branch firewalling.
      enable_peer_reviews: True to enforce peer review approval policies.
      min_approvals: Minimum human approvals floor (>= 0).
      require_code_owner_reviews: True to require pending CODEOWNERS reviews.
      enable_session_parking: True to recommend parking when checks or reviews wait.
      human_comment_policy: Policy governing non-author human PR comments
        (``"triage"``, ``"advisory"``, or ``"ignore"``).
      wait_fn: Optional injectable wait callback receiving wait seconds and
        returning truthy when interrupted by a signal or cancellation event.
      progress_fn: Optional callback receiving a compact status dict before
        each wait interval.

    Returns:
      Normalized dictionary matching the ``poll_ci_status`` response schema,
      including ``pollIntervalSeconds``, ``quiescenceSeconds``, and (when
      pending) ``quiescenceRemainingSeconds`` and
      ``recommendedNextPollSeconds``. Bounded ``gh`` subprocess timeouts return
      a structured retryable error payload (``mode="github_error"``,
      ``ciStatus="ERROR"``, ``retryable=True``) without hanging past
      ``max_wait_sec``.
    """
    eff_quiescence_sec = _parse_non_negative_int(quiescence_sec, 180)
    eff_poll_interval_sec = _parse_positive_int(poll_interval_sec, 30)
    raw_human_policy = str(human_comment_policy or "").strip().lower()
    eff_human_policy = (
        raw_human_policy
        if raw_human_policy in VALID_CI_HUMAN_COMMENT_POLICIES
        else DEFAULT_CI_HUMAN_COMMENT_POLICY
    )
    resolved_expected_branch = (
        expected_branch.strip()
        if isinstance(expected_branch, str) and expected_branch.strip()
        else ""
    )
    if not resolved_expected_branch:
      detected = _detect_workspace_branch(ws)
      if detected not in _DEFAULT_BRANCH_NAMES:
        resolved_expected_branch = detected

    start_monotonic = time.monotonic()
    ci_completed_at: Optional[float] = None
    last_quiescence_remaining: Optional[int] = None
    last_common_meta: Dict[str, Any] = {}
    iteration = 0
    graphql_query = (
        _PR_WITH_PROTECTION_GRAPHQL_QUERY
        if enable_peer_reviews
        else _PR_CORE_GRAPHQL_QUERY
    )

    while True:
      iteration += 1
      elapsed_total = time.monotonic() - start_monotonic
      now = time.time()
      if elapsed_total > max_wait_sec:
        return {
            "mode": "github",
            "ciStatus": "TIMEOUT",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": "PARKED" if enable_session_parking else "PENDING",
            "parkingRecommended": enable_session_parking,
            "parkingReason": (
                "Awaiting long-running CI pipeline (timed out)"
                if enable_session_parking
                else ""
            ),
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **last_common_meta,
            **_build_poll_timing_fields(
                eff_poll_interval_sec,
                eff_quiescence_sec,
                is_pending=True,
                quiescence_remaining=last_quiescence_remaining,
            ),
            "message": (
                f"Timed out after {int(elapsed_total)}s waiting for CI or"
                " quiescence."
            ),
        }

      graphql_timeout = _compute_gh_subprocess_timeout(
          _GH_GRAPHQL_TIMEOUT_SECONDS, max_wait_sec, elapsed_total
      )
      try:
        cmd = [
            "gh",
            "api",
            "graphql",
            "-F",
            "owner={owner}",
            "-F",
            "name={repo}",
            "-F",
            f"number={pr_number}",
            "-f",
            f"query={graphql_query}",
        ]
        res = subprocess.run(
            cmd,
            cwd=ws,
            capture_output=True,
            text=True,
            check=False,
            timeout=graphql_timeout,
        )
        pr_data, is_graphql = _parse_gh_graphql_result(res)
      except subprocess.TimeoutExpired as exc:
        timeout_label = _format_timeout_seconds(exc.timeout, graphql_timeout)
        return {
            "mode": "github_error",
            "ciStatus": "ERROR",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": "ERROR",
            "parkingRecommended": False,
            "retryable": True,
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **last_common_meta,
            **_build_poll_timing_fields(
                eff_poll_interval_sec,
                eff_quiescence_sec,
                is_pending=False,
            ),
            "message": f"gh api graphql timed out after {timeout_label}s.",
        }
      except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        return {
            "mode": "github_error",
            "ciStatus": "ERROR",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": "ERROR",
            "parkingRecommended": False,
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **_build_poll_timing_fields(
                eff_poll_interval_sec,
                eff_quiescence_sec,
                is_pending=False,
            ),
            "message": f"gh api graphql failed: {stderr}",
        }
      except (
          subprocess.SubprocessError,
          OSError,
          json.JSONDecodeError,
          ValueError,
          TypeError,
      ) as exc:
        return {
            "mode": "github_error",
            "ciStatus": "ERROR",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": "ERROR",
            "parkingRecommended": False,
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **_build_poll_timing_fields(
                eff_poll_interval_sec,
                eff_quiescence_sec,
                is_pending=False,
            ),
            "message": f"Error parsing gh output: {exc}",
        }

      pr_head_branch = str(pr_data.get("headRefName") or "").strip()
      pr_url = str(pr_data.get("url") or "").strip()
      pr_state = str(pr_data.get("state") or "").upper()
      if (
          resolved_expected_branch
          and pr_head_branch
          and pr_head_branch != resolved_expected_branch
      ):
        return {
            "mode": "github",
            "ciStatus": "ERROR",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "branchMismatch": True,
            "expectedBranch": resolved_expected_branch,
            "actualBranch": pr_head_branch,
            "headBranch": pr_head_branch,
            "prUrl": pr_url,
            "prState": pr_state,
            "sessionStatus": "ERROR",
            "parkingRecommended": False,
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **_build_poll_timing_fields(
                eff_poll_interval_sec,
                eff_quiescence_sec,
                is_pending=False,
            ),
            "message": (
                f"PR #{pr_number} headRefName '{pr_head_branch}' does not match"
                f" expected branch '{resolved_expected_branch}' (PR branch"
                " firewall)."
            ),
        }

      checks = pr_data.get("checks") or []
      all_completed, has_failure, failed_checks, max_check_completed_at = (
          _evaluate_checks(checks)
      )

      rest_timeout = _compute_gh_subprocess_timeout(
          _GH_REST_TIMEOUT_SECONDS, max_wait_sec, elapsed_total
      )
      policy = _resolve_branch_protection_policy(
          pr_data,
          is_graphql,
          enable_peer_reviews,
          ws,
          timeout_sec=rest_timeout,
      )
      review_summary = _evaluate_pr_reviews(
          pr_data,
          policy,
          min_approvals=min_approvals,
          require_code_owner_reviews=require_code_owner_reviews,
      )
      common_meta: Dict[str, Any] = {
          "prUrl": pr_url,
          "prState": pr_state,
          "prAuthor": str(pr_data.get("author") or "").strip(),
          "headBranch": pr_head_branch,
          "isDraft": bool(pr_data.get("isDraft", False)),
          "branchMismatch": False,
          "humanCommentPolicy": eff_human_policy,
          "mergeable": pr_data.get("mergeable"),
          "mergeStateStatus": pr_data.get("mergeStateStatus"),
          **review_summary.to_result_fields(),
      }
      last_common_meta = common_meta

      if pr_state in ("MERGED", "CLOSED"):
        ci_terminal = (
            "FAILURE"
            if has_failure
            else ("SUCCESS" if all_completed else "PENDING")
        )
        return {
            "mode": "github",
            "ciStatus": ci_terminal,
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": f"PR_{pr_state}",
            "parkingRecommended": False,
            "parkingReason": "",
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **common_meta,
            **_build_poll_timing_fields(
                eff_poll_interval_sec,
                eff_quiescence_sec,
                is_pending=False,
            ),
            "message": f"Pull request #{pr_number} is already {pr_state}.",
        }

      bot_comments, human_comments = _extract_pr_comments(
          pr_data, human_comment_policy=eff_human_policy
      )

      if has_failure:
        return {
            "mode": "github",
            "ciStatus": "FAILURE",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "failedChecks": failed_checks,
            "sessionStatus": "REMEDIATION_REQUIRED",
            "parkingRecommended": False,
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": len(bot_comments),
            "botComments": bot_comments,
            "humanCommentsCount": len(human_comments),
            "humanComments": human_comments,
            **common_meta,
            **_build_poll_timing_fields(
                eff_poll_interval_sec,
                eff_quiescence_sec,
                is_pending=False,
            ),
            "message": f"CI checks failed: {failed_checks}",
        }

      triage_human_comments = (
          [c for c in human_comments if c.get("type") != "review_thread"]
          if enable_peer_reviews
          else human_comments
      )
      has_human_comments_to_triage = (
          eff_human_policy == "triage" and len(triage_human_comments) > 0
      )

      mergeable_str = str(pr_data.get("mergeable") or "").upper()
      merge_state_str = str(pr_data.get("mergeStateStatus") or "").upper()
      has_conflict = mergeable_str == "CONFLICTING" or merge_state_str == "DIRTY"
      has_changes_requested = enable_peer_reviews and (
          review_summary.review_decision == "CHANGES_REQUESTED"
          or bool(review_summary.changes_requested_by)
      )

      has_checks = len(checks) > 0 or elapsed_total >= 15 or max_wait_sec <= 1
      if all_completed and has_checks:
        if ci_completed_at is None:
          if max_check_completed_at is not None:
            ci_completed_at = min(now, max_check_completed_at)
          else:
            pr_updated_ts = _parse_iso_timestamp(pr_data.get("updatedAt"))
            ci_completed_at = (
                min(now, pr_updated_ts) if pr_updated_ts is not None else now
            )

        latest_activity = ci_completed_at
        activity_comments = (
            list(bot_comments) + list(human_comments)
            if eff_human_policy != "ignore"
            else list(bot_comments)
        )
        for comment_item in activity_comments:
          ts_str = comment_item.get("createdAt") or comment_item.get(
              "submittedAt"
          )
          ts = _parse_iso_timestamp(ts_str)
          if ts is not None and ts > latest_activity:
            latest_activity = min(now, ts)

        elapsed_since_activity = max(0.0, now - latest_activity)
        quiescence_ok = elapsed_since_activity >= eff_quiescence_sec
        quiescence_remaining = (
            0
            if quiescence_ok
            else math.ceil(max(0.0, eff_quiescence_sec - elapsed_since_activity))
        )
        last_quiescence_remaining = quiescence_remaining
        if quiescence_ok or max_wait_sec <= 1:
          remediation_required = (
              has_conflict
              or has_changes_requested
              or len(bot_comments) > 0
              or has_human_comments_to_triage
          )

          peer_review_pending = False
          if enable_peer_reviews:
            approvals_needed = (
                review_summary.required_approvals > 0
                and review_summary.approvals_count
                < review_summary.required_approvals
            )
            review_required_gh = (
                review_summary.review_decision == "REVIEW_REQUIRED"
            )
            codeowners_pending = (
                review_summary.require_code_owner_reviews
                and bool(review_summary.pending_reviewers)
            )
            threads_unresolved = review_summary.unresolved_threads_count > 0
            draft_pr = bool(pr_data.get("isDraft", False))
            merge_blocked = merge_state_str == "BLOCKED"
            peer_review_pending = (
                approvals_needed
                or review_required_gh
                or codeowners_pending
                or threads_unresolved
                or draft_pr
                or merge_blocked
            )

          ready_to_land = (
              quiescence_ok
              and not remediation_required
              and not peer_review_pending
          )

          if remediation_required:
            session_status = "REMEDIATION_REQUIRED"
            parking_recommended = False
            parking_reason = ""
          elif ready_to_land:
            session_status = "READY"
            parking_recommended = False
            parking_reason = ""
          else:
            parking_reason = _build_parking_reason(
                "SUCCESS",
                quiescence_ok,
                review_summary,
                bool(pr_data.get("isDraft", False)),
                merge_state_str,
            )
            parking_recommended = enable_session_parking
            session_status = (
                "PARKED"
                if enable_session_parking
                else ("WAITING_REVIEW" if peer_review_pending else "PENDING")
            )

          if ready_to_land:
            msg = (
                "CI completed successfully and"
                f" {int(elapsed_since_activity)}s quiescence satisfied."
            )
          elif has_changes_requested:
            msg = (
                "Changes requested by reviewer(s): "
                f"{list(review_summary.changes_requested_by)}."
            )
          elif has_conflict:
            msg = "Pull request has merge conflicts requiring remediation."
          elif not quiescence_ok:
            msg = (
                f"CI completed; {int(elapsed_since_activity)}s of"
                f" {eff_quiescence_sec}s quiescence elapsed."
            )
          elif peer_review_pending:
            msg = parking_reason + "."
          elif len(bot_comments) > 0 and has_human_comments_to_triage:
            msg = (
                "CI completed successfully with"
                f" {len(bot_comments)} unresolved bot comment(s) and"
                f" {len(human_comments)} human PR comment(s) requiring triage."
            )
          elif has_human_comments_to_triage:
            msg = (
                "CI completed successfully with"
                f" {len(human_comments)} human PR comment(s) requiring triage."
            )
          else:
            msg = (
                "CI completed successfully with"
                f" {len(bot_comments)} unresolved bot comment(s)."
            )

          is_pending = not ready_to_land and not remediation_required
          return {
              "mode": "github",
              "ciStatus": "SUCCESS",
              "quiescenceSatisfied": quiescence_ok,
              "readyToLand": ready_to_land,
              "sessionStatus": session_status,
              "parkingRecommended": parking_recommended,
              "parkingReason": parking_reason if parking_recommended else "",
              "unresolvedBotCommentsCount": len(bot_comments),
              "botComments": bot_comments,
              "humanCommentsCount": len(human_comments),
              "humanComments": human_comments,
              **common_meta,
              **_build_poll_timing_fields(
                  eff_poll_interval_sec,
                  eff_quiescence_sec,
                  is_pending=is_pending,
                  quiescence_remaining=quiescence_remaining,
              ),
              "message": msg,
          }
      else:
        ci_completed_at = None
        last_quiescence_remaining = None

      if max_wait_sec <= 1:
        ci_status = "PENDING" if not all_completed else "SUCCESS"
        if has_changes_requested or has_conflict:
          remediation_msg = (
              "Changes requested by reviewer(s): "
              f"{list(review_summary.changes_requested_by)}."
              if has_changes_requested
              else "Pull request has merge conflicts requiring remediation."
          )
          return {
              "mode": "github",
              "ciStatus": ci_status,
              "quiescenceSatisfied": False,
              "readyToLand": False,
              "sessionStatus": "REMEDIATION_REQUIRED",
              "parkingRecommended": False,
              "parkingReason": "",
              "unresolvedBotCommentsCount": len(bot_comments),
              "botComments": bot_comments,
              "humanCommentsCount": len(human_comments),
              "humanComments": human_comments,
              **common_meta,
              **_build_poll_timing_fields(
                  eff_poll_interval_sec,
                  eff_quiescence_sec,
                  is_pending=False,
              ),
              "message": remediation_msg,
          }
        parking_reason = _build_parking_reason(
            ci_status,
            False,
            review_summary,
            bool(pr_data.get("isDraft", False)),
            merge_state_str,
        )
        return {
            "mode": "github",
            "ciStatus": ci_status,
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": "PARKED" if enable_session_parking else "PENDING",
            "parkingRecommended": enable_session_parking,
            "parkingReason": parking_reason if enable_session_parking else "",
            "unresolvedBotCommentsCount": len(bot_comments),
            "botComments": bot_comments,
            "humanCommentsCount": len(human_comments),
            "humanComments": human_comments,
            **common_meta,
            **_build_poll_timing_fields(
                eff_poll_interval_sec,
                eff_quiescence_sec,
                is_pending=True,
                quiescence_remaining=None,
            ),
            "message": "CI in progress or awaiting quiescence window.",
        }

      if progress_fn is not None:
        progress_fn({
            "iteration": iteration,
            "prNumber": pr_number,
            "ciStatus": "PENDING" if not all_completed else "SUCCESS",
            "quiescenceRemainingSeconds": last_quiescence_remaining,
            "elapsedSeconds": max(0, int(elapsed_total)),
            "pollIntervalSeconds": eff_poll_interval_sec,
            "unresolvedBotCommentsCount": len(bot_comments),
            "humanCommentsCount": len(human_comments),
        })

      if wait_fn is not None:
        remaining_budget = max_wait_sec - (time.monotonic() - start_monotonic)
        if remaining_budget <= 0:
          elapsed_timeout = max(0, int(time.monotonic() - start_monotonic))
          return {
              "mode": "github",
              "ciStatus": "TIMEOUT",
              "quiescenceSatisfied": False,
              "readyToLand": False,
              "sessionStatus": (
                  "PARKED" if enable_session_parking else "PENDING"
              ),
              "parkingRecommended": enable_session_parking,
              "parkingReason": (
                  "Awaiting long-running CI pipeline (timed out)"
                  if enable_session_parking
                  else ""
              ),
              "unresolvedBotCommentsCount": len(bot_comments),
              "botComments": bot_comments,
              "humanCommentsCount": len(human_comments),
              "humanComments": human_comments,
              **last_common_meta,
              **_build_poll_timing_fields(
                  eff_poll_interval_sec,
                  eff_quiescence_sec,
                  is_pending=True,
                  quiescence_remaining=last_quiescence_remaining,
              ),
              "message": (
                  f"Timed out after {elapsed_timeout}s waiting for CI or"
                  " quiescence."
              ),
          }
        sleep_sec = min(float(eff_poll_interval_sec), float(remaining_budget))
        if wait_fn(sleep_sec):
          return {
              "mode": "github",
              "ciStatus": "INTERRUPTED",
              "quiescenceSatisfied": False,
              "readyToLand": False,
              "interrupted": True,
              "sessionStatus": "INTERRUPTED",
              "parkingRecommended": False,
              "parkingReason": "",
              "unresolvedBotCommentsCount": len(bot_comments),
              "botComments": bot_comments,
              "humanCommentsCount": len(human_comments),
              "humanComments": human_comments,
              **last_common_meta,
              **_build_poll_timing_fields(
                  eff_poll_interval_sec,
                  eff_quiescence_sec,
                  is_pending=False,
              ),
              "message": "Polling interrupted by signal.",
          }
      else:
        time.sleep(eff_poll_interval_sec)

  def merge_change_request(
      self,
      pr_number: int = 0,
      branch: str = "",
      strategy: str = "squash",
      delete_branch: bool = True,
  ) -> Dict[str, Any]:
    """Merges an approved GitHub pull request via ``gh pr merge``.

    Args:
      pr_number: Pull request number to merge.
      branch: Unused when ``pr_number`` is supplied.
      strategy: Merge strategy (``squash``, ``merge``, or ``rebase``).
      delete_branch: True to pass ``--delete-branch``.

    Returns:
      Dictionary with ``merged`` boolean, ``mode``, ``pr_number``, and
      optional ``error``.
    """
    target_ref = str(pr_number) if pr_number > 0 else (branch or "").strip()
    if not target_ref:
      return {
          "merged": False,
          "mode": "github",
          "error": "A PR number or branch name is required for gh pr merge.",
      }
    flag = {
        "squash": "--squash",
        "merge": "--merge",
        "rebase": "--rebase",
    }.get((strategy or "squash").strip().lower(), "--squash")
    cmd = ["gh", "pr", "merge", target_ref, flag]
    if delete_branch:
      cmd.append("--delete-branch")
    try:
      proc = subprocess.run(
          cmd,
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=30,
      )
      if proc.returncode == 0:
        return {
            "merged": True,
            "mode": "github",
            "pr_number": pr_number,
        }
      return {
          "merged": False,
          "mode": "github",
          "pr_number": pr_number,
          "error": (proc.stderr or "").strip(),
      }
    except (subprocess.SubprocessError, OSError) as exc:
      return {
          "merged": False,
          "mode": "github",
          "pr_number": pr_number,
          "error": str(exc),
      }

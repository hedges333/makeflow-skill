"""GitLab Community Edition (CE) hosted Git forge provider (GH-312).

Implements ``GitLabForgeProvider`` behind ``GitForgeProvider`` with repository-
scoped detection (SCAR-GIT-0030), nested subgroup MR creation and squash-merge,
CE-safe GraphQL and REST v4 CI/discussion polling, ``detailed_merge_status``
mapping, source-branch firewalling, and declarative Target 75 ``glab mr merge``
CLI gating.
"""

from datetime import datetime, timezone
import math
import os
import subprocess
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.config import (
    DEFAULT_CI_HUMAN_COMMENT_POLICY,
    VALID_CI_HUMAN_COMMENT_POLICIES,
)
from lib.forges.base import (
    ForgeCapabilities,
    GitForgeProvider,
    MergeCliPattern,
)
from lib.forges.gitlab_client import (
    GitLabClient,
    parse_gitlab_remote_url,
    read_origin_remote_url,
)

GITLAB_MERGE_CLI_PATTERN = MergeCliPattern(
    tokens=("glab", "mr", "merge"),
    rule="forge_merge",
    short_value_chars="R",
    long_value_flags=("--repo",),
)
GITLAB_ACCEPT_CLI_PATTERN = MergeCliPattern(
    tokens=("glab", "mr", "accept"),
    rule="forge_merge",
    short_value_chars="R",
    long_value_flags=("--repo",),
)

_DEFAULT_BRANCH_NAMES = frozenset({"main", "master"})
_TRANSIENT_MERGE_STATUSES = frozenset({
    "checking",
    "unchecked",
    "preparing",
    "approvals_syncing",
    "ci_still_running",
})
_REMEDIATION_MERGE_STATUSES = frozenset({
    "conflict",
    "need_rebase",
    "broken_status",
    "blocked_status",
    "requested_changes",
    "commits_status",
    "jira_association_missing",
    "external_status_checks",
    "not_open",
})
_FAILURE_JOB_STATUSES = frozenset({"failed", "canceled", "cancelled"})
_PENDING_JOB_STATUSES = frozenset({
    "created",
    "waiting_for_resource",
    "preparing",
    "pending",
    "running",
    "scheduled",
})
_BOT_USERNAME_HINTS = (
    "gitlab-bot",
    "renovate",
    "dependabot",
    "copilot",
    "coderabbit",
    "sonarcloud",
    "gemini-code-assist",
)

# Strictly CE-safe GraphQL query omitting EE-only approvalState and CODEOWNERS fields.
_MR_CE_GRAPHQL_QUERY = """
query($fullPath: ID!, $iid: String!) {
  project(fullPath: $fullPath) {
    mergeRequest(iid: $iid) {
      iid
      title
      state
      draft
      webUrl
      sourceBranch
      targetBranch
      diffHeadSha
      detailedMergeStatus
      mergeableDiscussionsState
      updatedAt
      author {
        username
      }
      approved
      approvedBy {
        nodes {
          username
        }
      }
      headPipeline {
        status
        finishedAt
        updatedAt
        jobs(first: 100) {
          nodes {
            name
            status
            finishedAt
          }
        }
      }
      discussions(first: 100) {
        nodes {
          id
          resolvable
          resolved
          notes(first: 50) {
            nodes {
              id
              body
              system
              createdAt
              url
              author {
                username
                bot
              }
              position {
                newPath
                newLine
              }
            }
          }
        }
      }
    }
  }
}
""".strip()


def _parse_iso_timestamp(ts_str: Optional[str]) -> Optional[float]:
  """Parses an ISO-8601 UTC timestamp string into epoch seconds."""
  if not ts_str or not isinstance(ts_str, str):
    return None
  try:
    dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
    if dt.tzinfo is None:
      dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()
  except ValueError:
    return None


def _is_bot_note_author(username: str, explicit_bot: bool = False) -> bool:
  """Returns True when a GitLab note author represents an automated bot."""
  if explicit_bot:
    return True
  low = (username or "").strip().lower()
  if not low:
    return False
  if (
      low.endswith("[bot]")
      or low.endswith("-bot")
      or low.endswith("_bot")
      or low.startswith("project_")
      and "_bot_" in low
  ):
    return True
  return any(hint in low for hint in _BOT_USERNAME_HINTS)


def _detect_workspace_branch(ws: str) -> str:
  """Returns the active local Git branch name for ``ws`` when available."""
  try:
    proc = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=ws,
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    if proc.returncode == 0:
      branch = (proc.stdout or "").strip()
      if branch and branch != "HEAD":
        return branch
  except (subprocess.SubprocessError, OSError):
    return ""
  return ""


def _build_poll_timing_fields(
    poll_interval_sec: int,
    quiescence_sec: int,
    *,
    is_pending: bool,
    quiescence_remaining: Optional[int] = None,
) -> Dict[str, Any]:
  """Builds standardized timing metadata matching ``GitHubForgeProvider``."""
  fields: Dict[str, Any] = {
      "pollIntervalSeconds": poll_interval_sec,
      "quiescenceSeconds": quiescence_sec,
  }
  if is_pending:
    if quiescence_remaining is not None and quiescence_remaining > 0:
      fields["quiescenceRemainingSeconds"] = quiescence_remaining
      fields["recommendedNextPollSeconds"] = max(
          1, min(poll_interval_sec, quiescence_remaining)
      )
    else:
      fields["recommendedNextPollSeconds"] = max(1, poll_interval_sec)
  return fields


def _normalize_mr_from_graphql(mr_obj: Mapping[str, Any]) -> Dict[str, Any]:
  """Normalizes a GitLab CE GraphQL ``mergeRequest`` object into one dict."""
  author_obj = mr_obj.get("author")
  author_name = (
      str(author_obj.get("username") or "").strip()
      if isinstance(author_obj, Mapping)
      else ""
  )
  approved_by_nodes = (
      (mr_obj.get("approvedBy") or {}).get("nodes")
      if isinstance(mr_obj.get("approvedBy"), Mapping)
      else []
  )
  approved_by = [
      str(node.get("username") or "").strip()
      for node in (approved_by_nodes or [])
      if isinstance(node, Mapping) and str(node.get("username") or "").strip()
  ]

  head_pipeline = (
      mr_obj.get("headPipeline")
      if isinstance(mr_obj.get("headPipeline"), Mapping)
      else None
  )
  jobs: List[Dict[str, Any]] = []
  pipeline_status = ""
  pipeline_finished_at = None
  if head_pipeline is not None:
    pipeline_status = str(head_pipeline.get("status") or "").strip().lower()
    pipeline_finished_at = (
        head_pipeline.get("finishedAt") or head_pipeline.get("updatedAt")
    )
    job_nodes = (
        (head_pipeline.get("jobs") or {}).get("nodes")
        if isinstance(head_pipeline.get("jobs"), Mapping)
        else []
    )
    for node in job_nodes or []:
      if not isinstance(node, Mapping):
        continue
      jobs.append({
          "name": str(node.get("name") or "job").strip(),
          "status": str(node.get("status") or "").strip().lower(),
          "finishedAt": node.get("finishedAt"),
      })

  disc_nodes = (
      (mr_obj.get("discussions") or {}).get("nodes")
      if isinstance(mr_obj.get("discussions"), Mapping)
      else []
  )
  discussions: List[Dict[str, Any]] = []
  for disc in disc_nodes or []:
    if not isinstance(disc, Mapping):
      continue
    note_nodes = (
        (disc.get("notes") or {}).get("nodes")
        if isinstance(disc.get("notes"), Mapping)
        else []
    )
    notes: List[Dict[str, Any]] = []
    for note in note_nodes or []:
      if not isinstance(note, Mapping):
        continue
      note_author = note.get("author")
      pos = note.get("position")
      notes.append({
          "id": str(note.get("id") or "").strip(),
          "body": str(note.get("body") or ""),
          "system": bool(note.get("system", False)),
          "createdAt": str(note.get("createdAt") or ""),
          "url": str(note.get("url") or "").strip(),
          "author": (
              str(note_author.get("username") or "").strip()
              if isinstance(note_author, Mapping)
              else ""
          ),
          "authorBot": (
              bool(note_author.get("bot", False))
              if isinstance(note_author, Mapping)
              else False
          ),
          "path": (
              str(pos.get("newPath") or "").strip()
              if isinstance(pos, Mapping)
              else ""
          ),
          "line": pos.get("newLine") if isinstance(pos, Mapping) else None,
      })
    discussions.append({
        "id": str(disc.get("id") or "").strip(),
        "resolvable": bool(disc.get("resolvable", False)),
        "resolved": bool(disc.get("resolved", False)),
        "notes": notes,
    })

  return {
      "iid": str(mr_obj.get("iid") or "").strip(),
      "title": str(mr_obj.get("title") or "").strip(),
      "state": str(mr_obj.get("state") or "opened").strip().lower(),
      "draft": bool(mr_obj.get("draft", False)),
      "webUrl": str(mr_obj.get("webUrl") or "").strip(),
      "sourceBranch": str(mr_obj.get("sourceBranch") or "").strip(),
      "targetBranch": str(mr_obj.get("targetBranch") or "").strip(),
      "diffHeadSha": str(mr_obj.get("diffHeadSha") or "").strip(),
      "detailedMergeStatus": str(
          mr_obj.get("detailedMergeStatus") or ""
      ).strip().lower(),
      "blockingDiscussionsResolved": bool(
          mr_obj.get("mergeableDiscussionsState", True)
      ),
      "updatedAt": str(mr_obj.get("updatedAt") or ""),
      "author": author_name,
      "approved": bool(mr_obj.get("approved", False)),
      "approvedBy": approved_by,
      "approvalsRequired": 0,
      "pipelineStatus": pipeline_status,
      "pipelineFinishedAt": pipeline_finished_at,
      "jobs": jobs,
      "discussions": discussions,
  }


def _normalize_mr_from_rest(
    mr_obj: Mapping[str, Any],
    jobs_data: Sequence[Any],
    discussions_data: Sequence[Any],
    approvals_data: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
  """Normalizes GitLab REST v4 MR, job, discussion, and approval payloads."""
  author_obj = mr_obj.get("author")
  author_name = (
      str(author_obj.get("username") or "").strip()
      if isinstance(author_obj, Mapping)
      else ""
  )
  head_pipeline = (
      mr_obj.get("head_pipeline")
      if isinstance(mr_obj.get("head_pipeline"), Mapping)
      else None
  )
  pipeline_status = (
      str(head_pipeline.get("status") or "").strip().lower()
      if head_pipeline is not None
      else ""
  )
  pipeline_finished_at = (
      (head_pipeline.get("finished_at") or head_pipeline.get("updated_at"))
      if head_pipeline is not None
      else None
  )
  jobs: List[Dict[str, Any]] = []
  for item in jobs_data or ():
    if not isinstance(item, Mapping):
      continue
    jobs.append({
        "name": str(item.get("name") or "job").strip(),
        "status": str(item.get("status") or "").strip().lower(),
        "finishedAt": item.get("finished_at") or item.get("updated_at"),
    })

  discussions: List[Dict[str, Any]] = []
  for disc in discussions_data or ():
    if not isinstance(disc, Mapping):
      continue
    raw_notes = disc.get("notes") if isinstance(disc.get("notes"), list) else []
    resolvable = False
    resolved = True
    notes: List[Dict[str, Any]] = []
    for note in raw_notes:
      if not isinstance(note, Mapping):
        continue
      if note.get("resolvable"):
        resolvable = True
        if not note.get("resolved"):
          resolved = False
      note_author = note.get("author")
      pos = note.get("position")
      notes.append({
          "id": str(note.get("id") or "").strip(),
          "body": str(note.get("body") or ""),
          "system": bool(note.get("system", False)),
          "createdAt": str(note.get("created_at") or ""),
          "url": str(note.get("url") or "").strip(),
          "author": (
              str(note_author.get("username") or "").strip()
              if isinstance(note_author, Mapping)
              else ""
          ),
          "authorBot": (
              bool(note_author.get("bot", False))
              if isinstance(note_author, Mapping)
              else False
          ),
          "path": (
              str(pos.get("new_path") or "").strip()
              if isinstance(pos, Mapping)
              else ""
          ),
          "line": pos.get("new_line") if isinstance(pos, Mapping) else None,
      })
    discussions.append({
        "id": str(disc.get("id") or "").strip(),
        "resolvable": resolvable,
        "resolved": resolved if resolvable else False,
        "notes": notes,
    })

  approved_by: List[str] = []
  approvals_required = 0
  approved = False
  if isinstance(approvals_data, Mapping):
    approved = bool(approvals_data.get("approved", False))
    raw_req = approvals_data.get("approvals_required")
    if isinstance(raw_req, int) and not isinstance(raw_req, bool) and raw_req >= 0:
      approvals_required = raw_req
    for entry in approvals_data.get("approved_by") or ():
      if isinstance(entry, Mapping):
        user_obj = entry.get("user") if isinstance(entry.get("user"), Mapping) else entry
        uname = str(user_obj.get("username") or "").strip()
        if uname:
          approved_by.append(uname)

  return {
      "iid": str(mr_obj.get("iid") or "").strip(),
      "title": str(mr_obj.get("title") or "").strip(),
      "state": str(mr_obj.get("state") or "opened").strip().lower(),
      "draft": bool(mr_obj.get("draft", False) or mr_obj.get("work_in_progress", False)),
      "webUrl": str(mr_obj.get("web_url") or "").strip(),
      "sourceBranch": str(mr_obj.get("source_branch") or "").strip(),
      "targetBranch": str(mr_obj.get("target_branch") or "").strip(),
      "diffHeadSha": str(mr_obj.get("sha") or "").strip(),
      "detailedMergeStatus": str(
          mr_obj.get("detailed_merge_status") or ""
      ).strip().lower(),
      "blockingDiscussionsResolved": bool(
          mr_obj.get("blocking_discussions_resolved", True)
      ),
      "updatedAt": str(mr_obj.get("updated_at") or ""),
      "author": author_name,
      "approved": approved or bool(approved_by),
      "approvedBy": approved_by,
      "approvalsRequired": approvals_required,
      "pipelineStatus": pipeline_status,
      "pipelineFinishedAt": pipeline_finished_at,
      "jobs": jobs,
      "discussions": discussions,
  }


def _evaluate_gitlab_checks(
    mr_data: Mapping[str, Any],
    external_statuses: Sequence[Mapping[str, Any]],
) -> Tuple[bool, bool, List[str], Optional[float], int]:
  """Evaluates GitLab head pipeline, jobs, and external commit statuses.

  Returns:
    Tuple of ``(all_completed, has_failure, failed_checks, max_completed_at,
    total_checks_count)``.
  """
  checks: List[Tuple[str, str, Optional[str]]] = []
  for job in mr_data.get("jobs") or ():
    if isinstance(job, Mapping):
      checks.append((
          str(job.get("name") or "job"),
          str(job.get("status") or "").lower(),
          job.get("finishedAt"),
      ))
  for status_item in external_statuses or ():
    if isinstance(status_item, Mapping):
      checks.append((
          str(status_item.get("name") or status_item.get("context") or "external-status"),
          str(status_item.get("status") or "").lower(),
          status_item.get("finished_at") or status_item.get("updated_at"),
      ))

  pipeline_status = str(mr_data.get("pipelineStatus") or "").lower()
  if not checks and pipeline_status:
    checks.append((
        "head_pipeline",
        pipeline_status,
        mr_data.get("pipelineFinishedAt"),
    ))

  all_completed = True
  has_failure = False
  failed_checks: List[str] = []
  max_completed_at: Optional[float] = _parse_iso_timestamp(
      mr_data.get("pipelineFinishedAt")
  )

  if pipeline_status in _PENDING_JOB_STATUSES:
    all_completed = False
  elif pipeline_status in _FAILURE_JOB_STATUSES:
    has_failure = True

  for name, status, finished_at in checks:
    ts = _parse_iso_timestamp(finished_at)
    if ts is not None and (max_completed_at is None or ts > max_completed_at):
      max_completed_at = ts
    if status in _FAILURE_JOB_STATUSES:
      has_failure = True
      if name not in failed_checks:
        failed_checks.append(name)
    elif status in _PENDING_JOB_STATUSES:
      all_completed = False

  if has_failure and not failed_checks and pipeline_status in _FAILURE_JOB_STATUSES:
    failed_checks.append(f"head_pipeline ({pipeline_status})")

  return all_completed, has_failure, failed_checks, max_completed_at, len(checks)


def _extract_gitlab_comments(
    mr_data: Mapping[str, Any],
    *,
    human_comment_policy: str = DEFAULT_CI_HUMAN_COMMENT_POLICY,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
  """Extracts passive bot comments, human comments, and unresolved thread count.

  Filters out GitLab ``system: true`` activity notes and non-bot notes posted
  by the MR author, normalizing all content strictly as passive data
  (SCAR-SEC-0001).

  Returns:
    Tuple of ``(bot_comments, human_comments, unresolved_threads_count)``.
  """
  mr_author = str(mr_data.get("author") or "").strip().lower()
  bot_comments: List[Dict[str, Any]] = []
  human_comments: List[Dict[str, Any]] = []
  unresolved_threads_count = 0

  for disc in mr_data.get("discussions") or ():
    if not isinstance(disc, Mapping):
      continue
    resolvable = bool(disc.get("resolvable", False))
    resolved = bool(disc.get("resolved", False))
    if resolvable and not resolved:
      unresolved_threads_count += 1
    if resolvable and resolved:
      continue

    for note in disc.get("notes") or ():
      if not isinstance(note, Mapping):
        continue
      if bool(note.get("system", False)):
        continue
      author = str(note.get("author") or "").strip()
      is_bot = _is_bot_note_author(author, bool(note.get("authorBot", False)))
      if not is_bot and mr_author and author.lower() == mr_author:
        continue
      body = str(note.get("body") or "").strip()
      if not body:
        continue
      comment_entry: Dict[str, Any] = {
          "id": str(note.get("id") or disc.get("id") or "").strip(),
          "type": "discussion" if resolvable else "note",
          "author": author or "unknown",
          "body": body,
          "createdAt": str(note.get("createdAt") or ""),
          "url": str(note.get("url") or mr_data.get("webUrl") or ""),
      }
      if note.get("path"):
        comment_entry["path"] = str(note["path"])
      if note.get("line") is not None:
        comment_entry["line"] = note["line"]

      if is_bot:
        bot_comments.append(comment_entry)
      elif human_comment_policy != "ignore":
        human_comments.append(comment_entry)

  return bot_comments, human_comments, unresolved_threads_count


class GitLabForgeProvider(GitForgeProvider):
  """GitLab Community Edition (CE) forge provider over REST v4, GraphQL, and ``glab``."""

  provider_name: str = "gitlab"
  capabilities: ForgeCapabilities = ForgeCapabilities(
      supports_change_requests=True,
      supports_ci_polling=True,
      supports_peer_reviews=True,
      auto_closes_same_provider_issues=True,
      merge_cli_commands=(GITLAB_MERGE_CLI_PATTERN, GITLAB_ACCEPT_CLI_PATTERN),
  )

  def __init__(
      self,
      repo_root: str = ".",
      config: Optional[Mapping[str, Any]] = None,
      *,
      client: Optional[GitLabClient] = None,
  ) -> None:
    """Initializes the GitLab CE forge provider with a shared ``GitLabClient``.

    Args:
      repo_root: Git repository root directory path.
      config: Optional normalized ``forge`` configuration dictionary.
      client: Optional injectable ``GitLabClient`` collaborator for tests.
    """
    super().__init__(repo_root=repo_root, config=config)
    self._client: GitLabClient = (
        client
        if client is not None
        else GitLabClient(repo_root=self.repo_root, config=self.config)
    )

  @classmethod
  def matches_remote_url(cls, remote_url: str) -> bool:
    """Returns True when ``remote_url`` points to a GitLab hostname offline.

    Args:
      remote_url: Raw Git remote URL string.

    Returns:
      True when ``remote_url`` parses as a remote URL on ``gitlab.com``,
      ``*.gitlab.com``, or a ``gitlab.*`` hostname.
    """
    info = parse_gitlab_remote_url(remote_url)
    if info is None:
      return False
    hostname = info.host.split(":", 1)[0].lower()
    return (
        hostname == "gitlab.com"
        or hostname.endswith(".gitlab.com")
        or hostname.startswith("gitlab.")
        or ".gitlab." in hostname
    )

  @classmethod
  def detect(cls, repo_root: str) -> bool:
    """Detects an authenticated GitLab repository for ``repo_root`` (SCAR-GIT-0030).

    Loads workspace ``forge`` configuration (honoring ``forge.host`` and
    ``forge.tokenEnvVar``), verifies repository-scoped ``origin`` URL, and
    never sends ``PRIVATE-TOKEN`` unless the origin host matches
    ``matches_remote_url()`` or explicitly matches configured ``forge.host``.
    Verifies repository-scoped project reachability in both token and ``glab``
    branches before returning True.

    Args:
      repo_root: Git repository root directory path.

    Returns:
      True when ``origin`` points to a reachable authenticated GitLab project.
    """
    origin_url = read_origin_remote_url(repo_root)
    if not origin_url:
      return False
    info = parse_gitlab_remote_url(origin_url)
    if info is None:
      return False
    hostname = info.host.split(":", 1)[0].lower()
    if hostname == "github.com" or hostname.endswith(".github.com"):
      return False

    forge_cfg: Dict[str, Any] = {}
    if repo_root:
      try:
        from lib.config import resolve_workflow_config

        cfg = resolve_workflow_config(workspace_dir=repo_root)
        if isinstance(cfg.get("forge"), Mapping):
          forge_cfg = dict(cfg["forge"])
      except (ImportError, OSError, ValueError):
        forge_cfg = {}

    configured_host_raw = str(forge_cfg.get("host") or "").strip().lower()
    if "://" in configured_host_raw:
      configured_host_raw = configured_host_raw.split("://", 1)[1]
    configured_host_clean = configured_host_raw.split("/", 1)[0].split(":", 1)[0]
    host_allowed_for_token = cls.matches_remote_url(origin_url) or (
        bool(configured_host_clean) and hostname == configured_host_clean
    )

    client = GitLabClient(
        repo_root=repo_root, config=forge_cfg, remote_url=origin_url
    )
    if host_allowed_for_token and client.has_token():
      ver = client.probe_version(timeout=5.0)
      if not (ver.ok and isinstance(ver.data, dict) and ver.data.get("version")):
        return False
      proj = client.rest_request(
          "GET",
          f"/api/v4/projects/{info.encoded_project_path}",
          timeout=5.0,
      )
      return bool(proj.ok and isinstance(proj.data, dict))

    glab_env = dict(os.environ)
    for token_var in ("GITLAB_TOKEN", "GL_TOKEN"):
      glab_env.pop(token_var, None)
    configured_token_var = str(forge_cfg.get("tokenEnvVar") or "").strip()
    if configured_token_var:
      glab_env.pop(configured_token_var, None)

    glab_client = GitLabClient(
        repo_root=repo_root,
        config=forge_cfg,
        remote_url=origin_url,
        env=glab_env,
    )
    if glab_client.check_glab_auth(timeout=5.0):
      proj = glab_client.rest_request(
          "GET",
          f"/api/v4/projects/{info.encoded_project_path}",
          timeout=5.0,
      )
      return bool(proj.ok and isinstance(proj.data, dict))

    return False

  def create_change_request(
      self,
      title: str,
      body: str = "",
      base_branch: str = "",
      head_branch: str = "",
      draft: bool = False,
  ) -> Dict[str, Any]:
    """Creates a GitLab Merge Request via REST v4 or ``glab mr create``.

    Args:
      title: Merge Request title.
      body: Optional Markdown description body.
      base_branch: Optional target branch name (defaults to ``main``).
      head_branch: Optional source branch name (defaults to current branch).
      draft: True to create a Draft Merge Request.

    Returns:
      Dictionary with ``created`` boolean, ``mode``, ``url``, ``iid``, or ``error``.
    """
    info = self._client.resolve_remote_info()
    source_branch = (head_branch or "").strip() or _detect_workspace_branch(
        self.repo_root
    )
    target_branch = (base_branch or "").strip() or "main"
    raw_title = (title or "").strip()
    rest_title = raw_title
    if draft and rest_title and not rest_title.lower().startswith("draft:"):
      rest_title = f"Draft: {rest_title}"

    if info is not None and self._client.has_token():
      resp = self._client.rest_request(
          "POST",
          f"/api/v4/projects/{info.encoded_project_path}/merge_requests",
          payload={
              "title": rest_title,
              "description": body or "",
              "source_branch": source_branch,
              "target_branch": target_branch,
          },
          timeout=30.0,
      )
      if resp.ok and isinstance(resp.data, dict):
        return {
            "created": True,
            "mode": "gitlab",
            "iid": resp.data.get("iid"),
            "url": str(resp.data.get("web_url") or "").strip(),
        }
      return {
          "created": False,
          "mode": "gitlab",
          "error": resp.error or f"HTTP {resp.status_code}",
      }

    if self._client.has_glab():
      cmd = [
          "glab",
          "mr",
          "create",
          "--title",
          raw_title,
          "--description",
          body or "",
          "--target-branch",
          target_branch,
          "--yes",
      ]
      if source_branch:
        cmd.extend(["--source-branch", source_branch])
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
          return {"created": True, "mode": "gitlab", "url": url}
        return {
            "created": False,
            "mode": "gitlab",
            "error": (proc.stderr or "").strip(),
        }
      except (subprocess.SubprocessError, OSError) as exc:
        return {"created": False, "mode": "gitlab", "error": str(exc)}

    return {
        "created": False,
        "mode": "gitlab",
        "error": (
            "Cannot create GitLab Merge Request: configure GITLAB_TOKEN or"
            " install/authenticate glab."
        ),
    }

  def _fetch_mr_snapshot(
      self,
      mr_iid: int,
      *,
      enable_peer_reviews: bool,
      timeout: float = 15.0,
  ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str]:
    """Fetches MR state via CE-safe GraphQL with REST v4 fallback plus external statuses."""
    info = self._client.resolve_remote_info()
    if info is None:
      return None, [], "Unable to resolve GitLab project path from origin remote."

    mr_data: Optional[Dict[str, Any]] = None
    gql_error = ""
    gql_resp = self._client.graphql_request(
        _MR_CE_GRAPHQL_QUERY,
        {"fullPath": info.project_path, "iid": str(mr_iid)},
        timeout=timeout,
    )
    if gql_resp.ok and isinstance(gql_resp.data, Mapping):
      project_obj = (
          (gql_resp.data.get("data") or {}).get("project")
          if isinstance(gql_resp.data.get("data"), Mapping)
          else None
      )
      mr_obj = (
          project_obj.get("mergeRequest")
          if isinstance(project_obj, Mapping)
          else None
      )
      if isinstance(mr_obj, Mapping):
        mr_data = _normalize_mr_from_graphql(mr_obj)
      else:
        raw_errs = gql_resp.data.get("errors")
        gql_error = str(raw_errs) if raw_errs else "MR not found in GraphQL payload."
    else:
      gql_error = gql_resp.error or f"GraphQL HTTP {gql_resp.status_code}"

    if mr_data is None:
      mr_resp = self._client.rest_request(
          "GET",
          f"/api/v4/projects/{info.encoded_project_path}/merge_requests/{mr_iid}",
          timeout=timeout,
      )
      if not mr_resp.ok or not isinstance(mr_resp.data, Mapping):
        err_msg = mr_resp.error or gql_error or f"REST HTTP {mr_resp.status_code}"
        return None, [], err_msg

      jobs_data: List[Any] = []
      head_pipe = mr_resp.data.get("head_pipeline")
      if isinstance(head_pipe, Mapping) and head_pipe.get("id"):
        jobs_resp = self._client.rest_request(
            "GET",
            f"/api/v4/projects/{info.encoded_project_path}/pipelines/{head_pipe['id']}/jobs",
            timeout=timeout,
        )
        if jobs_resp.ok and isinstance(jobs_resp.data, list):
          jobs_data = jobs_resp.data

      disc_data: List[Any] = []
      disc_resp = self._client.rest_request(
          "GET",
          f"/api/v4/projects/{info.encoded_project_path}/merge_requests/{mr_iid}/discussions",
          timeout=timeout,
      )
      if disc_resp.ok and isinstance(disc_resp.data, list):
        disc_data = disc_resp.data

      approvals_data: Optional[Mapping[str, Any]] = None
      if enable_peer_reviews:
        appr_resp = self._client.rest_request(
            "GET",
            f"/api/v4/projects/{info.encoded_project_path}/merge_requests/{mr_iid}/approvals",
            timeout=timeout,
        )
        if appr_resp.ok and isinstance(appr_resp.data, Mapping):
          approvals_data = appr_resp.data
        # Degrade cleanly when CE/non-admin returns 403 or 404.

      mr_data = _normalize_mr_from_rest(
          mr_resp.data, jobs_data, disc_data, approvals_data
      )

    external_statuses: List[Dict[str, Any]] = []
    sha = str(mr_data.get("diffHeadSha") or "").strip()
    if sha:
      ext_resp = self._client.rest_request(
          "GET",
          f"/api/v4/projects/{info.encoded_project_path}/repository/commits/{sha}/statuses",
          timeout=timeout,
      )
      if ext_resp.ok and isinstance(ext_resp.data, list):
        external_statuses = [
            dict(item) for item in ext_resp.data if isinstance(item, Mapping)
        ]

    return mr_data, external_statuses, ""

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
    """Polls GitLab MR pipelines, external statuses, discussions, and CE reviews.

    Args:
      pr_number: GitLab Merge Request IID.
      ws: Workspace root directory path.
      quiescence_sec: Post-CI silence window in seconds (>= 0).
      poll_interval_sec: Sleep interval between poll iterations (>= 1).
      max_wait_sec: Maximum seconds to wait before returning ``TIMEOUT``.
      expected_branch: Optional expected source branch for branch firewalling.
      enable_peer_reviews: True to enforce CE approval and discussion policies.
      min_approvals: Minimum human approvals floor (>= 0).
      require_code_owner_reviews: Accepted for interface parity; degrades cleanly
        on GitLab CE where CODEOWNERS enforcement is EE-only.
      enable_session_parking: True to recommend parking while waiting.
      human_comment_policy: Policy for non-author human MR notes
        (``"triage"``, ``"advisory"``, or ``"ignore"``).
      wait_fn: Optional injectable wait callback.
      progress_fn: Optional status callback invoked before waits.

    Returns:
      Normalized dictionary matching the ``poll_ci_status`` response schema.
    """
    eff_poll_interval = max(1, int(poll_interval_sec))
    eff_quiescence = max(0, int(quiescence_sec))
    eff_min_approvals = max(0, int(min_approvals))
    cleaned_policy = str(human_comment_policy or "").strip().lower()
    eff_human_policy = (
        cleaned_policy
        if cleaned_policy in VALID_CI_HUMAN_COMMENT_POLICIES
        else DEFAULT_CI_HUMAN_COMMENT_POLICY
    )

    resolved_expected_branch = (expected_branch or "").strip()
    if not resolved_expected_branch:
      detected = _detect_workspace_branch(ws or self.repo_root)
      if detected and detected not in _DEFAULT_BRANCH_NAMES:
        resolved_expected_branch = detected

    start_monotonic = time.monotonic()
    ci_completed_at: Optional[float] = None
    iteration = 0
    last_common_meta: Dict[str, Any] = {}
    last_quiescence_remaining: Optional[int] = None

    while True:
      iteration += 1
      now = time.time()
      elapsed_total = time.monotonic() - start_monotonic

      mr_data, external_statuses, err_msg = self._fetch_mr_snapshot(
          pr_number,
          enable_peer_reviews=enable_peer_reviews,
          timeout=min(15.0, max(2.0, float(max_wait_sec) - elapsed_total + 1.0)),
      )
      if mr_data is None:
        return {
            "mode": "gitlab_error",
            "ciStatus": "ERROR",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": "ERROR",
            "parkingRecommended": False,
            "parkingReason": "",
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **_build_poll_timing_fields(
                eff_poll_interval, eff_quiescence, is_pending=False
            ),
            "message": f"GitLab MR !{pr_number} query failed: {err_msg}",
        }

      source_branch = str(mr_data.get("sourceBranch") or "").strip()
      mr_url = str(mr_data.get("webUrl") or "").strip()
      mr_state_raw = str(mr_data.get("state") or "opened").strip().lower()
      mr_state_upper = (
          "MERGED"
          if mr_state_raw == "merged"
          else ("CLOSED" if mr_state_raw == "closed" else "OPEN")
      )

      # MR branch firewall (SCAR-PROC-0107)
      if (
          resolved_expected_branch
          and source_branch
          and source_branch != resolved_expected_branch
      ):
        return {
            "mode": "gitlab",
            "ciStatus": "ERROR",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "branchMismatch": True,
            "expectedBranch": resolved_expected_branch,
            "actualBranch": source_branch,
            "headBranch": source_branch,
            "prUrl": mr_url,
            "prState": mr_state_upper,
            "sessionStatus": "ERROR",
            "parkingRecommended": False,
            "humanCommentPolicy": eff_human_policy,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **_build_poll_timing_fields(
                eff_poll_interval, eff_quiescence, is_pending=False
            ),
            "message": (
                f"MR !{pr_number} sourceBranch '{source_branch}' does not match"
                f" expected branch '{resolved_expected_branch}' (MR branch"
                " firewall)."
            ),
        }

      detailed_status = str(mr_data.get("detailedMergeStatus") or "").lower()
      bot_comments, human_comments, unresolved_threads_count = (
          _extract_gitlab_comments(
              mr_data, human_comment_policy=eff_human_policy
          )
      )
      if not bool(mr_data.get("blockingDiscussionsResolved", True)) or (
          detailed_status == "discussions_not_resolved"
      ):
        unresolved_threads_count = max(1, unresolved_threads_count)

      approvals_count = len(mr_data.get("approvedBy") or ())
      required_approvals = max(
          eff_min_approvals, int(mr_data.get("approvalsRequired") or 0)
      )
      is_draft = bool(mr_data.get("draft", False)) or detailed_status == "draft_status"
      has_conflict = detailed_status in ("conflict", "need_rebase")
      not_approved = detailed_status == "not_approved" or (
          required_approvals > 0 and approvals_count < required_approvals
      )

      mergeable_label = (
          "CONFLICTING"
          if has_conflict
          else ("MERGEABLE" if detailed_status == "mergeable" else "UNKNOWN")
      )
      merge_state_label = (
          "DIRTY"
          if has_conflict
          else (
              "CLEAN"
              if detailed_status == "mergeable"
              else ("BLOCKED" if detailed_status in (
                  "discussions_not_resolved",
                  "draft_status",
                  "not_approved",
                  "ci_must_pass",
              ) else "UNKNOWN")
          )
      )
      review_decision = (
          "APPROVED"
          if (
              not not_approved
              and (
                  mr_data.get("approved")
                  or (required_approvals > 0 and approvals_count >= required_approvals)
              )
          )
          else ("REVIEW_REQUIRED" if not_approved else "")
      )

      common_meta: Dict[str, Any] = {
          "prUrl": mr_url,
          "prState": mr_state_upper,
          "prAuthor": str(mr_data.get("author") or "").strip(),
          "headBranch": source_branch,
          "isDraft": is_draft,
          "branchMismatch": False,
          "humanCommentPolicy": eff_human_policy,
          "mergeable": mergeable_label,
          "mergeStateStatus": merge_state_label,
          "detailedMergeStatus": detailed_status,
          "approvalsCount": approvals_count,
          "requiredApprovals": required_approvals,
          "reviewDecision": review_decision,
          "changesRequestedBy": [],
          "pendingReviewers": [],
          "unresolvedThreadsCount": unresolved_threads_count,
          "requireCodeOwnerReviews": bool(
              require_code_owner_reviews and self._client.edition == "ee"
          ),
      }
      last_common_meta = common_meta

      (
          all_completed,
          has_failure,
          failed_checks,
          max_check_completed_at,
          total_checks_count,
      ) = _evaluate_gitlab_checks(mr_data, external_statuses)

      if detailed_status in _TRANSIENT_MERGE_STATUSES:
        all_completed = False
      elif detailed_status == "ci_must_pass" and not has_failure:
        all_completed = False

      if mr_state_upper in ("MERGED", "CLOSED"):
        ci_terminal = (
            "FAILURE"
            if has_failure
            else ("SUCCESS" if all_completed else "PENDING")
        )
        return {
            "mode": "gitlab",
            "ciStatus": ci_terminal,
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": f"PR_{mr_state_upper}",
            "parkingRecommended": False,
            "parkingReason": "",
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "humanCommentsCount": 0,
            "humanComments": [],
            **common_meta,
            **_build_poll_timing_fields(
                eff_poll_interval, eff_quiescence, is_pending=False
            ),
            "message": f"Merge request !{pr_number} is already {mr_state_upper}.",
        }

      if has_failure:
        return {
            "mode": "gitlab",
            "ciStatus": "FAILURE",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "failedChecks": failed_checks,
            "sessionStatus": "REMEDIATION_REQUIRED",
            "parkingRecommended": False,
            "unresolvedBotCommentsCount": len(bot_comments),
            "botComments": bot_comments,
            "humanCommentsCount": len(human_comments),
            "humanComments": human_comments,
            **common_meta,
            **_build_poll_timing_fields(
                eff_poll_interval, eff_quiescence, is_pending=False
            ),
            "message": f"GitLab CI checks failed: {failed_checks}",
        }

      has_human_triage = (
          eff_human_policy == "triage" and len(human_comments) > 0
      )
      has_checks = total_checks_count > 0 or elapsed_total >= 15 or max_wait_sec <= 1

      if all_completed and has_checks:
        if ci_completed_at is None:
          if max_check_completed_at is not None:
            ci_completed_at = min(now, max_check_completed_at)
          else:
            mr_updated_ts = _parse_iso_timestamp(mr_data.get("updatedAt"))
            ci_completed_at = (
                min(now, mr_updated_ts) if mr_updated_ts is not None else now
            )

        latest_activity = ci_completed_at
        activity_items = (
            list(bot_comments) + list(human_comments)
            if eff_human_policy != "ignore"
            else list(bot_comments)
        )
        for item in activity_items:
          ts = _parse_iso_timestamp(item.get("createdAt"))
          if ts is not None and ts > latest_activity:
            latest_activity = min(now, ts)

        elapsed_since = max(0.0, now - latest_activity)
        quiescence_ok = elapsed_since >= eff_quiescence
        quiescence_remaining = (
            0
            if quiescence_ok
            else math.ceil(max(0.0, eff_quiescence - elapsed_since))
        )
        last_quiescence_remaining = quiescence_remaining

        if quiescence_ok or max_wait_sec <= 1:
          status_needs_remediation = detailed_status in _REMEDIATION_MERGE_STATUSES
          status_waiting_approval = detailed_status == "not_approved"
          status_unmergeable = (
              bool(detailed_status)
              and detailed_status != "mergeable"
              and not status_needs_remediation
              and not status_waiting_approval
              and detailed_status not in ("discussions_not_resolved", "draft_status")
          )
          remediation_required = (
              has_conflict
              or status_needs_remediation
              or status_unmergeable
              or len(bot_comments) > 0
              or has_human_triage
              or (unresolved_threads_count > 0 and not enable_peer_reviews)
          )
          peer_review_pending = status_waiting_approval or (
              enable_peer_reviews
              and (not_approved or unresolved_threads_count > 0 or is_draft)
          )

          ready_to_land = (
              quiescence_ok
              and not remediation_required
              and not peer_review_pending
              and not is_draft
              and (not detailed_status or detailed_status == "mergeable")
          )

          if remediation_required:
            session_status = "REMEDIATION_REQUIRED"
            parking_recommended = False
            parking_reason = ""
            if has_conflict:
              msg = "Merge request has merge conflicts requiring remediation."
            elif status_needs_remediation or status_unmergeable:
              msg = (
                  f"GitLab MR detailed_merge_status '{detailed_status}' blocks"
                  " merging and requires remediation."
              )
            else:
              msg = "GitLab MR has unresolved discussions or comments requiring triage."
          elif ready_to_land:
            session_status = "READY"
            parking_recommended = False
            parking_reason = ""
            msg = (
                "GitLab CI completed successfully and"
                f" {int(elapsed_since)}s quiescence satisfied."
            )
          else:
            if is_draft:
              parking_reason = "Merge request is still marked Draft"
            elif not_approved:
              parking_reason = (
                  f"Awaiting approvals ({approvals_count}/{required_approvals})"
              )
            elif unresolved_threads_count > 0:
              parking_reason = (
                  f"{unresolved_threads_count} unresolved MR discussion(s)"
              )
            else:
              parking_reason = "Awaiting quiescence window"
            parking_recommended = enable_session_parking
            session_status = (
                "PARKED"
                if enable_session_parking
                else ("WAITING_REVIEW" if (peer_review_pending or is_draft) else "PENDING")
            )
            msg = parking_reason + "."

          return {
              "mode": "gitlab",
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
                  eff_poll_interval,
                  eff_quiescence,
                  is_pending=not ready_to_land and session_status in ("PENDING", "PARKED", "WAITING_REVIEW"),
                  quiescence_remaining=quiescence_remaining if not quiescence_ok else None,
              ),
              "message": msg,
          }

      if elapsed_total >= max_wait_sec or max_wait_sec <= 1:
        return {
            "mode": "gitlab",
            "ciStatus": "PENDING" if not all_completed else "TIMEOUT",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": "PARKED" if enable_session_parking else "PENDING",
            "parkingRecommended": enable_session_parking,
            "parkingReason": (
                "Awaiting GitLab CI pipeline completion"
                if enable_session_parking
                else ""
            ),
            "unresolvedBotCommentsCount": len(bot_comments),
            "botComments": bot_comments,
            "humanCommentsCount": len(human_comments),
            "humanComments": human_comments,
            **common_meta,
            **_build_poll_timing_fields(
                eff_poll_interval,
                eff_quiescence,
                is_pending=True,
                quiescence_remaining=last_quiescence_remaining,
            ),
            "message": "GitLab CI in progress or awaiting quiescence window.",
        }

      if progress_fn is not None:
        progress_fn({
            "iteration": iteration,
            "prNumber": pr_number,
            "ciStatus": "PENDING" if not all_completed else "SUCCESS",
            "quiescenceRemainingSeconds": last_quiescence_remaining,
            "elapsedSeconds": max(0, int(elapsed_total)),
            "pollIntervalSeconds": eff_poll_interval,
            "unresolvedBotCommentsCount": len(bot_comments),
            "humanCommentsCount": len(human_comments),
        })

      if wait_fn is not None:
        remaining_budget = max_wait_sec - (time.monotonic() - start_monotonic)
        if remaining_budget <= 0:
          return {
              "mode": "gitlab",
              "ciStatus": "TIMEOUT",
              "quiescenceSatisfied": False,
              "readyToLand": False,
              "sessionStatus": "PARKED" if enable_session_parking else "PENDING",
              "parkingRecommended": enable_session_parking,
              "parkingReason": (
                  "Awaiting GitLab CI pipeline (timed out)"
                  if enable_session_parking
                  else ""
              ),
              "unresolvedBotCommentsCount": len(bot_comments),
              "botComments": bot_comments,
              "humanCommentsCount": len(human_comments),
              "humanComments": human_comments,
              **last_common_meta,
              **_build_poll_timing_fields(
                  eff_poll_interval,
                  eff_quiescence,
                  is_pending=True,
                  quiescence_remaining=last_quiescence_remaining,
              ),
              "message": "Timed out waiting for GitLab CI or quiescence.",
          }
        sleep_sec = min(float(eff_poll_interval), float(remaining_budget))
        if wait_fn(sleep_sec):
          return {
              "mode": "gitlab",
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
                  eff_poll_interval, eff_quiescence, is_pending=False
              ),
              "message": "Polling interrupted by signal.",
          }
      else:
        time.sleep(eff_poll_interval)

  def merge_change_request(
      self,
      pr_number: int = 0,
      branch: str = "",
      strategy: str = "squash",
      delete_branch: bool = True,
  ) -> Dict[str, Any]:
    """Merges an approved GitLab Merge Request via REST v4 or ``glab mr merge``.

    Args:
      pr_number: GitLab Merge Request IID.
      branch: Optional source branch ref for ``glab mr merge``.
      strategy: Merge strategy (``squash`` default or ``merge``).
      delete_branch: True to remove the source branch after merging.

    Returns:
      Dictionary with ``merged`` boolean, ``mode``, ``pr_number``, and optional
      ``error``.
    """
    info = self._client.resolve_remote_info()
    use_squash = (strategy or "squash").strip().lower() == "squash"

    if pr_number > 0 and info is not None and self._client.has_token():
      resp = self._client.rest_request(
          "PUT",
          f"/api/v4/projects/{info.encoded_project_path}/merge_requests/{pr_number}/merge",
          payload={
              "squash": use_squash,
              "should_remove_source_branch": bool(delete_branch),
          },
          timeout=30.0,
      )
      if resp.ok:
        return {"merged": True, "mode": "gitlab", "pr_number": pr_number}
      return {
          "merged": False,
          "mode": "gitlab",
          "pr_number": pr_number,
          "error": resp.error or f"HTTP {resp.status_code}",
      }

    target_ref = str(pr_number) if pr_number > 0 else (branch or "").strip()
    if not target_ref:
      return {
          "merged": False,
          "mode": "gitlab",
          "error": "An MR IID or branch name is required for glab mr merge.",
      }

    if self._client.has_glab():
      cmd = ["glab", "mr", "merge", target_ref, "--yes"]
      if use_squash:
        cmd.append("--squash")
      if delete_branch:
        cmd.append("--remove-source-branch")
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
          return {"merged": True, "mode": "gitlab", "pr_number": pr_number}
        return {
            "merged": False,
            "mode": "gitlab",
            "pr_number": pr_number,
            "error": (proc.stderr or "").strip(),
        }
      except (subprocess.SubprocessError, OSError) as exc:
        return {
            "merged": False,
            "mode": "gitlab",
            "pr_number": pr_number,
            "error": str(exc),
        }

    return {
        "merged": False,
        "mode": "gitlab",
        "pr_number": pr_number,
        "error": (
            "Cannot merge GitLab MR: configure GITLAB_TOKEN or install glab."
        ),
    }


__all__ = [
    "GITLAB_ACCEPT_CLI_PATTERN",
    "GITLAB_MERGE_CLI_PATTERN",
    "GitLabForgeProvider",
]

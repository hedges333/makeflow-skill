"""GitHub issue tracker provider encapsulating ``gh`` CLI and GraphQL calls (GH-314).

Moves GitHub issue intake, conflict checks, GraphQL ``blockedBy`` dependency
inspection, claiming, backlog listing, creation, and closure out of core DAG
gates into one cohesive ``IssueTrackerProvider`` subclass.
"""

import json
import re
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lib.trackers.base import (
    IssueTrackerProvider,
    TicketDetail,
    TicketIdScheme,
    TicketSummary,
)

GITHUB_ID_SCHEME = TicketIdScheme(
    provider_name="github",
    prefix="GH-",
    branch_prefix="",
    trailer_key="Issue",
    uses_hash_ref=True,
    accepts_bare_digits=True,
)

_BLOCKED_BY_GRAPHQL_QUERY = """
query($owner: String!, $repo: String!, $issue: Int!) {
  repository(owner: $owner, name: $repo) {
    issue(number: $issue) {
      issueDependenciesSummary {
        totalBlockedBy
      }
      blockedBy(first: 20) {
        totalCount
        nodes {
          number
          title
          state
        }
      }
    }
  }
}
"""


def _extract_issue_num(ticket_id: str) -> str:
  """Extracts the numeric issue number string from a GitHub ticket ID."""
  match = re.search(r"\d+", ticket_id or "")
  return match.group(0) if match else str(ticket_id or "").strip()


def _extract_label_names(raw_labels: Any) -> Tuple[str, ...]:
  """Extracts normalized label names from GitHub JSON label objects or strings."""
  if not isinstance(raw_labels, list):
    return ()
  names: List[str] = []
  for item in raw_labels:
    if isinstance(item, dict) and item.get("name"):
      names.append(str(item["name"]).strip())
    elif isinstance(item, str) and item.strip():
      names.append(item.strip())
  return tuple(names)


def _extract_assignee_logins(raw_assignees: Any) -> Tuple[str, ...]:
  """Extracts normalized logins from GitHub JSON assignee objects or strings."""
  if not isinstance(raw_assignees, list):
    return ()
  logins: List[str] = []
  for item in raw_assignees:
    if isinstance(item, dict) and item.get("login"):
      logins.append(str(item["login"]).strip())
    elif isinstance(item, str) and item.strip():
      logins.append(item.strip())
  return tuple(logins)


def _normalize_comments(raw_comments: Any) -> Tuple[Dict[str, Any], ...]:
  """Normalizes GitHub issue comment nodes into passive dicts (SCAR-SEC-0001)."""
  if not isinstance(raw_comments, list):
    return ()
  normalized: List[Dict[str, Any]] = []
  for item in raw_comments:
    if not isinstance(item, dict):
      continue
    author_obj = item.get("author")
    author = (
        str(author_obj.get("login") or "").strip()
        if isinstance(author_obj, dict)
        else str(author_obj or "").strip()
    )
    normalized.append({
        "author": author,
        "body": str(item.get("body") or ""),
        "createdAt": str(item.get("createdAt") or ""),
    })
  return tuple(normalized)


class GitHubTrackerProvider(IssueTrackerProvider):
  """GitHub Issues tracker backed by the ``gh`` CLI and GraphQL API."""

  provider_name: str = "github"
  id_scheme: TicketIdScheme = GITHUB_ID_SCHEME

  def fetch_ticket(self, ticket_id: str) -> Optional[TicketDetail]:
    """Fetches a GitHub issue with full discussion comments via ``gh issue view``.

    Args:
      ticket_id: GitHub ticket ID (for example ``GH-314`` or ``314``).

    Returns:
      Frozen ``TicketDetail`` when the issue loads cleanly, otherwise None.
    """
    issue_num = _extract_issue_num(ticket_id)
    try:
      proc = subprocess.run(
          [
              "gh",
              "issue",
              "view",
              issue_num,
              "--json",
              "number,title,body,comments,labels,assignees,state,url",
          ],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode != 0:
        return None
      data = json.loads(proc.stdout or "{}")
      if not isinstance(data, dict):
        return None
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError, ValueError):
      return None

    self.last_raw_issue = data
    canon_id = (
        self.id_scheme.canonicalize(data.get("number"))
        or self.id_scheme.canonicalize(ticket_id)
        or str(ticket_id).strip()
    )
    return TicketDetail(
        ticket_id=canon_id,
        title=str(data.get("title") or "").strip(),
        body=str(data.get("body") or ""),
        comments=_normalize_comments(data.get("comments")),
        labels=_extract_label_names(data.get("labels")),
        assignees=_extract_assignee_logins(data.get("assignees")),
        status=str(data.get("state") or "OPEN").upper(),
        url=str(data.get("url") or "").strip(),
        source="github",
    )

  def list_backlog(self, status: str = "OPEN") -> List[TicketSummary]:
    """Lists GitHub issues filtered by state via ``gh issue list``.

    Args:
      status: State filter (``OPEN``, ``CLOSED``, or ``ALL``).

    Returns:
      List of frozen ``TicketSummary`` items.
    """
    gh_state = (status or "OPEN").strip().lower()
    if gh_state not in ("open", "closed", "all"):
      gh_state = "open"
    try:
      proc = subprocess.run(
          [
              "gh",
              "issue",
              "list",
              "--state",
              gh_state,
              "--json",
              "number,title,state,labels,assignees,url",
          ],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode != 0:
        return []
      items = json.loads(proc.stdout or "[]")
      if not isinstance(items, list):
        return []
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError, ValueError):
      return []

    summaries: List[TicketSummary] = []
    for item in items:
      if not isinstance(item, dict):
        continue
      canon_id = self.id_scheme.canonicalize(item.get("number")) or ""
      if not canon_id:
        continue
      summaries.append(
          TicketSummary(
              ticket_id=canon_id,
              title=str(item.get("title") or "").strip(),
              status=str(item.get("state") or "OPEN").upper(),
              labels=_extract_label_names(item.get("labels")),
              assignees=_extract_assignee_logins(item.get("assignees")),
              url=str(item.get("url") or "").strip(),
              source="github",
          )
      )
    return summaries

  def check_remote_conflict(self, ticket_id: str) -> Dict[str, Any]:
    """Checks GitHub assignees and ``in-progress`` labels for active collisions.

    Args:
      ticket_id: GitHub ticket identifier.

    Returns:
      Dictionary containing ``conflict``, ``hosting_mode``, ``assignees``,
      ``labels``, and optional ``reason`` or ``error``.
    """
    self.last_raw_issue = None
    issue_num = _extract_issue_num(ticket_id)
    try:
      proc = subprocess.run(
          [
              "gh",
              "issue",
              "view",
              issue_num,
              "--json",
              "number,title,url,assignees,labels",
          ],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode == 0:
        data = json.loads(proc.stdout)
        if not isinstance(data, dict):
          return {
              "conflict": False,
              "hosting_mode": "GITHUB",
              "error": "Unexpected non-object JSON payload from gh issue view",
          }
        self.last_raw_issue = data
        assignees = list(_extract_assignee_logins(data.get("assignees")))
        labels = list(_extract_label_names(data.get("labels")))
        has_in_progress = any(
            "in-progress" in lbl.lower() or "in progress" in lbl.lower()
            for lbl in labels
        )
        if assignees or has_in_progress:
          return {
              "conflict": True,
              "hosting_mode": "GITHUB",
              "reason": "REMOTE_ASSIGNED_OR_IN_PROGRESS",
              "assignees": assignees,
              "labels": labels,
          }
        return {
            "conflict": False,
            "hosting_mode": "GITHUB",
            "assignees": assignees,
            "labels": labels,
        }
      return {
          "conflict": False,
          "hosting_mode": "GITHUB",
          "error": (proc.stderr or "").strip(),
      }
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
      return {
          "conflict": False,
          "hosting_mode": "GITHUB",
          "error": str(exc),
      }

  def check_dependencies(self, ticket_id: str) -> Dict[str, Any]:
    """Queries GitHub GraphQL ``blockedBy`` nodes for open upstream blockers.

    Args:
      ticket_id: GitHub ticket identifier.

    Returns:
      Dictionary with ``blocked``, ``blocking_count``, ``open_blockers``, and
      ``hosting_mode``.
    """
    match = re.search(r"\d+", ticket_id or "")
    if not match:
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "GITHUB",
      }

    issue_num = int(match.group(0))
    try:
      proc = subprocess.run(
          [
              "gh",
              "api",
              "graphql",
              "-F",
              "owner=:owner",
              "-F",
              "repo=:repo",
              "-F",
              f"issue={issue_num}",
              "-f",
              f"query={_BLOCKED_BY_GRAPHQL_QUERY}",
          ],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode == 0:
        data = json.loads(proc.stdout)
        issue_data = (
            data.get("data", {}).get("repository", {}).get("issue") or {}
        )
        blocked_by = issue_data.get("blockedBy", {})
        nodes = (
            blocked_by.get("nodes", []) if isinstance(blocked_by, dict) else []
        )
        open_blockers = [
            node
            for node in nodes
            if isinstance(node, dict) and node.get("state") == "OPEN"
        ]
        return {
            "blocked": len(open_blockers) > 0,
            "blocking_count": len(open_blockers),
            "open_blockers": open_blockers,
            "hosting_mode": "GITHUB",
        }
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "GITHUB",
          "error": (proc.stderr or "").strip(),
      }
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "GITHUB",
          "error": str(exc),
      }

  def claim_ticket(self, ticket_id: str) -> Dict[str, Any]:
    """Assigns ``@me`` and adds the ``in-progress`` label via ``gh issue edit``.

    Args:
      ticket_id: GitHub ticket identifier.

    Returns:
      Dictionary with ``claimed`` boolean, ``ticket_id``, ``issue_num``, and
      optional ``error``.
    """
    issue_num = _extract_issue_num(ticket_id)
    try:
      proc = subprocess.run(
          [
              "gh",
              "issue",
              "edit",
              issue_num,
              "--add-assignee",
              "@me",
              "--add-label",
              "in-progress",
          ],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode == 0:
        return {"claimed": True, "ticket_id": ticket_id, "issue_num": issue_num}
      return {
          "claimed": False,
          "ticket_id": ticket_id,
          "issue_num": issue_num,
          "error": (proc.stderr or "").strip(),
      }
    except (subprocess.SubprocessError, OSError) as exc:
      return {
          "claimed": False,
          "ticket_id": ticket_id,
          "issue_num": issue_num,
          "error": str(exc),
      }

  def search_open(self, query: str = "") -> List[TicketSummary]:
    """Searches open GitHub issues via ``gh issue list --search``.

    Args:
      query: Optional search query text.

    Returns:
      List of matching open ``TicketSummary`` items.
    """
    cmd = [
        "gh",
        "issue",
        "list",
        "--state",
        "open",
        "--json",
        "number,title,state,labels,assignees,url",
    ]
    if query and query.strip():
      cmd.extend(["--search", query.strip()])
    try:
      proc = subprocess.run(
          cmd,
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode != 0:
        return []
      items = json.loads(proc.stdout or "[]")
      if not isinstance(items, list):
        return []
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError, ValueError):
      return []

    results: List[TicketSummary] = []
    for item in items:
      if not isinstance(item, dict):
        continue
      canon_id = self.id_scheme.canonicalize(item.get("number")) or ""
      if not canon_id:
        continue
      results.append(
          TicketSummary(
              ticket_id=canon_id,
              title=str(item.get("title") or "").strip(),
              status=str(item.get("state") or "OPEN").upper(),
              labels=_extract_label_names(item.get("labels")),
              assignees=_extract_assignee_logins(item.get("assignees")),
              url=str(item.get("url") or "").strip(),
              source="github",
          )
      )
    return results

  def create_ticket(
      self,
      title: str,
      body: str = "",
      labels: Optional[Sequence[str]] = None,
      priority: str = "",
      blocked_by: Optional[Sequence[str]] = None,
  ) -> TicketDetail:
    """Creates a GitHub issue via ``gh issue create``.

    Args:
      title: Non-empty issue title.
      body: Optional issue description body.
      labels: Optional sequence of labels.
      priority: Optional priority label string.
      blocked_by: Optional upstream blocker IDs (not natively set by CLI).

    Returns:
      Frozen ``TicketDetail`` describing the created issue.

    Raises:
      ValueError: When ``title`` is empty.
      RuntimeError: When ``gh issue create`` fails.
    """
    clean_title = (title or "").strip()
    if not clean_title:
      raise ValueError("Ticket title must not be empty.")
    cmd = ["gh", "issue", "create", "--title", clean_title, "--body", body or ""]
    eff_labels = [str(lbl).strip() for lbl in (labels or []) if str(lbl).strip()]
    if priority and priority.strip() and priority.strip() not in eff_labels:
      eff_labels.append(priority.strip())
    for lbl in eff_labels:
      cmd.extend(["--label", lbl])
    proc = subprocess.run(
        cmd,
        cwd=self.repo_root,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    if proc.returncode != 0:
      raise RuntimeError(
          f"gh issue create failed: {(proc.stderr or '').strip()}"
      )
    lines = (proc.stdout or "").strip().splitlines()
    url = lines[-1].strip() if lines else ""
    num_match = re.search(r"/issues/(\d+)", url)
    canon_id = f"GH-{num_match.group(1)}" if num_match else ""
    return TicketDetail(
        ticket_id=canon_id,
        title=clean_title,
        body=body or "",
        labels=tuple(eff_labels),
        status="OPEN",
        url=url,
        source="github",
    )

  def close_ticket(self, ticket_id: str, comment: str = "") -> Dict[str, Any]:
    """Closes a GitHub issue via ``gh issue close``.

    Args:
      ticket_id: GitHub ticket identifier.
      comment: Optional resolution comment text.

    Returns:
      Dictionary with ``closed`` boolean, ``ticket_id``, and optional ``error``.
    """
    issue_num = _extract_issue_num(ticket_id)
    cmd = ["gh", "issue", "close", issue_num]
    if comment and comment.strip():
      cmd.extend(["--comment", comment.strip()])
    try:
      proc = subprocess.run(
          cmd,
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode == 0:
        return {"closed": True, "ticket_id": ticket_id, "issue_num": issue_num}
      return {
          "closed": False,
          "ticket_id": ticket_id,
          "issue_num": issue_num,
          "error": (proc.stderr or "").strip(),
      }
    except (subprocess.SubprocessError, OSError) as exc:
      return {
          "closed": False,
          "ticket_id": ticket_id,
          "issue_num": issue_num,
          "error": str(exc),
      }

"""GitLab Community Edition (CE) issue tracker provider (GH-312).

Implements ``GITLAB_ID_SCHEME`` (``GL-<iid>``) and ``GitLabTrackerProvider``
behind ``IssueTrackerProvider`` using the shared ``GitLabClient`` collaborator.
Handles passive issue and discussion note ingestion (SCAR-SEC-0001,
SCAR-PROC-0107), priority-sorted backlog queries, assignee and ``in-progress``
mutex checks, and CE-safe blocker detection across ``relates_to`` links,
optional EE ``is_blocked_by`` links, ``blocked`` labels, and ``Blocked by``
description lines.
"""

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.forges.gitlab_client import GitLabClient
from lib.trackers.base import (
    IssueTrackerProvider,
    TicketDetail,
    TicketIdScheme,
    TicketSummary,
)

GITLAB_ID_SCHEME = TicketIdScheme(
    provider_name="gitlab",
    prefix="GL-",
    branch_prefix="gl-",
    trailer_key="Issue",
    uses_hash_ref=True,
    accepts_bare_digits=False,
)

_PRIORITY_ORDER: Dict[str, int] = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
_BLOCKED_BY_LINE_RE = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?Blocked\s+by\s*:\s*(.+)$"
)
_BLOCKER_REF_RE = re.compile(r"(?:GL-|#)([1-9][0-9]*)", re.IGNORECASE)


_ISSUE_IID_RE = re.compile(r"\A(?:GL-|#)?([1-9][0-9]*)\Z", re.IGNORECASE)


def _extract_issue_iid(ticket_id: str) -> str:
  """Extracts a validated positive integer issue IID from a GitLab ticket ID."""
  cleaned = str(ticket_id or "").strip()
  match = _ISSUE_IID_RE.fullmatch(cleaned)
  return match.group(1) if match else ""


def _extract_label_names(raw_labels: Any) -> Tuple[str, ...]:
  """Normalizes GitLab label strings or label objects into a tuple of strings."""
  if not isinstance(raw_labels, list):
    return ()
  names: List[str] = []
  for item in raw_labels:
    if isinstance(item, str) and item.strip():
      names.append(item.strip())
    elif isinstance(item, Mapping) and item.get("name"):
      names.append(str(item["name"]).strip())
  return tuple(names)


def _extract_assignee_usernames(raw_assignees: Any) -> Tuple[str, ...]:
  """Normalizes GitLab assignee objects or strings into a tuple of usernames."""
  if not isinstance(raw_assignees, list):
    return ()
  usernames: List[str] = []
  for item in raw_assignees:
    if isinstance(item, Mapping):
      name = str(item.get("username") or item.get("name") or "").strip()
      if name:
        usernames.append(name)
    elif isinstance(item, str) and item.strip():
      usernames.append(item.strip())
  return tuple(usernames)


def _extract_priority(labels: Sequence[str]) -> str:
  """Extracts the highest-precedence ``P0``-``P3`` label if present."""
  best = ""
  best_rank = 99
  for lbl in labels:
    upper = lbl.strip().upper()
    rank = _PRIORITY_ORDER.get(upper)
    if rank is not None and rank < best_rank:
      best = upper
      best_rank = rank
  return best


def _normalize_issue_notes(raw_notes: Any) -> Tuple[Dict[str, Any], ...]:
  """Normalizes non-system GitLab issue notes into passive dicts (SCAR-SEC-0001)."""
  if not isinstance(raw_notes, list):
    return ()
  notes: List[Dict[str, Any]] = []
  for item in raw_notes:
    if not isinstance(item, Mapping):
      continue
    if bool(item.get("system", False)):
      continue
    author_obj = item.get("author")
    author = (
        str(author_obj.get("username") or "").strip()
        if isinstance(author_obj, Mapping)
        else str(author_obj or "").strip()
    )
    notes.append({
        "author": author,
        "body": str(item.get("body") or ""),
        "createdAt": str(item.get("created_at") or ""),
    })
  return tuple(notes)


def _map_gitlab_issue_status(raw_state: Any) -> str:
  """Maps GitLab issue state strings (``opened``/``closed``) to ``OPEN``/``CLOSED``."""
  cleaned = str(raw_state or "opened").strip().lower()
  if cleaned == "closed":
    return "CLOSED"
  return "OPEN"


class GitLabTrackerProvider(IssueTrackerProvider):
  """GitLab CE/EE issue tracker backed by ``GitLabClient`` (REST v4 / ``glab``)."""

  provider_name: str = "gitlab"
  id_scheme: TicketIdScheme = GITLAB_ID_SCHEME

  def __init__(
      self,
      repo_root: str = ".",
      config: Optional[Mapping[str, Any]] = None,
      lock_dir: Optional[str] = None,
      *,
      client: Optional[GitLabClient] = None,
  ) -> None:
    """Initializes the GitLab tracker provider with a shared ``GitLabClient``.

    Args:
      repo_root: Git repository root directory path.
      config: Optional normalized ``tracker`` configuration dictionary.
      lock_dir: Optional workspace mutex lock directory override.
      client: Optional injectable ``GitLabClient`` collaborator for tests.
    """
    super().__init__(repo_root=repo_root, config=config, lock_dir=lock_dir)
    self._client: GitLabClient = (
        client
        if client is not None
        else GitLabClient(repo_root=self.repo_root, config=self.config)
    )

  def _project_prefix(self) -> Optional[str]:
    """Returns ``/api/v4/projects/<encoded_path>`` or None if unresolved."""
    info = self._client.resolve_remote_info()
    if info is None:
      return None
    return f"/api/v4/projects/{info.encoded_project_path}"

  def fetch_ticket(self, ticket_id: str) -> Optional[TicketDetail]:
    """Fetches a GitLab issue and its non-system discussion notes (SCAR-PROC-0107).

    Args:
      ticket_id: GitLab ticket identifier (for example ``GL-42`` or ``42``).

    Returns:
      Frozen ``TicketDetail`` when found, otherwise None.
    """
    prefix = self._project_prefix()
    iid = _extract_issue_iid(ticket_id)
    if not prefix or not iid:
      return None

    issue_resp = self._client.rest_request(
        "GET", f"{prefix}/issues/{iid}", timeout=10.0
    )
    if not issue_resp.ok or not isinstance(issue_resp.data, Mapping):
      return None

    data = dict(issue_resp.data)
    self.last_raw_issue = data
    notes_resp = self._client.rest_request(
        "GET",
        f"{prefix}/issues/{iid}/notes",
        params={"sort": "asc", "per_page": 100},
        timeout=10.0,
    )
    comments = (
        _normalize_issue_notes(notes_resp.data)
        if notes_resp.ok and isinstance(notes_resp.data, list)
        else ()
    )
    raw_iid = data.get("iid") or iid
    canon_id = (
        self.id_scheme.canonicalize(f"GL-{raw_iid}")
        or self.id_scheme.canonicalize(ticket_id)
        or f"GL-{iid}"
    )
    return TicketDetail(
        ticket_id=canon_id,
        title=str(data.get("title") or "").strip(),
        body=str(data.get("description") or ""),
        comments=comments,
        labels=_extract_label_names(data.get("labels")),
        assignees=_extract_assignee_usernames(data.get("assignees")),
        status=_map_gitlab_issue_status(data.get("state")),
        url=str(data.get("web_url") or data.get("url") or "").strip(),
        source="gitlab",
    )

  def list_backlog(self, status: str = "OPEN") -> List[TicketSummary]:
    """Lists GitLab issues filtered by state and sorted by priority (P0-P3).

    Args:
      status: Status filter (``OPEN``, ``CLOSED``, or ``ALL``).

    Returns:
      List of frozen ``TicketSummary`` records ordered by priority then IID.
    """
    prefix = self._project_prefix()
    if not prefix:
      return []
    state_map = {"OPEN": "opened", "CLOSED": "closed", "ALL": "all"}
    gl_state = state_map.get((status or "OPEN").strip().upper(), "opened")
    resp = self._client.rest_request(
        "GET",
        f"{prefix}/issues",
        params={"state": gl_state, "per_page": 100},
        timeout=10.0,
    )
    if not resp.ok or not isinstance(resp.data, list):
      return []

    items: List[Tuple[int, int, TicketSummary]] = []
    for raw in resp.data:
      if not isinstance(raw, Mapping):
        continue
      iid_val = raw.get("iid")
      iid_str = str(iid_val or "").strip()
      if not iid_str or not iid_str.isdigit():
        continue
      labels = _extract_label_names(raw.get("labels"))
      priority = _extract_priority(labels)
      prio_rank = _PRIORITY_ORDER.get(priority, 99)
      summary = TicketSummary(
          ticket_id=f"GL-{int(iid_str)}",
          title=str(raw.get("title") or "").strip(),
          status=_map_gitlab_issue_status(raw.get("state")),
          priority=priority,
          labels=labels,
          assignees=_extract_assignee_usernames(raw.get("assignees")),
          url=str(raw.get("web_url") or "").strip(),
          source="gitlab",
      )
      items.append((prio_rank, int(iid_str), summary))

    items.sort(key=lambda pair: (pair[0], pair[1]))
    return [summary for _, _, summary in items]

  def check_remote_conflict(self, ticket_id: str) -> Dict[str, Any]:
    """Checks GitLab issue assignees and ``in-progress`` labels for collisions.

    Args:
      ticket_id: GitLab ticket identifier.

    Returns:
      Dictionary with ``conflict``, ``hosting_mode``, ``assignees``, ``labels``,
      and optional ``reason`` or ``error``.
    """
    self.last_raw_issue = None
    prefix = self._project_prefix()
    iid = _extract_issue_iid(ticket_id)
    if not prefix or not iid:
      return {
          "conflict": False,
          "hosting_mode": "GITLAB",
          "error": "Unable to resolve GitLab project or issue IID.",
      }

    resp = self._client.rest_request(
        "GET", f"{prefix}/issues/{iid}", timeout=10.0
    )
    if not resp.ok or not isinstance(resp.data, Mapping):
      return {
          "conflict": False,
          "hosting_mode": "GITLAB",
          "error": resp.error or f"HTTP {resp.status_code}",
      }

    data = dict(resp.data)
    self.last_raw_issue = data
    assignees = list(_extract_assignee_usernames(data.get("assignees")))
    labels = list(_extract_label_names(data.get("labels")))
    has_in_progress = any(
        "in-progress" in lbl.lower() or "in progress" in lbl.lower()
        for lbl in labels
    )
    if assignees or has_in_progress:
      return {
          "conflict": True,
          "hosting_mode": "GITLAB",
          "reason": "REMOTE_ASSIGNED_OR_IN_PROGRESS",
          "assignees": assignees,
          "labels": labels,
      }
    return {
        "conflict": False,
        "hosting_mode": "GITLAB",
        "assignees": assignees,
        "labels": labels,
    }

  def check_dependencies(self, ticket_id: str) -> Dict[str, Any]:
    """Checks upstream blockers safely across GitLab CE and EE instances.

    Inspects ``/issues/:iid/links`` for ``is_blocked_by`` links (EE) while
    ignoring CE ``relates_to`` links and degrading cleanly on HTTP 403/404.
    Also supports CE conventions via ``Blocked by: #<iid>`` description lines
    and the ``blocked`` label without failing on CE instances.

    Args:
      ticket_id: GitLab ticket identifier.

    Returns:
      Dictionary with ``blocked``, ``blocking_count``, ``open_blockers``, and
      ``hosting_mode``.
    """
    prefix = self._project_prefix()
    iid = _extract_issue_iid(ticket_id)
    if not prefix or not iid:
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "GITLAB",
      }

    open_blockers: List[Dict[str, Any]] = []
    seen_numbers = set()

    # 1. Inspect /issues/:iid/links (CE returns relates_to; EE may include is_blocked_by)
    links_resp = self._client.rest_request(
        "GET", f"{prefix}/issues/{iid}/links", timeout=10.0
    )
    if links_resp.ok and isinstance(links_resp.data, list):
      for link in links_resp.data:
        if not isinstance(link, Mapping):
          continue
        link_type = str(link.get("link_type") or "").strip().lower()
        if link_type != "is_blocked_by":
          continue
        if _map_gitlab_issue_status(link.get("state")) != "OPEN":
          continue
        blocker_iid = link.get("iid")
        if (
            isinstance(blocker_iid, int)
            and not isinstance(blocker_iid, bool)
            and blocker_iid not in seen_numbers
        ):
          seen_numbers.add(blocker_iid)
          open_blockers.append({
              "number": blocker_iid,
              "title": str(link.get("title") or "").strip(),
              "state": "OPEN",
          })

    # 2. CE-safe description convention ('Blocked by: #N' / 'GL-N') and 'blocked' label
    issue_resp = self._client.rest_request(
        "GET", f"{prefix}/issues/{iid}", timeout=10.0
    )
    if issue_resp.ok and isinstance(issue_resp.data, Mapping):
      desc = str(issue_resp.data.get("description") or "")
      labels = _extract_label_names(issue_resp.data.get("labels"))
      for line_match in _BLOCKED_BY_LINE_RE.finditer(desc):
        for ref_match in _BLOCKER_REF_RE.finditer(line_match.group(1)):
          ref_num = int(ref_match.group(1))
          if str(ref_num) == iid or ref_num in seen_numbers:
            continue
          ref_resp = self._client.rest_request(
              "GET", f"{prefix}/issues/{ref_num}", timeout=10.0
          )
          if ref_resp.ok and isinstance(ref_resp.data, Mapping):
            if _map_gitlab_issue_status(ref_resp.data.get("state")) == "OPEN":
              seen_numbers.add(ref_num)
              open_blockers.append({
                  "number": ref_num,
                  "title": str(ref_resp.data.get("title") or "").strip(),
                  "state": "OPEN",
              })
      has_blocked_label = any(lbl.lower() == "blocked" for lbl in labels)
      if has_blocked_label and not open_blockers:
        open_blockers.append({
            "number": 0,
            "title": "Issue carries 'blocked' label (GitLab CE)",
            "state": "OPEN",
        })

    return {
        "blocked": len(open_blockers) > 0,
        "blocking_count": len(open_blockers),
        "open_blockers": open_blockers,
        "hosting_mode": "GITLAB",
    }

  def claim_ticket(self, ticket_id: str) -> Dict[str, Any]:
    """Assigns the authenticated GitLab user and adds the ``in-progress`` label.

    Args:
      ticket_id: GitLab ticket identifier.

    Returns:
      Dictionary with ``claimed`` boolean, ``ticket_id``, ``issue_num``, and
      optional ``error``.
    """
    prefix = self._project_prefix()
    iid = _extract_issue_iid(ticket_id)
    if not prefix or not iid:
      return {
          "claimed": False,
          "ticket_id": ticket_id,
          "issue_num": iid,
          "error": "Unable to resolve GitLab project or issue IID.",
      }

    payload: Dict[str, Any] = {"add_labels": "in-progress"}
    user_resp = self._client.rest_request("GET", "/api/v4/user", timeout=10.0)
    if user_resp.ok and isinstance(user_resp.data, Mapping):
      uid = user_resp.data.get("id")
      if isinstance(uid, int) and not isinstance(uid, bool):
        existing_ids: List[int] = []
        if isinstance(self.last_raw_issue, Mapping):
          for item in self.last_raw_issue.get("assignees") or ():
            if isinstance(item, Mapping):
              assignee_id = item.get("id")
              if isinstance(assignee_id, int) and not isinstance(assignee_id, bool):
                existing_ids.append(assignee_id)
        if uid not in existing_ids:
          existing_ids.append(uid)
        payload["assignee_ids"] = existing_ids

    resp = self._client.rest_request(
        "PUT", f"{prefix}/issues/{iid}", payload=payload, timeout=10.0
    )
    if resp.ok:
      return {"claimed": True, "ticket_id": ticket_id, "issue_num": iid}
    return {
        "claimed": False,
        "ticket_id": ticket_id,
        "issue_num": iid,
        "error": resp.error or f"HTTP {resp.status_code}",
    }

  def search_open(self, query: str = "") -> List[TicketSummary]:
    """Searches open GitLab issues for Target 40/45 NBO deduplication.

    Args:
      query: Optional search query string.

    Returns:
      List of matching open ``TicketSummary`` records.
    """
    prefix = self._project_prefix()
    if not prefix:
      return []
    params: Dict[str, Any] = {"state": "opened", "per_page": 100}
    if (query or "").strip():
      params["search"] = query.strip()
    resp = self._client.rest_request(
        "GET", f"{prefix}/issues", params=params, timeout=10.0
    )
    if not resp.ok or not isinstance(resp.data, list):
      return []
    results: List[TicketSummary] = []
    for raw in resp.data:
      if not isinstance(raw, Mapping):
        continue
      iid_str = str(raw.get("iid") or "").strip()
      if not iid_str or not iid_str.isdigit():
        continue
      labels = _extract_label_names(raw.get("labels"))
      results.append(
          TicketSummary(
              ticket_id=f"GL-{int(iid_str)}",
              title=str(raw.get("title") or "").strip(),
              status=_map_gitlab_issue_status(raw.get("state")),
              priority=_extract_priority(labels),
              labels=labels,
              assignees=_extract_assignee_usernames(raw.get("assignees")),
              url=str(raw.get("web_url") or "").strip(),
              source="gitlab",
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
    """Creates a new GitLab issue via REST v4 ``POST /projects/:id/issues``.

    Args:
      title: Non-empty issue title.
      body: Optional Markdown issue description.
      labels: Optional sequence of labels.
      priority: Optional priority label (for example ``P1``).
      blocked_by: Optional upstream blocker IDs recorded in the description
        when creating on GitLab CE.

    Returns:
      Frozen ``TicketDetail`` representing the created GitLab issue.

    Raises:
      ValueError: If ``title`` is empty or project resolution fails.
      RuntimeError: If GitLab issue creation fails.
    """
    clean_title = (title or "").strip()
    if not clean_title:
      raise ValueError("Issue title must be a non-empty string.")
    prefix = self._project_prefix()
    if not prefix:
      raise ValueError("Unable to resolve GitLab project path for issue creation.")

    description = body or ""
    if blocked_by:
      refs = ", ".join(str(b).strip() for b in blocked_by if str(b).strip())
      if refs:
        sep = "\n\n" if description else ""
        description = f"{description}{sep}Blocked by: {refs}"

    label_list: List[str] = []
    if priority and str(priority).strip():
      label_list.append(str(priority).strip())
    for lbl in labels or ():
      clean_lbl = str(lbl).strip()
      if clean_lbl and clean_lbl not in label_list:
        label_list.append(clean_lbl)

    payload: Dict[str, Any] = {
        "title": clean_title,
        "description": description,
    }
    if label_list:
      payload["labels"] = ",".join(label_list)

    resp = self._client.rest_request(
        "POST", f"{prefix}/issues", payload=payload, timeout=15.0
    )
    if not resp.ok or not isinstance(resp.data, Mapping):
      raise RuntimeError(
          f"GitLab issue creation failed: {resp.error or resp.status_code}"
      )

    created = resp.data
    raw_iid = created.get("iid")
    canon_id = f"GL-{raw_iid}" if raw_iid else ""
    return TicketDetail(
        ticket_id=canon_id,
        title=str(created.get("title") or clean_title).strip(),
        body=str(created.get("description") or description),
        labels=_extract_label_names(created.get("labels")),
        assignees=_extract_assignee_usernames(created.get("assignees")),
        status=_map_gitlab_issue_status(created.get("state")),
        url=str(created.get("web_url") or "").strip(),
        source="gitlab",
    )

  def close_ticket(self, ticket_id: str, comment: str = "") -> Dict[str, Any]:
    """Closes a GitLab issue and optionally posts a resolution note.

    Args:
      ticket_id: GitLab ticket identifier.
      comment: Optional closing note text.

    Returns:
      Dictionary containing ``closed`` boolean, ``ticket_id``, and optional
      ``error``.
    """
    prefix = self._project_prefix()
    iid = _extract_issue_iid(ticket_id)
    canon_id = (
        self.id_scheme.canonicalize(ticket_id)
        or (f"GL-{iid}" if iid else str(ticket_id or "").strip())
    )
    if not prefix or not iid:
      return {
          "closed": False,
          "ticket_id": canon_id,
          "error": "Unable to resolve GitLab project or issue IID.",
      }

    if (comment or "").strip():
      note_resp = self._client.rest_request(
          "POST",
          f"{prefix}/issues/{iid}/notes",
          payload={"body": comment.strip()},
          timeout=10.0,
      )
      if not note_resp.ok:
        return {
            "closed": False,
            "ticket_id": canon_id,
            "error": note_resp.error or f"HTTP {note_resp.status_code}",
        }

    close_resp = self._client.rest_request(
        "PUT",
        f"{prefix}/issues/{iid}",
        payload={"state_event": "close"},
        timeout=10.0,
    )
    if close_resp.ok:
      return {"closed": True, "ticket_id": canon_id}
    return {
        "closed": False,
        "ticket_id": canon_id,
        "error": close_resp.error or f"HTTP {close_resp.status_code}",
    }


__all__ = [
    "GITLAB_ID_SCHEME",
    "GitLabTrackerProvider",
]

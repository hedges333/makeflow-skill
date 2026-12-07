"""Local file-backed issue tracker provider adapting ``LocalTicketStore`` (GH-314).

Wraps ``.workflow/tickets/LOCAL-<N>.json`` behind ``IssueTrackerProvider`` using
lazy ``LocalTicketStore`` imports inside method bodies so ``lib/trackers/``
remains strictly acyclic with ``lib/workspace_mutex.py`` and ``lib/ticket_state.py``.
"""

from typing import Any, Dict, List, Optional, Sequence

from lib.trackers.base import (
    IssueTrackerProvider,
    TicketDetail,
    TicketIdScheme,
    TicketSummary,
)

LOCAL_ID_SCHEME = TicketIdScheme(
    provider_name="local",
    prefix="LOCAL-",
    branch_prefix="local-",
    trailer_key="Ticket",
    uses_hash_ref=False,
    accepts_bare_digits=False,
)


def _record_to_summary(record: Dict[str, Any]) -> TicketSummary:
  """Converts a raw ``LocalTicketStore`` dict into a frozen ``TicketSummary``."""
  raw_labels = record.get("labels") or []
  labels = tuple(
      str(lbl).strip() for lbl in raw_labels if isinstance(lbl, str) and lbl.strip()
  )
  return TicketSummary(
      ticket_id=str(record.get("id") or "").strip(),
      title=str(record.get("title") or "").strip(),
      status=str(record.get("status") or "OPEN").upper(),
      priority=str(record.get("priority") or "").strip(),
      labels=labels,
      assignees=(),
      url="",
      source="local",
  )


def _record_to_detail(record: Dict[str, Any]) -> TicketDetail:
  """Converts a raw ``LocalTicketStore`` dict into a frozen ``TicketDetail``."""
  raw_labels = record.get("labels") or []
  labels = tuple(
      str(lbl).strip() for lbl in raw_labels if isinstance(lbl, str) and lbl.strip()
  )
  comments: List[Dict[str, Any]] = []
  res_comment = record.get("resolution_comment")
  if isinstance(res_comment, str) and res_comment.strip():
    comments.append({"author": "local", "body": res_comment.strip()})
  return TicketDetail(
      ticket_id=str(record.get("id") or "").strip(),
      title=str(record.get("title") or "").strip(),
      body=str(record.get("body") or ""),
      comments=tuple(comments),
      labels=labels,
      assignees=(),
      status=str(record.get("status") or "OPEN").upper(),
      url="",
      source="local",
  )


class LocalTicketTrackerProvider(IssueTrackerProvider):
  """Object Adapter wrapping ``LocalTicketStore`` behind ``IssueTrackerProvider``."""

  provider_name: str = "local"
  id_scheme: TicketIdScheme = LOCAL_ID_SCHEME

  def _store(self) -> Any:
    """Lazily constructs ``LocalTicketStore`` for the provider workspace."""
    from lib.local_tickets import LocalTicketStore

    return LocalTicketStore(repo_root=self.repo_root, lock_dir=self.lock_dir)

  def fetch_ticket(self, ticket_id: str) -> Optional[TicketDetail]:
    """Reads a local ticket JSON file from ``.workflow/tickets/``.

    Args:
      ticket_id: Local ticket identifier (for example ``LOCAL-1`` or ``local-1``).

    Returns:
      Frozen ``TicketDetail`` when the ticket exists, otherwise None.
    """
    record = self._store().get_ticket(ticket_id)
    if not isinstance(record, dict):
      return None
    self.last_raw_issue = dict(record)
    return _record_to_detail(record)

  def list_backlog(self, status: str = "OPEN") -> List[TicketSummary]:
    """Lists local tickets sorted by priority (``P0`` through ``P3``).

    Args:
      status: Status filter (``OPEN``, ``CLOSED``, or ``ALL``).

    Returns:
      Priority-sorted list of ``TicketSummary`` records.
    """
    records = self._store().list_tickets(status=status, include_active=False)
    return [_record_to_summary(rec) for rec in records]

  def check_remote_conflict(self, ticket_id: str) -> Dict[str, Any]:
    """Reports zero tracker-side remote conflicts for file-backed local tickets.

    Remote Git branch collision checks are delegated to
    ``PureGitForgeProvider.check_remote_branch_conflict`` by ``WorkspaceMutex``.

    Args:
      ticket_id: Local ticket identifier.

    Returns:
      Non-conflicting status dictionary tagged ``PURE_GIT``.
    """
    self.last_raw_issue = None
    return {
        "conflict": False,
        "hosting_mode": "PURE_GIT",
        "provider": self.provider_name,
        "ticket_id": ticket_id,
    }

  def check_dependencies(self, ticket_id: str) -> Dict[str, Any]:
    """Checks ``blocked_by`` dependencies in ``.workflow/tickets/LOCAL-<N>.json``.

    Args:
      ticket_id: Local ticket identifier.

    Returns:
      Dictionary with ``blocked``, ``blocking_count``, ``open_blockers``, and
      ``hosting_mode``.
    """
    dep = self._store().check_local_dependencies(ticket_id)
    return {
        "blocked": bool(dep.get("blocked", False)),
        "blocking_count": int(dep.get("blocking_count", 0)),
        "open_blockers": list(dep.get("open_blockers", [])),
        "hosting_mode": "PURE_GIT",
    }

  def claim_ticket(self, ticket_id: str) -> Dict[str, Any]:
    """Acknowledges local ticket claim without remote network calls.

    Args:
      ticket_id: Local ticket identifier.

    Returns:
      Dictionary with ``claimed: True`` and ``ticket_id``.
    """
    return {
        "claimed": True,
        "ticket_id": self.id_scheme.canonicalize(ticket_id) or ticket_id,
        "provider": self.provider_name,
    }

  def search_open(self, query: str = "") -> List[TicketSummary]:
    """Searches open local tickets by case-insensitive substring match.

    Args:
      query: Optional search substring matched against ID, title, body, and labels.

    Returns:
      List of matching open ``TicketSummary`` records.
    """
    records = self._store().list_tickets(status="OPEN", include_active=True)
    needle = (query or "").strip().lower()
    matches: List[TicketSummary] = []
    for rec in records:
      if not needle:
        matches.append(_record_to_summary(rec))
        continue
      haystack = " ".join([
          str(rec.get("id") or ""),
          str(rec.get("title") or ""),
          str(rec.get("body") or ""),
          " ".join(str(lbl) for lbl in (rec.get("labels") or [])),
      ]).lower()
      if needle in haystack:
        matches.append(_record_to_summary(rec))
    return matches

  def create_ticket(
      self,
      title: str,
      body: str = "",
      labels: Optional[Sequence[str]] = None,
      priority: str = "",
      blocked_by: Optional[Sequence[str]] = None,
  ) -> TicketDetail:
    """Creates and persists a new local ticket JSON record.

    Args:
      title: Non-empty ticket title.
      body: Optional ticket description body.
      labels: Optional sequence of labels.
      priority: Optional priority level (``P0`` through ``P3``).
      blocked_by: Optional sequence of upstream blocking ticket IDs.

    Returns:
      Frozen ``TicketDetail`` representing the newly created local ticket.
    """
    record = self._store().create_ticket(
        title=title,
        body=body,
        priority=priority,
        labels=list(labels) if labels else None,
        blocked_by=list(blocked_by) if blocked_by else None,
    )
    self.last_raw_issue = dict(record)
    return _record_to_detail(record)

  def close_ticket(self, ticket_id: str, comment: str = "") -> Dict[str, Any]:
    """Marks a local ticket ``CLOSED`` and records an optional resolution comment.

    Args:
      ticket_id: Local ticket identifier.
      comment: Optional resolution summary comment.

    Returns:
      Dictionary with ``closed`` boolean and normalized ``ticket_id``.
    """
    closed = self._store().close_ticket(
        ticket_id, comment=comment if (comment and comment.strip()) else None
    )
    if closed is None:
      return {
          "closed": False,
          "ticket_id": ticket_id,
          "error": f"Local ticket not found: {ticket_id}",
      }
    return {
        "closed": True,
        "ticket_id": str(closed.get("id") or ticket_id),
        "status": str(closed.get("status") or "CLOSED"),
    }

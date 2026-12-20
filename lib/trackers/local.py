"""Local file-backed issue tracker provider adapting ``LocalTicketStore`` (GH-314).

Wraps ``.workflow/tickets/LOCAL-<N>.json`` behind ``IssueTrackerProvider`` using
lazy ``LocalTicketStore`` imports inside method bodies so ``lib/trackers/``
remains strictly acyclic with ``lib/workspace_mutex.py`` and ``lib/ticket_state.py``.
"""

from typing import Any, Dict, List, Optional, Sequence

from lib.forges.pure_git import PureGitForgeProvider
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

  def _remote_claims_enabled(self) -> bool:
    """Returns True when opt-in ``tracker.enableRemoteClaims`` is active."""
    return bool(self.config.get("enableRemoteClaims", False))

  def check_remote_conflict(self, ticket_id: str) -> Dict[str, Any]:
    """Checks ``origin`` for an active ``refs/makeflow/claims/local-<N>`` claim ref.

    Remote claim inspection is read-only and always runs even when
    ``tracker.enableRemoteClaims`` is disabled so clones detect claims
    published by other machines. Remote Git branch collision checks remain
    delegated to ``PureGitForgeProvider.check_remote_branch_conflict``.

    Args:
      ticket_id: Local ticket identifier.

    Returns:
      Status dictionary tagged ``PURE_GIT`` with ``conflict`` boolean and
      optional ``reason`` and ``refs``.
    """
    self.last_raw_issue = None
    res = PureGitForgeProvider(
        repo_root=self.repo_root
    ).check_remote_claim_conflict(ticket_id)
    out = dict(res)
    out["provider"] = self.provider_name
    out["ticket_id"] = ticket_id
    return out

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
    """Claims a local ticket, optionally publishing a bare-repo remote claim ref.

    When ``tracker.enableRemoteClaims`` is False (default), performs zero
    remote Git mutations. When True, atomically pushes a non-force claim ref
    under ``refs/makeflow/claims/local-<N>`` to ``origin`` (SCAR-GIT-0025).

    Args:
      ticket_id: Local ticket identifier.

    Returns:
      Dictionary with ``claimed`` boolean, ``ticket_id``, ``provider``,
      ``remote_published`` boolean, and optional conflict details.
    """
    norm_id = self.id_scheme.canonicalize(ticket_id) or ticket_id
    if not self._remote_claims_enabled():
      return {
          "claimed": True,
          "conflict": False,
          "ticket_id": norm_id,
          "provider": self.provider_name,
          "remote_published": False,
      }

    pub = PureGitForgeProvider(repo_root=self.repo_root).publish_remote_claim(
        norm_id,
        workspace_path=self.repo_root,
    )
    if pub.get("conflict"):
      return {
          "claimed": False,
          "conflict": True,
          "reason": str(pub.get("reason") or "REMOTE_CLAIM_EXISTS"),
          "ref": str(pub.get("ref") or ""),
          "refs": list(pub.get("refs") or []),
          "ticket_id": norm_id,
          "provider": self.provider_name,
          "remote_published": False,
      }

    res: Dict[str, Any] = {
        "claimed": True,
        "conflict": False,
        "ticket_id": norm_id,
        "provider": self.provider_name,
        "remote_published": bool(pub.get("published")),
        "ref": str(pub.get("ref") or ""),
    }
    if pub.get("error"):
      res["error"] = str(pub["error"])
    return res

  def release_claim(self, ticket_id: str) -> Dict[str, Any]:
    """Deletes an opt-in bare-repo remote claim ref for ``ticket_id`` if enabled.

    Args:
      ticket_id: Local ticket identifier whose remote claim should be removed.

    Returns:
      Dictionary with ``released`` boolean, ``remote_deleted`` boolean,
      ``ticket_id``, and ``provider``.
    """
    norm_id = self.id_scheme.canonicalize(ticket_id) or ticket_id
    if not self._remote_claims_enabled():
      return {
          "released": True,
          "remote_deleted": False,
          "ticket_id": norm_id,
          "provider": self.provider_name,
      }

    deleted = PureGitForgeProvider(
        repo_root=self.repo_root
    ).delete_remote_claim(norm_id)
    out: Dict[str, Any] = {
        "released": True,
        "remote_deleted": bool(deleted.get("deleted")),
        "ref": str(deleted.get("ref") or ""),
        "ticket_id": norm_id,
        "provider": self.provider_name,
    }
    if deleted.get("error"):
      out["error"] = str(deleted["error"])
    return out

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
    """Marks a local ticket ``CLOSED``, records an optional comment, and releases any remote claim.

    Args:
      ticket_id: Local ticket identifier.
      comment: Optional resolution summary comment.

    Returns:
      Dictionary with ``closed`` boolean and normalized ``ticket_id``.
    """
    closed = self._store().close_ticket(
        ticket_id,
        comment=comment if (comment and comment.strip()) else None,
        cleanup_remote_claim=False,
    )
    if closed is None:
      return {
          "closed": False,
          "ticket_id": ticket_id,
          "error": f"Local ticket not found: {ticket_id}",
      }
    closed_id = str(closed.get("id") or ticket_id)
    if self._remote_claims_enabled():
      self.release_claim(closed_id)
    return {
        "closed": True,
        "ticket_id": closed_id,
        "status": str(closed.get("status") or "CLOSED"),
    }

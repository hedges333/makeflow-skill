"""OpenProject REST API v3 HAL+JSON issue tracker provider (GH-305).

Implements ``OPENPROJECT_ID_SCHEME`` (``OP-<N>``) and
``OpenProjectTrackerProvider`` behind ``IssueTrackerProvider`` using the shared
``TrackerHttpClient`` collaborator. Handles passive work package and paginated
``Activity::Comment`` ingestion (SCAR-SEC-0001, SCAR-PROC-0107), priority-sorted
backlog queries, assignee and ``inProgressStatus`` mutex checks, directional
``blocks``/``blocked``/``precedes``/``follows`` dependency inspection via
status ``isClosed`` booleans, ``lockVersion`` optimistic locking, creation, and
closure.
"""

import base64
import json
import os
import re
import urllib.parse
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.trackers.base import (
    IssueTrackerProvider,
    TicketDetail,
    TicketIdScheme,
    TicketSummary,
)
from lib.trackers.http_client import (
    HttpApiResponse,
    TrackerHttpClient,
    redact_secret,
)

DEFAULT_OPENPROJECT_TOKEN_ENV_VAR = "OPENPROJECT_API_TOKEN"
_DEFAULT_PAGE_SIZE = 100
_MAX_PAGINATION_PAGES = 50

OPENPROJECT_ID_SCHEME = TicketIdScheme(
    provider_name="openproject",
    prefix="OP-",
    branch_prefix="op-",
    trailer_key="Ticket",
    uses_hash_ref=False,
    accepts_bare_digits=False,
)

_WP_ID_RE = re.compile(r"\A(?:OP-|#)?([1-9][0-9]*)\Z", re.IGNORECASE)
_WP_HREF_RE = re.compile(r"/api/v3/work_packages/([1-9][0-9]*)(?:\Z|[?#])")
_STATUS_HREF_RE = re.compile(r"(/api/v3/statuses/[1-9][0-9]*)(?:\Z|[?#])")

_PRIORITY_MAP: Dict[str, Tuple[str, int]] = {
    "immediate": ("P0", 0),
    "urgent": ("P0", 0),
    "critical": ("P0", 0),
    "p0": ("P0", 0),
    "high": ("P1", 1),
    "p1": ("P1", 1),
    "normal": ("P2", 2),
    "medium": ("P2", 2),
    "p2": ("P2", 2),
    "low": ("P3", 3),
    "p3": ("P3", 3),
}


def _extract_wp_id(ticket_id: str) -> str:
  """Extracts a validated positive integer work package ID string."""
  cleaned = str(ticket_id or "").strip()
  match = _WP_ID_RE.fullmatch(cleaned)
  return match.group(1) if match else ""


def _link_obj(payload: Mapping[str, Any], name: str) -> Mapping[str, Any]:
  """Returns ``payload['_links'][name]`` when it is a mapping, else empty dict."""
  links = payload.get("_links")
  if isinstance(links, Mapping):
    entry = links.get(name)
    if isinstance(entry, Mapping):
      return entry
  return {}


def _link_href(payload: Mapping[str, Any], name: str) -> str:
  """Returns stripped ``_links[name].href`` string, or empty string when absent."""
  href = _link_obj(payload, name).get("href")
  return str(href).strip() if isinstance(href, str) else ""


def _link_title(payload: Mapping[str, Any], name: str) -> str:
  """Returns stripped ``_links[name].title`` string, or empty string when absent."""
  title = _link_obj(payload, name).get("title")
  return str(title).strip() if isinstance(title, str) else ""


def _extract_wp_id_from_href(href: str) -> str:
  """Extracts a work package numeric ID from an OpenProject HAL href."""
  match = _WP_HREF_RE.search(str(href or "").strip())
  return match.group(1) if match else ""


def _extract_description_raw(wp_data: Mapping[str, Any]) -> str:
  """Extracts Markdown raw text from an OpenProject ``description`` object."""
  desc = wp_data.get("description")
  if isinstance(desc, Mapping):
    raw = desc.get("raw")
    if isinstance(raw, str):
      return raw
    html = desc.get("html")
    if isinstance(html, str):
      return html
    return ""
  return str(desc) if isinstance(desc, str) else ""


def _normalize_priority(raw_priority: str) -> Tuple[str, int]:
  """Maps an OpenProject priority title to ``(P0..P3, sort_rank)``."""
  cleaned = (raw_priority or "").strip().lower()
  if cleaned in _PRIORITY_MAP:
    return _PRIORITY_MAP[cleaned]
  return ("", 99)


def _extract_labels(wp_data: Mapping[str, Any]) -> Tuple[str, ...]:
  """Extracts passive label tags from OpenProject type and status link titles."""
  labels: List[str] = []
  for link_name in ("type", "status"):
    title = _link_title(wp_data, link_name)
    if title and title not in labels:
      labels.append(title)
  return tuple(labels)


def _extract_assignees(wp_data: Mapping[str, Any]) -> Tuple[str, ...]:
  """Extracts passive assignee display name when ``_links.assignee.href`` is set."""
  href = _link_href(wp_data, "assignee")
  if not href:
    return ()
  title = _link_title(wp_data, "assignee")
  return (title or href,)


def _normalize_activity_comments(
    elements: Sequence[Any],
) -> Tuple[Dict[str, Any], ...]:
  """Extracts non-empty human activity comments into passive dicts (SCAR-SEC-0001)."""
  comments: List[Dict[str, Any]] = []
  for elem in elements:
    if not isinstance(elem, Mapping):
      continue
    elem_type = str(elem.get("_type") or "").strip()
    if elem_type not in ("Activity::Comment", "Activity"):
      continue
    comment_obj = elem.get("comment")
    body = ""
    if isinstance(comment_obj, Mapping):
      raw = comment_obj.get("raw")
      if isinstance(raw, str):
        body = raw
    elif isinstance(comment_obj, str):
      body = comment_obj
    if not body.strip():
      continue
    author = _link_title(elem, "user") or _link_href(elem, "user")
    comments.append({
        "author": author,
        "body": body,
        "createdAt": str(elem.get("createdAt") or ""),
    })
  return tuple(comments)


def _extract_upstream_blocker_id(
    relation: Mapping[str, Any], target_wp_id: str
) -> Optional[str]:
  """Returns the upstream blocker work package ID if ``relation`` blocks ``target_wp_id``.

  Inspects ``_links.from``, ``_links.to``, ``type``, and ``reverseType`` so
  downstream relations (where ``target_wp_id`` blocks or precedes another item)
  are never flagged as blockers.
  """
  from_id = _extract_wp_id_from_href(_link_href(relation, "from"))
  to_id = _extract_wp_id_from_href(_link_href(relation, "to"))
  rel_type = str(relation.get("type") or "").strip().lower()
  rev_type = str(relation.get("reverseType") or "").strip().lower()

  if (
      to_id == target_wp_id
      and from_id
      and from_id != target_wp_id
      and (rel_type in ("blocks", "precedes") or rev_type in ("blocked", "follows"))
  ):
    return from_id

  if (
      from_id == target_wp_id
      and to_id
      and to_id != target_wp_id
      and (rel_type in ("blocked", "follows") or rev_type in ("blocks", "precedes"))
  ):
    return to_id

  return None


class OpenProjectTrackerProvider(IssueTrackerProvider):
  """OpenProject REST API v3 issue tracker backed by ``TrackerHttpClient``."""

  provider_name: str = "openproject"
  id_scheme: TicketIdScheme = OPENPROJECT_ID_SCHEME

  def __init__(
      self,
      repo_root: str = ".",
      config: Optional[Mapping[str, Any]] = None,
      lock_dir: Optional[str] = None,
      *,
      env: Optional[Mapping[str, str]] = None,
      http_client: Optional[TrackerHttpClient] = None,
  ) -> None:
    """Initializes the OpenProject tracker provider.

    Args:
      repo_root: Git repository root directory path.
      config: Optional normalized ``tracker`` configuration dictionary.
      lock_dir: Optional workspace mutex lock directory override.
      env: Optional environment mapping override for hermetic token lookup.
      http_client: Optional injectable ``TrackerHttpClient`` collaborator.
    """
    super().__init__(repo_root=repo_root, config=config, lock_dir=lock_dir)
    self._env: Mapping[str, str] = os.environ if env is None else env
    self._injected_client: Optional[TrackerHttpClient] = http_client
    self._status_closed_cache: Dict[str, bool] = {}

  def _option(self, key: str, default: Any = "") -> Any:
    """Reads an option from ``tracker.options`` with top-level fallback."""
    opts = self.config.get("options")
    if isinstance(opts, Mapping) and key in opts:
      return opts[key]
    if key in self.config:
      return self.config[key]
    return default

  def _page_size(self) -> int:
    """Returns bounded OpenProject collection page size (1..500)."""
    raw = self._option("pageSize", _DEFAULT_PAGE_SIZE)
    if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= 500:
      return raw
    return _DEFAULT_PAGE_SIZE

  def _base_url(self) -> str:
    """Returns configured OpenProject instance base URL without trailing slash."""
    return str(self.config.get("baseUrl") or "").strip().rstrip("/")

  def _project(self) -> str:
    """Returns configured OpenProject project identifier or slug."""
    return str(self.config.get("project") or "").strip()

  def _resolve_token(self) -> str:
    """Resolves OpenProject personal API token strictly from environment variables."""
    env_var = (
        str(self.config.get("tokenEnvVar") or "").strip()
        or DEFAULT_OPENPROJECT_TOKEN_ENV_VAR
    )
    return str(self._env.get(env_var) or "").strip()

  def _get_client(self) -> Tuple[Optional[TrackerHttpClient], str]:
    """Returns ``(TrackerHttpClient, error_message)`` for API dispatch."""
    if self._injected_client is not None:
      return (self._injected_client, "")
    base_url = self._base_url()
    if not base_url:
      return (
          None,
          "OpenProject tracker.baseUrl is not configured.",
      )
    token = self._resolve_token()
    if not token:
      env_var = (
          str(self.config.get("tokenEnvVar") or "").strip()
          or DEFAULT_OPENPROJECT_TOKEN_ENV_VAR
      )
      return (
          None,
          f"OpenProject API token environment variable '{env_var}' is not set.",
      )
    return (
        TrackerHttpClient(
            base_url=base_url,
            basic_auth=("apikey", token),
        ),
        "",
    )

  def _web_url(self, wp_id: str) -> str:
    """Constructs the human-facing OpenProject work package URL."""
    base = self._base_url()
    if not base and self._injected_client is not None:
      base = self._injected_client.base_url.rstrip("/")
    if not base or not wp_id:
      return ""
    return f"{base}/work_packages/{wp_id}"

  def _paginate_collection(
      self,
      client: TrackerHttpClient,
      endpoint: str,
      *,
      params: Optional[Mapping[str, Any]] = None,
      timeout: float = 15.0,
  ) -> Tuple[List[Dict[str, Any]], Optional[HttpApiResponse]]:
    """Fetches all HAL+JSON ``_embedded.elements`` pages for a collection endpoint."""
    page_size = self._page_size()
    elements: List[Dict[str, Any]] = []
    offset = 1
    for _ in range(_MAX_PAGINATION_PAGES):
      req_params: Dict[str, Any] = dict(params or {})
      req_params["pageSize"] = page_size
      req_params["offset"] = offset
      resp = client.request_json(
          "GET", endpoint, params=req_params, timeout=timeout
      )
      if not resp.ok or not isinstance(resp.data, Mapping):
        if offset == 1:
          return ([], resp)
        break
      embedded = resp.data.get("_embedded")
      page_elems = (
          embedded.get("elements")
          if isinstance(embedded, Mapping)
          and isinstance(embedded.get("elements"), list)
          else []
      )
      for item in page_elems:
        if isinstance(item, Mapping):
          elements.append(dict(item))
      raw_total = resp.data.get("total")
      raw_count = resp.data.get("count")
      page_count = (
          raw_count
          if isinstance(raw_count, int) and not isinstance(raw_count, bool)
          else len(page_elems)
      )
      if page_count == 0 or not page_elems:
        break
      if (
          isinstance(raw_total, int)
          and not isinstance(raw_total, bool)
          and len(elements) >= raw_total
      ):
        break
      if page_count < page_size:
        break
      offset += 1
    return (elements, None)

  def _is_status_closed(
      self,
      client: TrackerHttpClient,
      wp_data: Mapping[str, Any],
  ) -> bool:
    """Determines whether a work package's status has ``isClosed == True``."""
    embedded = wp_data.get("_embedded")
    if isinstance(embedded, Mapping):
      emb_status = embedded.get("status")
      if isinstance(emb_status, Mapping) and isinstance(
          emb_status.get("isClosed"), bool
      ):
        return bool(emb_status["isClosed"])

    status_href = _link_href(wp_data, "status")
    if not status_href:
      return False
    if status_href in self._status_closed_cache:
      return self._status_closed_cache[status_href]

    match = _STATUS_HREF_RE.search(status_href)
    if not match:
      return False
    resp = client.request_json("GET", match.group(1), timeout=10.0)
    if resp.ok and isinstance(resp.data, Mapping):
      is_closed = bool(resp.data.get("isClosed", False))
      self._status_closed_cache[status_href] = is_closed
      return is_closed
    return False

  def _matches_in_progress_status(self, wp_data: Mapping[str, Any]) -> bool:
    """Returns True when ``wp_data`` status matches configured ``inProgressStatus``."""
    configured = str(self._option("inProgressStatus", "") or "").strip()
    status_title = _link_title(wp_data, "status")
    status_href = _link_href(wp_data, "status")
    if configured:
      if configured.startswith("/"):
        return status_href == configured
      return status_title.lower() == configured.lower()
    lowered = status_title.lower()
    return lowered in ("in progress", "in-progress")

  def _build_last_raw_issue(
      self, wp_data: Mapping[str, Any], wp_id: str
  ) -> Dict[str, Any]:
    """Builds a normalized metadata-friendly snapshot for ``self.last_raw_issue``."""
    subject = str(wp_data.get("subject") or "").strip()
    return {
        "ticket_id": f"OP-{wp_id}",
        "id": wp_data.get("id", int(wp_id)),
        "title": subject,
        "subject": subject,
        "url": self._web_url(wp_id),
        "labels": list(_extract_labels(wp_data)),
        "source": "openproject",
        "lockVersion": wp_data.get("lockVersion"),
    }

  def _wp_to_summary(
      self, client: TrackerHttpClient, wp_data: Mapping[str, Any]
  ) -> Optional[Tuple[int, int, TicketSummary]]:
    """Converts a HAL+JSON work package dict into ``(prio_rank, id, TicketSummary)``."""
    raw_id = wp_data.get("id")
    wp_id = _extract_wp_id(str(raw_id or ""))
    if not wp_id:
      return None
    priority_label, prio_rank = _normalize_priority(
        _link_title(wp_data, "priority")
    )
    status_str = (
        "CLOSED" if self._is_status_closed(client, wp_data) else "OPEN"
    )
    summary = TicketSummary(
        ticket_id=f"OP-{wp_id}",
        title=str(wp_data.get("subject") or "").strip(),
        status=status_str,
        priority=priority_label,
        labels=_extract_labels(wp_data),
        assignees=_extract_assignees(wp_data),
        url=self._web_url(wp_id),
        source="openproject",
    )
    return (prio_rank, int(wp_id), summary)

  def _work_packages_collection_endpoint(self) -> str:
    """Returns project-scoped or global OpenProject work packages endpoint."""
    project = self._project()
    if project:
      encoded = urllib.parse.quote(project, safe="")
      return f"/api/v3/projects/{encoded}/work_packages"
    return "/api/v3/work_packages"

  def fetch_ticket(self, ticket_id: str) -> Optional[TicketDetail]:
    """Fetches a work package and its paginated ``Activity::Comment`` entries.

    Args:
      ticket_id: OpenProject ticket identifier (for example ``OP-42`` or ``42``).

    Returns:
      Frozen ``TicketDetail`` when found, otherwise None.
    """
    wp_id = _extract_wp_id(ticket_id)
    if not wp_id:
      return None
    client, _ = self._get_client()
    if client is None:
      return None

    resp = client.request_json(
        "GET", f"/api/v3/work_packages/{wp_id}", timeout=10.0
    )
    if not resp.ok or not isinstance(resp.data, Mapping):
      return None

    wp_data = dict(resp.data)
    self.last_raw_issue = self._build_last_raw_issue(wp_data, wp_id)

    activities, _ = self._paginate_collection(
        client, f"/api/v3/work_packages/{wp_id}/activities", timeout=10.0
    )
    comments = _normalize_activity_comments(activities)
    status_str = (
        "CLOSED" if self._is_status_closed(client, wp_data) else "OPEN"
    )
    return TicketDetail(
        ticket_id=f"OP-{wp_id}",
        title=str(wp_data.get("subject") or "").strip(),
        body=_extract_description_raw(wp_data),
        comments=comments,
        labels=_extract_labels(wp_data),
        assignees=_extract_assignees(wp_data),
        status=status_str,
        url=self._web_url(wp_id),
        source="openproject",
    )

  def list_backlog(self, status: str = "OPEN") -> List[TicketSummary]:
    """Lists OpenProject work packages filtered by status and sorted by priority.

    Args:
      status: Status filter (``OPEN``, ``CLOSED``, or ``ALL``).

    Returns:
      List of frozen ``TicketSummary`` records ordered by priority then ID.
    """
    client, _ = self._get_client()
    if client is None:
      return []

    norm_status = (status or "OPEN").strip().upper()
    params: Dict[str, Any] = {}
    if norm_status == "OPEN":
      params["filters"] = json.dumps(
          [{"status": {"operator": "o", "values": []}}]
      )
    elif norm_status == "CLOSED":
      params["filters"] = json.dumps(
          [{"status": {"operator": "c", "values": []}}]
      )

    elements, err = self._paginate_collection(
        client,
        self._work_packages_collection_endpoint(),
        params=params,
        timeout=15.0,
    )
    if err is not None:
      return []

    ranked: List[Tuple[int, int, TicketSummary]] = []
    for item in elements:
      converted = self._wp_to_summary(client, item)
      if converted is not None:
        ranked.append(converted)
    ranked.sort(key=lambda entry: (entry[0], entry[1]))
    return [summary for _, _, summary in ranked]

  def check_remote_conflict(self, ticket_id: str) -> Dict[str, Any]:
    """Checks OpenProject assignee and ``inProgressStatus`` for active collisions.

    Args:
      ticket_id: OpenProject ticket identifier.

    Returns:
      Dictionary with ``conflict``, ``hosting_mode``, ``assignees``, ``labels``,
      and optional ``reason`` or ``error``.
    """
    self.last_raw_issue = None
    wp_id = _extract_wp_id(ticket_id)
    if not wp_id:
      return {
          "conflict": False,
          "hosting_mode": "OPENPROJECT",
          "error": f"Invalid OpenProject work package identifier: '{ticket_id}'.",
      }
    client, err_msg = self._get_client()
    if client is None:
      return {
          "conflict": False,
          "hosting_mode": "OPENPROJECT",
          "error": err_msg,
      }

    resp = client.request_json(
        "GET", f"/api/v3/work_packages/{wp_id}", timeout=10.0
    )
    if not resp.ok or not isinstance(resp.data, Mapping):
      return {
          "conflict": False,
          "hosting_mode": "OPENPROJECT",
          "error": resp.error or f"HTTP {resp.status_code}",
      }

    wp_data = dict(resp.data)
    self.last_raw_issue = self._build_last_raw_issue(wp_data, wp_id)
    assignees = list(_extract_assignees(wp_data))
    labels = list(_extract_labels(wp_data))
    in_progress = self._matches_in_progress_status(wp_data)
    if assignees or in_progress:
      return {
          "conflict": True,
          "hosting_mode": "OPENPROJECT",
          "reason": "REMOTE_ASSIGNED_OR_IN_PROGRESS",
          "assignees": assignees,
          "labels": labels,
      }
    return {
        "conflict": False,
        "hosting_mode": "OPENPROJECT",
        "assignees": assignees,
        "labels": labels,
    }

  def check_dependencies(self, ticket_id: str) -> Dict[str, Any]:
    """Inspects OpenProject work package relations for open upstream blockers.

    Only flags work packages that block or precede ``ticket_id`` (or where
    ``ticket_id`` is ``blocked`` by or ``follows`` them) and whose status has
    ``isClosed == False``.

    Args:
      ticket_id: OpenProject ticket identifier.

    Returns:
      Dictionary with ``blocked``, ``blocking_count``, ``open_blockers``, and
      ``hosting_mode``.
    """
    wp_id = _extract_wp_id(ticket_id)
    if not wp_id:
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "OPENPROJECT",
      }
    client, err_msg = self._get_client()
    if client is None:
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "OPENPROJECT",
          "error": err_msg,
      }

    relations, err = self._paginate_collection(
        client, f"/api/v3/work_packages/{wp_id}/relations", timeout=10.0
    )
    if err is not None:
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "OPENPROJECT",
          "error": err.error or f"HTTP {err.status_code}",
      }

    open_blockers: List[Dict[str, Any]] = []
    seen_ids = set()
    for rel in relations:
      blocker_id = _extract_upstream_blocker_id(rel, wp_id)
      if not blocker_id or blocker_id in seen_ids:
        continue
      blocker_resp = client.request_json(
          "GET", f"/api/v3/work_packages/{blocker_id}", timeout=10.0
      )
      if not blocker_resp.ok or not isinstance(blocker_resp.data, Mapping):
        continue
      blocker_wp = blocker_resp.data
      if self._is_status_closed(client, blocker_wp):
        continue
      seen_ids.add(blocker_id)
      canon_blocker = f"OP-{blocker_id}"
      open_blockers.append({
          "ticket_id": canon_blocker,
          "number": canon_blocker,
          "title": str(blocker_wp.get("subject") or canon_blocker).strip(),
          "state": "OPEN",
      })

    return {
        "blocked": len(open_blockers) > 0,
        "blocking_count": len(open_blockers),
        "open_blockers": open_blockers,
        "hosting_mode": "OPENPROJECT",
    }

  def search_open(self, query: str = "") -> List[TicketSummary]:
    """Searches open OpenProject work packages for Target 45/70 deduplication.

    Args:
      query: Optional search substring matched against subject or ticket ID.

    Returns:
      List of matching open ``TicketSummary`` records.
    """
    client, _ = self._get_client()
    if client is None:
      return []

    needle = (query or "").strip()
    filters: List[Dict[str, Any]] = [
        {"status": {"operator": "o", "values": []}}
    ]
    extracted_id = _extract_wp_id(needle) if needle else ""
    remote_needle = extracted_id if extracted_id else needle
    if remote_needle:
      filters.append(
          {"subjectOrId": {"operator": "**", "values": [remote_needle]}}
      )

    elements, err = self._paginate_collection(
        client,
        self._work_packages_collection_endpoint(),
        params={"filters": json.dumps(filters)},
        timeout=15.0,
    )
    if err is not None:
      return []

    lower_needle = needle.lower()
    expected_canon = f"op-{extracted_id}" if extracted_id else ""
    results: List[TicketSummary] = []
    for item in elements:
      converted = self._wp_to_summary(client, item)
      if converted is None:
        continue
      _, _, summary = converted
      if lower_needle:
        haystack = f"{summary.ticket_id} {summary.title}".lower()
        if lower_needle not in haystack and (
            not expected_canon or expected_canon not in haystack
        ):
          continue
      results.append(summary)
    return results

  def _active_secrets(self) -> Tuple[str, ...]:
    """Collects active API token and encoded Basic Auth secrets for error redaction."""
    secrets: List[str] = []
    token = self._resolve_token()
    if token:
      secrets.append(token)
      encoded = base64.b64encode(f"apikey:{token}".encode("utf-8")).decode(
          "ascii"
      )
      secrets.append(encoded)
    if self._injected_client is not None:
      for item in getattr(self._injected_client, "_secrets", ()):
        if item and item not in secrets:
          secrets.append(item)
    return tuple(secrets)

  def _format_hal_error(self, resp: HttpApiResponse) -> str:
    """Extracts redacted diagnostic text from an OpenProject HAL+JSON error response."""
    secrets = self._active_secrets()
    if isinstance(resp.data, Mapping):
      messages: List[str] = []
      top_msg = str(resp.data.get("message") or "").strip()
      if top_msg:
        messages.append(top_msg)
      embedded = resp.data.get("_embedded")
      if isinstance(embedded, Mapping):
        sub_errors = embedded.get("errors")
        if isinstance(sub_errors, list):
          for sub in sub_errors:
            if isinstance(sub, Mapping):
              sub_msg = str(sub.get("message") or "").strip()
              if sub_msg and sub_msg not in messages:
                messages.append(sub_msg)
      if messages:
        return redact_secret("; ".join(messages), secrets)
    return redact_secret(resp.error or f"HTTP {resp.status_code}", secrets)

  def _resolve_status_href(
      self,
      client: TrackerHttpClient,
      configured: str,
      *,
      require_closed: bool = False,
  ) -> Optional[str]:
    """Resolves a status name or href to an ``/api/v3/statuses/<id>`` href."""
    cleaned = (configured or "").strip()
    if cleaned.startswith("/api/v3/statuses/"):
      return cleaned
    resp = client.request_json("GET", "/api/v3/statuses", timeout=10.0)
    if not resp.ok or not isinstance(resp.data, Mapping):
      return None
    embedded = resp.data.get("_embedded")
    elements = (
        embedded.get("elements")
        if isinstance(embedded, Mapping)
        and isinstance(embedded.get("elements"), list)
        else []
    )
    if cleaned:
      lower_target = cleaned.lower()
      for item in elements:
        if not isinstance(item, Mapping):
          continue
        name = str(item.get("name") or "").strip().lower()
        if name == lower_target:
          href = _link_href(item, "self")
          if href:
            return href
          sid = item.get("id")
          if isinstance(sid, int) and not isinstance(sid, bool):
            return f"/api/v3/statuses/{sid}"
      return None

    if require_closed:
      for item in elements:
        if isinstance(item, Mapping) and item.get("isClosed") is True:
          href = _link_href(item, "self")
          if href:
            return href
          sid = item.get("id")
          if isinstance(sid, int) and not isinstance(sid, bool):
            return f"/api/v3/statuses/{sid}"
    return None

  def _resolve_type_href(
      self,
      client: TrackerHttpClient,
      project: str,
  ) -> Optional[str]:
    """Resolves ``defaultType`` option or first available project work package type href."""
    configured = str(self._option("defaultType", "") or "").strip()
    if configured.startswith("/api/v3/types/"):
      return configured
    encoded_project = urllib.parse.quote(project, safe="")
    resp = client.request_json(
        "GET", f"/api/v3/projects/{encoded_project}/types", timeout=10.0
    )
    if not resp.ok or not isinstance(resp.data, Mapping):
      return None
    embedded = resp.data.get("_embedded")
    elements = (
        embedded.get("elements")
        if isinstance(embedded, Mapping)
        and isinstance(embedded.get("elements"), list)
        else []
    )
    first_href: Optional[str] = None
    lower_target = configured.lower()
    for item in elements:
      if not isinstance(item, Mapping):
        continue
      href = _link_href(item, "self")
      if not href:
        tid = item.get("id")
        if isinstance(tid, int) and not isinstance(tid, bool):
          href = f"/api/v3/types/{tid}"
      if not href:
        continue
      if first_href is None:
        first_href = href
      name = str(item.get("name") or "").strip().lower()
      if lower_target and name == lower_target:
        return href
    return first_href if not lower_target else None

  def _resolve_priority_href(
      self,
      client: TrackerHttpClient,
      priority: str,
  ) -> Optional[str]:
    """Resolves an optional priority label or name to ``/api/v3/priorities/<id>``."""
    cleaned = (priority or "").strip()
    if not cleaned:
      return None
    if cleaned.startswith("/api/v3/priorities/"):
      return cleaned
    resp = client.request_json("GET", "/api/v3/priorities", timeout=10.0)
    if not resp.ok or not isinstance(resp.data, Mapping):
      return None
    embedded = resp.data.get("_embedded")
    elements = (
        embedded.get("elements")
        if isinstance(embedded, Mapping)
        and isinstance(embedded.get("elements"), list)
        else []
    )
    wanted_norm, _ = _normalize_priority(cleaned)
    lower_clean = cleaned.lower()
    for item in elements:
      if not isinstance(item, Mapping):
        continue
      name = str(item.get("name") or "").strip()
      item_norm, _ = _normalize_priority(name)
      if name.lower() == lower_clean or (wanted_norm and item_norm == wanted_norm):
        href = _link_href(item, "self")
        if href:
          return href
        pid = item.get("id")
        if isinstance(pid, int) and not isinstance(pid, bool):
          return f"/api/v3/priorities/{pid}"
    return None

  def claim_ticket(self, ticket_id: str) -> Dict[str, Any]:
    """Claims a work package using fresh ``lockVersion`` and ``/api/v3/users/me``.

    Treats HTTP ``409 Conflict`` as a remote collision and re-fetches the work
    package without blindly retrying over another user's claim.

    Args:
      ticket_id: OpenProject ticket identifier.

    Returns:
      Dictionary with ``claimed`` boolean, ``conflict`` boolean, ``ticket_id``,
      and diagnostic fields.
    """
    wp_id = _extract_wp_id(ticket_id)
    canon_id = f"OP-{wp_id}" if wp_id else str(ticket_id or "").strip()
    if not wp_id:
      return {
          "claimed": False,
          "conflict": False,
          "ticket_id": canon_id,
          "error": f"Invalid OpenProject work package identifier: '{ticket_id}'.",
      }
    client, err_msg = self._get_client()
    if client is None:
      return {
          "claimed": False,
          "conflict": False,
          "ticket_id": canon_id,
          "error": err_msg,
      }

    wp_resp = client.request_json(
        "GET", f"/api/v3/work_packages/{wp_id}", timeout=10.0
    )
    if not wp_resp.ok or not isinstance(wp_resp.data, Mapping):
      return {
          "claimed": False,
          "conflict": False,
          "ticket_id": canon_id,
          "error": self._format_hal_error(wp_resp),
      }

    lock_version = wp_resp.data.get("lockVersion")
    if not isinstance(lock_version, int) or isinstance(lock_version, bool):
      return {
          "claimed": False,
          "conflict": False,
          "ticket_id": canon_id,
          "error": "OpenProject work package response is missing integer lockVersion.",
      }

    links: Dict[str, Any] = {}
    me_resp = client.request_json("GET", "/api/v3/users/me", timeout=10.0)
    if me_resp.ok and isinstance(me_resp.data, Mapping):
      me_href = _link_href(me_resp.data, "self")
      if not me_href:
        uid = me_resp.data.get("id")
        if isinstance(uid, int) and not isinstance(uid, bool):
          me_href = f"/api/v3/users/{uid}"
      if me_href:
        links["assignee"] = {"href": me_href}

    configured_status = str(self._option("inProgressStatus", "") or "").strip()
    if configured_status:
      status_href = self._resolve_status_href(client, configured_status)
      if status_href:
        links["status"] = {"href": status_href}

    if not links:
      return {
          "claimed": False,
          "conflict": False,
          "ticket_id": canon_id,
          "issue_num": wp_id,
          "error": (
              "Unable to resolve assignee (/api/v3/users/me) or configured "
              "inProgressStatus; refusing no-op claim PATCH."
          ),
      }

    patch_payload: Dict[str, Any] = {
        "lockVersion": lock_version,
        "_links": links,
    }

    patch_resp = client.request_json(
        "PATCH",
        f"/api/v3/work_packages/{wp_id}",
        payload=patch_payload,
        timeout=10.0,
    )
    if patch_resp.ok:
      if isinstance(patch_resp.data, Mapping):
        self.last_raw_issue = self._build_last_raw_issue(patch_resp.data, wp_id)
      return {
          "claimed": True,
          "conflict": False,
          "ticket_id": canon_id,
          "issue_num": wp_id,
      }

    if patch_resp.status_code == 409:
      latest_assignees: List[str] = []
      latest_status = ""
      refetch = client.request_json(
          "GET", f"/api/v3/work_packages/{wp_id}", timeout=10.0
      )
      if refetch.ok and isinstance(refetch.data, Mapping):
        latest_assignees = list(_extract_assignees(refetch.data))
        latest_status = _link_title(refetch.data, "status")
        self.last_raw_issue = self._build_last_raw_issue(refetch.data, wp_id)
      return {
          "claimed": False,
          "conflict": True,
          "reason": "REMOTE_CLAIM_CONFLICT",
          "ticket_id": canon_id,
          "issue_num": wp_id,
          "assignees": latest_assignees,
          "status": latest_status,
          "error": self._format_hal_error(patch_resp),
      }

    return {
        "claimed": False,
        "conflict": False,
        "ticket_id": canon_id,
        "issue_num": wp_id,
        "error": self._format_hal_error(patch_resp),
    }

  def create_ticket(
      self,
      title: str,
      body: str = "",
      labels: Optional[Sequence[str]] = None,
      priority: str = "",
      blocked_by: Optional[Sequence[str]] = None,
  ) -> TicketDetail:
    """Creates an OpenProject work package via ``POST /api/v3/work_packages``.

    Args:
      title: Non-empty work package subject.
      body: Optional Markdown description.
      labels: Optional sequence of labels (unused natively by OpenProject).
      priority: Optional priority label or name (for example ``P1`` or ``High``).
      blocked_by: Optional upstream blocker IDs linked via ``blocks`` relations.

    Returns:
      Frozen ``TicketDetail`` representing the newly created work package.

    Raises:
      ValueError: If ``title`` or configured ``tracker.project`` is empty.
      RuntimeError: If type resolution or OpenProject API creation fails.
    """
    clean_title = (title or "").strip()
    if not clean_title:
      raise ValueError("Work package title must be a non-empty string.")
    project = self._project()
    if not project:
      raise ValueError(
          "OpenProject tracker.project must be configured to create work packages."
      )
    client, err_msg = self._get_client()
    if client is None:
      raise RuntimeError(err_msg)

    type_href = self._resolve_type_href(client, project)
    if not type_href:
      raise RuntimeError(
          f"Unable to resolve OpenProject work package type for project '{project}'."
      )

    encoded_project = urllib.parse.quote(project, safe="")
    links: Dict[str, Any] = {
        "project": {"href": f"/api/v3/projects/{encoded_project}"},
        "type": {"href": type_href},
    }
    prio_href = self._resolve_priority_href(client, priority)
    if prio_href:
      links["priority"] = {"href": prio_href}

    payload: Dict[str, Any] = {
        "subject": clean_title,
        "description": {"format": "markdown", "raw": body or ""},
        "_links": links,
    }
    resp = client.request_json(
        "POST", "/api/v3/work_packages", payload=payload, timeout=15.0
    )
    if not resp.ok or not isinstance(resp.data, Mapping):
      raise RuntimeError(
          f"OpenProject work package creation failed (HTTP {resp.status_code}): "
          f"{self._format_hal_error(resp)}"
      )

    created = resp.data
    wp_id = _extract_wp_id(str(created.get("id") or ""))
    if not wp_id:
      raise RuntimeError(
          "OpenProject work package creation response is missing a valid positive integer id."
      )
    canon_id = f"OP-{wp_id}"

    if blocked_by:
      target_href = f"/api/v3/work_packages/{wp_id}"
      for raw_blocker in blocked_by:
        blocker_id = _extract_wp_id(str(raw_blocker))
        if blocker_id and blocker_id != wp_id:
          rel_resp = client.request_json(
              "POST",
              f"/api/v3/work_packages/{blocker_id}/relations",
              payload={
                  "type": "blocks",
                  "_links": {"to": {"href": target_href}},
              },
              timeout=10.0,
          )
          if not rel_resp.ok:
            raise RuntimeError(
                f"OpenProject work package {canon_id} created, but linking "
                f"blocker OP-{blocker_id} failed (HTTP {rel_resp.status_code}): "
                f"{self._format_hal_error(rel_resp)}"
            )

    status_str = (
        "CLOSED" if self._is_status_closed(client, created) else "OPEN"
    )
    return TicketDetail(
        ticket_id=canon_id,
        title=str(created.get("subject") or clean_title).strip(),
        body=_extract_description_raw(created),
        labels=_extract_labels(created),
        assignees=_extract_assignees(created),
        status=status_str,
        url=self._web_url(wp_id),
        source="openproject",
    )

  def close_ticket(self, ticket_id: str, comment: str = "") -> Dict[str, Any]:
    """Closes an OpenProject work package with an optional activity comment.

    Posts optional resolution prose to ``POST /api/v3/work_packages/{id}/activities``
    and transitions status via ``PATCH`` with fresh ``lockVersion``, allowing
    one bounded retry on HTTP ``409 Conflict`` if the work package remains open.

    Args:
      ticket_id: OpenProject ticket identifier.
      comment: Optional Markdown resolution comment.

    Returns:
      Dictionary containing ``closed`` boolean, ``ticket_id``, and optional
      ``error``.
    """
    wp_id = _extract_wp_id(ticket_id)
    canon_id = f"OP-{wp_id}" if wp_id else str(ticket_id or "").strip()
    if not wp_id:
      return {
          "closed": False,
          "ticket_id": canon_id,
          "error": f"Invalid OpenProject work package identifier: '{ticket_id}'.",
      }
    client, err_msg = self._get_client()
    if client is None:
      return {"closed": False, "ticket_id": canon_id, "error": err_msg}

    wp_resp = client.request_json(
        "GET", f"/api/v3/work_packages/{wp_id}", timeout=10.0
    )
    if not wp_resp.ok or not isinstance(wp_resp.data, Mapping):
      return {
          "closed": False,
          "ticket_id": canon_id,
          "error": self._format_hal_error(wp_resp),
      }
    wp_data = dict(wp_resp.data)

    configured_closed = str(self._option("closedStatus", "") or "").strip()
    closed_href = self._resolve_status_href(
        client, configured_closed, require_closed=True
    )
    if not closed_href:
      return {
          "closed": False,
          "ticket_id": canon_id,
          "error": (
              "Unable to resolve OpenProject closed status href "
              f"(configured closedStatus='{configured_closed}')."
          ),
      }

    if (comment or "").strip():
      act_resp = client.request_json(
          "POST",
          f"/api/v3/work_packages/{wp_id}/activities",
          payload={"comment": {"format": "markdown", "raw": comment.strip()}},
          timeout=10.0,
      )
      if not act_resp.ok:
        return {
            "closed": False,
            "ticket_id": canon_id,
            "error": self._format_hal_error(act_resp),
        }

    if self._is_status_closed(client, wp_data):
      return {"closed": True, "ticket_id": canon_id, "already_closed": True}

    for attempt in range(2):
      lock_version = wp_data.get("lockVersion")
      if not isinstance(lock_version, int) or isinstance(lock_version, bool):
        return {
            "closed": False,
            "ticket_id": canon_id,
            "error": "OpenProject work package response is missing integer lockVersion.",
        }
      patch_resp = client.request_json(
          "PATCH",
          f"/api/v3/work_packages/{wp_id}",
          payload={
              "lockVersion": lock_version,
              "_links": {"status": {"href": closed_href}},
          },
          timeout=10.0,
      )
      if patch_resp.ok:
        return {"closed": True, "ticket_id": canon_id}
      if patch_resp.status_code == 409 and attempt == 0:
        refetch = client.request_json(
            "GET", f"/api/v3/work_packages/{wp_id}", timeout=10.0
        )
        if not refetch.ok or not isinstance(refetch.data, Mapping):
          return {
              "closed": False,
              "ticket_id": canon_id,
              "error": self._format_hal_error(refetch),
          }
        wp_data = dict(refetch.data)
        if self._is_status_closed(client, wp_data):
          return {"closed": True, "ticket_id": canon_id}
        continue
      return {
          "closed": False,
          "ticket_id": canon_id,
          "error": self._format_hal_error(patch_resp),
      }

    return {
        "closed": False,
        "ticket_id": canon_id,
        "error": "OpenProject close_ticket exhausted lockVersion retry.",
    }


__all__ = [
    "DEFAULT_OPENPROJECT_TOKEN_ENV_VAR",
    "OPENPROJECT_ID_SCHEME",
    "OpenProjectTrackerProvider",
]

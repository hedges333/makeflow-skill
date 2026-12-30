"""Data models and constants for the documentation reference freshness tracker (GH-830)."""

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

SCHEMA_VERSION = 1

DEFAULT_LEDGER_REL_PATH = ".workflow/doc_references.json"
DEFAULT_DB_REL_PATH = ".workflow/doc_references.db"

VALID_SCOPE_TYPES: Tuple[str, ...] = (
    "language",
    "framework",
    "app_mcp",
    "compliance",
)

VALID_FILE_KINDS: Tuple[str, ...] = (
    "md",
    "json",
    "pack",
)

VALID_LINK_ROLES: Tuple[str, ...] = (
    "normative",
    "revision_watch",
    "companion_profile",
    "reference",
)

LINK_ROLE_PRIORITY: Mapping[str, int] = {
    "normative": 4,
    "revision_watch": 3,
    "companion_profile": 2,
    "reference": 1,
}

VALID_LINK_STATUSES: Tuple[str, ...] = (
    "OK",
    "CHANGED",
    "BROKEN",
    "STALE",
    "UNCHECKED",
)

VALID_LIFECYCLE_TRANSITIONS: Tuple[str, ...] = (
    "revision_available",
    "status_changed",
)


class DocRefError(ValueError):
  """Raised when documentation reference configuration, ledger, or CLI arguments are invalid."""


@dataclass(frozen=True)
class DocLinkSourceRecord:
  """One citing repository file linked to a canonical documentation URL.

  Attributes:
    url: Canonical HTTP or HTTPS documentation URL.
    rel_path: POSIX path relative to the repository root.
    file_kind: Source file category (``md``, ``json``, or ``pack``).
    scope_type: Scope layer (``language``, ``framework``, ``app_mcp``, or ``compliance``).
    scope_key: Deterministic scope key (for example ``python``, ``react``, or ``nist-ssdf``).
    link_role: Link role assigned from this source file.
    reference_source: Optional human-readable citation label from scar JSON or manifest.
  """

  url: str
  rel_path: str
  file_kind: str
  scope_type: str
  scope_key: str
  link_role: str = "reference"
  reference_source: Optional[str] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this source mapping into a JSON-compatible dictionary.

    Returns:
      Dictionary matching canonical ledger ``sources`` item keys.
    """
    return {
        "url": self.url,
        "rel_path": self.rel_path,
        "file_kind": self.file_kind,
        "scope_type": self.scope_type,
        "scope_key": self.scope_key,
        "link_role": self.link_role,
        "reference_source": self.reference_source,
    }

  @classmethod
  def from_dict(cls, data: Mapping[str, Any]) -> "DocLinkSourceRecord":
    """Deserializes a ``DocLinkSourceRecord`` from a JSON mapping.

    Args:
      data: Mapping read from the JSON ledger.

    Returns:
      Immutable ``DocLinkSourceRecord`` instance.
    """
    return cls(
        url=str(data["url"]),
        rel_path=str(data["rel_path"]),
        file_kind=str(data["file_kind"]),
        scope_type=str(data["scope_type"]),
        scope_key=str(data["scope_key"]),
        link_role=str(data.get("link_role") or "reference"),
        reference_source=(
            str(data["reference_source"])
            if data.get("reference_source") is not None
            else None
        ),
    )


@dataclass(frozen=True)
class DocLinkRecord:
  """Canonical documentation URL record with freshness and standards-lifecycle metadata.

  Attributes:
    url: Primary key HTTP or HTTPS documentation URL.
    scope_types: Sorted tuple of unique scope types referencing this URL.
    scope_keys: Sorted tuple of unique scope keys referencing this URL.
    link_role: Highest-priority link role (``normative``, ``revision_watch``,
      ``companion_profile``, or ``reference``).
    license: Optional SPDX or open-content license string harvested from sources.
    http_status: Last observed HTTP status code (or ``0`` on transport failure).
    final_url: Final resolved URL after HTTP redirects.
    redirected: True when upstream redirected to a different canonical path.
    etag: Last observed HTTP ``ETag`` header value.
    content_sha256: Last observed 64-character SHA-256 digest of fetched body bytes.
    source_last_modified: ISO-8601 UTC timestamp of upstream modification when available.
    content_changed_detected_at: ISO-8601 UTC timestamp when drift was first detected.
    last_checked_at: ISO-8601 UTC timestamp of the most recent probe.
    last_incorporated_at: ISO-8601 UTC timestamp when maintainers incorporated changes.
    lifecycle_status: Extracted standard lifecycle state (for example ``Final`` or
      ``Initial Public Draft``).
    previous_lifecycle_status: Previously acknowledged lifecycle state.
    lifecycle_transition: Detected lifecycle alert (``revision_available`` or
      ``status_changed``), or ``None``.
    lifecycle_detail: Human-readable detail for lifecycle or redirect transitions.
    status: Current status (``OK``, ``CHANGED``, ``BROKEN``, ``STALE``, or ``UNCHECKED``).
  """

  url: str
  scope_types: Tuple[str, ...]
  scope_keys: Tuple[str, ...]
  link_role: str = "reference"
  license: Optional[str] = None
  http_status: Optional[int] = None
  final_url: Optional[str] = None
  redirected: bool = False
  etag: Optional[str] = None
  content_sha256: Optional[str] = None
  source_last_modified: Optional[str] = None
  content_changed_detected_at: Optional[str] = None
  last_checked_at: Optional[str] = None
  last_incorporated_at: Optional[str] = None
  lifecycle_status: Optional[str] = None
  previous_lifecycle_status: Optional[str] = None
  lifecycle_transition: Optional[str] = None
  lifecycle_detail: Optional[str] = None
  status: str = "UNCHECKED"

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this link record into a deterministic JSON dictionary.

    Returns:
      Dictionary matching canonical ledger ``links[url]`` keys.
    """
    return {
        "url": self.url,
        "scope_types": list(self.scope_types),
        "scope_keys": list(self.scope_keys),
        "link_role": self.link_role,
        "license": self.license,
        "http_status": self.http_status,
        "final_url": self.final_url,
        "redirected": self.redirected,
        "etag": self.etag,
        "content_sha256": self.content_sha256,
        "source_last_modified": self.source_last_modified,
        "content_changed_detected_at": self.content_changed_detected_at,
        "last_checked_at": self.last_checked_at,
        "last_incorporated_at": self.last_incorporated_at,
        "lifecycle_status": self.lifecycle_status,
        "previous_lifecycle_status": self.previous_lifecycle_status,
        "lifecycle_transition": self.lifecycle_transition,
        "lifecycle_detail": self.lifecycle_detail,
        "status": self.status,
    }

  @classmethod
  def from_dict(cls, data: Mapping[str, Any]) -> "DocLinkRecord":
    """Deserializes a ``DocLinkRecord`` from a JSON mapping.

    Args:
      data: Mapping read from the JSON ledger.

    Returns:
      Immutable ``DocLinkRecord`` instance.
    """
    raw_status = data.get("http_status")
    http_status = int(raw_status) if raw_status is not None else None
    return cls(
        url=str(data["url"]),
        scope_types=tuple(sorted(str(x) for x in (data.get("scope_types") or ()))),
        scope_keys=tuple(sorted(str(x) for x in (data.get("scope_keys") or ()))),
        link_role=str(data.get("link_role") or "reference"),
        license=str(data["license"]) if data.get("license") is not None else None,
        http_status=http_status,
        final_url=str(data["final_url"]) if data.get("final_url") is not None else None,
        redirected=bool(data.get("redirected", False)),
        etag=str(data["etag"]) if data.get("etag") is not None else None,
        content_sha256=(
            str(data["content_sha256"]) if data.get("content_sha256") is not None else None
        ),
        source_last_modified=(
            str(data["source_last_modified"])
            if data.get("source_last_modified") is not None
            else None
        ),
        content_changed_detected_at=(
            str(data["content_changed_detected_at"])
            if data.get("content_changed_detected_at") is not None
            else None
        ),
        last_checked_at=(
            str(data["last_checked_at"]) if data.get("last_checked_at") is not None else None
        ),
        last_incorporated_at=(
            str(data["last_incorporated_at"])
            if data.get("last_incorporated_at") is not None
            else None
        ),
        lifecycle_status=(
            str(data["lifecycle_status"])
            if data.get("lifecycle_status") is not None
            else None
        ),
        previous_lifecycle_status=(
            str(data["previous_lifecycle_status"])
            if data.get("previous_lifecycle_status") is not None
            else None
        ),
        lifecycle_transition=(
            str(data["lifecycle_transition"])
            if data.get("lifecycle_transition") is not None
            else None
        ),
        lifecycle_detail=(
            str(data["lifecycle_detail"])
            if data.get("lifecycle_detail") is not None
            else None
        ),
        status=str(data.get("status") or "UNCHECKED"),
    )


@dataclass(frozen=True)
class HarvestResult:
  """Result of scanning a repository for documentation URLs and file lineage.

  Attributes:
    links: Sorted tuple of deduplicated ``DocLinkRecord`` entries.
    sources: Sorted tuple of ``DocLinkSourceRecord`` lineage mappings.
  """

  links: Tuple[DocLinkRecord, ...]
  sources: Tuple[DocLinkSourceRecord, ...]


@dataclass(frozen=True)
class SyncResult:
  """Summary returned by ``sync_doc_references()``.

  Attributes:
    ledger_path: Resolved path to the written JSON ledger.
    total_links: Total deduplicated documentation URLs in the ledger.
    total_sources: Total ``(url, rel_path)`` lineage mappings in the ledger.
    added_links: Count of newly discovered URLs added as ``UNCHECKED``.
    preserved_links: Count of existing URLs whose check metadata was preserved.
    removed_links: Count of obsolete URLs pruned from the ledger.
  """

  ledger_path: str
  total_links: int
  total_sources: int
  added_links: int
  preserved_links: int
  removed_links: int

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this sync summary to a JSON-compatible dictionary.

    Returns:
      Dictionary containing ledger path and link/source counters.
    """
    return {
        "ledger_path": self.ledger_path,
        "total_links": self.total_links,
        "total_sources": self.total_sources,
        "added_links": self.added_links,
        "preserved_links": self.preserved_links,
        "removed_links": self.removed_links,
    }


@dataclass(frozen=True)
class LedgerState:
  """In-memory snapshot of the canonical JSON documentation reference ledger.

  Attributes:
    schema_version: Integer schema version number.
    links: Mapping of URL string to ``DocLinkRecord``.
    sources: Sorted tuple of ``DocLinkSourceRecord`` lineage mappings.
  """

  schema_version: int
  links: Mapping[str, DocLinkRecord]
  sources: Tuple[DocLinkSourceRecord, ...]


@dataclass(frozen=True)
class BuildDbResult:
  """Summary returned by ``build_doc_refs_db()``.

  Attributes:
    ledger_path: Resolved path to the source JSON ledger.
    db_path: Resolved path to the SQLite database file.
    total_links: Count of rows in ``doc_links``.
    total_sources: Count of rows in ``doc_link_sources``.
    checked_only: True when invoked in read-only ``--check`` mode.
  """

  ledger_path: str
  db_path: str
  total_links: int
  total_sources: int
  checked_only: bool = False

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this build/check summary to a JSON-compatible dictionary.

    Returns:
      Dictionary containing paths, row counts, and mode flag.
    """
    return {
        "ledger_path": self.ledger_path,
        "db_path": self.db_path,
        "total_links": self.total_links,
        "total_sources": self.total_sources,
        "checked_only": self.checked_only,
    }


@dataclass(frozen=True)
class CheckSummary:
  """Summary returned by ``check_doc_references()``.

  Attributes:
    ledger_path: Resolved path to the updated JSON ledger.
    checked_count: Number of URLs actively probed in this run.
    skipped_count: Number of URLs skipped due to scope filter or fresh cache window.
    ok_count: Count of probed URLs classified as ``OK``.
    changed_count: Count of probed URLs classified as ``CHANGED``.
    broken_count: Count of probed URLs classified as ``BROKEN``.
    lifecycle_alerts: Count of probed URLs with ``revision_available`` or ``status_changed``.
  """

  ledger_path: str
  checked_count: int
  skipped_count: int
  ok_count: int
  changed_count: int
  broken_count: int
  lifecycle_alerts: int = 0

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this probe summary to a JSON-compatible dictionary.

    Returns:
      Dictionary containing ledger path and status counts.
    """
    return {
        "ledger_path": self.ledger_path,
        "checked_count": self.checked_count,
        "skipped_count": self.skipped_count,
        "ok_count": self.ok_count,
        "changed_count": self.changed_count,
        "broken_count": self.broken_count,
        "lifecycle_alerts": self.lifecycle_alerts,
    }


@dataclass(frozen=True)
class MarkIncorporatedResult:
  """Summary returned by ``mark_doc_refs_incorporated()``.

  Attributes:
    ledger_path: Resolved path to the updated JSON ledger.
    updated_urls: Tuple of URLs stamped with ``last_incorporated_at``.
    incorporated_at: UTC ISO-8601 timestamp stamped onto each URL.
  """

  ledger_path: str
  updated_urls: Tuple[str, ...]
  incorporated_at: str

  @property
  def updated_count(self) -> int:
    """Returns the number of URLs marked as incorporated.

    Returns:
      Integer count of updated URLs.
    """
    return len(self.updated_urls)

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this incorporation result to a JSON-compatible dictionary.

    Returns:
      Dictionary containing ledger path, count, timestamp, and URLs.
    """
    return {
        "ledger_path": self.ledger_path,
        "updated_count": self.updated_count,
        "incorporated_at": self.incorporated_at,
        "updated_urls": list(self.updated_urls),
    }


@dataclass(frozen=True)
class ReportItem:
  """Single prioritized maintenance entry inside ``DocRefsReport``.

  Attributes:
    url: Canonical documentation URL.
    effective_status: Evaluated status (``BROKEN``, ``CHANGED``, ``STALE``,
      ``UNCHECKED``, or ``OK``).
    priority_rank: Numeric sort key (lower numbers appear first).
    scope_types: Sorted tuple of scope layers referencing this URL.
    scope_keys: Sorted tuple of scope keys referencing this URL.
    link_role: Link role assigned to this URL.
    http_status: Last observed HTTP status code, or ``None``.
    final_url: Final resolved URL after redirects, or ``None``.
    redirected: True when upstream redirected to a new canonical path.
    source_last_modified: Upstream modification timestamp when available.
    content_changed_detected_at: Timestamp when drift was first detected.
    last_checked_at: Timestamp of the most recent probe.
    last_incorporated_at: Timestamp of last maintainer incorporation.
    lifecycle_status: Extracted standard lifecycle state.
    lifecycle_transition: Detected lifecycle alert (``revision_available`` or
      ``status_changed``), or ``None``.
    lifecycle_detail: Human-readable lifecycle or redirect transition detail.
    affected_files: Sorted tuple of derived ``.md``, ``.json``, and ``pack.json`` paths.
  """

  url: str
  effective_status: str
  priority_rank: int
  scope_types: Tuple[str, ...]
  scope_keys: Tuple[str, ...]
  link_role: str
  http_status: Optional[int]
  final_url: Optional[str]
  redirected: bool
  source_last_modified: Optional[str]
  content_changed_detected_at: Optional[str]
  last_checked_at: Optional[str]
  last_incorporated_at: Optional[str]
  lifecycle_status: Optional[str]
  lifecycle_transition: Optional[str]
  lifecycle_detail: Optional[str]
  affected_files: Tuple[str, ...]

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this report item into a JSON-compatible dictionary.

    Returns:
      Dictionary describing status, scope, lifecycle alerts, and affected files.
    """
    return {
        "url": self.url,
        "effective_status": self.effective_status,
        "priority_rank": self.priority_rank,
        "scope_types": list(self.scope_types),
        "scope_keys": list(self.scope_keys),
        "link_role": self.link_role,
        "http_status": self.http_status,
        "final_url": self.final_url,
        "redirected": self.redirected,
        "source_last_modified": self.source_last_modified,
        "content_changed_detected_at": self.content_changed_detected_at,
        "last_checked_at": self.last_checked_at,
        "last_incorporated_at": self.last_incorporated_at,
        "lifecycle_status": self.lifecycle_status,
        "lifecycle_transition": self.lifecycle_transition,
        "lifecycle_detail": self.lifecycle_detail,
        "affected_files": list(self.affected_files),
    }


@dataclass(frozen=True)
class DocRefsReport:
  """Aggregate prioritized maintenance report for documentation references.

  Attributes:
    ledger_path: Resolved path to the source JSON ledger.
    total_links: Total number of links in the ledger (matching scope filters).
    stale_days: Configured staleness threshold in days.
    counts: Mapping of status bucket names to integer counts.
    items: Priority-ordered tuple of ``ReportItem`` entries matching filters.
  """

  ledger_path: str
  total_links: int
  stale_days: int
  counts: Mapping[str, int]
  items: Tuple[ReportItem, ...]

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this maintenance report to a JSON-compatible dictionary.

    Returns:
      Dictionary with counts and priority-ordered ``items``.
    """
    return {
        "ledger_path": self.ledger_path,
        "total_links": self.total_links,
        "stale_days": self.stale_days,
        "counts": dict(self.counts),
        "items": [item.to_dict() for item in self.items],
    }

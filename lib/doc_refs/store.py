"""Deterministic JSON ledger persistence and two-table SQLite compiler/query layer (GH-830)."""

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePath
import sqlite3
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from lib.active_state import atomic_write_text
from lib.doc_refs.models import (
    SCHEMA_VERSION,
    BuildDbResult,
    DocLinkRecord,
    DocLinkSourceRecord,
    DocRefError,
    LedgerState,
    MarkIncorporatedResult,
)
from lib.packs.freshness import parse_iso_utc_date

_SCHEMA_DDL = """
CREATE TABLE doc_links (
  url TEXT PRIMARY KEY,
  scope_types TEXT NOT NULL,
  scope_keys TEXT NOT NULL,
  link_role TEXT NOT NULL,
  license TEXT,
  http_status INTEGER,
  final_url TEXT,
  redirected INTEGER NOT NULL DEFAULT 0,
  etag TEXT,
  content_sha256 TEXT,
  source_last_modified TEXT,
  content_changed_detected_at TEXT,
  last_checked_at TEXT,
  last_incorporated_at TEXT,
  lifecycle_status TEXT,
  previous_lifecycle_status TEXT,
  lifecycle_transition TEXT,
  lifecycle_detail TEXT,
  status TEXT NOT NULL
);

CREATE TABLE doc_link_sources (
  url TEXT NOT NULL REFERENCES doc_links(url) ON DELETE CASCADE,
  rel_path TEXT NOT NULL,
  file_kind TEXT NOT NULL,
  scope_type TEXT NOT NULL,
  scope_key TEXT NOT NULL,
  link_role TEXT NOT NULL,
  reference_source TEXT,
  PRIMARY KEY (url, rel_path)
);

CREATE INDEX idx_doc_links_status ON doc_links(status);
CREATE INDEX idx_doc_links_role ON doc_links(link_role);
CREATE INDEX idx_doc_link_sources_scope ON doc_link_sources(scope_type, scope_key);
CREATE INDEX idx_doc_link_sources_rel_path ON doc_link_sources(rel_path);
"""


def _readonly_sqlite_uri(db_path: PurePath) -> str:
  """Builds an RFC 8089 SQLite read-only file URI for POSIX or Windows paths."""
  return f"{db_path.as_uri()}?mode=ro"


def open_doc_refs_db(
    db_path: Union[str, os.PathLike],
    *,
    readonly: bool = False,
) -> sqlite3.Connection:
  """Opens a SQLite connection to the doc-refs database with foreign keys enabled.

  Always executes ``PRAGMA foreign_keys = ON`` immediately after connecting
  (``SCAR-LANG-PYTHON-DB-0002``).

  Args:
    db_path: Path to the SQLite database file.
    readonly: When True, opens the database strictly read-only via SQLite URI.

  Returns:
    Configured ``sqlite3.Connection`` with ``sqlite3.Row`` row factory.
  """
  abs_path = Path(os.path.abspath(os.path.expanduser(os.fspath(db_path))))
  if readonly:
    conn = sqlite3.connect(_readonly_sqlite_uri(abs_path), uri=True)
  else:
    conn = sqlite3.connect(str(abs_path))
  conn.row_factory = sqlite3.Row
  conn.execute("PRAGMA foreign_keys = ON")
  return conn


def load_ledger(ledger_path: Union[str, os.PathLike]) -> LedgerState:
  """Loads and validates the canonical JSON documentation reference ledger.

  Args:
    ledger_path: Path to the JSON ledger file.

  Returns:
    Immutable ``LedgerState`` containing schema version, links, and sources.

  Raises:
    DocRefError: If the ledger file does not exist or contains invalid JSON.
  """
  path = Path(os.path.abspath(os.path.expanduser(os.fspath(ledger_path))))
  if not path.is_file():
    raise DocRefError(
        f"Documentation reference ledger not found at '{path}'. Run 'scripts/doc_refs.py sync' first."
    )
  try:
    raw = json.loads(path.read_text(encoding="utf-8"))
  except (OSError, ValueError) as exc:
    raise DocRefError(f"Failed to parse ledger '{path}': {exc}") from exc

  if not isinstance(raw, Mapping):
    raise DocRefError(f"Ledger '{path}' must be a JSON object.")
  raw_links = raw.get("links")
  raw_sources = raw.get("sources")
  if not isinstance(raw_links, Mapping) or not isinstance(raw_sources, list):
    raise DocRefError(f"Ledger '{path}' must define object 'links' and list 'sources'.")

  links: Dict[str, DocLinkRecord] = {}
  for url_key in sorted(raw_links.keys()):
    item = raw_links[url_key]
    if not isinstance(item, Mapping):
      raise DocRefError(f"Ledger link entry for '{url_key}' must be a JSON object.")
    merged = dict(item)
    merged.setdefault("url", str(url_key))
    record = DocLinkRecord.from_dict(merged)
    links[record.url] = record

  sources: List[DocLinkSourceRecord] = []
  for idx, item in enumerate(raw_sources):
    if not isinstance(item, Mapping):
      raise DocRefError(f"Ledger source entry at index {idx} must be a JSON object.")
    sources.append(DocLinkSourceRecord.from_dict(item))
  sources.sort(key=lambda s: (s.url, s.rel_path))

  version = int(raw.get("schema_version") or SCHEMA_VERSION)
  return LedgerState(
      schema_version=version,
      links=links,
      sources=tuple(sources),
  )


def save_ledger(
    ledger_path: Union[str, os.PathLike],
    links: Mapping[str, DocLinkRecord],
    sources: Sequence[DocLinkSourceRecord],
) -> Path:
  """Atomically writes a deterministic sorted JSON documentation reference ledger.

  Args:
    ledger_path: Destination JSON ledger file path.
    links: Mapping of URL string to ``DocLinkRecord``.
    sources: Sequence of ``DocLinkSourceRecord`` lineage entries.

  Returns:
    Resolved destination ``Path``.
  """
  path = Path(os.path.abspath(os.path.expanduser(os.fspath(ledger_path))))
  sorted_links = {url: links[url].to_dict() for url in sorted(links.keys())}
  sorted_sources = [
      src.to_dict() for src in sorted(sources, key=lambda s: (s.url, s.rel_path))
  ]
  payload = {
      "schema_version": SCHEMA_VERSION,
      "links": sorted_links,
      "sources": sorted_sources,
  }
  path.parent.mkdir(parents=True, exist_ok=True)
  atomic_write_text(
      str(path),
      json.dumps(payload, indent=2, sort_keys=False) + "\n",
      prefix=".tmp_doc_refs_",
      suffix=".json",
  )
  return path


def _link_row_tuple(record: DocLinkRecord) -> Tuple[Any, ...]:
  """Converts a ``DocLinkRecord`` to its canonical SQLite column tuple."""
  return (
      record.url,
      json.dumps(list(record.scope_types), separators=(",", ":")),
      json.dumps(list(record.scope_keys), separators=(",", ":")),
      record.link_role,
      record.license,
      record.http_status,
      record.final_url,
      1 if record.redirected else 0,
      record.etag,
      record.content_sha256,
      record.source_last_modified,
      record.content_changed_detected_at,
      record.last_checked_at,
      record.last_incorporated_at,
      record.lifecycle_status,
      record.previous_lifecycle_status,
      record.lifecycle_transition,
      record.lifecycle_detail,
      record.status,
  )


def _source_row_tuple(record: DocLinkSourceRecord) -> Tuple[Any, ...]:
  """Converts a ``DocLinkSourceRecord`` to its canonical SQLite column tuple."""
  return (
      record.url,
      record.rel_path,
      record.file_kind,
      record.scope_type,
      record.scope_key,
      record.link_role,
      record.reference_source,
  )


def _check_db_parity(ledger: LedgerState, db_path: Path) -> None:
  """Verifies 1-to-1 read-only parity between the JSON ledger and SQLite database."""
  if not db_path.is_file():
    raise DocRefError(
        f"SQLite database drift: '{db_path}' does not exist. Run 'scripts/doc_refs.py build-db'."
    )
  expected_links = [
      _link_row_tuple(ledger.links[url]) for url in sorted(ledger.links.keys())
  ]
  expected_sources = [
      _source_row_tuple(src)
      for src in sorted(ledger.sources, key=lambda s: (s.url, s.rel_path))
      if src.url in ledger.links
  ]
  try:
    with closing(open_doc_refs_db(db_path, readonly=True)) as conn:
      actual_links = [
          tuple(row)
          for row in conn.execute(
              """
              SELECT url, scope_types, scope_keys, link_role, license, http_status,
                     final_url, redirected, etag, content_sha256, source_last_modified,
                     content_changed_detected_at, last_checked_at, last_incorporated_at,
                     lifecycle_status, previous_lifecycle_status, lifecycle_transition,
                     lifecycle_detail, status
              FROM doc_links
              ORDER BY url ASC
              """
          ).fetchall()
      ]
      actual_sources = [
          tuple(row)
          for row in conn.execute(
              """
              SELECT url, rel_path, file_kind, scope_type, scope_key, link_role, reference_source
              FROM doc_link_sources
              ORDER BY url ASC, rel_path ASC
              """
          ).fetchall()
      ]
  except sqlite3.Error as exc:
    raise DocRefError(
        f"SQLite database drift: failed to inspect '{db_path}': {exc}"
    ) from exc

  if actual_links != expected_links or actual_sources != expected_sources:
    raise DocRefError(
        f"SQLite database drift detected between ledger and '{db_path}' "
        f"(expected {len(expected_links)} links / {len(expected_sources)} sources, "
        f"found {len(actual_links)} links / {len(actual_sources)} sources). "
        "Run 'scripts/doc_refs.py build-db' to rebuild."
    )


def build_doc_refs_db(
    ledger_path: Union[str, os.PathLike],
    db_path: Union[str, os.PathLike],
    *,
    check_only: bool = False,
) -> BuildDbResult:
  """Compiles the JSON ledger into a normalized two-table SQLite database atomically.

  Args:
    ledger_path: Path to the canonical JSON ledger file.
    db_path: Destination SQLite database file path.
    check_only: When True, opens ``db_path`` strictly read-only and verifies
      1-to-1 parity without modifying disk.

  Returns:
    ``BuildDbResult`` summarizing table counts and file paths.

  Raises:
    DocRefError: If the ledger is missing/invalid or ``check_only`` detects drift.
  """
  abs_ledger = Path(os.path.abspath(os.path.expanduser(os.fspath(ledger_path))))
  abs_db = Path(os.path.abspath(os.path.expanduser(os.fspath(db_path))))
  ledger = load_ledger(abs_ledger)

  if check_only:
    _check_db_parity(ledger, abs_db)
    return BuildDbResult(
        ledger_path=str(abs_ledger),
        db_path=str(abs_db),
        total_links=len(ledger.links),
        total_sources=len(ledger.sources),
        checked_only=True,
    )

  abs_db.parent.mkdir(parents=True, exist_ok=True)
  fd, tmp_name = tempfile.mkstemp(
      prefix=".tmp_doc_refs_",
      suffix=".db",
      dir=str(abs_db.parent),
  )
  os.close(fd)
  tmp_path = Path(tmp_name)
  try:
    with closing(open_doc_refs_db(tmp_path)) as conn:
      conn.executescript(_SCHEMA_DDL)
      conn.execute("PRAGMA foreign_keys = ON")
      link_rows = [
          _link_row_tuple(ledger.links[url]) for url in sorted(ledger.links.keys())
      ]
      source_rows = [
          _source_row_tuple(src)
          for src in sorted(ledger.sources, key=lambda s: (s.url, s.rel_path))
          if src.url in ledger.links
      ]
      conn.executemany(
          """
          INSERT INTO doc_links (
            url, scope_types, scope_keys, link_role, license, http_status,
            final_url, redirected, etag, content_sha256, source_last_modified,
            content_changed_detected_at, last_checked_at, last_incorporated_at,
            lifecycle_status, previous_lifecycle_status, lifecycle_transition,
            lifecycle_detail, status
          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
          """,
          link_rows,
      )
      conn.executemany(
          """
          INSERT INTO doc_link_sources (
            url, rel_path, file_kind, scope_type, scope_key, link_role, reference_source
          ) VALUES (?, ?, ?, ?, ?, ?, ?)
          """,
          source_rows,
      )
      conn.commit()
    os.replace(str(tmp_path), str(abs_db))
  except Exception:
    if tmp_path.exists():
      try:
        tmp_path.unlink()
      except OSError:
        pass
    raise

  return BuildDbResult(
      ledger_path=str(abs_ledger),
      db_path=str(abs_db),
      total_links=len(ledger.links),
      total_sources=len(ledger.sources),
      checked_only=False,
  )


def query_doc_refs(
    db_path: Union[str, os.PathLike],
    *,
    scope_type: Optional[str] = None,
    scope_key: Optional[str] = None,
    status: Optional[str] = None,
    link_role: Optional[str] = None,
    rel_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
  """Queries compiled documentation reference rows with parameterized SQL filters.

  Args:
    db_path: Path to the compiled SQLite database file.
    scope_type: Optional scope layer filter (``language``, ``framework``,
      ``app_mcp``, or ``compliance``).
    scope_key: Optional scope key filter (for example ``python`` or ``nist-ssdf``).
    status: Optional status filter (``OK``, ``CHANGED``, ``BROKEN``, ``STALE``,
      or ``UNCHECKED``).
    link_role: Optional link role filter.
    rel_path: Optional exact repository-relative derived file path filter.

  Returns:
    List of normalized dictionaries ordered by URL, each including ``affected_files``.

  Raises:
    DocRefError: If ``db_path`` does not exist or cannot be queried.
  """
  abs_db = Path(os.path.abspath(os.path.expanduser(os.fspath(db_path))))
  if not abs_db.is_file():
    raise DocRefError(
        f"SQLite database not found at '{abs_db}'. Run 'scripts/doc_refs.py build-db' first."
    )

  where_clauses: List[str] = []
  params: List[Any] = []
  source_sub_clauses: List[str] = []
  source_sub_params: List[Any] = []

  if status:
    where_clauses.append("l.status = ?")
    params.append(status)
  if link_role:
    where_clauses.append("l.link_role = ?")
    params.append(link_role)
  if scope_type:
    source_sub_clauses.append("s.scope_type = ?")
    source_sub_params.append(scope_type)
  if scope_key:
    source_sub_clauses.append("s.scope_key = ?")
    source_sub_params.append(scope_key)
  if rel_path:
    source_sub_clauses.append("s.rel_path = ?")
    source_sub_params.append(rel_path)

  if source_sub_clauses:
    sub_sql = " AND ".join(source_sub_clauses)
    where_clauses.append(
        f"EXISTS (SELECT 1 FROM doc_link_sources s WHERE s.url = l.url AND {sub_sql})"
    )
    params.extend(source_sub_params)

  sql = "SELECT l.* FROM doc_links l"
  if where_clauses:
    sql += " WHERE " + " AND ".join(where_clauses)
  sql += " ORDER BY l.url ASC"

  results: List[Dict[str, Any]] = []
  try:
    with closing(open_doc_refs_db(abs_db, readonly=True)) as conn:
      link_rows = conn.execute(sql, params).fetchall()
      urls = [str(row["url"]) for row in link_rows]
      files_by_url: Dict[str, List[str]] = {url: [] for url in urls}
      if urls:
        chunk_size = 500
        for idx in range(0, len(urls), chunk_size):
          chunk = urls[idx : idx + chunk_size]
          placeholders = ",".join("?" for _ in chunk)
          src_rows = conn.execute(
              f"SELECT url, rel_path FROM doc_link_sources WHERE url IN ({placeholders}) ORDER BY rel_path ASC",
              chunk,
          ).fetchall()
          for srow in src_rows:
            files_by_url[str(srow["url"])].append(str(srow["rel_path"]))

      for row in link_rows:
        url = str(row["url"])
        results.append({
            "url": url,
            "scope_types": json.loads(row["scope_types"]),
            "scope_keys": json.loads(row["scope_keys"]),
            "link_role": row["link_role"],
            "license": row["license"],
            "http_status": row["http_status"],
            "final_url": row["final_url"],
            "redirected": bool(row["redirected"]),
            "etag": row["etag"],
            "content_sha256": row["content_sha256"],
            "source_last_modified": row["source_last_modified"],
            "content_changed_detected_at": row["content_changed_detected_at"],
            "last_checked_at": row["last_checked_at"],
            "last_incorporated_at": row["last_incorporated_at"],
            "lifecycle_status": row["lifecycle_status"],
            "previous_lifecycle_status": row["previous_lifecycle_status"],
            "lifecycle_transition": row["lifecycle_transition"],
            "lifecycle_detail": row["lifecycle_detail"],
            "status": row["status"],
            "affected_files": files_by_url.get(url, []),
        })
  except sqlite3.Error as exc:
    raise DocRefError(f"Failed to query SQLite database '{abs_db}': {exc}") from exc

  return results


def _normalize_utc_now(today_iso: Optional[str]) -> str:
  """Resolves an optional ISO-8601 date/timestamp override into canonical UTC ISO-8601."""
  if today_iso is None:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
  cleaned = today_iso.strip()
  candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
  try:
    if "T" in candidate or " " in candidate:
      dt = datetime.fromisoformat(candidate)
      utc_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
      return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    parsed_date = parse_iso_utc_date(cleaned)
    if parsed_date is not None:
      return f"{parsed_date.isoformat()}T00:00:00Z"
  except ValueError:
    pass
  raise DocRefError(
      f"Option '--today' must be a valid ISO-8601 date or timestamp, got {today_iso!r}."
  )


def mark_doc_refs_incorporated(
    ledger_path: Union[str, os.PathLike],
    urls: Sequence[str],
    *,
    db_path: Optional[Union[str, os.PathLike]] = None,
    today_iso: Optional[str] = None,
) -> MarkIncorporatedResult:
  """Stamps ``last_incorporated_at`` on reviewed URLs and acknowledges change alerts.

  Args:
    ledger_path: Path to the canonical JSON ledger file.
    urls: Non-empty sequence of documentation URLs to mark as incorporated.
    db_path: Optional SQLite DB path to rebuild automatically when present.
    today_iso: Optional ISO-8601 UTC date or timestamp override.

  Returns:
    ``MarkIncorporatedResult`` detailing updated URLs and timestamp.

  Raises:
    DocRefError: If ``urls`` is empty, any URL is absent from the ledger, or
      ``today_iso`` is invalid.
  """
  if not urls:
    raise DocRefError("At least one URL is required for 'mark-incorporated'.")

  abs_ledger = Path(os.path.abspath(os.path.expanduser(os.fspath(ledger_path))))
  ledger = load_ledger(abs_ledger)
  stamp = _normalize_utc_now(today_iso)

  cleaned_urls: List[str] = []
  missing: List[str] = []
  for raw in urls:
    url = str(raw).strip()
    if not url or url not in ledger.links:
      missing.append(url or repr(raw))
    elif url not in cleaned_urls:
      cleaned_urls.append(url)
  if missing:
    raise DocRefError(
        "Unknown documentation URL(s) not found in ledger: " + ", ".join(missing)
    )

  updated_links: Dict[str, DocLinkRecord] = dict(ledger.links)
  for url in cleaned_urls:
    rec = updated_links[url]
    healthy_http = rec.http_status is None or (0 < rec.http_status < 400)
    next_status = "OK" if (rec.status == "CHANGED" and healthy_http) else rec.status
    updated_links[url] = DocLinkRecord(
        url=rec.url,
        scope_types=rec.scope_types,
        scope_keys=rec.scope_keys,
        link_role=rec.link_role,
        license=rec.license,
        http_status=rec.http_status,
        final_url=rec.final_url,
        redirected=rec.redirected,
        etag=rec.etag,
        content_sha256=rec.content_sha256,
        source_last_modified=rec.source_last_modified,
        content_changed_detected_at=rec.content_changed_detected_at,
        last_checked_at=rec.last_checked_at,
        last_incorporated_at=stamp,
        lifecycle_status=rec.lifecycle_status,
        previous_lifecycle_status=rec.lifecycle_status or rec.previous_lifecycle_status,
        lifecycle_transition=None,
        lifecycle_detail=None,
        status=next_status,
    )

  save_ledger(abs_ledger, updated_links, ledger.sources)
  if db_path is not None:
    abs_db = Path(os.path.abspath(os.path.expanduser(os.fspath(db_path))))
    if abs_db.is_file():
      build_doc_refs_db(abs_ledger, abs_db)

  return MarkIncorporatedResult(
      ledger_path=str(abs_ledger),
      updated_urls=tuple(cleaned_urls),
      incorporated_at=stamp,
  )

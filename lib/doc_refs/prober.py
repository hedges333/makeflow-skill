"""Zero-LLM upstream HTTP/GitHub prober and HTML metadata extractor (GH-830)."""

from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
import hashlib
import http.client
from html.parser import HTMLParser
import json
import logging
import math
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union
from urllib.parse import quote, urlparse

from lib.doc_refs.models import (
    VALID_SCOPE_TYPES,
    CheckSummary,
    DocLinkRecord,
    DocRefError,
)
from lib.doc_refs.store import build_doc_refs_db, load_ledger, save_ledger
from lib.packs.freshness import (
    HttpResponse,
    HttpTransport,
    default_http_transport,
    parse_iso_utc_date,
    validate_http_url,
)

_GITHUB_API_HOST = "api.github.com"
_USER_AGENT = "makeflow-doc-refs/1.0"
_MAX_HTML_PARSE_BYTES = 512 * 1024
_LOGGER = logging.getLogger(__name__)
_TRANSPORT_ERRORS = (OSError, http.client.HTTPException, ValueError)
_STANDARDS_ROLES = frozenset({"normative", "revision_watch", "companion_profile"})

_META_MODIFIED_KEYS = frozenset({
    "article:modified_time",
    "og:updated_time",
    "last-modified",
    "dcterms.modified",
    "dc.date.modified",
})

_META_STATUS_KEYS = frozenset({
    "status",
    "document-status",
    "citation_status",
    "dcterms.status",
})

_HEADING_TAGS = frozenset({"title", "h1", "h2", "h3", "h4"})
_SKIP_TEXT_TAGS = frozenset({"script", "style"})

_SUPERSEDED_RE = re.compile(r"(superseded\s+by\b[^.<\n]{0,120})", re.IGNORECASE)
_OBSOLETED_RE = re.compile(r"(obsoleted\s+by\b[^.<\n]{0,120})", re.IGNORECASE)
_WITHDRAWN_RE = re.compile(r"(\bwithdrawn\b[^.<\n]{0,80})", re.IGNORECASE)
_IPD_RE = re.compile(r"\binitial\s+public\s+draft\b", re.IGNORECASE)
_FPD_RE = re.compile(r"\bfinal\s+public\s+draft\b", re.IGNORECASE)
_STATUS_FINAL_RE = re.compile(
    r"(?:\bstatus\s*:\s*final\b|\bversion\s+[0-9.]+\s+final\b|\bfinal\s+publication\b)",
    re.IGNORECASE,
)
_HEADING_FINAL_RE = re.compile(r"\bfinal\b", re.IGNORECASE)
_FINAL_PATH_RE = re.compile(r"/(?:final|release|published)(?:/|$)", re.IGNORECASE)


def _format_utc_iso(dt: datetime) -> str:
  """Formats a datetime as canonical UTC ISO-8601 ``YYYY-MM-DDTHH:MM:SSZ``."""
  if dt.tzinfo is None:
    utc_dt = dt.replace(tzinfo=timezone.utc)
  else:
    utc_dt = dt.astimezone(timezone.utc)
  return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_http_date(raw_iso: Optional[str]) -> Optional[str]:
  """Formats a stored ISO-8601 UTC timestamp into RFC 9110 IMF-fixdate HTTP-date."""
  if not raw_iso or not isinstance(raw_iso, str):
    return None
  cleaned = raw_iso.strip()
  if not cleaned:
    return None
  candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
  try:
    dt = datetime.fromisoformat(candidate)
  except ValueError:
    return None
  utc_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
  return format_datetime(utc_dt, usegmt=True)


def _normalize_timestamp(raw_value: Optional[str]) -> Optional[str]:
  """Normalizes an ISO-8601 or RFC-2822 HTTP date string into UTC ISO-8601."""
  if not raw_value or not isinstance(raw_value, str):
    return None
  cleaned = raw_value.strip()
  if not cleaned:
    return None

  # Try ISO-8601 date or datetime first
  iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
  try:
    if "T" in iso_candidate or " " in iso_candidate:
      dt = datetime.fromisoformat(iso_candidate)
      return _format_utc_iso(dt)
    parsed_date = parse_iso_utc_date(cleaned)
    if parsed_date is not None:
      return f"{parsed_date.isoformat()}T00:00:00Z"
  except ValueError:
    pass

  # Fallback to HTTP RFC 2822 / IMF-fixdate header format
  try:
    dt = parsedate_to_datetime(cleaned)
    return _format_utc_iso(dt)
  except (TypeError, ValueError, IndexError):
    return None


def _parse_github_target(url: str) -> Optional[Tuple[str, str, Optional[str], Optional[str]]]:
  """Parses a GitHub repo or file/tree URL into ``(owner, repo, ref, path)``."""
  parsed = urlparse(url)
  host = (parsed.hostname or "").lower()
  if host not in ("github.com", "www.github.com"):
    return None
  parts = [part for part in parsed.path.split("/") if part]
  if len(parts) < 2:
    return None
  owner, repo = parts[0], parts[1]
  if repo.endswith(".git"):
    repo = repo[:-4]
  if not owner or not repo:
    return None
  if len(parts) == 2:
    return (owner, repo, None, None)
  if len(parts) >= 5 and parts[2] in ("blob", "tree"):
    ref = parts[3]
    rel_path = "/".join(parts[4:])
    return (owner, repo, ref, rel_path)
  return None


class _MetadataHtmlParser(HTMLParser):
  """Bounded stdlib HTMLParser extracting modification dates and lifecycle hints."""

  def __init__(self) -> None:
    super().__init__(convert_charrefs=True)
    self.meta_modified: Optional[str] = None
    self.meta_status: List[str] = []
    self.jsonld_blocks: List[str] = []
    self.time_datetimes: List[str] = []
    self.heading_texts: List[str] = []
    self.body_chunks: List[str] = []
    self._in_jsonld = False
    self._jsonld_buf: List[str] = []
    self._skip_depth = 0
    self._heading_depth = 0
    self._heading_buf: List[str] = []

  def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
    tag_l = tag.lower()
    attr_map = {str(k).lower(): (v or "") for k, v in attrs}
    if tag_l == "meta":
      key = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
      content = attr_map.get("content", "").strip()
      if key in _META_MODIFIED_KEYS and content and self.meta_modified is None:
        self.meta_modified = content
      elif key in _META_STATUS_KEYS and content:
        self.meta_status.append(content)
    elif tag_l == "script":
      self._skip_depth += 1
      script_type = attr_map.get("type", "").strip().lower().split(";")[0].strip()
      if script_type == "application/ld+json":
        self._in_jsonld = True
        self._jsonld_buf = []
    elif tag_l == "style":
      self._skip_depth += 1
    elif tag_l == "time":
      dt_val = attr_map.get("datetime", "").strip()
      if dt_val:
        self.time_datetimes.append(dt_val)
    elif tag_l in _HEADING_TAGS:
      self._heading_depth += 1
      self._heading_buf = []

  def handle_endtag(self, tag: str) -> None:
    tag_l = tag.lower()
    if tag_l == "script":
      if self._in_jsonld:
        self._in_jsonld = False
        text = "".join(self._jsonld_buf).strip()
        if text:
          self.jsonld_blocks.append(text)
        self._jsonld_buf = []
      if self._skip_depth > 0:
        self._skip_depth -= 1
    elif tag_l == "style":
      if self._skip_depth > 0:
        self._skip_depth -= 1
    elif tag_l in _HEADING_TAGS and self._heading_depth > 0:
      self._heading_depth -= 1
      heading = " ".join("".join(self._heading_buf).split())
      if heading:
        self.heading_texts.append(heading)
      self._heading_buf = []

  def handle_data(self, data: str) -> None:
    if self._in_jsonld:
      self._jsonld_buf.append(data)
    if self._skip_depth > 0:
      return
    if self._heading_depth > 0:
      self._heading_buf.append(data)
    cleaned = " ".join(data.split())
    if cleaned:
      self.body_chunks.append(cleaned)


def _find_jsonld_date_modified(obj: Any) -> Optional[str]:
  """Recursively searches parsed JSON-LD nodes for ``dateModified``."""
  if isinstance(obj, Mapping):
    val = obj.get("dateModified")
    if isinstance(val, str) and val.strip():
      return val.strip()
    graph = obj.get("@graph")
    if graph is not None:
      found = _find_jsonld_date_modified(graph)
      if found:
        return found
    for child in obj.values():
      if isinstance(child, (Mapping, list)):
        found = _find_jsonld_date_modified(child)
        if found:
          return found
  elif isinstance(obj, list):
    for item in obj:
      found = _find_jsonld_date_modified(item)
      if found:
        return found
  return None


def _parse_html_metadata(body: bytes) -> Optional[_MetadataHtmlParser]:
  """Parses bounded HTML bytes via stdlib HTMLParser without raising on malformed markup."""
  if not body:
    return None
  text = body[:_MAX_HTML_PARSE_BYTES].decode("utf-8", errors="replace")
  parser = _MetadataHtmlParser()
  try:
    parser.feed(text)
    parser.close()
  except (ValueError, AssertionError) as exc:
    _LOGGER.debug("Skipping malformed HTML metadata payload: %s", exc)
    return None
  return parser


def extract_html_modified_date(body: bytes) -> Optional[str]:
  """Extracts an upstream modification date from bounded HTML metadata.

  Priority order: ``article:modified_time`` (or modified ``<meta>`` tags),
  JSON-LD ``dateModified``, and ``<time datetime="...">``.

  Args:
    body: Raw HTTP response bytes.

  Returns:
    Normalized UTC ISO-8601 timestamp string, or ``None`` when unavailable.
  """
  parser = _parse_html_metadata(body)
  if parser is None:
    return None

  if parser.meta_modified:
    normalized = _normalize_timestamp(parser.meta_modified)
    if normalized:
      return normalized

  for block in parser.jsonld_blocks:
    try:
      parsed = json.loads(block)
    except ValueError:
      continue
    found = _find_jsonld_date_modified(parsed)
    if found:
      normalized = _normalize_timestamp(found)
      if normalized:
        return normalized

  for dt_val in parser.time_datetimes:
    normalized = _normalize_timestamp(dt_val)
    if normalized:
      return normalized

  return None


def extract_html_lifecycle_status(
    body: bytes,
) -> Tuple[Optional[str], Optional[str]]:
  """Extracts standard-lifecycle status hints from bounded HTML metadata and headings.

  Recognizes ``Superseded by``, ``Obsoleted by``, ``Withdrawn``,
  ``Initial Public Draft``, ``Final Public Draft``, and ``Final`` markers.

  Args:
    body: Raw HTTP response bytes.

  Returns:
    Tuple of ``(lifecycle_status, detail_snippet)`` where either element may be ``None``.
  """
  parser = _parse_html_metadata(body)
  if parser is None:
    return None, None

  combined = "\n".join(parser.meta_status + parser.heading_texts + parser.body_chunks)
  if not combined.strip():
    return None, None

  sup_match = _SUPERSEDED_RE.search(combined)
  if sup_match:
    return "Superseded", " ".join(sup_match.group(1).split())

  obs_match = _OBSOLETED_RE.search(combined)
  if obs_match:
    return "Obsoleted", " ".join(obs_match.group(1).split())

  wd_match = _WITHDRAWN_RE.search(combined)
  if wd_match:
    return "Withdrawn", " ".join(wd_match.group(1).split())

  if _FPD_RE.search(combined):
    return "Final Public Draft", "Final Public Draft"

  if _IPD_RE.search(combined):
    return "Initial Public Draft", "Initial Public Draft"

  if _STATUS_FINAL_RE.search(combined):
    return "Final", "Final"

  for meta_or_heading in parser.meta_status + parser.heading_texts:
    if _HEADING_FINAL_RE.search(meta_or_heading):
      return "Final", meta_or_heading

  return None, None


def _is_canonical_redirect(orig_url: str, final_url: str) -> bool:
  """Returns True when ``final_url`` changes host or canonical path beyond trailing slash."""
  if not final_url:
    return False
  orig_parsed = urlparse(orig_url)
  final_parsed = urlparse(final_url)
  orig_host = (orig_parsed.hostname or "").lower()
  final_host = (final_parsed.hostname or "").lower()
  orig_path = (orig_parsed.path or "/").rstrip("/") or "/"
  final_path = (final_parsed.path or "/").rstrip("/") or "/"
  return (orig_host, orig_path) != (final_host, final_path)


def _probe_github_url(
    record: DocLinkRecord,
    target: Tuple[str, str, Optional[str], Optional[str]],
    *,
    http_client: HttpTransport,
    timeout_seconds: float,
    now_iso: str,
    github_token: Optional[str],
) -> DocLinkRecord:
  """Probes a GitHub repository or file URL via GitHub REST API."""
  owner, repo, ref, rel_path = target
  headers: Dict[str, str] = {
      "Accept": "application/vnd.github+json",
      "User-Agent": _USER_AGENT,
  }
  if github_token and github_token.strip():
    headers["Authorization"] = f"Bearer {github_token.strip()}"

  obs_status: int = 0
  obs_modified: Optional[str] = None
  obs_etag: Optional[str] = None
  obs_sha: Optional[str] = None

  if rel_path is not None and ref is not None:
    enc_path = quote(rel_path, safe="/")
    enc_ref = quote(ref, safe="")
    api_url = (
        f"https://{_GITHUB_API_HOST}/repos/{owner}/{repo}/commits"
        f"?path={enc_path}&sha={enc_ref}&per_page=1"
    )
    try:
      resp = http_client("GET", api_url, headers, timeout_seconds)
    except _TRANSPORT_ERRORS as exc:
      _LOGGER.debug("GitHub file commits probe failed for %s: %s", record.url, exc)
      return _mark_broken(record, http_status=0, now_iso=now_iso)
    obs_status = resp.status_code
    obs_etag = resp.header("ETag")
    if resp.status_code != 200:
      return _mark_broken(record, http_status=resp.status_code, now_iso=now_iso)
    obs_sha = hashlib.sha256(resp.body).hexdigest()
    try:
      payload = json.loads(resp.body.decode("utf-8", errors="replace"))
    except ValueError:
      payload = None
    if isinstance(payload, list) and payload and isinstance(payload[0], Mapping):
      commit_obj = payload[0].get("commit")
      if isinstance(commit_obj, Mapping):
        committer = commit_obj.get("committer") or commit_obj.get("author")
        if isinstance(committer, Mapping):
          obs_modified = _normalize_timestamp(committer.get("date"))
  else:
    rel_url = f"https://{_GITHUB_API_HOST}/repos/{owner}/{repo}/releases/latest"
    try:
      resp = http_client("GET", rel_url, headers, timeout_seconds)
    except _TRANSPORT_ERRORS as exc:
      _LOGGER.debug("GitHub releases probe failed for %s: %s", record.url, exc)
      return _mark_broken(record, http_status=0, now_iso=now_iso)
    obs_status = resp.status_code
    obs_etag = resp.header("ETag")
    if resp.status_code == 200:
      obs_sha = hashlib.sha256(resp.body).hexdigest()
      try:
        data = json.loads(resp.body.decode("utf-8", errors="replace"))
      except ValueError:
        data = None
      if isinstance(data, Mapping):
        obs_modified = _normalize_timestamp(
            data.get("published_at") or data.get("created_at")
        )
    elif resp.status_code == 404:
      commits_url = f"https://{_GITHUB_API_HOST}/repos/{owner}/{repo}/commits?per_page=1"
      try:
        c_resp = http_client("GET", commits_url, headers, timeout_seconds)
      except _TRANSPORT_ERRORS as exc:
        _LOGGER.debug("GitHub commits fallback probe failed for %s: %s", record.url, exc)
        return _mark_broken(record, http_status=0, now_iso=now_iso)
      obs_status = c_resp.status_code
      obs_etag = c_resp.header("ETag") or obs_etag
      if c_resp.status_code != 200:
        return _mark_broken(record, http_status=c_resp.status_code, now_iso=now_iso)
      obs_sha = hashlib.sha256(c_resp.body).hexdigest()
      try:
        c_data = json.loads(c_resp.body.decode("utf-8", errors="replace"))
      except ValueError:
        c_data = None
      if isinstance(c_data, list) and c_data and isinstance(c_data[0], Mapping):
        commit_obj = c_data[0].get("commit")
        if isinstance(commit_obj, Mapping):
          committer = commit_obj.get("committer") or commit_obj.get("author")
          if isinstance(committer, Mapping):
            obs_modified = _normalize_timestamp(committer.get("date"))
    else:
      return _mark_broken(record, http_status=resp.status_code, now_iso=now_iso)

  return _finalize_probe_record(
      record,
      http_status=obs_status,
      final_url=record.url,
      obs_etag=obs_etag,
      obs_sha=obs_sha,
      obs_modified=obs_modified,
      body=b"",
      now_iso=now_iso,
  )


def _mark_broken(
    record: DocLinkRecord,
    *,
    http_status: int,
    now_iso: str,
    final_url: Optional[str] = None,
) -> DocLinkRecord:
  """Returns an updated ``DocLinkRecord`` classified as ``BROKEN``."""
  return DocLinkRecord(
      url=record.url,
      scope_types=record.scope_types,
      scope_keys=record.scope_keys,
      link_role=record.link_role,
      license=record.license,
      http_status=http_status,
      final_url=final_url or record.final_url,
      redirected=record.redirected,
      etag=record.etag,
      content_sha256=record.content_sha256,
      source_last_modified=record.source_last_modified,
      content_changed_detected_at=record.content_changed_detected_at,
      last_checked_at=now_iso,
      last_incorporated_at=record.last_incorporated_at,
      lifecycle_status=record.lifecycle_status,
      previous_lifecycle_status=record.previous_lifecycle_status,
      lifecycle_transition=record.lifecycle_transition,
      lifecycle_detail=record.lifecycle_detail,
      status="BROKEN",
  )


def _finalize_probe_record(
    record: DocLinkRecord,
    *,
    http_status: int,
    final_url: str,
    obs_etag: Optional[str],
    obs_sha: Optional[str],
    obs_modified: Optional[str],
    body: bytes,
    now_iso: str,
) -> DocLinkRecord:
  """Evaluates drift, redirects, lifecycle transitions, and status after a successful probe."""
  resolved_final = final_url or record.url
  redirected = _is_canonical_redirect(record.url, resolved_final)

  obs_lifecycle, obs_lifecycle_detail = (
      extract_html_lifecycle_status(body)
      if (body and record.link_role in _STANDARDS_ROLES)
      else (None, None)
  )
  eff_lifecycle = obs_lifecycle if obs_lifecycle is not None else record.lifecycle_status
  prev_lifecycle = record.previous_lifecycle_status
  if (
      obs_lifecycle is not None
      and record.lifecycle_status is not None
      and obs_lifecycle != record.lifecycle_status
  ):
    prev_lifecycle = record.lifecycle_status

  transition: Optional[str] = record.lifecycle_transition
  detail: Optional[str] = record.lifecycle_detail

  if obs_lifecycle in ("Superseded", "Obsoleted", "Withdrawn"):
    transition = "revision_available"
    detail = obs_lifecycle_detail or f"Standard marked as {obs_lifecycle}"
  elif redirected and record.link_role == "revision_watch" and (
      _FINAL_PATH_RE.search(urlparse(resolved_final).path or "")
      or obs_lifecycle == "Final"
  ):
    transition = "revision_available"
    detail = f"Revision-watch URL redirected to canonical final path: {resolved_final}"
  elif redirected and record.link_role in ("normative", "companion_profile"):
    transition = "revision_available"
    detail = f"Normative URL redirected to new canonical path: {resolved_final}"
  elif record.link_role == "revision_watch" and obs_lifecycle == "Final":
    transition = "revision_available"
    detail = obs_lifecycle_detail or "Watched draft reached Final status"
  elif (
      obs_lifecycle is not None
      and record.lifecycle_status is not None
      and obs_lifecycle != record.lifecycle_status
  ):
    transition = "status_changed"
    detail = (
        f"Lifecycle status changed from '{record.lifecycle_status}' to '{obs_lifecycle}'"
    )
  elif redirected and record.final_url and _is_canonical_redirect(record.final_url, resolved_final):
    transition = "status_changed"
    detail = f"Canonical destination changed to {resolved_final}"

  had_baseline = record.last_checked_at is not None
  changed = transition is not None
  if had_baseline:
    if obs_etag and record.etag and obs_etag != record.etag:
      changed = True
    if obs_sha and record.content_sha256 and obs_sha != record.content_sha256:
      changed = True
    if obs_modified and record.source_last_modified and obs_modified != record.source_last_modified:
      changed = True
    if redirected and record.final_url and _is_canonical_redirect(record.final_url, resolved_final):
      changed = True

  if obs_modified and record.last_incorporated_at and obs_modified > record.last_incorporated_at:
    changed = True

  eff_etag = obs_etag if obs_etag is not None else record.etag
  eff_sha = obs_sha if obs_sha is not None else record.content_sha256
  eff_modified = obs_modified if obs_modified is not None else record.source_last_modified

  if changed:
    stale_detected = (
        record.content_changed_detected_at is None
        or record.status != "CHANGED"
        or (
            record.last_incorporated_at is not None
            and record.content_changed_detected_at <= record.last_incorporated_at
        )
    )
    detected_at = now_iso if stale_detected else record.content_changed_detected_at
    status = "CHANGED"
  elif record.status == "CHANGED" and (
      record.last_incorporated_at is None
      or (
          record.content_changed_detected_at is not None
          and record.content_changed_detected_at > record.last_incorporated_at
      )
  ):
    detected_at = record.content_changed_detected_at
    status = "CHANGED"
  else:
    detected_at = record.content_changed_detected_at
    status = "OK"

  return DocLinkRecord(
      url=record.url,
      scope_types=record.scope_types,
      scope_keys=record.scope_keys,
      link_role=record.link_role,
      license=record.license,
      http_status=http_status,
      final_url=resolved_final,
      redirected=redirected,
      etag=eff_etag,
      content_sha256=eff_sha,
      source_last_modified=eff_modified,
      content_changed_detected_at=detected_at,
      last_checked_at=now_iso,
      last_incorporated_at=record.last_incorporated_at,
      lifecycle_status=eff_lifecycle,
      previous_lifecycle_status=prev_lifecycle,
      lifecycle_transition=transition,
      lifecycle_detail=detail,
      status=status,
  )


def _probe_http_url(
    record: DocLinkRecord,
    *,
    http_client: HttpTransport,
    timeout_seconds: float,
    now_iso: str,
) -> DocLinkRecord:
  """Probes a general HTTP/HTTPS documentation URL via HEAD/GET, HTML metadata, and SHA-256."""
  base_headers: Dict[str, str] = {"User-Agent": _USER_AGENT}
  cond_headers = dict(base_headers)
  if record.etag:
    cond_headers["If-None-Match"] = record.etag
  http_ims = _format_http_date(record.source_last_modified)
  if http_ims:
    cond_headers["If-Modified-Since"] = http_ims

  try:
    head_resp: HttpResponse = http_client("HEAD", record.url, cond_headers, timeout_seconds)
  except _TRANSPORT_ERRORS as exc:
    _LOGGER.debug("HTTP HEAD probe failed for %s: %s", record.url, exc)
    return _mark_broken(record, http_status=0, now_iso=now_iso)

  if head_resp.status_code == 304:
    return _finalize_probe_record(
        record,
        http_status=304,
        final_url=head_resp.final_url or record.url,
        obs_etag=head_resp.header("ETag") or record.etag,
        obs_sha=record.content_sha256,
        obs_modified=_normalize_timestamp(head_resp.header("Last-Modified"))
        or record.source_last_modified,
        body=b"",
        now_iso=now_iso,
    )

  if head_resp.status_code >= 400 and head_resp.status_code not in (405, 501):
    return _mark_broken(
        record,
        http_status=head_resp.status_code,
        now_iso=now_iso,
        final_url=head_resp.final_url or record.url,
    )

  obs_etag = head_resp.header("ETag")
  obs_modified = _normalize_timestamp(head_resp.header("Last-Modified"))
  obs_status = head_resp.status_code
  final_url = head_resp.final_url or record.url
  obs_sha: Optional[str] = None
  body = b""

  need_get = (
      head_resp.status_code in (405, 501)
      or obs_modified is None
      or record.content_sha256 is not None
      or obs_etag is None
      or record.link_role in ("normative", "revision_watch", "companion_profile")
  )

  if need_get:
    try:
      get_resp = http_client("GET", record.url, base_headers, timeout_seconds)
    except _TRANSPORT_ERRORS as exc:
      _LOGGER.debug("HTTP GET probe failed for %s: %s", record.url, exc)
      return _mark_broken(record, http_status=0, now_iso=now_iso)
    obs_status = get_resp.status_code
    final_url = get_resp.final_url or final_url
    if get_resp.status_code >= 400:
      return _mark_broken(
          record,
          http_status=get_resp.status_code,
          now_iso=now_iso,
          final_url=final_url,
      )
    body = get_resp.body
    obs_etag = get_resp.header("ETag") or obs_etag
    obs_modified = _normalize_timestamp(get_resp.header("Last-Modified")) or obs_modified
    if obs_modified is None and body:
      obs_modified = extract_html_modified_date(body)
    obs_sha = hashlib.sha256(body).hexdigest()

  return _finalize_probe_record(
      record,
      http_status=obs_status,
      final_url=final_url,
      obs_etag=obs_etag,
      obs_sha=obs_sha,
      obs_modified=obs_modified,
      body=body,
      now_iso=now_iso,
  )


def _probe_single_record(
    record: DocLinkRecord,
    *,
    http_client: HttpTransport,
    timeout_seconds: float,
    now_iso: str,
    github_token: Optional[str],
) -> DocLinkRecord:
  """Dispatches one ``DocLinkRecord`` to the GitHub API or general HTTP prober."""
  try:
    validate_http_url(record.url)
  except ValueError:
    return _mark_broken(record, http_status=0, now_iso=now_iso)

  gh_target = _parse_github_target(record.url)
  if gh_target is not None:
    return _probe_github_url(
        record,
        gh_target,
        http_client=http_client,
        timeout_seconds=timeout_seconds,
        now_iso=now_iso,
        github_token=github_token,
    )
  return _probe_http_url(
      record,
      http_client=http_client,
      timeout_seconds=timeout_seconds,
      now_iso=now_iso,
  )


def check_doc_references(
    ledger_path: Union[str, os.PathLike],
    *,
    db_path: Optional[Union[str, os.PathLike]] = None,
    scope_type: Optional[str] = None,
    scope_key: Optional[str] = None,
    stale_days: int = 90,
    force: bool = False,
    http_client: Optional[HttpTransport] = None,
    today_iso: Optional[str] = None,
    timeout_seconds: float = 15.0,
    github_token: Optional[str] = None,
) -> CheckSummary:
  """Probes upstream documentation URLs with zero LLM calls and updates the ledger.

  Args:
    ledger_path: Path to the canonical JSON ledger file.
    db_path: Optional SQLite DB path to rebuild automatically when present.
    scope_type: Optional scope filter (``language``, ``framework``, ``app_mcp``,
      or ``compliance``).
    scope_key: Optional scope key filter (for example ``python`` or ``nist-ssdf``).
    stale_days: Re-check links whose ``last_checked_at`` is older than this many
      days (or unchecked), unless ``force=True``.
    force: When True, probes every matching URL regardless of ``stale_days``.
    http_client: Optional injected ``HttpTransport`` callable for hermetic tests.
    today_iso: Optional ISO-8601 UTC date or timestamp override.
    timeout_seconds: Finite positive per-request timeout budget in seconds.
    github_token: Optional GitHub API bearer token sent exclusively to
      ``api.github.com``.

  Returns:
    ``CheckSummary`` detailing probed, skipped, ok, changed, broken, and alert counts.

  Raises:
    DocRefError: If options or the ledger are invalid.
  """
  if scope_type is not None and scope_type not in VALID_SCOPE_TYPES:
    allowed = ", ".join(VALID_SCOPE_TYPES)
    raise DocRefError(f"Invalid '--scope' value '{scope_type}'. Expected one of: {allowed}.")
  if (
      isinstance(timeout_seconds, bool)
      or not isinstance(timeout_seconds, (int, float))
      or not math.isfinite(float(timeout_seconds))
      or float(timeout_seconds) <= 0.0
  ):
    raise DocRefError(
        f"Option '--timeout' must be a finite positive number, got {timeout_seconds!r}."
    )
  if isinstance(stale_days, bool) or not isinstance(stale_days, int) or stale_days < 0:
    raise DocRefError(
        f"Option '--stale-days' must be a non-negative integer, got {stale_days!r}."
    )

  if today_iso is not None:
    now_iso = _normalize_timestamp(today_iso)
    if now_iso is None:
      raise DocRefError(
          f"Option '--today' must be a valid ISO-8601 date or timestamp, got {today_iso!r}."
      )
  else:
    now_iso = _format_utc_iso(datetime.now(timezone.utc))
  today_date = parse_iso_utc_date(now_iso)
  assert today_date is not None

  eff_http = http_client if http_client is not None else default_http_transport
  if github_token is not None:
    eff_token: Optional[str] = github_token
  elif http_client is None:
    eff_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None
  else:
    eff_token = None

  abs_ledger = Path(os.path.abspath(os.path.expanduser(os.fspath(ledger_path))))
  ledger = load_ledger(abs_ledger)
  updated_links: Dict[str, DocLinkRecord] = dict(ledger.links)

  checked_count = 0
  skipped_count = 0
  ok_count = 0
  changed_count = 0
  broken_count = 0
  lifecycle_alerts = 0

  norm_key = scope_key.strip().lower() if scope_key else None

  for url in sorted(ledger.links.keys()):
    record = ledger.links[url]
    if scope_type is not None and scope_type not in record.scope_types:
      skipped_count += 1
      continue
    if norm_key is not None and norm_key not in record.scope_keys:
      skipped_count += 1
      continue
    if not force and record.last_checked_at is not None:
      last_date = parse_iso_utc_date(record.last_checked_at)
      if last_date is not None and (today_date - last_date).days < stale_days:
        skipped_count += 1
        continue

    probed = _probe_single_record(
        record,
        http_client=eff_http,
        timeout_seconds=float(timeout_seconds),
        now_iso=now_iso,
        github_token=eff_token,
    )
    updated_links[url] = probed
    checked_count += 1
    if probed.status == "BROKEN":
      broken_count += 1
    elif probed.status == "CHANGED":
      changed_count += 1
    else:
      ok_count += 1
    if probed.lifecycle_transition:
      lifecycle_alerts += 1

  save_ledger(abs_ledger, updated_links, ledger.sources)
  if db_path is not None:
    abs_db = Path(os.path.abspath(os.path.expanduser(os.fspath(db_path))))
    if abs_db.is_file():
      build_doc_refs_db(abs_ledger, abs_db)

  return CheckSummary(
      ledger_path=str(abs_ledger),
      checked_count=checked_count,
      skipped_count=skipped_count,
      ok_count=ok_count,
      changed_count=changed_count,
      broken_count=broken_count,
      lifecycle_alerts=lifecycle_alerts,
  )

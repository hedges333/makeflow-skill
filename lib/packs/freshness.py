"""Zero-LLM upstream watchlist freshness engine for Makeflow Scar Packs (GH-683).

Deterministically queries GitHub Releases/Commits APIs, HTTP ``HEAD``/``ETag``/
``Last-Modified``/SHA-256 doc endpoints, review cadence dates, and optional
local binary ``smoke_probes`` without invoking an LLM. Supports atomic
``--update-snapshot`` updates to ``pack.json`` and full dependency injection
for hermetic unit testing.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union
import urllib.error
import urllib.request
from urllib.parse import urlparse

from lib.active_state import atomic_write_text
from lib.packs.manifest import (
    PACK_MANIFEST_FILENAME,
    PackManifest,
    PackValidationError,
    WatchlistDoc,
    WatchlistRepo,
    WatchlistSmokeProbe,
    load_pack_manifest,
    validate_pack_manifest_dict,
)

_ALLOWED_HTTP_SCHEMES = frozenset({"http", "https"})
_GITHUB_API_HOST = "api.github.com"
_USER_AGENT = "makeflow-scar-pack-freshness/1.0"
_MAX_BODY_BYTES = 5 * 1024 * 1024
_PROBE_ENV_ALLOWLIST: Tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "TERM",
    "SYSTEMROOT",
    "COMSPEC",
)


@dataclass(frozen=True)
class HttpResponse:
  """Immutable HTTP response value returned by an ``HttpTransport`` callable.

  Attributes:
    status_code: Numeric HTTP status code (for example ``200``, ``304``, ``404``).
    headers: Mapping of HTTP response header names to values.
    body: Raw response payload bytes.
    final_url: Final resolved URL after redirects.
  """

  status_code: int
  headers: Mapping[str, str]
  body: bytes
  final_url: str = ""

  def header(self, name: str) -> Optional[str]:
    """Looks up an HTTP header value case-insensitively.

    Args:
      name: Header name to search for.

    Returns:
      Trimmed non-empty header value string, or ``None`` when absent.
    """
    target = name.lower()
    for key, val in self.headers.items():
      if str(key).lower() == target and isinstance(val, str) and val.strip():
        return val.strip()
    return None


@dataclass(frozen=True)
class ProbeExecutionResult:
  """Immutable execution record returned by a ``ProbeRunner`` callable.

  Attributes:
    exit_code: Integer exit code, or ``None`` when binary was not installed.
    stdout: Captured standard output text.
    stderr: Captured standard error text.
    missing_binary: True when ``probe.binary`` is not installed in ``PATH``.
    timed_out: True when probe execution exceeded the timeout budget.
  """

  exit_code: Optional[int]
  stdout: str
  stderr: str
  missing_binary: bool = False
  timed_out: bool = False


HttpTransport = Callable[[str, str, Mapping[str, str], float], HttpResponse]
ProbeRunner = Callable[[WatchlistSmokeProbe, float], ProbeExecutionResult]


@dataclass(frozen=True)
class RepoFreshnessStatus:
  """Freshness check result for one ``watchlist.upstream_repos`` entry.

  Attributes:
    repo: Repository slug (``owner/name``).
    status: One of ``UP_TO_DATE``, ``NEW_RELEASE``, ``NEW_COMMIT``,
      ``UNTRACKED_BASELINE``, or ``ERROR``.
    last_reviewed_tag: Stored tag from ``pack.json`` if present.
    latest_tag: Observed upstream tag when querying releases/tags.
    last_reviewed_commit: Stored commit SHA from ``pack.json`` if present.
    latest_commit: Observed upstream commit SHA when tracking a branch/commit.
    branch: Tracked branch name when configured.
    detail: Human-readable status detail.
  """

  repo: str
  status: str
  last_reviewed_tag: Optional[str] = None
  latest_tag: Optional[str] = None
  last_reviewed_commit: Optional[str] = None
  latest_commit: Optional[str] = None
  branch: Optional[str] = None
  detail: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this repository freshness record to a JSON dictionary.

    Returns:
      Dictionary describing stored vs observed upstream repository state.
    """
    payload: Dict[str, Any] = {
        "repo": self.repo,
        "status": self.status,
    }
    if self.last_reviewed_tag is not None:
      payload["lastReviewedTag"] = self.last_reviewed_tag
    if self.latest_tag is not None:
      payload["latestTag"] = self.latest_tag
    if self.last_reviewed_commit is not None:
      payload["lastReviewedCommit"] = self.last_reviewed_commit
    if self.latest_commit is not None:
      payload["latestCommit"] = self.latest_commit
    if self.branch is not None:
      payload["branch"] = self.branch
    if self.detail:
      payload["detail"] = self.detail
    return payload


@dataclass(frozen=True)
class DocFreshnessStatus:
  """Freshness check result for one ``watchlist.upstream_docs`` entry.

  Attributes:
    url: Watched HTTP/HTTPS documentation URL.
    status: One of ``UP_TO_DATE``, ``CHANGED``, ``UNTRACKED_BASELINE``, or ``ERROR``.
    stored_etag: Stored ``etag`` from ``pack.json``.
    observed_etag: Observed ``ETag`` header from upstream.
    stored_last_modified: Stored ``last_modified`` from ``pack.json``.
    observed_last_modified: Observed ``Last-Modified`` header from upstream.
    stored_sha256: Stored ``content_sha256`` from ``pack.json``.
    observed_sha256: Observed SHA-256 digest of fetched response body.
    detail: Human-readable status detail.
  """

  url: str
  status: str
  stored_etag: Optional[str] = None
  observed_etag: Optional[str] = None
  stored_last_modified: Optional[str] = None
  observed_last_modified: Optional[str] = None
  stored_sha256: Optional[str] = None
  observed_sha256: Optional[str] = None
  detail: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this documentation freshness record to a JSON dictionary.

    Returns:
      Dictionary describing stored vs observed upstream document state.
    """
    payload: Dict[str, Any] = {
        "url": self.url,
        "status": self.status,
    }
    if self.stored_etag is not None:
      payload["storedEtag"] = self.stored_etag
    if self.observed_etag is not None:
      payload["observedEtag"] = self.observed_etag
    if self.stored_last_modified is not None:
      payload["storedLastModified"] = self.stored_last_modified
    if self.observed_last_modified is not None:
      payload["observedLastModified"] = self.observed_last_modified
    if self.stored_sha256 is not None:
      payload["storedSha256"] = self.stored_sha256
    if self.observed_sha256 is not None:
      payload["observedSha256"] = self.observed_sha256
    if self.detail:
      payload["detail"] = self.detail
    return payload


@dataclass(frozen=True)
class ProbeFreshnessStatus:
  """Freshness check result for one local ``watchlist.smoke_probes`` entry.

  Attributes:
    id: Unique probe identifier from ``pack.json``.
    binary: Target bare executable name.
    status: One of ``PASSED``, ``FAILED``, or ``SKIPPED_MISSING_BINARY``.
    exit_code: Observed integer exit code, or ``None`` when skipped.
    detail: Human-readable status detail.
  """

  id: str
  binary: str
  status: str
  exit_code: Optional[int] = None
  detail: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this smoke probe record to a JSON dictionary.

    Returns:
      Dictionary with ``id``, ``binary``, ``status``, ``exitCode``, and ``detail``.
    """
    payload: Dict[str, Any] = {
        "id": self.id,
        "binary": self.binary,
        "status": self.status,
        "exitCode": self.exit_code,
    }
    if self.detail:
      payload["detail"] = self.detail
    return payload


@dataclass(frozen=True)
class PackFreshnessReport:
  """Aggregate zero-LLM freshness report for one Scar Pack.

  Attributes:
    pack_id: Canonical lowercase pack identifier.
    pack_dir: Resolved absolute directory path of the pack.
    has_watchlist: True when ``pack.json`` declares a ``watchlist`` block.
    fresh: True when pack is within cadence and has zero upstream drift, errors,
      or failing probes.
    stale: True when ``review_cadence_days`` is exceeded or ``last_verified_at``
      is missing while cadence is set.
    last_verified_at: Stored ``last_verified_at`` ISO string when present.
    review_cadence_days: Configured review cadence in days when present.
    days_since_verified: Integer days elapsed since ``last_verified_at``.
    repos: Tuple of ``RepoFreshnessStatus`` results.
    docs: Tuple of ``DocFreshnessStatus`` results.
    probes: Tuple of ``ProbeFreshnessStatus`` results.
    snapshot_updated: True when ``--update-snapshot`` updated ``pack.json``.
    errors: Tuple of top-level check errors.
  """

  pack_id: str
  pack_dir: str
  has_watchlist: bool
  fresh: bool
  stale: bool
  last_verified_at: Optional[str] = None
  review_cadence_days: Optional[int] = None
  days_since_verified: Optional[int] = None
  repos: Tuple[RepoFreshnessStatus, ...] = ()
  docs: Tuple[DocFreshnessStatus, ...] = ()
  probes: Tuple[ProbeFreshnessStatus, ...] = ()
  snapshot_updated: bool = False
  errors: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this pack freshness report to a canonical JSON dictionary.

    Returns:
      Dictionary summarizing cadence staleness, repos, docs, probes, and errors.
    """
    return {
        "id": self.pack_id,
        "packDir": self.pack_dir,
        "hasWatchlist": self.has_watchlist,
        "fresh": self.fresh,
        "stale": self.stale,
        "lastVerifiedAt": self.last_verified_at,
        "reviewCadenceDays": self.review_cadence_days,
        "daysSinceVerified": self.days_since_verified,
        "repos": [r.to_dict() for r in self.repos],
        "docs": [d.to_dict() for d in self.docs],
        "probes": [p.to_dict() for p in self.probes],
        "snapshotUpdated": self.snapshot_updated,
        "errors": list(self.errors),
    }


def validate_http_url(url: str) -> Tuple[str, str]:
  """Validates ``url`` uses http/https with a non-empty host (SCAR-LANG-PYTHON-WIRE-0002).

  Args:
    url: Candidate HTTP or HTTPS URL string.

  Returns:
    Tuple of ``(scheme, lowercased_netloc)``.

  Raises:
    ValueError: If ``url`` does not use ``http``/``https`` or lacks a host.
  """
  parsed = urlparse(url)
  scheme = (parsed.scheme or "").lower()
  if scheme not in _ALLOWED_HTTP_SCHEMES or not parsed.netloc:
    raise ValueError(f"Unsupported or invalid URL '{url}'. Expected http or https with host.")
  return scheme, parsed.netloc.lower()


_validate_http_url = validate_http_url


class _SameOriginAuthRedirectHandler(urllib.request.HTTPRedirectHandler):
  """Preserves Authorization headers only on same-origin redirects (SCAR-AUTH-0002)."""

  def redirect_request(self, req, fp, code, msg, headers, newurl):
    """Builds the redirected request while stripping Authorization across origins."""
    new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
    if new_req is None:
      return None
    old_scheme, old_netloc = _validate_http_url(req.full_url)
    new_scheme, new_netloc = _validate_http_url(new_req.full_url)
    if (old_scheme, old_netloc) != (new_scheme, new_netloc):
      new_req.remove_header("Authorization")
      new_req.unredirected_hdrs.pop("Authorization", None)
    return new_req


def default_http_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    timeout_seconds: float,
) -> HttpResponse:
  """Executes a bounded stdlib HTTP request with safe redirect auth handling.

  Args:
    method: HTTP method such as ``"HEAD"`` or ``"GET"``.
    url: Target HTTP or HTTPS URL.
    headers: Request headers mapping.
    timeout_seconds: Finite network timeout in seconds.

  Returns:
    Immutable ``HttpResponse`` capturing status code, headers, body, and final URL.

  Raises:
    ValueError: If ``url`` is not a valid HTTP or HTTPS URL.
  """
  validate_http_url(url)
  opener = urllib.request.build_opener(_SameOriginAuthRedirectHandler())
  req = urllib.request.Request(url, method=method.upper())
  for key, val in headers.items():
    req.add_header(key, val)
  try:
    with opener.open(req, timeout=timeout_seconds) as resp:
      body = b"" if method.upper() == "HEAD" else resp.read(_MAX_BODY_BYTES)
      resp_headers = {k: v for k, v in resp.headers.items()}
      return HttpResponse(
          status_code=int(getattr(resp, "status", 200)),
          headers=resp_headers,
          body=body,
          final_url=resp.geturl(),
      )
  except urllib.error.HTTPError as exc:
    try:
      err_body = exc.read(_MAX_BODY_BYTES) if method.upper() != "HEAD" else b""
    except OSError:
      err_body = b""
    resp_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
    return HttpResponse(
        status_code=int(exc.code),
        headers=resp_headers,
        body=err_body,
        final_url=exc.geturl() if hasattr(exc, "geturl") else url,
    )


_default_http_transport = default_http_transport


def _allowlisted_probe_env(base_env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
  """Builds a minimal allowlisted subprocess env for local smoke probes (SCAR-LANG-PYTHON-SYS-0003)."""
  source = os.environ if base_env is None else base_env
  return {key: source[key] for key in _PROBE_ENV_ALLOWLIST if key in source}


def _default_probe_runner(
    probe: WatchlistSmokeProbe,
    timeout_seconds: float,
) -> ProbeExecutionResult:
  """Executes one local binary smoke probe via ``shell=False`` and allowlisted env."""
  env = _allowlisted_probe_env()
  resolved = shutil.which(probe.binary, path=env.get("PATH"))
  if not resolved:
    return ProbeExecutionResult(
        exit_code=None,
        stdout="",
        stderr="",
        missing_binary=True,
    )
  try:
    proc = subprocess.run(
        [resolved, *probe.args],
        shell=False,
        env=env,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout_seconds,
        check=False,
    )
    return ProbeExecutionResult(
        exit_code=int(proc.returncode),
        stdout=proc.stdout or "",
        stderr=proc.stderr or "",
    )
  except subprocess.TimeoutExpired as exc:
    return ProbeExecutionResult(
        exit_code=124,
        stdout=str(exc.stdout or ""),
        stderr=str(exc.stderr or "Probe timed out."),
        timed_out=True,
    )
  except OSError as exc:
    return ProbeExecutionResult(
        exit_code=127,
        stdout="",
        stderr=str(exc),
    )


def parse_iso_utc_date(raw_val: Optional[str]) -> Optional[date]:
  """Parses an ISO-8601 date or UTC timestamp string into a ``date``.

  Args:
    raw_val: Optional ISO-8601 date or timestamp string.

  Returns:
    Parsed ``datetime.date`` in UTC, or ``None`` when blank or invalid.
  """
  if not raw_val or not isinstance(raw_val, str):
    return None
  cleaned = raw_val.strip()
  if not cleaned:
    return None
  candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
  try:
    if "T" in candidate or " " in candidate:
      dt = datetime.fromisoformat(candidate)
      if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).date()
      return dt.date()
    return date.fromisoformat(candidate)
  except ValueError:
    return None


_parse_iso_utc_date = parse_iso_utc_date


def _check_single_repo(
    repo: WatchlistRepo,
    *,
    http_client: HttpTransport,
    timeout_seconds: float,
    github_token: Optional[str],
) -> RepoFreshnessStatus:
  """Checks one watched GitHub repository via Releases/Tags or Commits API."""
  headers: Dict[str, str] = {
      "Accept": "application/vnd.github+json",
      "User-Agent": _USER_AGENT,
  }
  if github_token and github_token.strip():
    headers["Authorization"] = f"Bearer {github_token.strip()}"

  track_commit = bool(repo.branch) or (
      bool(repo.last_reviewed_commit) and not repo.last_reviewed_tag
  )

  if track_commit:
    ref = repo.branch or "HEAD"
    url = f"https://{_GITHUB_API_HOST}/repos/{repo.repo}/commits/{ref}"
    try:
      resp = http_client("GET", url, headers, timeout_seconds)
    except Exception as exc:
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="ERROR",
          last_reviewed_commit=repo.last_reviewed_commit,
          branch=repo.branch,
          detail=f"GitHub commits request failed: {exc}",
      )
    if resp.status_code != 200:
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="ERROR",
          last_reviewed_commit=repo.last_reviewed_commit,
          branch=repo.branch,
          detail=f"GitHub commits API returned HTTP {resp.status_code}.",
      )
    try:
      data = json.loads(resp.body.decode("utf-8", errors="replace"))
      sha = str(data.get("sha") or "").strip().lower()
    except (ValueError, AttributeError) as exc:
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="ERROR",
          last_reviewed_commit=repo.last_reviewed_commit,
          branch=repo.branch,
          detail=f"Invalid GitHub commits JSON: {exc}",
      )
    if not sha:
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="ERROR",
          last_reviewed_commit=repo.last_reviewed_commit,
          branch=repo.branch,
          detail="GitHub commits payload missing 'sha'.",
      )
    if not repo.last_reviewed_commit:
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="UNTRACKED_BASELINE",
          latest_commit=sha,
          branch=repo.branch,
          detail=f"Observed latest commit {sha[:12]} without stored baseline.",
      )
    stored = repo.last_reviewed_commit.lower()
    if sha == stored or sha.startswith(stored) or stored.startswith(sha):
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="UP_TO_DATE",
          last_reviewed_commit=repo.last_reviewed_commit,
          latest_commit=sha,
          branch=repo.branch,
          detail="Commit matches reviewed baseline.",
      )
    return RepoFreshnessStatus(
        repo=repo.repo,
        status="NEW_COMMIT",
        last_reviewed_commit=repo.last_reviewed_commit,
        latest_commit=sha,
        branch=repo.branch,
        detail=f"Upstream commit advanced from {stored[:12]} to {sha[:12]}.",
    )

  # Releases API (with tags fallback on HTTP 404)
  rel_url = f"https://{_GITHUB_API_HOST}/repos/{repo.repo}/releases/latest"
  try:
    resp = http_client("GET", rel_url, headers, timeout_seconds)
  except Exception as exc:
    return RepoFreshnessStatus(
        repo=repo.repo,
        status="ERROR",
        last_reviewed_tag=repo.last_reviewed_tag,
        detail=f"GitHub releases request failed: {exc}",
    )

  latest_tag: Optional[str] = None
  if resp.status_code == 200:
    try:
      data = json.loads(resp.body.decode("utf-8", errors="replace"))
      tag_val = data.get("tag_name")
      if isinstance(tag_val, str) and tag_val.strip():
        latest_tag = tag_val.strip()
    except (ValueError, AttributeError) as exc:
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="ERROR",
          last_reviewed_tag=repo.last_reviewed_tag,
          detail=f"Invalid GitHub releases JSON: {exc}",
      )
  elif resp.status_code == 404:
    tags_url = f"https://{_GITHUB_API_HOST}/repos/{repo.repo}/tags?per_page=1"
    try:
      tags_resp = http_client("GET", tags_url, headers, timeout_seconds)
    except Exception as exc:
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="ERROR",
          last_reviewed_tag=repo.last_reviewed_tag,
          detail=f"GitHub tags fallback failed: {exc}",
      )
    if tags_resp.status_code == 200:
      try:
        tags_data = json.loads(tags_resp.body.decode("utf-8", errors="replace"))
        if isinstance(tags_data, list) and tags_data and isinstance(tags_data[0], Mapping):
          tag_name = tags_data[0].get("name")
          if isinstance(tag_name, str) and tag_name.strip():
            latest_tag = tag_name.strip()
      except ValueError as exc:
        return RepoFreshnessStatus(
            repo=repo.repo,
            status="ERROR",
            last_reviewed_tag=repo.last_reviewed_tag,
            detail=f"Invalid GitHub tags JSON: {exc}",
        )
    else:
      return RepoFreshnessStatus(
          repo=repo.repo,
          status="ERROR",
          last_reviewed_tag=repo.last_reviewed_tag,
          detail=f"GitHub releases returned HTTP 404 and tags returned HTTP {tags_resp.status_code}.",
      )
  else:
    return RepoFreshnessStatus(
        repo=repo.repo,
        status="ERROR",
        last_reviewed_tag=repo.last_reviewed_tag,
        detail=f"GitHub releases API returned HTTP {resp.status_code}.",
    )

  if not latest_tag:
    return RepoFreshnessStatus(
        repo=repo.repo,
        status="ERROR",
        last_reviewed_tag=repo.last_reviewed_tag,
        detail="No upstream release or tag found.",
    )
  if not repo.last_reviewed_tag:
    return RepoFreshnessStatus(
        repo=repo.repo,
        status="UNTRACKED_BASELINE",
        latest_tag=latest_tag,
        detail=f"Observed latest release '{latest_tag}' without stored baseline.",
    )
  if latest_tag == repo.last_reviewed_tag:
    return RepoFreshnessStatus(
        repo=repo.repo,
        status="UP_TO_DATE",
        last_reviewed_tag=repo.last_reviewed_tag,
        latest_tag=latest_tag,
        detail=f"Release matches reviewed tag '{latest_tag}'.",
    )
  return RepoFreshnessStatus(
      repo=repo.repo,
      status="NEW_RELEASE",
      last_reviewed_tag=repo.last_reviewed_tag,
      latest_tag=latest_tag,
      detail=f"New upstream release '{latest_tag}' (reviewed: '{repo.last_reviewed_tag}').",
  )


def _check_single_doc(
    doc: WatchlistDoc,
    *,
    http_client: HttpTransport,
    timeout_seconds: float,
) -> DocFreshnessStatus:
  """Checks one watched upstream documentation URL via HEAD/ETag/Last-Modified/SHA-256."""
  base_headers: Dict[str, str] = {"User-Agent": _USER_AGENT}
  head_headers = dict(base_headers)
  if doc.etag:
    head_headers["If-None-Match"] = doc.etag
  if doc.last_modified:
    head_headers["If-Modified-Since"] = doc.last_modified

  try:
    head_resp = http_client("HEAD", doc.url, head_headers, timeout_seconds)
  except Exception as exc:
    return DocFreshnessStatus(
        url=doc.url,
        status="ERROR",
        stored_etag=doc.etag,
        stored_last_modified=doc.last_modified,
        stored_sha256=doc.content_sha256,
        detail=f"HTTP HEAD request failed: {exc}",
    )

  if head_resp.status_code == 304:
    return DocFreshnessStatus(
        url=doc.url,
        status="UP_TO_DATE",
        stored_etag=doc.etag,
        observed_etag=head_resp.header("ETag") or doc.etag,
        stored_last_modified=doc.last_modified,
        observed_last_modified=head_resp.header("Last-Modified") or doc.last_modified,
        stored_sha256=doc.content_sha256,
        observed_sha256=doc.content_sha256,
        detail="Upstream returned HTTP 304 Not Modified.",
    )

  obs_etag = head_resp.header("ETag")
  obs_last_mod = head_resp.header("Last-Modified")
  obs_sha: Optional[str] = None

  need_get = (
      head_resp.status_code in (405, 501)
      or doc.content_sha256 is not None
      or (obs_etag is None and obs_last_mod is None and head_resp.status_code == 200)
  )
  if head_resp.status_code >= 400 and head_resp.status_code not in (405, 501):
    return DocFreshnessStatus(
        url=doc.url,
        status="ERROR",
        stored_etag=doc.etag,
        stored_last_modified=doc.last_modified,
        stored_sha256=doc.content_sha256,
        detail=f"HTTP HEAD returned status {head_resp.status_code}.",
    )

  if need_get:
    try:
      get_resp = http_client("GET", doc.url, base_headers, timeout_seconds)
    except Exception as exc:
      return DocFreshnessStatus(
          url=doc.url,
          status="ERROR",
          stored_etag=doc.etag,
          stored_last_modified=doc.last_modified,
          stored_sha256=doc.content_sha256,
          detail=f"HTTP GET request failed: {exc}",
      )
    if get_resp.status_code >= 400:
      return DocFreshnessStatus(
          url=doc.url,
          status="ERROR",
          stored_etag=doc.etag,
          stored_last_modified=doc.last_modified,
          stored_sha256=doc.content_sha256,
          detail=f"HTTP GET returned status {get_resp.status_code}.",
      )
    obs_etag = get_resp.header("ETag") or obs_etag
    obs_last_mod = get_resp.header("Last-Modified") or obs_last_mod
    obs_sha = hashlib.sha256(get_resp.body).hexdigest()

  has_baseline = any(
      val is not None for val in (doc.etag, doc.last_modified, doc.content_sha256)
  )
  if not has_baseline:
    return DocFreshnessStatus(
        url=doc.url,
        status="UNTRACKED_BASELINE",
        observed_etag=obs_etag,
        observed_last_modified=obs_last_mod,
        observed_sha256=obs_sha,
        detail="No stored ETag, Last-Modified, or SHA-256 baseline yet.",
    )

  changed_reasons: List[str] = []
  compared_fields = 0
  if doc.content_sha256 is not None and obs_sha is not None:
    compared_fields += 1
    if obs_sha != doc.content_sha256:
      changed_reasons.append("SHA-256 changed")
  if doc.etag is not None and obs_etag is not None:
    compared_fields += 1
    if obs_etag != doc.etag:
      changed_reasons.append("ETag changed")
  if doc.last_modified is not None and obs_last_mod is not None:
    compared_fields += 1
    if obs_last_mod != doc.last_modified:
      changed_reasons.append("Last-Modified changed")

  if compared_fields == 0:
    changed_reasons.append(
        "Stored baseline headers were not returned by upstream"
    )

  if changed_reasons:
    return DocFreshnessStatus(
        url=doc.url,
        status="CHANGED",
        stored_etag=doc.etag,
        observed_etag=obs_etag,
        stored_last_modified=doc.last_modified,
        observed_last_modified=obs_last_mod,
        stored_sha256=doc.content_sha256,
        observed_sha256=obs_sha,
        detail="; ".join(changed_reasons) + ".",
    )

  return DocFreshnessStatus(
      url=doc.url,
      status="UP_TO_DATE",
      stored_etag=doc.etag,
      observed_etag=obs_etag,
      stored_last_modified=doc.last_modified,
      observed_last_modified=obs_last_mod,
      stored_sha256=doc.content_sha256,
      observed_sha256=obs_sha,
      detail="Document headers and content digest match baseline.",
  )


def _check_single_probe(
    probe: WatchlistSmokeProbe,
    *,
    probe_runner: ProbeRunner,
    timeout_seconds: float,
) -> ProbeFreshnessStatus:
  """Executes and evaluates one optional local binary smoke probe."""
  res = probe_runner(probe, timeout_seconds)
  if res.missing_binary:
    return ProbeFreshnessStatus(
        id=probe.id,
        binary=probe.binary,
        status="SKIPPED_MISSING_BINARY",
        exit_code=None,
        detail=f"Binary '{probe.binary}' is not installed on PATH.",
    )
  if res.timed_out:
    return ProbeFreshnessStatus(
        id=probe.id,
        binary=probe.binary,
        status="FAILED",
        exit_code=res.exit_code,
        detail=f"Probe '{probe.id}' timed out.",
    )
  if res.exit_code != probe.expect_exit_code:
    return ProbeFreshnessStatus(
        id=probe.id,
        binary=probe.binary,
        status="FAILED",
        exit_code=res.exit_code,
        detail=f"Expected exit code {probe.expect_exit_code}, got {res.exit_code}.",
    )
  if probe.expect_stdout_regex is not None:
    if not re.search(probe.expect_stdout_regex, res.stdout or ""):
      return ProbeFreshnessStatus(
          id=probe.id,
          binary=probe.binary,
          status="FAILED",
          exit_code=res.exit_code,
          detail=f"Stdout did not match regex /{probe.expect_stdout_regex}/.",
      )
  return ProbeFreshnessStatus(
      id=probe.id,
      binary=probe.binary,
      status="PASSED",
      exit_code=res.exit_code,
      detail="Probe exited with expected code and output.",
  )


def _apply_snapshot_update(
    pack_dir: Path,
    *,
    today_date: date,
    repo_statuses: Sequence[RepoFreshnessStatus],
    doc_statuses: Sequence[DocFreshnessStatus],
) -> None:
  """Atomically updates stored watchlist tags, commits, doc hashes, and ``last_verified_at``."""
  manifest_path = pack_dir / PACK_MANIFEST_FILENAME
  raw_data = json.loads(manifest_path.read_text(encoding="utf-8"))
  watchlist = raw_data.get("watchlist")
  if not isinstance(watchlist, dict):
    watchlist = {}
    raw_data["watchlist"] = watchlist

  repo_by_slug = {item.repo: item for item in repo_statuses}
  raw_repos = watchlist.get("upstream_repos")
  if isinstance(raw_repos, list):
    for entry in raw_repos:
      if not isinstance(entry, dict):
        continue
      slug = entry.get("repo")
      st = repo_by_slug.get(str(slug or ""))
      if st is None:
        continue
      if st.latest_tag:
        entry["last_reviewed_tag"] = st.latest_tag
      if st.latest_commit:
        entry["last_reviewed_commit"] = st.latest_commit

  doc_by_url = {item.url: item for item in doc_statuses}
  raw_docs = watchlist.get("upstream_docs")
  if isinstance(raw_docs, list):
    for entry in raw_docs:
      if not isinstance(entry, dict):
        continue
      url = entry.get("url")
      st = doc_by_url.get(str(url or ""))
      if st is None:
        continue
      if st.observed_etag:
        entry["etag"] = st.observed_etag
      if st.observed_last_modified:
        entry["last_modified"] = st.observed_last_modified
      if st.observed_sha256:
        entry["content_sha256"] = st.observed_sha256

  watchlist["last_verified_at"] = today_date.isoformat()

  # Re-validate updated manifest before persisting atomically
  validate_pack_manifest_dict(raw_data, pack_dir=pack_dir)
  atomic_write_text(
      str(manifest_path),
      json.dumps(raw_data, indent=2) + "\n",
      prefix=".tmp_pack_snapshot_",
      suffix=".json",
  )


def check_pack_freshness(
    pack_dir: Union[str, os.PathLike],
    *,
    http_client: Optional[HttpTransport] = None,
    probe_runner: Optional[ProbeRunner] = None,
    today_iso: Optional[str] = None,
    update_snapshot: bool = False,
    timeout_seconds: float = 15.0,
    github_token: Optional[str] = None,
) -> PackFreshnessReport:
  """Audits one Scar Pack's ``watchlist`` freshness deterministically without an LLM.

  Args:
    pack_dir: Path to the Scar Pack root directory.
    http_client: Optional injected HTTP transport callable for hermetic testing.
    probe_runner: Optional injected local binary probe runner callable.
    today_iso: Optional ISO-8601 UTC date override (defaults to current UTC date).
    update_snapshot: When True and zero errors or failing probes occurred,
      atomically refreshes ``pack.json`` watchlist baselines and
      ``last_verified_at``.
    timeout_seconds: Per-request and per-probe timeout budget in seconds.
    github_token: Optional GitHub API bearer token sent only to
      ``api.github.com`` (defaults to ``GITHUB_TOKEN`` or ``GH_TOKEN`` env var
      when ``http_client`` is omitted).

  Returns:
    Immutable ``PackFreshnessReport`` detailing cadence, repos, docs, probes,
    and whether the snapshot was updated.

  Raises:
    PackValidationError: If ``today_iso`` is invalid ISO-8601 or
      ``timeout_seconds`` is not a finite positive number.
  """
  if (
      isinstance(timeout_seconds, bool)
      or not isinstance(timeout_seconds, (int, float))
      or not math.isfinite(float(timeout_seconds))
      or float(timeout_seconds) <= 0.0
  ):
    raise PackValidationError(
        f"Option '--timeout' must be a finite positive number, got {timeout_seconds!r}."
    )
  eff_timeout = float(timeout_seconds)

  if today_iso is not None:
    parsed_today = _parse_iso_utc_date(today_iso)
    if parsed_today is None:
      raise PackValidationError(
          f"Option '--today' must be a valid ISO-8601 date or timestamp, got {today_iso!r}."
      )
    today_date = parsed_today
  else:
    today_date = datetime.now(timezone.utc).date()

  abs_dir = Path(os.path.abspath(os.path.expanduser(os.fspath(pack_dir))))
  try:
    manifest: PackManifest = load_pack_manifest(abs_dir)
  except PackValidationError as exc:
    return PackFreshnessReport(
        pack_id="",
        pack_dir=str(abs_dir),
        has_watchlist=False,
        fresh=False,
        stale=False,
        errors=exc.errors,
    )

  watchlist = manifest.watchlist
  if watchlist is None:
    return PackFreshnessReport(
        pack_id=manifest.id,
        pack_dir=str(abs_dir),
        has_watchlist=False,
        fresh=True,
        stale=False,
    )

  eff_http = http_client if http_client is not None else _default_http_transport
  eff_probe = probe_runner if probe_runner is not None else _default_probe_runner
  if github_token is not None:
    eff_token: Optional[str] = github_token
  elif http_client is None:
    eff_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None
  else:
    eff_token = None

  verified_date = _parse_iso_utc_date(watchlist.last_verified_at)
  days_since: Optional[int] = (
      (today_date - verified_date).days if verified_date is not None else None
  )
  cadence = watchlist.review_cadence_days
  stale = False
  if cadence is not None:
    if days_since is None or days_since > cadence:
      stale = True

  repo_results = tuple(
      _check_single_repo(
          repo,
          http_client=eff_http,
          timeout_seconds=eff_timeout,
          github_token=eff_token,
      )
      for repo in watchlist.upstream_repos
  )
  doc_results = tuple(
      _check_single_doc(
          doc,
          http_client=eff_http,
          timeout_seconds=eff_timeout,
      )
      for doc in watchlist.upstream_docs
  )
  probe_results = tuple(
      _check_single_probe(
          probe,
          probe_runner=eff_probe,
          timeout_seconds=eff_timeout,
      )
      for probe in watchlist.smoke_probes
  )

  has_errors = any(r.status == "ERROR" for r in repo_results) or any(
      d.status == "ERROR" for d in doc_results
  )
  has_probe_failures = any(p.status == "FAILED" for p in probe_results)

  snapshot_updated = False
  errors: List[str] = []
  if update_snapshot:
    if has_errors or has_probe_failures:
      errors.append(
          "Skipped --update-snapshot because one or more upstream checks errored or smoke probes failed."
      )
    else:
      _apply_snapshot_update(
          abs_dir,
          today_date=today_date,
          repo_statuses=repo_results,
          doc_statuses=doc_results,
      )
      snapshot_updated = True

  has_drift = (
      stale
      or any(r.status != "UP_TO_DATE" for r in repo_results)
      or any(d.status != "UP_TO_DATE" for d in doc_results)
      or has_probe_failures
      or bool(errors)
  )
  fresh = snapshot_updated or (not has_drift)
  effective_stale = False if snapshot_updated else stale

  return PackFreshnessReport(
      pack_id=manifest.id,
      pack_dir=str(abs_dir),
      has_watchlist=True,
      fresh=fresh,
      stale=effective_stale,
      last_verified_at=(
          today_date.isoformat() if snapshot_updated else watchlist.last_verified_at
      ),
      review_cadence_days=cadence,
      days_since_verified=0 if snapshot_updated else days_since,
      repos=repo_results,
      docs=doc_results,
      probes=probe_results,
      snapshot_updated=snapshot_updated,
      errors=tuple(errors),
  )


def check_packs_freshness(
    pack_dirs: Sequence[Union[str, os.PathLike]],
    *,
    http_client: Optional[HttpTransport] = None,
    probe_runner: Optional[ProbeRunner] = None,
    today_iso: Optional[str] = None,
    update_snapshot: bool = False,
    timeout_seconds: float = 15.0,
    github_token: Optional[str] = None,
) -> Tuple[PackFreshnessReport, ...]:
  """Runs ``check_pack_freshness()`` across an ordered sequence of pack directories.

  Args:
    pack_dirs: Non-empty sequence of pack directory paths.
    http_client: Optional injected HTTP transport callable.
    probe_runner: Optional injected local smoke probe runner callable.
    today_iso: Optional ISO-8601 UTC date override.
    update_snapshot: When True, refreshes stored watchlist baselines atomically.
    timeout_seconds: Per-request and per-probe timeout budget in seconds.
    github_token: Optional GitHub API bearer token.

  Returns:
    Tuple of ``PackFreshnessReport`` instances in input order.

  Raises:
    PackValidationError: If ``pack_dirs`` is empty.
  """
  if not pack_dirs:
    raise PackValidationError("At least one pack directory is required for check-freshness.")
  return tuple(
      check_pack_freshness(
          pdir,
          http_client=http_client,
          probe_runner=probe_runner,
          today_iso=today_iso,
          update_snapshot=update_snapshot,
          timeout_seconds=timeout_seconds,
          github_token=github_token,
      )
      for pdir in pack_dirs
  )


def format_freshness_report(reports: Sequence[PackFreshnessReport]) -> str:
  """Formats pack freshness reports as concise human-readable text.

  Args:
    reports: Ordered sequence of ``PackFreshnessReport`` instances.

  Returns:
    Multi-line human-readable freshness audit summary.
  """
  if not reports:
    return "No Scar Packs checked.\n"
  lines: List[str] = []
  for rep in reports:
    badge = "FRESH" if rep.fresh else "NEEDS_REVIEW"
    label = rep.pack_id or rep.pack_dir
    cadence_note = ""
    if rep.snapshot_updated:
      cadence_note = " [SNAPSHOT_UPDATED]"
    elif rep.stale:
      cadence_note = f" [STALE: {rep.days_since_verified}d > {rep.review_cadence_days}d]"
    lines.append(f"[{badge}] {label} ({rep.pack_dir}){cadence_note}")
    for r in rep.repos:
      lines.append(f"  repo  {r.repo}: {r.status} ({r.detail})")
    for d in rep.docs:
      lines.append(f"  doc   {d.url}: {d.status} ({d.detail})")
    for p in rep.probes:
      lines.append(f"  probe {p.id} ({p.binary}): {p.status} ({p.detail})")
    for err in rep.errors:
      lines.append(f"  error {err}")
  return "\n".join(lines) + "\n"

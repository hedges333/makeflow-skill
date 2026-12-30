"""Zero-network documentation link and file lineage harvester (GH-830)."""

import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union
from urllib.parse import urlparse

from lib.doc_refs.models import (
    DEFAULT_LEDGER_REL_PATH,
    LINK_ROLE_PRIORITY,
    VALID_LINK_ROLES,
    DocLinkRecord,
    DocLinkSourceRecord,
    HarvestResult,
    SyncResult,
)
from lib.doc_refs.store import load_ledger, save_ledger
from lib.packs.freshness import validate_http_url

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_MD_LINK_URL_RE = re.compile(r"!?\[[^\]]*\]\((https?://[^)\s]+)\)")
_BARE_URL_RE = re.compile(r"(?<![(\[\w])(https?://[^\s<>)\]]+)")
_REVISION_PATH_RE = re.compile(
    r"(?:/(?:ipd|fpd|draft|pre-?release|rc\d+|r\d+)(?:/|$)|[-_](?:draft|ipd|fpd)(?:[./]|$))",
    re.IGNORECASE,
)
_COMPANION_PATH_RE = re.compile(
    r"(?:/218a(?:/|$)|companion[-_]?profile)",
    re.IGNORECASE,
)

_IGNORED_HOSTS = frozenset({
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "example.com",
    "www.example.com",
    "example.org",
    "www.example.org",
    "example.net",
    "www.example.net",
    "api.example.com",
})

_PACK_KIND_TO_SCOPE = {
    "compliance": "compliance",
    "application_mcp": "app_mcp",
    "domain": "framework",
}


def _clean_url(raw_url: str) -> Optional[str]:
  """Normalizes and validates a candidate HTTP/HTTPS URL, returning None when excluded."""
  if not isinstance(raw_url, str):
    return None
  candidate = raw_url.strip()
  if not candidate or "\n" in candidate or "\r" in candidate:
    return None
  # Strip trailing prose punctuation left on bare URLs
  while candidate and candidate[-1] in ".,;:!?'\"":
    candidate = candidate[:-1]
  while candidate.endswith(")") and candidate.count(")") > candidate.count("("):
    candidate = candidate[:-1]
  try:
    _, netloc = validate_http_url(candidate)
  except ValueError:
    return None
  host = (urlparse(candidate).hostname or "").lower()
  if not host or host in _IGNORED_HOSTS or host.endswith(".local") or host.endswith(".invalid"):
    return None
  if "{{" in candidate or "}}" in candidate or "<" in candidate or ">" in candidate:
    return None
  if not netloc:
    return None
  return candidate


def _infer_link_role(
    url: str,
    *,
    explicit_role: Optional[str] = None,
    scope_type: str = "language",
    from_provenance: bool = False,
) -> str:
  """Determines canonical link role from explicit metadata or compliance URL heuristics."""
  if explicit_role and explicit_role.strip() in VALID_LINK_ROLES:
    return explicit_role.strip()
  if from_provenance:
    return "normative"
  if scope_type == "compliance":
    parsed_path = (urlparse(url).path or "").lower()
    if _REVISION_PATH_RE.search(parsed_path):
      return "revision_watch"
    if _COMPANION_PATH_RE.search(parsed_path):
      return "companion_profile"
    return "normative"
  return "reference"


def _pick_higher_role(current: str, candidate: str) -> str:
  """Returns the higher-priority link role between ``current`` and ``candidate``."""
  if LINK_ROLE_PRIORITY.get(candidate, 0) > LINK_ROLE_PRIORITY.get(current, 0):
    return candidate
  return current


def _extract_markdown_urls(markdown_text: str) -> List[str]:
  """Extracts curated HTTP/HTTPS URLs from Markdown while skipping fences and inline code."""
  urls: List[str] = []
  seen: Set[str] = set()
  in_fence = False
  fence_char = ""
  fence_len = 0

  for line in markdown_text.splitlines():
    stripped = line.strip()
    if not in_fence:
      open_match = _FENCE_OPEN_RE.match(line)
      if open_match:
        marker = open_match.group(1)
        in_fence = True
        fence_char = marker[0]
        fence_len = len(marker)
        continue
    else:
      if (
          stripped
          and stripped[0] == fence_char
          and len(stripped) >= fence_len
          and set(stripped) == {fence_char}
      ):
        in_fence = False
        fence_char = ""
        fence_len = 0
      continue

    scrubbed = _INLINE_CODE_RE.sub(" ", line)
    for match in _MD_LINK_URL_RE.finditer(scrubbed):
      cleaned = _clean_url(match.group(1))
      if cleaned and cleaned not in seen:
        seen.add(cleaned)
        urls.append(cleaned)
    # Remove markdown links before scanning bare URLs to avoid partial duplicates
    without_md_links = _MD_LINK_URL_RE.sub(" ", scrubbed)
    for match in _BARE_URL_RE.finditer(without_md_links):
      cleaned = _clean_url(match.group(1))
      if cleaned and cleaned not in seen:
        seen.add(cleaned)
        urls.append(cleaned)

  return urls


def _to_posix_rel(root: Path, file_path: Path) -> str:
  """Returns POSIX repository-relative path for ``file_path`` under ``root``."""
  return file_path.relative_to(root).as_posix()


def _load_json_dict(file_path: Path) -> Optional[Mapping[str, Any]]:
  """Loads a JSON object from disk, returning None on non-object payloads."""
  try:
    data = json.loads(file_path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return None
  return data if isinstance(data, Mapping) else None


def harvest_doc_references(repo_root: Union[str, os.PathLike]) -> HarvestResult:
  """Harvests all documentation URLs and exact file lineage across Makeflow layers.

  Scans bundled scar JSONs, pack scar JSONs, polyglot Markdown guides, optional
  framework Markdown guides, and pack manifests without making network calls.

  Args:
    repo_root: Path to the Makeflow repository root directory.

  Returns:
    Deterministic ``HarvestResult`` with sorted ``links`` and ``sources``.
  """
  root = Path(os.path.abspath(os.path.expanduser(os.fspath(repo_root))))

  # Per-URL accumulators
  scope_types_by_url: Dict[str, Set[str]] = {}
  scope_keys_by_url: Dict[str, Set[str]] = {}
  role_by_url: Dict[str, str] = {}
  license_by_url: Dict[str, str] = {}
  sources_by_key: Dict[Tuple[str, str], DocLinkSourceRecord] = {}

  def _record(
      *,
      raw_url: str,
      rel_path: str,
      file_kind: str,
      scope_type: str,
      scope_key: str,
      explicit_role: Optional[str] = None,
      from_provenance: bool = False,
      license_id: Optional[str] = None,
      reference_source: Optional[str] = None,
      extra_scopes: Sequence[Tuple[str, str]] = (),
  ) -> None:
    url = _clean_url(raw_url)
    if not url:
      return
    role = _infer_link_role(
        url,
        explicit_role=explicit_role,
        scope_type=scope_type,
        from_provenance=from_provenance,
    )
    scope_types_by_url.setdefault(url, set()).add(scope_type)
    scope_keys_by_url.setdefault(url, set()).add(scope_key)
    for extra_type, extra_key in extra_scopes:
      if extra_type and extra_key:
        scope_types_by_url[url].add(extra_type)
        scope_keys_by_url[url].add(extra_key)

    role_by_url[url] = (
        _pick_higher_role(role_by_url[url], role) if url in role_by_url else role
    )
    if license_id and license_id.strip() and url not in license_by_url:
      license_by_url[url] = license_id.strip()

    key = (url, rel_path)
    existing = sources_by_key.get(key)
    if existing is None:
      sources_by_key[key] = DocLinkSourceRecord(
          url=url,
          rel_path=rel_path,
          file_kind=file_kind,
          scope_type=scope_type,
          scope_key=scope_key,
          link_role=role,
          reference_source=reference_source.strip() if reference_source else None,
      )
    else:
      merged_role = _pick_higher_role(existing.link_role, role)
      merged_ref = existing.reference_source or (
          reference_source.strip() if reference_source else None
      )
      sources_by_key[key] = DocLinkSourceRecord(
          url=existing.url,
          rel_path=existing.rel_path,
          file_kind=existing.file_kind,
          scope_type=existing.scope_type,
          scope_key=existing.scope_key,
          link_role=merged_role,
          reference_source=merged_ref,
      )

  # 1. Bundled scar JSONs: skills/makeflow/data/scars/**/*.json
  bundled_scars_dir = root / "skills" / "makeflow" / "data" / "scars"
  if bundled_scars_dir.is_dir():
    for json_path in sorted(bundled_scars_dir.rglob("*.json")):
      data = _load_json_dict(json_path)
      if not data:
        continue
      raw_url = data.get("reference_url")
      if not isinstance(raw_url, str) or not raw_url.strip():
        continue
      rel_path = _to_posix_rel(root, json_path)
      parent_key = json_path.parent.name.lower()
      frameworks = [
          str(fw).strip().lower()
          for fw in (data.get("frameworks") or ())
          if isinstance(fw, str) and fw.strip()
      ]
      extra_scopes = [("framework", fw) for fw in frameworks]
      _record(
          raw_url=raw_url,
          rel_path=rel_path,
          file_kind="json",
          scope_type="language",
          scope_key=parent_key,
          license_id=str(data["license"]) if isinstance(data.get("license"), str) else None,
          reference_source=(
              str(data["reference_source"])
              if isinstance(data.get("reference_source"), str)
              else None
          ),
          extra_scopes=extra_scopes,
      )

  # 2. Polyglot Markdown guides: skills/makeflow/references/polyglot/*.md
  polyglot_dir = root / "skills" / "makeflow" / "references" / "polyglot"
  if polyglot_dir.is_dir():
    for md_path in sorted(polyglot_dir.glob("*.md")):
      rel_path = _to_posix_rel(root, md_path)
      scope_key = md_path.stem.lower()
      for url in _extract_markdown_urls(md_path.read_text(encoding="utf-8")):
        _record(
            raw_url=url,
            rel_path=rel_path,
            file_kind="md",
            scope_type="language",
            scope_key=scope_key,
        )

  # 3. Framework Markdown guides: skills/makeflow/references/frameworks/*.md
  frameworks_dir = root / "skills" / "makeflow" / "references" / "frameworks"
  if frameworks_dir.is_dir():
    for md_path in sorted(frameworks_dir.glob("*.md")):
      rel_path = _to_posix_rel(root, md_path)
      scope_key = md_path.stem.lower()
      for url in _extract_markdown_urls(md_path.read_text(encoding="utf-8")):
        _record(
            raw_url=url,
            rel_path=rel_path,
            file_kind="md",
            scope_type="framework",
            scope_key=scope_key,
        )

  # 4. Pack manifests and pack scar JSONs: packs/*/pack.json and packs/*/scars/*.json
  packs_dir = root / "packs"
  if packs_dir.is_dir():
    for pack_dir in sorted(p for p in packs_dir.iterdir() if p.is_dir()):
      manifest_path = pack_dir / "pack.json"
      manifest_data = _load_json_dict(manifest_path) if manifest_path.is_file() else None
      pack_id = (
          str(manifest_data.get("id") or pack_dir.name).strip().lower()
          if manifest_data
          else pack_dir.name.lower()
      )
      pack_kind = (
          str(manifest_data.get("kind") or "").strip().lower()
          if manifest_data
          else ""
      )
      scope_type = _PACK_KIND_TO_SCOPE.get(pack_kind, "app_mcp")
      pack_license = (
          str(manifest_data["license"])
          if manifest_data and isinstance(manifest_data.get("license"), str)
          else None
      )

      if manifest_data and manifest_path.is_file():
        rel_manifest = _to_posix_rel(root, manifest_path)
        provenance = manifest_data.get("provenance")
        if isinstance(provenance, Mapping) and isinstance(provenance.get("url"), str):
          _record(
              raw_url=provenance["url"],
              rel_path=rel_manifest,
              file_kind="pack",
              scope_type=scope_type,
              scope_key=pack_id,
              from_provenance=True,
              license_id=pack_license,
              reference_source=(
                  str(provenance.get("standard"))
                  if isinstance(provenance.get("standard"), str)
                  else None
              ),
          )
        watchlist = manifest_data.get("watchlist")
        if isinstance(watchlist, Mapping):
          raw_repos = watchlist.get("upstream_repos")
          if isinstance(raw_repos, list):
            for entry in raw_repos:
              if not isinstance(entry, Mapping):
                continue
              slug = entry.get("repo")
              if isinstance(slug, str) and "/" in slug.strip():
                _record(
                    raw_url=f"https://github.com/{slug.strip()}",
                    rel_path=rel_manifest,
                    file_kind="pack",
                    scope_type=scope_type,
                    scope_key=pack_id,
                    license_id=pack_license,
                    reference_source=slug.strip(),
                )
          raw_docs = watchlist.get("upstream_docs")
          if isinstance(raw_docs, list):
            for entry in raw_docs:
              if not isinstance(entry, Mapping):
                continue
              doc_url = entry.get("url")
              if isinstance(doc_url, str) and doc_url.strip():
                explicit_role = (
                    str(entry["role"]).strip()
                    if isinstance(entry.get("role"), str)
                    else None
                )
                _record(
                    raw_url=doc_url,
                    rel_path=rel_manifest,
                    file_kind="pack",
                    scope_type=scope_type,
                    scope_key=pack_id,
                    explicit_role=explicit_role,
                    license_id=pack_license,
                )

      scars_dir = pack_dir / "scars"
      if scars_dir.is_dir():
        for scar_path in sorted(scars_dir.glob("*.json")):
          scar_data = _load_json_dict(scar_path)
          if not scar_data:
            continue
          raw_url = scar_data.get("reference_url")
          if not isinstance(raw_url, str) or not raw_url.strip():
            continue
          _record(
              raw_url=raw_url,
              rel_path=_to_posix_rel(root, scar_path),
              file_kind="json",
              scope_type=scope_type,
              scope_key=pack_id,
              license_id=(
                  str(scar_data["license"])
                  if isinstance(scar_data.get("license"), str)
                  else pack_license
              ),
              reference_source=(
                  str(scar_data["reference_source"])
                  if isinstance(scar_data.get("reference_source"), str)
                  else None
              ),
          )

  links = tuple(
      DocLinkRecord(
          url=url,
          scope_types=tuple(sorted(scope_types_by_url[url])),
          scope_keys=tuple(sorted(scope_keys_by_url[url])),
          link_role=role_by_url[url],
          license=license_by_url.get(url),
          status="UNCHECKED",
      )
      for url in sorted(scope_types_by_url.keys())
  )
  sources = tuple(
      sources_by_key[key] for key in sorted(sources_by_key.keys())
  )
  return HarvestResult(links=links, sources=sources)


def _merge_link_with_existing(
    fresh: DocLinkRecord,
    existing: Optional[DocLinkRecord],
) -> DocLinkRecord:
  """Merges freshly harvested scope/role metadata with preserved check metadata."""
  if existing is None:
    return fresh
  return DocLinkRecord(
      url=fresh.url,
      scope_types=fresh.scope_types,
      scope_keys=fresh.scope_keys,
      link_role=fresh.link_role,
      license=fresh.license if fresh.license is not None else existing.license,
      http_status=existing.http_status,
      final_url=existing.final_url,
      redirected=existing.redirected,
      etag=existing.etag,
      content_sha256=existing.content_sha256,
      source_last_modified=existing.source_last_modified,
      content_changed_detected_at=existing.content_changed_detected_at,
      last_checked_at=existing.last_checked_at,
      last_incorporated_at=existing.last_incorporated_at,
      lifecycle_status=existing.lifecycle_status,
      previous_lifecycle_status=existing.previous_lifecycle_status,
      lifecycle_transition=existing.lifecycle_transition,
      lifecycle_detail=existing.lifecycle_detail,
      status=existing.status,
  )


def sync_doc_references(
    repo_root: Union[str, os.PathLike],
    *,
    ledger_path: Optional[Union[str, os.PathLike]] = None,
) -> SyncResult:
  """Re-harvests all documentation links and updates the sorted JSON ledger offline.

  Preserves existing freshness metadata for retained URLs, initializes newly
  discovered URLs as ``UNCHECKED``, prunes obsolete URLs, and writes the
  canonical JSON ledger atomically.

  Args:
    repo_root: Path to the Makeflow repository root directory.
    ledger_path: Optional explicit JSON ledger path (defaults to
      ``<repo_root>/.workflow/doc_references.json``).

  Returns:
    ``SyncResult`` summarizing link and source counts.
  """
  root = Path(os.path.abspath(os.path.expanduser(os.fspath(repo_root))))
  target_ledger = (
      Path(os.path.abspath(os.path.expanduser(os.fspath(ledger_path))))
      if ledger_path is not None
      else root / DEFAULT_LEDGER_REL_PATH
  )

  existing_by_url: Dict[str, DocLinkRecord] = {}
  if target_ledger.is_file():
    existing_by_url = dict(load_ledger(target_ledger).links)

  harvested = harvest_doc_references(root)
  merged_links: Dict[str, DocLinkRecord] = {}
  added = 0
  preserved = 0
  for link in harvested.links:
    prev = existing_by_url.get(link.url)
    if prev is None:
      added += 1
    else:
      preserved += 1
    merged_links[link.url] = _merge_link_with_existing(link, prev)

  removed = len(set(existing_by_url.keys()) - set(merged_links.keys()))
  save_ledger(target_ledger, merged_links, harvested.sources)

  return SyncResult(
      ledger_path=str(target_ledger),
      total_links=len(merged_links),
      total_sources=len(harvested.sources),
      added_links=added,
      preserved_links=preserved,
      removed_links=removed,
  )

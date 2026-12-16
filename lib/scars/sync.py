"""Single-purpose upstream synthetic scars registry synchronization CLI (GH-209, GH-378, GH-507).

Fetches https://syntheticscars.org/registry.json, updates matched ss_id records
in place while preserving renamed Makeflow IDs, canonical domain categories,
curated languages, and overridden prose, imports unmatched ss_id records in
deterministic ascending order, leaves Makeflow-owned rows untouched, writes
upstream per-scar JSON source files and ``_sync_meta.json`` when JSON source
directories are active, rebuilds SQLite and FTS5 deterministically, and prints
explicit pipeline status counts.
"""

import argparse
from datetime import datetime, timezone
import json
import os
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple
import urllib.error
import urllib.request

from lib.base_script import BaseScript, ScriptArgumentParser
from lib.scars.builder import (
    DEFAULT_SCARS_JSON_DIR,
    build_scars_db,
    load_scar_json_files,
)
from lib.scars.metadata import extract_scar_metadata, parse_json_list
from lib.scars.ontology import DOMAIN_CATEGORY_ONTOLOGY, compute_canonical_scar_id
from lib.scars.db import (
    DEFAULT_REGISTRY_URL,
    ENFORCED_SCAR_LIFECYCLES,
    LEGACY_LIFECYCLE_ALIASES,
    LIFECYCLE_ACTIVE,
    RAW_HASH_VERSION,
    backfill_raw_hashes_if_needed,
    classify_upstream_lifecycle,
    compute_raw_fields_hash,
    count_scar_pipeline_status,
    enrich_scars_cursor,
    init_scars_db_schema,
    populate_scars_fts,
    resolve_scars_db_path,
    update_db_size_meta,
    upsert_scar,
)
from lib.scars.upstream_json import (
    DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    compile_upstream_scar_record,
    format_canonical_upstream_scar_json,
    load_sync_meta,
    load_upstream_scar_json_files,
    readonly_sqlite_uri,
    upstream_scar_json_relpath,
    validate_upstream_scar_json_record,
    write_sync_meta,
    write_upstream_scar_json,
)


def _extract_ss_targets_list(item: Dict[str, Any]) -> List[str]:
  """Extract upstream workflow phases as a Python list of strings."""
  phases_raw = item.get("workflowPhases")
  if phases_raw is None:
    phases_raw = item.get("workflow_phases", [])
  if isinstance(phases_raw, list):
    return [str(x) for x in phases_raw]
  if phases_raw is None:
    return []
  return [str(phases_raw)]


def _extract_ss_targets_json(item: Dict[str, Any]) -> str:
  """Serialize upstream workflow phases into a JSON array string."""
  return json.dumps(_extract_ss_targets_list(item))


def _parse_incoming_upstream_item(item: Dict[str, Any]) -> Dict[str, Any]:
  """Parse raw upstream registry item fields, 4-field raw_hash, and lifecycle."""
  raw_upstream_id = str(item.get("id") or "").strip()
  raw_wound = str(item.get("wound", "") or "")
  raw_trap = str(item.get("trap", "") or "")
  raw_breaker = str(
      item.get("circuitBreaker") or item.get("circuit_breaker", "") or ""
  )
  raw_reflex = str(item.get("reflex", "") or "")
  incoming_hash = compute_raw_fields_hash(
      raw_wound, raw_trap, raw_breaker, raw_reflex
  )
  grad_status = str(
      item.get("graduationStatus")
      or item.get("graduation_status", "")
      or ""
  ).strip()
  raw_lifecycle = item.get("lifecycle")
  raw_enforced = (
      item.get("enforcedBy")
      if "enforcedBy" in item
      else item.get("enforced_by")
  )
  derived_lifecycle, derived_enforced = classify_upstream_lifecycle(
      grad_status,
      lifecycle=raw_lifecycle,
      enforced_by=raw_enforced,
      source="upstream",
  )
  ss_targets_list = _extract_ss_targets_list(item)
  raw_vis = item.get("visibility")
  visibility = str(raw_vis).strip() if raw_vis is not None else "public"
  return {
      "ss_id": raw_upstream_id,
      "title": str(item.get("title", "") or ""),
      "raw_category": str(item.get("category", "") or ""),
      "raw_cat_slug": str(
          item.get("categorySlug") or item.get("category_slug", "") or ""
      ),
      "visibility": visibility,
      "ss_targets_list": ss_targets_list,
      "ss_targets_json": json.dumps(ss_targets_list),
      "applies_when": str(
          item.get("appliesWhen") or item.get("applies_when", "") or ""
      ),
      "graduation_status": grad_status,
      "derived_lifecycle": derived_lifecycle,
      "derived_enforced": derived_enforced,
      "raw_wound": raw_wound,
      "raw_trap": raw_trap,
      "raw_circuit_breaker": raw_breaker,
      "raw_reflex": raw_reflex,
      "raw_hash": incoming_hash,
  }


def _reconcile_matched_upstream_record(
    existing: Dict[str, Any],
    parsed: Dict[str, Any],
) -> Tuple[Optional[str], Optional[Dict[str, Any]], List[str]]:
  """Compute the reconciled action for one matched upstream scar.

  Returns:
    Tuple of ``(action, payload_dict, notices)`` where ``action`` is one of
    ``None`` (no change), ``"status_only"``, ``"override_change"``, or
    ``"full_reset"``.
  """
  notices: List[str] = []
  raw_upstream_id = parsed["ss_id"]
  grad_status = parsed["graduation_status"]
  derived_lifecycle = parsed["derived_lifecycle"]
  derived_enforced = parsed["derived_enforced"]

  raw_existing_lc = str(existing.get("lifecycle") or LIFECYCLE_ACTIVE).strip().lower()
  existing_lifecycle = LEGACY_LIFECYCLE_ALIASES.get(
      raw_existing_lc, raw_existing_lc or LIFECYCLE_ACTIVE
  )
  locally_enforced = (
      existing_lifecycle in ENFORCED_SCAR_LIFECYCLES
      and bool(existing["enforced_by"])
  )

  if existing["raw_hash"] == parsed["raw_hash"]:
    if existing["override"] == 0:
      status_changed = existing["graduation_status"] != grad_status
      upstream_enforced_changed = (
          derived_enforced is not None
          and existing["enforced_by"] != derived_enforced
      )
      if locally_enforced and status_changed:
        notices.append(
            f"Notice: upstream status changed on locally {existing_lifecycle} scar "
            f"{existing['id']} (ss_id={raw_upstream_id}); preserved "
            f"lifecycle={existing_lifecycle!r} and enforced_by={existing['enforced_by']!r}.\n"
        )
        return (
            "status_only",
            {
                "graduation_status": grad_status,
                "lifecycle": existing_lifecycle,
                "enforced_by": existing["enforced_by"],
            },
            notices,
        )
      if (not locally_enforced) and (
          status_changed or upstream_enforced_changed
      ):
        return (
            "status_only",
            {
                "graduation_status": grad_status,
                "lifecycle": derived_lifecycle,
                "enforced_by": derived_enforced,
            },
            notices,
        )
    return None, None, notices

  if existing["override"] == 1:
    notes_suffix = (
        f" Previous override_notes: {existing['override_notes']}"
        if existing["override_notes"]
        else ""
    )
    notices.append(
        f"Notice: upstream change flagged override for reconciliation on "
        f"{existing['id']} (ss_id={raw_upstream_id}, "
        f"previous active={existing['active']}, "
        f"override={existing['override']}).{notes_suffix}\n"
    )
  elif existing["active"] == 0:
    notices.append(
        f"Notice: upstream change reset curation flags for "
        f"{existing['id']} (ss_id={raw_upstream_id}, "
        f"previous active={existing['active']}, "
        f"override={existing['override']}).\n"
    )

  existing_cat = existing["category"]
  effective_category = (
      existing_cat
      if existing_cat in DOMAIN_CATEGORY_ONTOLOGY
      else parsed["raw_category"]
  )
  effective_cat_slug = (
      existing.get("category_slug") or existing_cat.lower()
      if existing_cat in DOMAIN_CATEGORY_ONTOLOGY
      else parsed["raw_cat_slug"]
  )
  meta_input: Dict[str, Any] = {
      "id": existing["id"],
      "ss_id": raw_upstream_id,
      "title": parsed["title"],
      "category": effective_category,
      "category_slug": effective_cat_slug,
      "workflow_phases": parsed["ss_targets_list"],
      "ss_targets": parsed["ss_targets_list"],
      "applies_when": parsed["applies_when"],
      "raw_wound": parsed["raw_wound"],
      "raw_trap": parsed["raw_trap"],
      "raw_circuit_breaker": parsed["raw_circuit_breaker"],
      "raw_reflex": parsed["raw_reflex"],
  }
  if existing["languages"]:
    meta_input["languages"] = existing["languages"]
  if existing["override"] == 1 and "wound" in existing:
    meta_input["wound"] = existing.get("wound")
    meta_input["trap"] = existing.get("trap")
    meta_input["circuit_breaker"] = existing.get("circuit_breaker")
    meta_input["reflex"] = existing.get("reflex")
    meta_input["socratic_probe"] = existing.get("socratic_probe")
    meta_input["keywords"] = existing.get("keywords")
  meta = extract_scar_metadata(meta_input)
  domain = meta["domain_category"]

  common = {
      "ss_id": raw_upstream_id,
      "title": parsed["title"],
      "category": domain,
      "category_slug": domain.lower(),
      "visibility": parsed["visibility"],
      "languages": meta["languages"],
      "frameworks": meta["frameworks"],
      "diagnostic_codes": meta["diagnostic_codes"],
      "mf_targets": meta["mf_targets"],
      "workflow_phases": meta["workflow_phases"],
      "ss_targets": parsed["ss_targets_list"],
      "ss_targets_json": parsed["ss_targets_json"],
      "applies_when": parsed["applies_when"],
      "graduation_status": grad_status,
      "raw_wound": parsed["raw_wound"],
      "raw_trap": parsed["raw_trap"],
      "raw_circuit_breaker": parsed["raw_circuit_breaker"],
      "raw_reflex": parsed["raw_reflex"],
      "raw_hash": parsed["raw_hash"],
  }
  if existing["override"] == 1:
    common["vetted"] = 0
    return "override_change", common, notices

  if locally_enforced:
    notices.append(
        f"Notice: upstream change on locally {existing_lifecycle} scar "
        f"{existing['id']} (ss_id={raw_upstream_id}); preserved "
        f"lifecycle={existing_lifecycle!r} and enforced_by={existing['enforced_by']!r}.\n"
    )
  common.update({
      "wound": None,
      "trap": None,
      "circuit_breaker": None,
      "reflex": None,
      "socratic_probe": None,
      "keywords": meta["keywords"],
      "active": 1,
      "vetted": 0,
      "override": 0,
      "override_notes": None,
      "lifecycle": existing_lifecycle if locally_enforced else derived_lifecycle,
      "enforced_by": (
          existing["enforced_by"] if locally_enforced else derived_enforced
      ),
  })
  return "full_reset", common, notices


def _build_unmatched_upstream_record(
    parsed: Dict[str, Any],
    reserved_ids: Set[str],
) -> Dict[str, Any]:
  """Allocate a canonical Makeflow ID and build a new unprocessed upstream record."""
  raw_upstream_id = parsed["ss_id"]
  seed_meta = extract_scar_metadata({
      "id": raw_upstream_id,
      "ss_id": raw_upstream_id,
      "title": parsed["title"],
      "category": parsed["raw_category"],
      "category_slug": parsed["raw_cat_slug"],
      "workflow_phases": parsed["ss_targets_list"],
      "ss_targets": parsed["ss_targets_list"],
      "applies_when": parsed["applies_when"],
      "raw_wound": parsed["raw_wound"],
      "raw_trap": parsed["raw_trap"],
      "raw_circuit_breaker": parsed["raw_circuit_breaker"],
      "raw_reflex": parsed["raw_reflex"],
  })
  domain = seed_meta["domain_category"]
  canonical_id = compute_canonical_scar_id(
      raw_id=raw_upstream_id,
      domain=domain,
      languages=seed_meta["languages"],
      reserved_ids=reserved_ids,
  )
  final_meta = extract_scar_metadata({
      "id": canonical_id,
      "ss_id": raw_upstream_id,
      "title": parsed["title"],
      "category": domain,
      "category_slug": domain.lower(),
      "workflow_phases": parsed["ss_targets_list"],
      "ss_targets": parsed["ss_targets_list"],
      "applies_when": parsed["applies_when"],
      "raw_wound": parsed["raw_wound"],
      "raw_trap": parsed["raw_trap"],
      "raw_circuit_breaker": parsed["raw_circuit_breaker"],
      "raw_reflex": parsed["raw_reflex"],
  })
  return format_canonical_upstream_scar_json({
      "id": canonical_id,
      "ss_id": raw_upstream_id,
      "original_id": None,
      "title": parsed["title"],
      "category": domain,
      "visibility": parsed["visibility"],
      "languages": final_meta["languages"],
      "frameworks": final_meta["frameworks"],
      "diagnostic_codes": final_meta["diagnostic_codes"],
      "mf_targets": final_meta["mf_targets"],
      "workflow_phases": final_meta["workflow_phases"],
      "ss_targets": parsed["ss_targets_list"],
      "applies_when": parsed["applies_when"],
      "graduation_status": parsed["graduation_status"],
      "raw_wound": parsed["raw_wound"],
      "raw_trap": parsed["raw_trap"],
      "raw_circuit_breaker": parsed["raw_circuit_breaker"],
      "raw_reflex": parsed["raw_reflex"],
      "raw_hash": parsed["raw_hash"],
      "wound": None,
      "trap": None,
      "circuit_breaker": None,
      "reflex": None,
      "socratic_probe": None,
      "keywords": final_meta["keywords"],
      "active": 1,
      "vetted": 0,
      "override": 0,
      "override_notes": None,
      "lifecycle": parsed["derived_lifecycle"],
      "enforced_by": parsed["derived_enforced"],
      "license": None,
      "reference_source": None,
      "reference_url": None,
  })


class SyncSyntheticScarsScript(BaseScript):
  """Template Method CLI syncing upstream syntheticscars.org records into JSON and SQLite."""

  def __init__(self) -> None:
    """Initialize SyncSyntheticScarsScript with default registry URL and DB state."""
    super().__init__()
    self.db_path: str = ""
    self.upstream_dir: Optional[str] = None
    self.scars_dir: Optional[str] = None
    self.url: str = DEFAULT_REGISTRY_URL
    self.has_fts5: bool = False
    self.conn: Optional[sqlite3.Connection] = None

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parse CLI arguments accepting ``--db-path``, ``--upstream-dir``, and ``--scars-dir``.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = ScriptArgumentParser(
        prog="sync_synthetic_scars.py",
        description=(
            "Synchronize upstream syntheticscars.org records into per-scar "
            "JSON source files and compile SQLite deterministically."
        ),
        epilog=(
            "Examples:\n"
            "  python3 scripts/sync_synthetic_scars.py\n"
            "  python3 scripts/sync_synthetic_scars.py --db-path skills/makeflow/data/scars_registry.db "
            "--upstream-dir skills/makeflow/data/scars_upstream --scars-dir skills/makeflow/data/scars"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    parser.add_argument(
        "--upstream-dir",
        default=None,
        help=(
            "Optional directory for upstream per-scar JSON files "
            "(defaults to skills/makeflow/data/scars_upstream when targeting the bundled DB)."
        ),
    )
    parser.add_argument(
        "--scars-dir",
        default=None,
        help=(
            "Optional directory for Makeflow per-scar JSON files "
            "(defaults to skills/makeflow/data/scars when syncing the bundled DB)."
        ),
    )
    parsed = parser.parse_args(self.raw_args)
    self.db_path = resolve_scars_db_path(db_path=parsed.db_path)
    bundled_db = resolve_scars_db_path(db_path=None)
    targeting_bundled = os.path.realpath(self.db_path) == os.path.realpath(
        bundled_db
    )

    if parsed.upstream_dir is not None:
      cleaned_up = str(parsed.upstream_dir).strip()
      self.upstream_dir = (
          os.path.abspath(os.path.expanduser(cleaned_up)) if cleaned_up else None
      )
    elif targeting_bundled and os.path.isdir(DEFAULT_UPSTREAM_SCARS_JSON_DIR):
      self.upstream_dir = os.path.abspath(DEFAULT_UPSTREAM_SCARS_JSON_DIR)
    else:
      self.upstream_dir = None

    if parsed.scars_dir is not None:
      cleaned_mf = str(parsed.scars_dir).strip()
      self.scars_dir = (
          os.path.abspath(os.path.expanduser(cleaned_mf)) if cleaned_mf else None
      )
    elif self.upstream_dir is not None and targeting_bundled:
      self.scars_dir = os.path.abspath(DEFAULT_SCARS_JSON_DIR)
    else:
      self.scars_dir = None

  def setup(self) -> None:
    """Ensure parent directories for the SQLite database and upstream JSON exist."""
    if self.db_path:
      os.makedirs(
          os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True
      )
    if self.upstream_dir:
      os.makedirs(self.upstream_dir, exist_ok=True)

  def _fetch_registry_payload(
      self, current_etag: Optional[str]
  ) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str], bool, int]:
    """Fetch upstream registry JSON with optional ETag conditional request.

    Returns:
      Tuple of ``(scars_list, new_etag, not_modified, error_code)``.
    """
    req = urllib.request.Request(
        self.url,
        headers={
            "User-Agent": "makeflow-sync/1.0",
            "Accept": "application/json",
        },
    )
    if current_etag:
      req.add_header("If-None-Match", current_etag)

    new_etag: Optional[str] = None
    try:
      with urllib.request.urlopen(req, timeout=30) as resp:
        status_code = getattr(resp, "status", None)
        if status_code is None and hasattr(resp, "getcode"):
          status_code = resp.getcode()

        if status_code == 304:
          return None, current_etag, True, 0

        new_etag = (
            resp.headers.get("ETag") if hasattr(resp, "headers") else None
        )
        if not new_etag and hasattr(resp, "info"):
          info_hdrs = resp.info()
          if info_hdrs:
            new_etag = info_hdrs.get("ETag")

        raw_body = resp.read().decode("utf-8")
        data = json.loads(raw_body)
    except urllib.error.HTTPError as exc:
      if exc.code == 304:
        return None, current_etag, True, 0
      self.stderr.write(f"Error: HTTP error during sync: {exc}\n")
      return None, None, False, 1
    except Exception as exc:  # pylint: disable=broad-except
      self.stderr.write(
          f"Error: Failed to fetch or parse registry JSON: {exc}\n"
      )
      return None, None, False, 1

    scars_list = data.get("scars", []) if isinstance(data, dict) else data
    if not isinstance(scars_list, list):
      self.stderr.write(
          "Error: Registry response does not contain a valid scar list.\n"
      )
      return None, None, False, 1
    return scars_list, new_etag, False, 0

  def _run_json_sync(self) -> int:
    """Sync upstream registry into per-scar JSON files and rebuild SQLite deterministically."""
    assert self.upstream_dir is not None
    up_loaded, up_errors = load_upstream_scar_json_files(
        self.upstream_dir, allow_empty=True
    )
    if up_errors:
      self.stderr.write(
          "Error: Existing upstream scar JSON validation failed:\n"
          + "\n".join(up_errors)
          + "\n"
      )
      return 1

    reserved_ids: Set[str] = set()
    existing_by_ss_id: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    makeflow_ss_ids: Set[str] = set()

    if self.scars_dir is not None:
      mf_loaded, mf_errors = load_scar_json_files(self.scars_dir)
      if mf_errors:
        self.stderr.write(
            "Error: Existing Makeflow scar JSON validation failed:\n"
            + "\n".join(mf_errors)
            + "\n"
        )
        return 1
      for _, mf_rec in mf_loaded:
        reserved_ids.add(str(mf_rec["id"]).strip())
    elif os.path.isfile(self.db_path):
      ro_conn = sqlite3.connect(readonly_sqlite_uri(self.db_path), uri=True)
      try:
        ro_cur = ro_conn.cursor()
        ro_cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
        )
        if ro_cur.fetchone() is not None:
          ro_cur.execute(
              "SELECT id, ss_id FROM scars WHERE LOWER(COALESCE(source, '')) = 'makeflow'"
          )
          for row_id, row_ss_id in ro_cur.fetchall():
            if row_id:
              reserved_ids.add(str(row_id).strip())
            if row_ss_id:
              makeflow_ss_ids.add(str(row_ss_id).strip())
      finally:
        ro_conn.close()

    for rel_path, rec in up_loaded:
      scar_id = str(rec["id"]).strip()
      ss_id = str(rec["ss_id"]).strip()
      reserved_ids.add(scar_id)
      existing_by_ss_id[ss_id] = (rel_path, format_canonical_upstream_scar_json(rec))

    sync_meta = load_sync_meta(self.upstream_dir)
    current_etag = sync_meta.get("etag") or None

    scars_list, new_etag, not_modified, err_code = self._fetch_registry_payload(
        current_etag
    )
    if err_code != 0:
      return err_code

    if not_modified:
      if not os.path.isfile(self.db_path) or os.path.getsize(self.db_path) == 0:
        if self.scars_dir is not None:
          build_scars_db(
              self.db_path,
              self.scars_dir,
              upstream_dir=self.upstream_dir,
              allow_empty_upstream=True,
          )
        else:
          self._compile_upstream_only_into_db(
              [rec for _, rec in existing_by_ss_id.values()],
              etag=current_etag or "",
              last_synced_at=sync_meta.get("last_synced_at", ""),
          )
      self.stdout.write(
          f"Scars database is up to date (HTTP 304 Not Modified, ETag: {current_etag}).\n"
      )
      self.conn = sqlite3.connect(readonly_sqlite_uri(self.db_path), uri=True)
      self._emit_status_counts(self.conn.cursor())
      return 0

    assert scars_list is not None
    matched_items: List[Dict[str, Any]] = []
    unmatched_items: List[Dict[str, Any]] = []
    seen_upstream_ids: Set[str] = set()
    for item in scars_list:
      if not isinstance(item, dict):
        continue
      raw_upstream_id = str(item.get("id") or "").strip()
      if not raw_upstream_id or raw_upstream_id in seen_upstream_ids:
        continue
      seen_upstream_ids.add(raw_upstream_id)
      if raw_upstream_id in makeflow_ss_ids:
        continue
      if raw_upstream_id in existing_by_ss_id:
        matched_items.append(item)
      else:
        unmatched_items.append(item)

    updated_count = 0
    inserted_count = 0
    reset_notices: List[str] = []
    pending_writes: List[Tuple[Optional[str], Dict[str, Any]]] = []
    validation_errors: List[str] = []

    for item in matched_items:
      parsed = _parse_incoming_upstream_item(item)
      raw_upstream_id = parsed["ss_id"]
      old_rel, existing = existing_by_ss_id[raw_upstream_id]
      action, delta, notices = _reconcile_matched_upstream_record(
          existing, parsed
      )
      reset_notices.extend(notices)
      if action is None or delta is None:
        continue
      updated = dict(existing)
      for key, val in delta.items():
        if key not in ("category_slug", "ss_targets_json"):
          updated[key] = val
      canonical = format_canonical_upstream_scar_json(updated)
      validation_errors.extend(validate_upstream_scar_json_record(canonical))
      pending_writes.append((old_rel, canonical))
      existing_by_ss_id[raw_upstream_id] = (
          upstream_scar_json_relpath(canonical),
          canonical,
      )
      updated_count += 1

    unmatched_items.sort(key=lambda rec: str(rec.get("id") or "").strip())
    for item in unmatched_items:
      parsed = _parse_incoming_upstream_item(item)
      new_rec = _build_unmatched_upstream_record(parsed, reserved_ids)
      validation_errors.extend(validate_upstream_scar_json_record(new_rec))
      pending_writes.append((None, new_rec))
      existing_by_ss_id[parsed["ss_id"]] = (
          upstream_scar_json_relpath(new_rec),
          new_rec,
      )
      inserted_count += 1

    # BLOCKER-1: Fail closed before writing any JSON file, unlinking paths, or
    # updating _sync_meta.json if any incoming upstream record fails validation.
    if validation_errors:
      self.stderr.write(
          "Error: Incoming upstream scar validation failed:\n"
          + "\n".join(validation_errors)
          + "\n"
      )
      return 1

    prev_sync_meta = dict(sync_meta)
    try:
      for old_rel, rec in pending_writes:
        new_rel = write_upstream_scar_json(self.upstream_dir, rec)
        if old_rel is not None and old_rel != new_rel:
          old_abs = os.path.join(self.upstream_dir, *old_rel.split("/"))
          if os.path.isfile(old_abs):
            os.unlink(old_abs)

      now_iso = datetime.now(timezone.utc).isoformat()
      write_sync_meta(
          self.upstream_dir,
          etag=new_etag or "",
          last_synced_at=now_iso,
      )

      if self.scars_dir is not None:
        build_scars_db(
            self.db_path,
            self.scars_dir,
            upstream_dir=self.upstream_dir,
            allow_empty_upstream=True,
        )
      else:
        self._compile_upstream_only_into_db(
            [rec for _, rec in existing_by_ss_id.values()],
            etag=new_etag or "",
            last_synced_at=now_iso,
        )
    except Exception as exc:  # pylint: disable=broad-except
      if prev_sync_meta:
        try:
          write_sync_meta(
              self.upstream_dir,
              etag=prev_sync_meta.get("etag", ""),
              last_synced_at=prev_sync_meta.get("last_synced_at", ""),
          )
        except OSError:
          pass
      self.stderr.write(
          f"Error: Failed to synchronize scars into JSON and database: {exc}\n"
      )
      return 1

    for notice in reset_notices:
      self.stdout.write(notice)
    self.stdout.write(
        f"Synchronized upstream registry into '{self.db_path}' "
        f"(inserted={inserted_count}, updated={updated_count}).\n"
    )
    self.conn = sqlite3.connect(readonly_sqlite_uri(self.db_path), uri=True)
    self._emit_status_counts(self.conn.cursor())
    return 0

  def _compile_upstream_only_into_db(
      self,
      records: List[Dict[str, Any]],
      *,
      etag: str,
      last_synced_at: str,
  ) -> None:
    """Compile upstream JSON records into SQLite while preserving Makeflow rows."""
    conn = sqlite3.connect(self.db_path)
    try:
      has_fts5 = init_scars_db_schema(conn)
      cur = conn.cursor()
      cur.execute("BEGIN TRANSACTION")
      compiled = sorted(
          [compile_upstream_scar_record(r) for r in records],
          key=lambda rec: str(rec["id"]),
      )
      for rec in compiled:
        upsert_scar(
            self.db_path, rec, conn=conn, rebuild_fts=False, commit=False
        )
      if has_fts5:
        populate_scars_fts(cur)
      cur.execute("SELECT COUNT(*) FROM scars")
      total_count = int(cur.fetchone()[0])
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('raw_hash_version', ?)",
          (RAW_HASH_VERSION,),
      )
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('etag', ?)",
          (etag,),
      )
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('last_synced_at', ?)",
          (last_synced_at,),
      )
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('total_scars', ?)",
          (str(total_count),),
      )
      conn.commit()
      conn.execute("VACUUM")
      update_db_size_meta(conn, self.db_path)
    except Exception:
      conn.rollback()
      raise
    finally:
      conn.close()

  def _emit_status_counts(self, cur: sqlite3.Cursor) -> None:
    """Print explicit pipeline and curation counts.

    Args:
      cur: Open SQLite cursor on an initialized scars database.
    """
    counts = count_scar_pipeline_status(cur)
    self.stdout.write(
        f"Total scars: {counts['total']}\n"
        f"Complete scars: {counts['complete']}\n"
        f"Scars needing processing: {counts['needs_processing']}\n"
        f"Scars needing override reconciliation: {counts['needs_reconciliation']}\n"
        f"Active scars: {counts['active']}\n"
        f"Inactive scars: {counts['inactive']}\n"
        f"Hybrid scars: {counts['hybrid']}\n"
        f"Automated scars: {counts['automated']}\n"
        f"Dormant scars: {counts['dormant']}\n"
        f"Vetted scars: {counts['vetted']}\n"
        f"Unvetted scars: {counts['unvetted']}\n"
        f"Overridden scars: {counts['overridden']}\n"
    )

  def run(self) -> int:
    """Fetch upstream registry JSON, reconcile records, and print status counts.

    Returns:
      Process exit code (0 on success, 1 on network/parse/database error).
    """
    if self.upstream_dir is not None:
      return self._run_json_sync()

    self.conn = sqlite3.connect(self.db_path)
    self.has_fts5 = init_scars_db_schema(self.conn)
    backfilled = backfill_raw_hashes_if_needed(self.conn)

    current_etag: Optional[str] = None
    if backfilled == 0:
      cur = self.conn.cursor()
      cur.execute("SELECT value FROM meta WHERE key = 'etag'")
      etag_row = cur.fetchone()
      if etag_row and etag_row[0]:
        current_etag = str(etag_row[0])

    scars_list, new_etag, not_modified, err_code = self._fetch_registry_payload(
        current_etag
    )
    if err_code != 0:
      return err_code
    if not_modified:
      self.stdout.write(
          f"Scars database is up to date (HTTP 304 Not Modified, ETag: {current_etag}).\n"
      )
      self._emit_status_counts(self.conn.cursor())
      return 0
    assert scars_list is not None

    cur = self.conn.cursor()
    cur.execute("BEGIN TRANSACTION")
    updated_count = 0
    inserted_count = 0
    modified = False
    reset_notices: List[str] = []
    try:
      cur.execute(
          "SELECT id, ss_id, raw_hash, source, active, vetted, override, "
          "override_notes, category, category_slug, languages, "
          "graduation_status, lifecycle, enforced_by FROM scars"
      )
      reserved_ids: Set[str] = set()
      existing_by_ss_id: Dict[str, Dict[str, Any]] = {}
      for (
          row_id,
          row_ss_id,
          row_hash,
          row_source,
          row_active,
          row_vetted,
          row_override,
          row_override_notes,
          row_category,
          row_category_slug,
          row_languages,
          row_grad_status,
          row_lifecycle,
          row_enforced_by,
      ) in cur.fetchall():
        reserved_ids.add(row_id)
        src = (row_source or "upstream").strip().lower()
        row_info = {
            "id": row_id,
            "ss_id": row_ss_id,
            "raw_hash": row_hash,
            "source": src,
            "active": int(1 if row_active is None else row_active),
            "vetted": int(0 if row_vetted is None else row_vetted),
            "override": int(0 if row_override is None else row_override),
            "override_notes": (
                str(row_override_notes).strip()
                if row_override_notes is not None
                else ""
            ),
            "category": str(row_category or "").strip().upper(),
            "category_slug": str(row_category_slug or "").strip().lower(),
            "languages": parse_json_list(row_languages),
            "graduation_status": str(row_grad_status or "").strip(),
            "lifecycle": str(row_lifecycle or "active").strip().lower() or "active",
            "enforced_by": (
                str(row_enforced_by).strip()
                if row_enforced_by is not None and str(row_enforced_by).strip()
                else None
            ),
        }
        if src == "makeflow":
          if row_ss_id:
            existing_by_ss_id[row_ss_id] = row_info
          continue
        ss_key = row_ss_id or row_id
        existing_by_ss_id[ss_key] = row_info

      matched_items: List[Dict[str, Any]] = []
      unmatched_items: List[Dict[str, Any]] = []
      seen_upstream_ids: Set[str] = set()
      for item in scars_list:
        if not isinstance(item, dict):
          continue
        raw_upstream_id = str(item.get("id") or "").strip()
        if not raw_upstream_id or raw_upstream_id in seen_upstream_ids:
          continue
        seen_upstream_ids.add(raw_upstream_id)
        if raw_upstream_id in existing_by_ss_id:
          matched_items.append(item)
        else:
          unmatched_items.append(item)

      # 1.a Matched ss_id: check 4-field raw_hash; update in place if changed
      for item in matched_items:
        parsed = _parse_incoming_upstream_item(item)
        raw_upstream_id = parsed["ss_id"]
        existing = existing_by_ss_id[raw_upstream_id]
        if existing["source"] == "makeflow":
          continue
        if existing["raw_hash"] == parsed["raw_hash"] and existing["ss_id"] is None:
          cur.execute(
              "UPDATE scars SET ss_id = ? WHERE id = ?",
              (raw_upstream_id, existing["id"]),
          )
          modified = True
        action, delta, notices = _reconcile_matched_upstream_record(
            existing, parsed
        )
        reset_notices.extend(notices)
        if action is None or delta is None:
          continue
        if action == "status_only":
          cur.execute(
              """
              UPDATE scars
              SET graduation_status = ?,
                  lifecycle = ?,
                  enforced_by = ?
              WHERE id = ?
              """,
              (
                  delta["graduation_status"],
                  delta["lifecycle"],
                  delta["enforced_by"],
                  existing["id"],
              ),
          )
        elif action == "override_change":
          cur.execute(
              """
              UPDATE scars
              SET ss_id = ?,
                  title = ?,
                  category = ?,
                  category_slug = ?,
                  visibility = ?,
                  workflow_phases = ?,
                  ss_targets = ?,
                  mf_targets = ?,
                  applies_when = ?,
                  graduation_status = ?,
                  raw_wound = ?,
                  raw_trap = ?,
                  raw_circuit_breaker = ?,
                  raw_reflex = ?,
                  raw_hash = ?,
                  vetted = 0,
                  languages = ?,
                  frameworks = ?,
                  diagnostic_codes = ?
              WHERE id = ?
              """,
              (
                  delta["ss_id"],
                  delta["title"],
                  delta["category"],
                  delta["category_slug"],
                  delta["visibility"],
                  json.dumps(delta["workflow_phases"]),
                  delta["ss_targets_json"],
                  json.dumps(delta["mf_targets"]),
                  delta["applies_when"],
                  delta["graduation_status"],
                  delta["raw_wound"],
                  delta["raw_trap"],
                  delta["raw_circuit_breaker"],
                  delta["raw_reflex"],
                  delta["raw_hash"],
                  json.dumps(delta["languages"]),
                  json.dumps(delta["frameworks"]),
                  json.dumps(delta["diagnostic_codes"]),
                  existing["id"],
              ),
          )
        else:
          cur.execute(
              """
              UPDATE scars
              SET ss_id = ?,
                  title = ?,
                  category = ?,
                  category_slug = ?,
                  visibility = ?,
                  workflow_phases = ?,
                  ss_targets = ?,
                  mf_targets = ?,
                  applies_when = ?,
                  graduation_status = ?,
                  raw_wound = ?,
                  raw_trap = ?,
                  raw_circuit_breaker = ?,
                  raw_reflex = ?,
                  raw_hash = ?,
                  wound = NULL,
                  trap = NULL,
                  circuit_breaker = NULL,
                  reflex = NULL,
                  socratic_probe = NULL,
                  active = 1,
                  vetted = 0,
                  override = 0,
                  lifecycle = ?,
                  enforced_by = ?,
                  keywords = ?,
                  languages = ?,
                  frameworks = ?,
                  diagnostic_codes = ?
              WHERE id = ?
              """,
              (
                  delta["ss_id"],
                  delta["title"],
                  delta["category"],
                  delta["category_slug"],
                  delta["visibility"],
                  json.dumps(delta["workflow_phases"]),
                  delta["ss_targets_json"],
                  json.dumps(delta["mf_targets"]),
                  delta["applies_when"],
                  delta["graduation_status"],
                  delta["raw_wound"],
                  delta["raw_trap"],
                  delta["raw_circuit_breaker"],
                  delta["raw_reflex"],
                  delta["raw_hash"],
                  delta["lifecycle"],
                  delta["enforced_by"],
                  json.dumps(delta["keywords"]),
                  json.dumps(delta["languages"]),
                  json.dumps(delta["frameworks"]),
                  json.dumps(delta["diagnostic_codes"]),
                  existing["id"],
              ),
          )
        updated_count += 1
        modified = True

      # 1.b Unmatched ss_id: sort ascending and derive deterministic Makeflow ID
      unmatched_items.sort(key=lambda rec: str(rec.get("id") or "").strip())
      for item in unmatched_items:
        parsed = _parse_incoming_upstream_item(item)
        new_rec = _build_unmatched_upstream_record(parsed, reserved_ids)
        cur.execute(
            """
            INSERT INTO scars (
                id, ss_id, title, category, category_slug, visibility,
                workflow_phases, ss_targets, mf_targets, applies_when,
                graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
                raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
                socratic_probe, source, original_id,
                keywords, languages, frameworks, diagnostic_codes,
                active, vetted, override, override_notes,
                lifecycle, enforced_by
            ) VALUES (
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, NULL, NULL, NULL, NULL,
                NULL, 'upstream', NULL,
                ?, ?, ?, ?,
                1, 0, 0, NULL,
                ?, ?
            )
            """,
            (
                new_rec["id"],
                new_rec["ss_id"],
                new_rec["title"],
                new_rec["category"],
                new_rec["category"].lower(),
                new_rec["visibility"],
                json.dumps(new_rec["workflow_phases"]),
                parsed["ss_targets_json"],
                json.dumps(new_rec["mf_targets"]),
                new_rec["applies_when"],
                new_rec["graduation_status"],
                new_rec["raw_wound"],
                new_rec["raw_trap"],
                new_rec["raw_circuit_breaker"],
                new_rec["raw_reflex"],
                new_rec["raw_hash"],
                json.dumps(new_rec["keywords"]),
                json.dumps(new_rec["languages"]),
                json.dumps(new_rec["frameworks"]),
                json.dumps(new_rec["diagnostic_codes"]),
                new_rec["lifecycle"],
                new_rec["enforced_by"],
            ),
        )
        inserted_count += 1
        modified = True

      cur.execute(
          """
          SELECT id FROM scars
          WHERE COALESCE(source, 'upstream') != 'makeflow'
            AND (keywords IS NULL OR keywords = '')
          """
      )
      unenriched_ids = [r[0] for r in cur.fetchall()]
      if unenriched_ids:
        enrich_scars_cursor(cur, scar_ids=unenriched_ids)
        modified = True

      cur.execute("SELECT COUNT(*) FROM scars")
      total_count = int(cur.fetchone()[0])

      if self.has_fts5:
        cur.execute("SELECT COUNT(*) FROM scars_fts")
        fts_count = int(cur.fetchone()[0])
        if modified or (fts_count == 0 and total_count > 0):
          populate_scars_fts(cur)

      now_iso = datetime.now(timezone.utc).isoformat()
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('etag', ?)",
          (new_etag or "",),
      )
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('last_synced_at', ?)",
          (now_iso,),
      )
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('total_scars', ?)",
          (str(total_count),),
      )
      self.conn.commit()
      if modified:
        self.conn.execute("VACUUM")
      update_db_size_meta(self.conn, self.db_path)
    except Exception as exc:  # pylint: disable=broad-except
      self.conn.rollback()
      self.stderr.write(
          f"Error: Failed to synchronize scars into database: {exc}\n"
      )
      return 1

    for notice in reset_notices:
      self.stdout.write(notice)
    self.stdout.write(
        f"Synchronized upstream registry into '{self.db_path}' "
        f"(inserted={inserted_count}, updated={updated_count}).\n"
    )
    self._emit_status_counts(self.conn.cursor())
    return 0

  def cleanup(self, exit_code: int) -> None:
    """Close SQLite connection if open.

    Args:
      exit_code: Process exit status produced by ``run()``.
    """
    if self.conn is not None:
      try:
        self.conn.close()
      except sqlite3.Error as exc:
        self.stderr.write(f"Warning: failed to close SQLite connection: {exc}\n")
      self.conn = None

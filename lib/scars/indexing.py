"""Synthetic scar FTS5 indexing, metadata enrichment, upsert, and lifecycle writers (GH-317, GH-523).

Provides deterministic metadata enrichment over SQLite cursors and databases,
re-exports ``populate_scars_fts``, and implements the single-writer
``upsert_scar``, ``set_scar_lifecycle_in_db``, and ``automate_scar_in_db``
pipelines keeping rows, metadata, and ``scars_fts`` synchronized.
"""

import json
import os
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from lib.scars.metadata import extract_scar_metadata
from lib.scars.ontology import (
    TARGET_INT_TO_PHASE_LABEL,
    extract_id_namespace_prefix,
    is_framework_scar_id,
    normalize_domain_category,
    parse_canonical_framework_namespace,
)
from lib.scars.paths import resolve_scars_db_path
from lib.scars.schema import (
    ENFORCED_SCAR_LIFECYCLES,
    LIFECYCLE_AUTOMATED,
    RAW_HASH_VERSION,
    _serialize_json_list_field,
    compute_raw_fields_hash,
    init_scars_db_schema,
    normalize_applications_list,
    normalize_enforced_by,
    normalize_lifecycle,
    normalize_provenance_field,
    normalize_version_scope_field,
    populate_scars_fts,
    update_db_size_meta,
    validate_applications_field,
    validate_lifecycle_enforcement,
    validate_provenance_fields,
    validate_version_scope_fields,
)

_UNSET = object()


def _resolve_framework_scar_frameworks(
    scar_id: str,
    raw_frameworks: Any,
) -> List[str]:
  """Resolves exact lowercase deduplicated frameworks for a ``SCAR-FW-*`` row.

  Never falls back to prose-extracted metadata. Uses explicit entries when
  present, or derives ``[fw_key]`` from the canonical ``SCAR-FW-*`` ID
  namespace, returning ``[]`` if the namespace is unrecognized.
  """
  candidates: Sequence[Any] = ()
  if isinstance(raw_frameworks, str) and raw_frameworks.strip():
    try:
      parsed = json.loads(raw_frameworks)
      if isinstance(parsed, list):
        candidates = parsed
    except (TypeError, ValueError):
      candidates = ()
  elif isinstance(raw_frameworks, (list, tuple)):
    candidates = raw_frameworks

  resolved: List[str] = []
  seen = set()
  for item in candidates:
    norm = str(item).strip().lower()
    if norm and norm not in seen:
      seen.add(norm)
      resolved.append(norm)
  if resolved:
    return resolved

  try:
    fw_key, _ = parse_canonical_framework_namespace(
        extract_id_namespace_prefix(scar_id)
    )
    return [fw_key]
  except ValueError:
    return []


def enrich_scars_cursor(
    cur: sqlite3.Cursor,
    scar_ids: Optional[Sequence[str]] = None,
) -> int:
  """Populates metadata columns in ``scars`` for all or specified scar IDs.

  Preserves non-empty curated ``keywords`` and ``languages`` already stored on
  each row while refreshing frameworks, diagnostic codes, and Makeflow targets.

  Args:
    cur: Open SQLite cursor.
    scar_ids: Optional sequence of canonical Makeflow scar IDs to enrich.

  Returns:
    Number of enriched rows.
  """
  base_cols = (
      "id, title, category, category_slug, workflow_phases,"
      " ss_targets, applies_when, raw_wound, raw_trap, raw_circuit_breaker,"
      " raw_reflex, wound, trap, circuit_breaker, reflex, socratic_probe,"
      " original_id, keywords, languages, frameworks"
  )
  if scar_ids is not None:
    if not scar_ids:
      return 0
    placeholders = ", ".join(["?"] * len(scar_ids))
    cur.execute(
        f"SELECT {base_cols} FROM scars WHERE id IN ({placeholders})",
        tuple(scar_ids),
    )
  else:
    cur.execute(f"SELECT {base_cols} FROM scars")
  rows = cur.fetchall()
  enriched_count = 0
  for r in rows:
    raw_ss_targets = r[5]
    if raw_ss_targets is None:
      raw_ss_targets = r[4]
    scar_row = {
        "id": r[0],
        "title": r[1],
        "category": r[2],
        "category_slug": r[3],
        "workflow_phases": r[4],
        "ss_targets": raw_ss_targets,
        "applies_when": r[6],
        "raw_wound": r[7],
        "raw_trap": r[8],
        "raw_circuit_breaker": r[9],
        "raw_reflex": r[10],
        "wound": r[11],
        "trap": r[12],
        "circuit_breaker": r[13],
        "reflex": r[14],
        "socratic_probe": r[15],
        "original_id": r[16],
        "keywords": r[17],
        "languages": r[18],
    }
    meta = extract_scar_metadata(scar_row)
    if is_framework_scar_id(r[0]):
      frameworks_out = _resolve_framework_scar_frameworks(r[0], r[19])
    else:
      frameworks_out = meta["frameworks"]
    cur.execute(
        """
        UPDATE scars
        SET keywords = ?,
            languages = ?,
            frameworks = ?,
            diagnostic_codes = ?,
            workflow_phases = ?,
            ss_targets = ?,
            mf_targets = ?
        WHERE id = ?
        """,
        (
            json.dumps(meta["keywords"]),
            json.dumps(meta["languages"]),
            json.dumps(frameworks_out),
            json.dumps(meta["diagnostic_codes"]),
            json.dumps(meta["workflow_phases"]),
            raw_ss_targets,
            json.dumps(meta["mf_targets"]),
            r[0],
        ),
    )
    enriched_count += 1
  return enriched_count


def enrich_scars_database(db_path: str) -> Dict[str, Any]:
  """Enriches metadata columns and rebuilds FTS5 index for all scars in ``db_path``.

  Args:
    db_path: Path to SQLite scars registry database.

  Returns:
    Summary dictionary with ``db_path``, ``enriched``, ``enriched_scars``, and
    ``total_scars``.
  """
  resolved_path = resolve_scars_db_path(db_path=db_path)
  if not os.path.isfile(resolved_path):
    return {
        "db_path": resolved_path,
        "enriched": 0,
        "enriched_scars": 0,
        "total_scars": 0,
    }

  conn = sqlite3.connect(resolved_path)
  try:
    has_fts5 = init_scars_db_schema(conn)
    cur = conn.cursor()
    cur.execute("BEGIN TRANSACTION")
    enriched_count = enrich_scars_cursor(cur)
    if has_fts5:
      populate_scars_fts(cur)
    conn.commit()
    update_db_size_meta(conn, resolved_path)
    return {
        "db_path": resolved_path,
        "enriched": enriched_count,
        "enriched_scars": enriched_count,
        "total_scars": enriched_count,
    }
  finally:
    conn.close()


def _merge_curated_list(
    existing_json: Any,
    extras: Sequence[str],
) -> List[str]:
  """Merge auto-extracted JSON list items with explicit curated extras."""
  base: List[str] = []
  if isinstance(existing_json, str) and existing_json.strip():
    try:
      parsed = json.loads(existing_json)
      if isinstance(parsed, list):
        base = [str(item).strip() for item in parsed if str(item).strip()]
    except (json.JSONDecodeError, TypeError, ValueError):
      base = []
  seen = set(base)
  merged = list(base)
  for item in extras:
    cleaned = str(item or "").strip()
    if cleaned and cleaned not in seen:
      seen.add(cleaned)
      merged.append(cleaned)
  return merged


def _parse_optional_binary_column(
    record: Dict[str, Any], field_name: str
) -> Optional[int]:
  """Parse an optional 0/1 integer flag from a scar record."""
  if field_name not in record or record[field_name] is None:
    return None
  raw = record[field_name]
  if isinstance(raw, bool) or not isinstance(raw, int) or raw not in (0, 1):
    raise ValueError(
        f"Scar field '{field_name}' must be integer 0 or 1, got {raw!r}."
    )
  return raw


def upsert_scar(
    db_path: str,
    record: Dict[str, Any],
    *,
    conn: Optional[sqlite3.Connection] = None,
    rebuild_fts: bool = True,
    commit: bool = True,
    preserve_explicit_targets: bool = False,
) -> Dict[str, Any]:
  """Initializes schema, upserts one scar row, enriches metadata, and rebuilds FTS5.

  Acts as the single schema writer for all SQLite scar tiers so stored rows,
  ``raw_hash`` digests, metadata columns (including curated ``keywords`` and
  ``languages``), and ``scars_fts`` stay synchronized.

  Args:
    db_path: Filesystem path to the target SQLite scars database.
    record: Dictionary containing ``id``, ``title``, ``category``, ``wound``,
      ``trap``, ``reflex``, ``socratic_probe``, and optional metadata fields
      such as ``keywords``, ``languages``, ``frameworks``,
      ``diagnostic_codes``, ``active``, ``vetted``, ``license``,
      ``reference_source``, and ``reference_url``.
    conn: Optional open SQLite connection owned by the caller for atomic
      multi-row transactions. When provided, ``upsert_scar`` does not close it.
    rebuild_fts: When True (default), rebuilds ``scars_fts`` after upserting.
      Set False inside caller-managed batch transactions that rebuild FTS5 once.
    commit: When True (default), commits the transaction and updates
      ``meta.db_size_bytes``. Set False inside caller-managed transactions.
    preserve_explicit_targets: When True and ``record`` supplies non-empty
      integer ``mf_targets``, preserves those explicit ``mf_targets`` and
      matching ``workflow_phases`` after metadata enrichment. Derives phase
      labels from ``TARGET_INT_TO_PHASE_LABEL`` when ``workflow_phases`` is
      omitted or empty.

  Returns:
    Dictionary with ``id``, ``db_path``, ``category``, ``source``,
    ``lifecycle``, ``enforced_by``, ``license``, ``reference_source``,
    ``reference_url``, ``raw_hash``, and ``updated`` (True when an existing
    row was overwritten).

  Raises:
    ValueError: If ``db_path``, ``id``, or ``title`` is invalid, ``db_path``
      points to an existing directory, or lifecycle/provenance/curation flags
      fail validation.
  """
  if not isinstance(db_path, str) or not db_path.strip() or "\x00" in db_path:
    raise ValueError("db_path must be a non-empty filesystem path.")
  abs_db_path = os.path.abspath(os.path.expanduser(db_path.strip()))
  if os.path.isdir(abs_db_path):
    raise ValueError(
        f"Target scar database path '{abs_db_path}' is a directory."
    )

  scar_id = str(record.get("id") or "").strip()
  if not scar_id:
    raise ValueError("Scar record must include a non-empty 'id'.")
  title = str(record.get("title") or "").strip()
  if not title:
    raise ValueError("Scar record must include a non-empty 'title'.")

  source = str(record.get("source") or "local").strip().lower()
  preserve_null_prose = source == "upstream"

  def _prose_val(key: str) -> Optional[str]:
    raw_v = record.get(key)
    if raw_v is None and preserve_null_prose:
      return None
    return str(raw_v or "").strip()

  wound = _prose_val("wound")
  trap = _prose_val("trap")
  circuit_breaker = _prose_val("circuit_breaker")
  reflex = _prose_val("reflex")
  socratic_probe = _prose_val("socratic_probe")
  applies_when = str(record.get("applies_when") or "").strip()

  domain = normalize_domain_category(
      str(record.get("category") or ""),
      scar_id=scar_id,
      title=title,
      wound=wound or str(record.get("raw_wound") or ""),
      trap=trap or str(record.get("raw_trap") or ""),
      reflex=reflex or str(record.get("raw_reflex") or ""),
  )
  category_slug = (
      str(record.get("category_slug") or domain.lower()).strip().lower()
  )
  raw_visibility = record.get("visibility")
  visibility = (
      str(raw_visibility).strip()
      if raw_visibility is not None and (str(raw_visibility).strip() or preserve_null_prose)
      else source
  )
  raw_grad_status = record.get("graduation_status")
  graduation_status = (
      str(raw_grad_status).strip()
      if raw_grad_status is not None and (str(raw_grad_status).strip() or preserve_null_prose)
      else source
  )
  lifecycle = normalize_lifecycle(record.get("lifecycle"))
  raw_enforced = (
      record.get("enforced_by")
      if "enforced_by" in record
      else record.get("enforcedBy")
  )
  lifecycle_errors = validate_lifecycle_enforcement(
      lifecycle, raw_enforced, scar_id=scar_id
  )
  if lifecycle_errors:
    raise ValueError("; ".join(lifecycle_errors))
  enforced_by = normalize_enforced_by(raw_enforced)

  explicit_active = _parse_optional_binary_column(record, "active")
  explicit_vetted = _parse_optional_binary_column(record, "vetted")
  explicit_override = _parse_optional_binary_column(record, "override")
  insert_active = 1 if explicit_active is None else explicit_active
  insert_vetted = 0 if explicit_vetted is None else explicit_vetted
  insert_override = 0 if explicit_override is None else explicit_override
  raw_override_notes = record.get("override_notes")
  if raw_override_notes is not None and not isinstance(raw_override_notes, str):
    raise ValueError(
        f"Scar field 'override_notes' must be a string or null, got {type(raw_override_notes).__name__}."
    )
  override_notes = (
      raw_override_notes.strip()
      if isinstance(raw_override_notes, str) and raw_override_notes.strip()
      else None
  )

  raw_license = record.get("license")
  raw_ref_source = (
      record.get("reference_source")
      if "reference_source" in record
      else record.get("referenceSource")
  )
  raw_ref_url = (
      record.get("reference_url")
      if "reference_url" in record
      else record.get("referenceUrl")
  )
  provenance_errors = validate_provenance_fields(
      raw_license, raw_ref_source, raw_ref_url, scar_id=scar_id
  )
  if provenance_errors:
    raise ValueError("; ".join(provenance_errors))
  license_val = normalize_provenance_field(raw_license, "license")
  reference_source = normalize_provenance_field(
      raw_ref_source, "reference_source"
  )
  reference_url = normalize_provenance_field(raw_ref_url, "reference_url")

  raw_applies_versions = (
      record.get("applies_versions")
      if "applies_versions" in record
      else record.get("appliesVersions")
  )
  raw_superseded_in = (
      record.get("superseded_in")
      if "superseded_in" in record
      else record.get("supersededIn")
  )
  version_errors = validate_version_scope_fields(
      raw_applies_versions, raw_superseded_in, scar_id=scar_id
  )
  if version_errors:
    raise ValueError("; ".join(version_errors))
  applies_versions = normalize_version_scope_field(
      raw_applies_versions, "applies_versions"
  )
  superseded_in = normalize_version_scope_field(
      raw_superseded_in, "superseded_in"
  )

  raw_applications = record.get("applications")
  app_errors = validate_applications_field(raw_applications, scar_id=scar_id)
  if app_errors:
    raise ValueError("; ".join(app_errors))
  applications_list = normalize_applications_list(raw_applications)
  applications_json = json.dumps(applications_list)

  raw_ss_id = record.get("ss_id") if "ss_id" in record else record.get("ssId")
  ss_id = (
      str(raw_ss_id).strip()
      if raw_ss_id is not None and str(raw_ss_id).strip()
      else None
  )
  raw_orig = (
      record.get("original_id")
      if "original_id" in record
      else record.get("originalId")
  )
  original_id = (
      str(raw_orig).strip()
      if raw_orig is not None and str(raw_orig).strip()
      else None
  )

  workflow_phases_json = _serialize_json_list_field(
      record.get("workflow_phases"), default_none=False
  )
  ss_targets_json = _serialize_json_list_field(
      record.get("ss_targets"), default_none=True
  )
  keywords_json = _serialize_json_list_field(
      record.get("keywords"), default_none=True
  )
  languages_json = _serialize_json_list_field(
      record.get("languages"), default_none=True
  )
  raw_frameworks = record.get("frameworks")
  explicit_frameworks = (
      [str(x).strip() for x in raw_frameworks if str(x).strip()]
      if isinstance(raw_frameworks, (list, tuple))
      else []
  )
  raw_diag = record.get("diagnostic_codes")
  explicit_diag = (
      [str(x).strip() for x in raw_diag if str(x).strip()]
      if isinstance(raw_diag, (list, tuple))
      else []
  )
  raw_mf_targets = record.get("mf_targets")
  explicit_mf_targets = (
      sorted({
          int(x)
          for x in raw_mf_targets
          if not isinstance(x, bool) and isinstance(x, int)
      })
      if preserve_explicit_targets and isinstance(raw_mf_targets, (list, tuple))
      else []
  )
  if explicit_mf_targets and workflow_phases_json == "[]":
    derived_phases = [
        TARGET_INT_TO_PHASE_LABEL[t]
        for t in explicit_mf_targets
        if t in TARGET_INT_TO_PHASE_LABEL
    ]
    if derived_phases:
      workflow_phases_json = json.dumps(derived_phases)

  raw_wound = str(
      record.get("raw_wound")
      if record.get("raw_wound") is not None
      else (wound or "")
  )
  raw_trap = str(
      record.get("raw_trap")
      if record.get("raw_trap") is not None
      else (trap or "")
  )
  raw_cb = str(
      record.get("raw_circuit_breaker")
      if record.get("raw_circuit_breaker") is not None
      else (circuit_breaker or "")
  )
  raw_reflex = str(
      record.get("raw_reflex")
      if record.get("raw_reflex") is not None
      else (reflex or "")
  )
  raw_hash = compute_raw_fields_hash(raw_wound, raw_trap, raw_cb, raw_reflex)

  owns_conn = conn is None
  if owns_conn:
    parent_dir = os.path.dirname(abs_db_path)
    if parent_dir:
      os.makedirs(parent_dir, exist_ok=True)
    active_conn = sqlite3.connect(abs_db_path)
  else:
    active_conn = conn

  try:
    cur = active_conn.cursor()
    if owns_conn:
      has_fts5 = init_scars_db_schema(active_conn)
    elif rebuild_fts:
      cur.execute(
          "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars_fts'"
      )
      has_fts5 = cur.fetchone() is not None
    else:
      has_fts5 = False
    cur.execute("SELECT 1 FROM scars WHERE id = ?", (scar_id,))
    existed = cur.fetchone() is not None

    active_update_sql = (
        "active = excluded.active"
        if explicit_active is not None
        else "active = scars.active"
    )
    vetted_update_sql = (
        "vetted = excluded.vetted"
        if explicit_vetted is not None
        else "vetted = scars.vetted"
    )
    override_update_sql = (
        "override = excluded.override, override_notes = excluded.override_notes"
        if explicit_override is not None
        else "override = scars.override, override_notes = scars.override_notes"
    )

    cur.execute(
        f"""
        INSERT INTO scars (
            id, ss_id, title, category, category_slug, visibility,
            workflow_phases, ss_targets, applies_when, graduation_status,
            raw_wound, raw_trap, raw_circuit_breaker, raw_reflex, raw_hash,
            wound, trap, circuit_breaker, reflex, socratic_probe,
            source, original_id, keywords, languages, active, vetted, override,
            override_notes, lifecycle, enforced_by, license, reference_source, reference_url,
            applies_versions, superseded_in, applications
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            ss_id = excluded.ss_id,
            title = excluded.title,
            category = excluded.category,
            category_slug = excluded.category_slug,
            visibility = excluded.visibility,
            workflow_phases = excluded.workflow_phases,
            ss_targets = excluded.ss_targets,
            applies_when = excluded.applies_when,
            graduation_status = excluded.graduation_status,
            raw_wound = excluded.raw_wound,
            raw_trap = excluded.raw_trap,
            raw_circuit_breaker = excluded.raw_circuit_breaker,
            raw_reflex = excluded.raw_reflex,
            raw_hash = excluded.raw_hash,
            wound = excluded.wound,
            trap = excluded.trap,
            circuit_breaker = excluded.circuit_breaker,
            reflex = excluded.reflex,
            socratic_probe = excluded.socratic_probe,
            source = excluded.source,
            original_id = excluded.original_id,
            keywords = COALESCE(excluded.keywords, scars.keywords),
            languages = COALESCE(excluded.languages, scars.languages),
            {active_update_sql},
            {vetted_update_sql},
            {override_update_sql},
            lifecycle = excluded.lifecycle,
            enforced_by = excluded.enforced_by,
            license = excluded.license,
            reference_source = excluded.reference_source,
            reference_url = excluded.reference_url,
            applies_versions = excluded.applies_versions,
            superseded_in = excluded.superseded_in,
            applications = excluded.applications
        """,
        (
            scar_id,
            ss_id,
            title,
            domain,
            category_slug,
            visibility,
            workflow_phases_json,
            ss_targets_json,
            applies_when,
            graduation_status,
            raw_wound,
            raw_trap,
            raw_cb,
            raw_reflex,
            raw_hash,
            wound,
            trap,
            circuit_breaker,
            reflex,
            socratic_probe,
            source,
            original_id,
            keywords_json,
            languages_json,
            insert_active,
            insert_vetted,
            insert_override,
            override_notes if insert_override == 1 else None,
            lifecycle,
            enforced_by,
            license_val,
            reference_source,
            reference_url,
            applies_versions,
            superseded_in,
            applications_json,
        ),
    )
    enrich_scars_cursor(cur, scar_ids=[scar_id])
    if is_framework_scar_id(scar_id) or explicit_frameworks or explicit_diag:
      cur.execute(
          "SELECT frameworks, diagnostic_codes FROM scars WHERE id = ?",
          (scar_id,),
      )
      fw_row = cur.fetchone()
      if fw_row is not None:
        if is_framework_scar_id(scar_id):
          merged_fw = _resolve_framework_scar_frameworks(
              scar_id, explicit_frameworks
          )
        else:
          merged_fw = _merge_curated_list(fw_row[0], explicit_frameworks)
        merged_diag = _merge_curated_list(fw_row[1], explicit_diag)
        cur.execute(
            "UPDATE scars SET frameworks = ?, diagnostic_codes = ? WHERE id = ?",
            (json.dumps(merged_fw), json.dumps(merged_diag), scar_id),
        )
    if explicit_mf_targets:
      cur.execute(
          "UPDATE scars SET mf_targets = ?, workflow_phases = ? WHERE id = ?",
          (
              json.dumps(explicit_mf_targets),
              workflow_phases_json,
              scar_id,
          ),
      )
    if rebuild_fts and has_fts5:
      populate_scars_fts(cur)
    cur.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('raw_hash_version', ?)",
        (RAW_HASH_VERSION,),
    )
    if commit:
      active_conn.commit()
      update_db_size_meta(active_conn, abs_db_path)
    return {
        "id": scar_id,
        "db_path": abs_db_path,
        "category": domain,
        "source": source,
        "lifecycle": lifecycle,
        "enforced_by": enforced_by,
        "license": license_val,
        "reference_source": reference_source,
        "reference_url": reference_url,
        "applies_versions": applies_versions,
        "superseded_in": superseded_in,
        "applications": applications_list,
        "raw_hash": raw_hash,
        "updated": existed,
    }
  finally:
    if owns_conn:
      active_conn.close()


def set_scar_lifecycle_in_db(
    db_path: str,
    scar_id: str,
    lifecycle: str,
    *,
    enforced_by: Optional[str] = None,
    superseded_in: Any = _UNSET,
    conn: Optional[sqlite3.Connection] = None,
    vacuum: bool = False,
) -> Dict[str, Any]:
  """Atomically update a scar's operational lifecycle, rebuild FTS5, and refresh DB size metadata.

  Acts as the single shared SQLite mutation path for lifecycle transitions
  across all scar CLIs and stores so ``scars``, ``scars_fts``, and
  ``meta.db_size_bytes`` never drift. Sets ``vetted = 1`` automatically when
  transitioning to ``lifecycle = 'automated'`` or ``lifecycle = 'hybrid'``.
  Preserves existing ``applies_versions`` and ``superseded_in`` history unless
  ``superseded_in`` is explicitly supplied.

  Args:
    db_path: Filesystem path to the target SQLite scars database (or
      ``":memory:"`` when supplying an open in-memory ``conn``).
    scar_id: Existing canonical scar identifier to update.
    lifecycle: Target lifecycle state (``active``, ``hybrid``, ``automated``,
      or ``dormant``; legacy ``graduated`` normalizes to ``automated``).
    enforced_by: Deterministic enforcement reference (required when
      ``lifecycle`` is ``hybrid`` or ``automated``; must be empty or None
      otherwise).
    superseded_in: Optional superseding version string recorded without
      deleting history when retiring a scar to ``dormant``. Leave omitted to
      preserve the existing stored value.
    conn: Optional open SQLite connection owned by the caller. When provided,
      this helper reuses it without closing it. The connection must not already
      have an active transaction (``conn.in_transaction`` must be False)
      because this helper starts an explicit ``BEGIN TRANSACTION`` block.
    vacuum: When True, runs ``VACUUM`` after committing the transaction and
      before recording ``meta.db_size_bytes``.

  Returns:
    Dictionary with ``id``, ``db_path``, ``lifecycle``, ``enforced_by``, and
    ``db_size_bytes``, plus ``superseded_in`` when ``superseded_in`` is
    explicitly supplied.

  Raises:
    ValueError: If ``db_path``, ``scar_id``, ``lifecycle``, ``enforced_by``,
      or ``superseded_in`` is invalid, if ``db_path`` does not exist on disk
      (when ``conn`` is None), or if ``scar_id`` does not exist in ``scars``.
    sqlite3.OperationalError: If a caller-supplied ``conn`` already has an
      active transaction or another SQLite operational failure occurs.
  """
  if not isinstance(db_path, str) or not db_path.strip() or "\x00" in db_path:
    raise ValueError("db_path must be a non-empty filesystem path.")
  stripped_path = db_path.strip()
  owns_conn = conn is None
  if not owns_conn and stripped_path == ":memory:":
    abs_db_path = ":memory:"
  else:
    abs_db_path = os.path.abspath(os.path.expanduser(stripped_path))
  if owns_conn and not os.path.isfile(abs_db_path):
    raise ValueError(f"Scars database not found at '{abs_db_path}'.")

  if (
      not isinstance(scar_id, str)
      or not scar_id.strip()
      or "\n" in scar_id
      or "\r" in scar_id
      or "\x00" in scar_id
  ):
    raise ValueError("Scar ID must be a non-empty single-line string.")
  clean_id = scar_id.strip()

  errors = validate_lifecycle_enforcement(
      lifecycle, enforced_by, scar_id=clean_id
  )
  if superseded_in is not _UNSET:
    errors.extend(
        validate_version_scope_fields(None, superseded_in, scar_id=clean_id)
    )
  if errors:
    raise ValueError("; ".join(errors))
  norm_lifecycle = normalize_lifecycle(lifecycle)
  norm_enforced = normalize_enforced_by(enforced_by)
  update_superseded = superseded_in is not _UNSET
  norm_superseded = (
      normalize_version_scope_field(superseded_in, "superseded_in")
      if update_superseded
      else None
  )

  active_conn = sqlite3.connect(abs_db_path) if owns_conn else conn
  assert active_conn is not None
  try:
    cur = active_conn.cursor()
    if owns_conn:
      has_fts5 = init_scars_db_schema(active_conn)
    else:
      cur.execute(
          "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars_fts'"
      )
      has_fts5 = cur.fetchone() is not None

    cur.execute("PRAGMA table_info(scars)")
    existing_cols = {r[1] for r in cur.fetchall()}
    has_superseded_col = "superseded_in" in existing_cols
    if update_superseded and not has_superseded_col:
      raise ValueError(
          f"Cannot persist 'superseded_in' on '{abs_db_path}': table 'scars' "
          "is missing the 'superseded_in' column. Run init_scars_db_schema() first."
      )
    if has_superseded_col:
      cur.execute("SELECT superseded_in FROM scars WHERE id = ?", (clean_id,))
    else:
      cur.execute("SELECT 1 FROM scars WHERE id = ?", (clean_id,))
    existing_row = cur.fetchone()
    if existing_row is None:
      raise ValueError(
          f"Scar '{clean_id}' does not exist in '{abs_db_path}'."
      )
    stored_superseded = existing_row[0] if has_superseded_col else None
    effective_superseded = (
        norm_superseded if update_superseded else stored_superseded
    )

    cur.execute("BEGIN TRANSACTION")
    try:
      if norm_lifecycle in ENFORCED_SCAR_LIFECYCLES:
        if update_superseded and has_superseded_col:
          cur.execute(
              """
              UPDATE scars
              SET lifecycle = ?,
                  enforced_by = ?,
                  vetted = 1,
                  superseded_in = ?
              WHERE id = ?
              """,
              (norm_lifecycle, norm_enforced, norm_superseded, clean_id),
          )
        else:
          cur.execute(
              """
              UPDATE scars
              SET lifecycle = ?,
                  enforced_by = ?,
                  vetted = 1
              WHERE id = ?
              """,
              (norm_lifecycle, norm_enforced, clean_id),
          )
      else:
        if update_superseded and has_superseded_col:
          cur.execute(
              "UPDATE scars SET lifecycle = ?, enforced_by = ?, superseded_in = ? WHERE id = ?",
              (norm_lifecycle, norm_enforced, norm_superseded, clean_id),
          )
        else:
          cur.execute(
              "UPDATE scars SET lifecycle = ?, enforced_by = ? WHERE id = ?",
              (norm_lifecycle, norm_enforced, clean_id),
          )
      if has_fts5:
        populate_scars_fts(cur)
      active_conn.commit()
    except Exception:
      if active_conn.in_transaction:
        active_conn.rollback()
      raise

    if vacuum:
      active_conn.execute("VACUUM")
    db_size = update_db_size_meta(active_conn, abs_db_path)
    result_payload: Dict[str, Any] = {
        "id": clean_id,
        "db_path": abs_db_path,
        "lifecycle": norm_lifecycle,
        "enforced_by": norm_enforced,
        "db_size_bytes": db_size,
    }
    if update_superseded:
      result_payload["superseded_in"] = effective_superseded
    return result_payload
  finally:
    if owns_conn:
      active_conn.close()


def automate_scar_in_db(
    db_path: str,
    scar_id: str,
    enforced_by: Optional[str],
    *,
    lifecycle: str = LIFECYCLE_AUTOMATED,
    conn: Optional[sqlite3.Connection] = None,
    vacuum: bool = False,
) -> Dict[str, Any]:
  """Atomically transition one scar to deterministic enforcement in SQLite.

  Validates ``lifecycle`` (``automated`` or ``hybrid``) and ``enforced_by``,
  updates ``lifecycle``, ``enforced_by``, and ``vetted = 1`` inside one
  transaction, rebuilds ``scars_fts``, optionally runs ``VACUUM``, and
  refreshes ``meta.db_size_bytes``.

  Args:
    db_path: Filesystem path to the target SQLite scars database (or
      ``":memory:"`` when supplying an open in-memory ``conn``).
    scar_id: Existing canonical scar identifier to transition.
    enforced_by: Non-empty deterministic lint, test, schema gate, or hook
      reference enforcing the scar rule.
    lifecycle: Target enforced lifecycle (``automated`` default or ``hybrid``;
      legacy ``graduated`` normalizes to ``automated``).
    conn: Optional open SQLite connection owned by the caller. When provided,
      this helper reuses it without closing it. The connection must not already
      have an active transaction (``conn.in_transaction`` must be False).
    vacuum: When True, runs ``VACUUM`` after committing the transaction and
      before recording ``meta.db_size_bytes``.

  Returns:
    Dictionary with ``id``, ``db_path``, ``lifecycle``, ``enforced_by``, and
    ``db_size_bytes``.

  Raises:
    ValueError: If ``db_path``, ``scar_id``, ``lifecycle``, or ``enforced_by``
      is invalid, if ``db_path`` does not exist on disk (when ``conn`` is
      None), or if ``scar_id`` does not exist in ``scars``.
    sqlite3.OperationalError: If a caller-supplied ``conn`` already has an
      active transaction or another SQLite operational failure occurs.
  """
  norm_target = normalize_lifecycle(lifecycle)
  if norm_target not in ENFORCED_SCAR_LIFECYCLES:
    allowed = ", ".join(ENFORCED_SCAR_LIFECYCLES)
    raise ValueError(
        f"Invalid target lifecycle '{lifecycle}' for automate_scar_in_db. "
        f"Expected one of: {allowed}."
    )
  return set_scar_lifecycle_in_db(
      db_path,
      scar_id,
      norm_target,
      enforced_by=enforced_by,
      conn=conn,
      vacuum=vacuum,
  )


def delete_scar_from_db(
    db_path: str,
    scar_id: str,
    *,
    conn: Optional[sqlite3.Connection] = None,
    vacuum: bool = False,
) -> Dict[str, Any]:
  """Atomically delete one scar row, rebuild FTS5, and refresh DB size metadata.

  Acts as the single shared SQLite deletion path across all user and local scar
  CLIs so ``scars``, ``scars_fts``, and ``meta.db_size_bytes`` stay aligned.

  Args:
    db_path: Filesystem path to the target SQLite scars database (or
      ``":memory:"`` when supplying an open in-memory ``conn``).
    scar_id: Existing canonical scar identifier to delete.
    conn: Optional open SQLite connection owned by the caller. When provided,
      this helper reuses it without closing it. The connection must not already
      have an active transaction because this helper starts ``BEGIN TRANSACTION``.
    vacuum: When True, runs ``VACUUM`` after committing and before recording
      ``meta.db_size_bytes``.

  Returns:
    Dictionary with ``id``, ``db_path``, ``deleted``, and ``db_size_bytes``.

  Raises:
    ValueError: If ``db_path`` or ``scar_id`` is invalid, if ``db_path`` does
      not exist on disk (when ``conn`` is None), or if ``scar_id`` is absent.
    sqlite3.OperationalError: If SQLite fails during deletion or transaction
      handling.
  """
  if not isinstance(db_path, str) or not db_path.strip() or "\x00" in db_path:
    raise ValueError("db_path must be a non-empty filesystem path.")
  stripped_path = db_path.strip()
  owns_conn = conn is None
  if not owns_conn and stripped_path == ":memory:":
    abs_db_path = ":memory:"
  else:
    abs_db_path = os.path.abspath(os.path.expanduser(stripped_path))
  if owns_conn and not os.path.isfile(abs_db_path):
    raise ValueError(f"Scars database not found at '{abs_db_path}'.")

  if (
      not isinstance(scar_id, str)
      or not scar_id.strip()
      or "\n" in scar_id
      or "\r" in scar_id
      or "\x00" in scar_id
  ):
    raise ValueError("Scar ID must be a non-empty single-line string.")
  clean_id = scar_id.strip()

  active_conn = sqlite3.connect(abs_db_path) if owns_conn else conn
  assert active_conn is not None
  try:
    active_conn.execute("PRAGMA foreign_keys = ON")
    cur = active_conn.cursor()
    if owns_conn:
      has_fts5 = init_scars_db_schema(active_conn)
    else:
      cur.execute(
          "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars_fts'"
      )
      has_fts5 = cur.fetchone() is not None

    cur.execute("SELECT 1 FROM scars WHERE id = ?", (clean_id,))
    if cur.fetchone() is None:
      raise ValueError(
          f"Scar '{clean_id}' does not exist in '{abs_db_path}'."
      )

    cur.execute("BEGIN TRANSACTION")
    try:
      cur.execute("DELETE FROM scars WHERE id = ?", (clean_id,))
      if has_fts5:
        populate_scars_fts(cur)
      active_conn.commit()
    except Exception:
      if active_conn.in_transaction:
        active_conn.rollback()
      raise

    if vacuum:
      active_conn.execute("VACUUM")
    db_size = update_db_size_meta(active_conn, abs_db_path)
    return {
        "id": clean_id,
        "db_path": abs_db_path,
        "deleted": True,
        "db_size_bytes": db_size,
    }
  finally:
    if owns_conn:
      active_conn.close()

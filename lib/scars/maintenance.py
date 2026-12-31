"""Deterministic CLI library for interactive synthetic scar maintenance and local telemetry (GH-357, GH-378, GH-391, GH-394, GH-507).

Provides ``MaintainScarsScript`` (``BaseScript`` Template Method) with eleven
subcommands for maintainer ``agy`` sessions on ``skills/makeflow/data/scars_upstream/``,
``skills/makeflow/data/scars_registry.db``, and user-local ``scar_telemetry.db``:

- ``pending``: Lists counts, ``automation_prompt`` (``D < N * C``),
  ``needs_reconciliation`` (changed upstream overrides), ``needs_processing``
  (unprocessed or probe-missing scars), and ``unvetted_complete`` rows
  (including ``languages``, ``lifecycle``, ``enforced_by``, ``license``,
  ``reference_source``, and ``reference_url``) as structured JSON.
- ``query``: Opens SQLite read-only and queries scars by operational lifecycle
  cohort (``--scars=active|hybrid|automated|dormant|all``) for post-model-upgrade
  regression audits.
- ``automate``: Evaluates optional ``D < N * C`` crossover metrics and
  transitions a scar atomically to ``lifecycle = 'automated'`` (default) or
  ``lifecycle = 'hybrid'`` with a required ``enforced_by`` reference.
- ``validate``: Validates candidate JSON records against Simple English rules,
  raw-span parity (for non-overrides), ``socratic_probe`` rules, happy-path
  ``keywords``, curated ``languages``, optional ``target_namespace`` and
  ``target_domain`` rename fields, optional provenance fields (``license``,
  ``reference_source``, ``reference_url``), lifecycle and ``enforced_by``
  invariants, curation invariants, and immutable upstream column guards.
- ``save``: Re-validates atomically, allocates collision-free canonical IDs
  inside ``BEGIN TRANSACTION`` when renaming, updates mutable columns
  (including optional ``license``, ``reference_source``, and
  ``reference_url``) while preserving ``ss_id``, enriches metadata without
  overwriting curated ``languages``, rebuilds ``scars_fts``, vacuums (unless
  ``--no-vacuum``), updates ``meta.db_size_bytes``, and emits old-to-new
  ``renamed`` mappings.
- ``finalize``: Rebuilds ``scars_fts``, vacuums, updates ``meta.db_size_bytes``,
  and prints status counts as JSON without mutating ``scars`` rows.
- ``soak``: Updates post-merge soak health (``healthy``, ``hotfix``, or
  ``rollback``) and optional monitored invariant in user-local
  ``scar_telemetry.db`` without dirtying consumer Git history.
- ``stats``: Aggregates local cross-repo ``N_exposed``, ``W_soak`` outcomes,
  Axis 1 failure rates, Axis 3a/3b counts, ``autopilotDeferredCount``, and
  zero-exposure scars across tiers with zero network transfer.
- ``automation-candidates``: Ranks all non-enforced active SQLite scars in
  ``scar_telemetry.db`` strictly read-only with ``--tier``, ``--threshold``,
  ``--min-cited``, ``--sort``, and ``--format`` options.
- ``deferred-regrets``: Lists unreviewed autopilot-deferred regret summaries
  from ``scar_telemetry.db`` strictly read-only for optional offline triage.
- ``keyword-feedback``: Aggregates per-query scar relevance counters from
  tracking issue comments or local telemetry to highlight noisy keywords.
"""

import argparse
import json
import os
import sqlite3
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from lib.base_script import BaseScript, ScriptArgumentParser
from lib.config.agent_paths import PathContext
from lib.config.loader import resolve_workflow_config
from lib.config.scar_locations import resolve_scar_locations
from lib.scars.automation import (
    VALID_AUTOMATION_SORT_KEYS,
    VALID_GLOBAL_AUTOMATION_TIERS,
    SessionAutomationEvaluator,
    render_automation_candidates_text,
    resolve_automation_exposure_threshold,
)
from lib.scars.builder import (
    DEFAULT_SCARS_JSON_DIR,
    build_scars_db,
    compile_scar_record,
    format_canonical_scar_json,
    load_scar_json_files,
    validate_scar_json_record,
    write_makeflow_scar_json,
)
from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.metadata import extract_scar_metadata
from lib.scars.ontology import (
    DOMAIN_CATEGORY_ONTOLOGY,
    HELPER_LANGUAGES,
    NON_SHELL_DOMAINS,
    VALID_SCAR_LANGUAGES,
    compute_canonical_scar_id,
    extract_id_namespace_prefix,
    parse_canonical_namespace,
    select_primary_language,
)
from lib.scars.db import (
    ENFORCED_SCAR_LIFECYCLES,
    LEGACY_LIFECYCLE_ALIASES,
    LIFECYCLE_ACTIVE,
    LIFECYCLE_AUTOMATED,
    LIFECYCLE_HYBRID,
    VALID_QUERY_LIFECYCLES,
    ScarQueryFilter,
    automate_scar_in_db,
    build_automation_prompt,
    count_scar_pipeline_status,
    enrich_scars_cursor,
    evaluate_automation_crossover,
    init_scars_db_schema,
    normalize_enforced_by,
    normalize_lifecycle,
    normalize_provenance_field,
    normalize_version_scope_field,
    populate_scars_fts,
    resolve_scars_db_path,
    select_scar_row_by_id,
    select_scars_needing_processing,
    select_scars_needing_reconciliation,
    select_unvetted_complete_scars,
    update_db_size_meta,
    upsert_scar,
    validate_lifecycle_enforcement,
    validate_provenance_fields,
    validate_version_scope_fields,
)
from lib.scars.query import _query_scars_connection
from lib.scars.telemetry import (
    VALID_SOAK_UPDATE_STATUSES,
    VALID_STATS_TIERS,
    ScarTelemetryStore,
    collect_known_scars_by_tier,
    compute_repo_fingerprint,
    resolve_telemetry_db_path,
)
from lib.scars.relevance import (
    RELEVANCE_TRACKING_ISSUE_TITLE,
    aggregate_relevance_feedback,
    match_tracking_issue_number,
    parse_relevance_comment_blocks,
    render_keyword_feedback_markdown,
)
from lib.scars.upstream_json import (
    DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    compile_upstream_scar_record,
    format_canonical_upstream_scar_json,
    load_upstream_scar_json_files,
    readonly_sqlite_uri,
    validate_upstream_scar_json_record,
    write_upstream_scar_json,
)

IMMUTABLE_UPSTREAM_COLUMNS: Tuple[str, ...] = (
    "source",
    "ss_id",
    "original_id",
    "title",
    "category",
    "applies_when",
    "raw_wound",
    "raw_trap",
    "raw_circuit_breaker",
    "raw_reflex",
    "raw_hash",
)

ALLOWED_CANDIDATE_KEYS = frozenset(
    (
        "id",
        "wound",
        "trap",
        "circuit_breaker",
        "reflex",
        "socratic_probe",
        "keywords",
        "languages",
        "target_namespace",
        "target_domain",
        "active",
        "vetted",
        "override",
        "override_notes",
        "lifecycle",
        "enforced_by",
        "license",
        "reference_source",
        "reference_url",
        "applies_versions",
        "superseded_in",
        *IMMUTABLE_UPSTREAM_COLUMNS,
    )
)

_NULLABLE_IMMUTABLE_COLUMNS = frozenset(
    {"ss_id", "original_id", "raw_hash", "applies_when"}
)


def _parse_json_list_field(raw_val: Any) -> List[Any]:
  """Decode a SQLite JSON list column into a native Python list."""
  if isinstance(raw_val, list):
    return raw_val
  if isinstance(raw_val, str) and raw_val.strip():
    try:
      parsed = json.loads(raw_val)
      if isinstance(parsed, list):
        return parsed
    except ValueError:
      return [raw_val.strip()]
  return []


def _format_pending_row(row: Dict[str, Any]) -> Dict[str, Any]:
  """Format one pending SQLite scar row dictionary for JSON serialization."""
  formatted = dict(row)
  formatted["keywords"] = _parse_json_list_field(formatted.get("keywords"))
  parsed_langs = _parse_json_list_field(formatted.get("languages"))
  formatted["languages"] = parsed_langs if parsed_langs else None
  return formatted


def _parse_binary_flag(
    value: Any,
    field_name: str,
    scar_id: str,
    default: int,
) -> Tuple[Optional[int], Optional[str]]:
  """Parse a 0/1 curation flag value with strict type checking."""
  if value is None:
    return default, None
  if isinstance(value, bool):
    return (1 if value else 0), None
  if isinstance(value, int) and value in (0, 1):
    return value, None
  return None, (
      f"Scar '{scar_id}' field '{field_name}' must be 0 or 1, got {value!r}."
  )


def _normalize_keywords(keywords: Sequence[str]) -> List[str]:
  """Strip and case-insensitively deduplicate validated happy-path keywords."""
  seen = set()
  normalized: List[str] = []
  for raw_kw in keywords:
    cleaned = raw_kw.strip()
    low = cleaned.lower()
    if cleaned and low not in seen:
      seen.add(low)
      normalized.append(cleaned)
  return normalized


def _validate_and_normalize_languages(
    raw_languages: Any,
    scar_id: str,
) -> Tuple[Optional[List[str]], List[str]]:
  """Validate curated ``languages`` list against ``VALID_SCAR_LANGUAGES``."""
  if not isinstance(raw_languages, list) or not raw_languages:
    return None, [
        f"Scar '{scar_id}' field 'languages' must be a non-empty list of valid language strings."
    ]
  errors: List[str] = []
  seen: Set[str] = set()
  normalized: List[str] = []
  for idx, item in enumerate(raw_languages):
    if not isinstance(item, str) or not item.strip():
      errors.append(
          f"Scar '{scar_id}' field 'languages[{idx}]' must be a non-empty string."
      )
      continue
    norm = item.strip().lower()
    if norm not in VALID_SCAR_LANGUAGES:
      errors.append(
          f"Scar '{scar_id}' field 'languages[{idx}]' contains unknown language '{item}'."
      )
      continue
    if norm not in seen:
      seen.add(norm)
      normalized.append(norm)
  if "universal" in seen and len(normalized) > 1:
    errors.append(
        f"Scar '{scar_id}' field 'languages' cannot combine 'universal' with specific languages."
    )
  if errors:
    return None, errors
  return normalized, []


def _resolve_rename_request(
    record: Dict[str, Any],
    existing: Dict[str, Any],
    normalized_languages: Optional[List[str]],
    scar_id: str,
    *,
    languages_invalid: bool = False,
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
  """Validate optional ``target_namespace`` and ``target_domain`` rename fields."""
  errors: List[str] = []
  raw_ns = record.get("target_namespace")
  raw_dom = record.get("target_domain")

  ns_lang: Optional[str] = None
  ns_domain: Optional[str] = None
  if raw_ns is not None:
    if not isinstance(raw_ns, str) or not raw_ns.strip():
      errors.append(
          f"Scar '{scar_id}' field 'target_namespace' must be a non-empty string or null."
      )
    else:
      try:
        ns_lang, ns_domain = parse_canonical_namespace(raw_ns)
      except ValueError as exc:
        errors.append(f"Scar '{scar_id}' field 'target_namespace': {exc}")

  parsed_dom: Optional[str] = None
  if raw_dom is not None:
    if not isinstance(raw_dom, str) or not raw_dom.strip():
      errors.append(
          f"Scar '{scar_id}' field 'target_domain' must be a non-empty string or null."
      )
    else:
      cand_dom = raw_dom.strip().upper()
      if cand_dom not in DOMAIN_CATEGORY_ONTOLOGY:
        errors.append(
            f"Scar '{scar_id}' field 'target_domain' contains unknown domain '{raw_dom}'."
        )
      else:
        parsed_dom = cand_dom

  if ns_domain is not None and parsed_dom is not None and ns_domain != parsed_dom:
    errors.append(
        f"Scar '{scar_id}' field 'target_namespace' domain '{ns_domain}' "
        f"conflicts with 'target_domain' '{parsed_dom}'."
    )

  if errors or languages_invalid:
    return None, errors

  existing_langs = [
      str(x).strip().lower()
      for x in _parse_json_list_field(existing.get("languages"))
      if str(x).strip()
  ]
  effective_languages = (
      normalized_languages
      if normalized_languages is not None
      else (existing_langs if existing_langs else ["universal"])
  )

  if raw_ns is None and raw_dom is None:
    return {
        "rename_requested": False,
        "target_domain": str(existing.get("category") or "").strip().upper(),
        "effective_languages": effective_languages,
    }, []

  resolved_domain = ns_domain or parsed_dom or str(existing.get("category") or "").strip().upper()
  derived_primary = select_primary_language(
      effective_languages, domain=resolved_domain
  )

  if raw_ns is not None and ns_lang is not None and derived_primary != ns_lang:
    errors.append(
        f"Scar '{scar_id}' field 'target_namespace' ('{raw_ns}') requires "
        f"primary language '{ns_lang}' for domain '{resolved_domain}', but "
        f"effective languages {effective_languages!r} resolve to {derived_primary!r}."
    )
  elif raw_ns is not None and ns_lang is None and derived_primary is not None:
    errors.append(
        f"Scar '{scar_id}' field 'target_namespace' ('{raw_ns}') is universal "
        f"or multi-language, but effective languages {effective_languages!r} "
        f"select single language '{derived_primary}'."
    )
  elif resolved_domain in NON_SHELL_DOMAINS and all(
      lang in HELPER_LANGUAGES for lang in effective_languages
  ):
    errors.append(
        f"Scar '{scar_id}' renames into non-shell domain '{resolved_domain}' "
        f"while effective languages remain helper-only ({effective_languages!r}). "
        "Curate 'languages' to ['universal'] or specific application languages."
    )

  if errors:
    return None, errors

  return {
      "rename_requested": True,
      "target_domain": resolved_domain,
      "effective_languages": effective_languages,
  }, []


def _parse_positive_limit(value: str) -> int:
  """Validate a positive integer CLI ``--limit`` argument."""
  try:
    parsed = int(value)
  except (TypeError, ValueError) as exc:
    raise argparse.ArgumentTypeError(
        f"--limit must be a positive integer >= 1, got {value!r}."
    ) from exc
  if parsed < 1:
    raise argparse.ArgumentTypeError(
        f"--limit must be a positive integer >= 1, got {parsed}."
    )
  return parsed


def _require_non_blank_optional_str(
    value: Optional[str], flag_name: str
) -> Optional[str]:
  """Rejects explicit empty, whitespace-only, or null-byte CLI flag values (SCAR-API-0011)."""
  if value is None:
    return None
  if not isinstance(value, str) or not value.strip() or "\x00" in value:
    raise ValueError(
        f"CLI option '{flag_name}' must not be blank when explicitly provided."
    )
  return value.strip()


def _parse_non_negative_int(value: str) -> int:
  """Validate a non-negative integer CLI count argument."""
  try:
    parsed = int(value)
  except (TypeError, ValueError) as exc:
    raise argparse.ArgumentTypeError(
        f"Value must be a non-negative integer >= 0, got {value!r}."
    ) from exc
  if parsed < 0:
    raise argparse.ArgumentTypeError(
        f"Value must be a non-negative integer >= 0, got {parsed}."
    )
  return parsed


def load_candidate_records(input_path: str) -> List[Dict[str, Any]]:
  """Load scar candidate record dictionaries from a JSON file.

  Accepts a single JSON object, a JSON array of objects, or an object with a
  ``"scars"`` array field.

  Args:
    input_path: Filesystem path to the JSON candidate file.

  Returns:
    Non-empty list of candidate dictionaries.

  Raises:
    ValueError: Raised when the file cannot be read, contains invalid JSON,
      or does not contain one or more JSON objects.
  """
  try:
    with open(input_path, "r", encoding="utf-8") as fh:
      data = json.load(fh)
  except (OSError, ValueError) as exc:
    raise ValueError(
        f"Failed to read candidate JSON '{input_path}': {exc}"
    ) from exc

  if isinstance(data, dict):
    if "scars" in data and isinstance(data["scars"], list):
      records = data["scars"]
    else:
      records = [data]
  elif isinstance(data, list):
    records = data
  else:
    raise ValueError(
        "Candidate JSON must be an object, a list of objects, or {'scars': [...]}."
    )

  if not records:
    raise ValueError("Candidate JSON contains zero scar records.")
  for idx, item in enumerate(records):
    if not isinstance(item, dict):
      raise ValueError(
          f"Candidate record at index {idx} must be a JSON object."
      )
  return records


def _validate_single_record(
    cur: sqlite3.Cursor,
    record: Dict[str, Any],
    validator: ScarCandidateValidator,
    index: int,
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
  """Validate one candidate record against its stored SQLite row.

  Returns:
    Tuple of ``(normalized_update_dict, error_list)``.
  """
  errors: List[str] = []
  raw_id = record.get("id")
  scar_id = str(raw_id or "").strip() if isinstance(raw_id, str) else ""
  if not scar_id:
    return None, [f"Record[{index}] missing non-empty string 'id'."]

  existing = select_scar_row_by_id(cur, scar_id)
  if existing is None:
    return None, [f"Scar '{scar_id}' does not exist in the target database."]

  unknown_keys = sorted(
      key for key in record.keys() if key not in ALLOWED_CANDIDATE_KEYS
  )
  for bad_key in unknown_keys:
    errors.append(
        f"Scar '{scar_id}' contains unknown key '{bad_key}'."
    )

  for col in IMMUTABLE_UPSTREAM_COLUMNS:
    if col in record:
      incoming = record[col]
      stored = existing.get(col)
      if col in _NULLABLE_IMMUTABLE_COLUMNS:
        norm_in = (
            None
            if incoming is None or str(incoming).strip() == ""
            else str(incoming)
        )
        norm_stored = (
            None
            if stored is None or str(stored).strip() == ""
            else str(stored)
        )
      else:
        norm_in = "" if incoming is None else str(incoming)
        norm_stored = "" if stored is None else str(stored)
      if norm_in != norm_stored:
        errors.append(
            f"Scar '{scar_id}' attempted to mutate immutable column '{col}'."
        )

  active, err = _parse_binary_flag(
      record.get("active"), "active", scar_id, default=1
  )
  if err:
    errors.append(err)
  vetted, err = _parse_binary_flag(
      record.get("vetted"), "vetted", scar_id, default=1
  )
  if err:
    errors.append(err)
  override, err = _parse_binary_flag(
      record.get("override"), "override", scar_id, default=0
  )
  if err:
    errors.append(err)

  raw_notes = record.get("override_notes")
  if raw_notes is not None and not isinstance(raw_notes, str):
    errors.append(
        f"Scar '{scar_id}' field 'override_notes' must be a string or null."
    )
    cleaned_notes = ""
  else:
    cleaned_notes = raw_notes.strip() if isinstance(raw_notes, str) else ""

  if active is None or vetted is None or override is None:
    return None, errors

  raw_existing_lc = (
      str(existing.get("lifecycle") or LIFECYCLE_ACTIVE).strip().lower()
      or LIFECYCLE_ACTIVE
  )
  existing_lifecycle = LEGACY_LIFECYCLE_ALIASES.get(
      raw_existing_lc, raw_existing_lc
  )
  existing_enforced = existing.get("enforced_by")
  raw_lifecycle = (
      record.get("lifecycle") if "lifecycle" in record else existing_lifecycle
  )
  raw_lifecycle_token = (
      str(raw_lifecycle or "").strip().lower()
      if isinstance(raw_lifecycle, str)
      else ""
  )
  canonical_candidate_lc = LEGACY_LIFECYCLE_ALIASES.get(
      raw_lifecycle_token, raw_lifecycle_token
  )
  if "enforced_by" in record:
    raw_enforced = record.get("enforced_by")
  elif "lifecycle" in record and canonical_candidate_lc != existing_lifecycle:
    raw_enforced = None
  else:
    raw_enforced = existing_enforced

  lifecycle_errs = validate_lifecycle_enforcement(
      raw_lifecycle, raw_enforced, scar_id=scar_id
  )
  errors.extend(lifecycle_errs)
  norm_lifecycle = (
      normalize_lifecycle(raw_lifecycle)
      if not lifecycle_errs
      else existing_lifecycle
  )
  norm_enforced = (
      normalize_enforced_by(raw_enforced)
      if not lifecycle_errs
      else None
  )

  raw_license = (
      record.get("license")
      if "license" in record
      else existing.get("license")
  )
  raw_ref_source = (
      record.get("reference_source")
      if "reference_source" in record
      else existing.get("reference_source")
  )
  raw_ref_url = (
      record.get("reference_url")
      if "reference_url" in record
      else existing.get("reference_url")
  )
  provenance_errs = validate_provenance_fields(
      raw_license, raw_ref_source, raw_ref_url, scar_id=scar_id
  )
  errors.extend(provenance_errs)
  norm_license = (
      normalize_provenance_field(raw_license, "license")
      if not provenance_errs
      else existing.get("license")
  )
  norm_ref_source = (
      normalize_provenance_field(raw_ref_source, "reference_source")
      if not provenance_errs
      else existing.get("reference_source")
  )
  norm_ref_url = (
      normalize_provenance_field(raw_ref_url, "reference_url")
      if not provenance_errs
      else existing.get("reference_url")
  )
  raw_applies_ver = (
      record.get("applies_versions")
      if "applies_versions" in record
      else existing.get("applies_versions")
  )
  raw_superseded = (
      record.get("superseded_in")
      if "superseded_in" in record
      else existing.get("superseded_in")
  )
  version_errs = validate_version_scope_fields(
      raw_applies_ver, raw_superseded, scar_id=scar_id
  )
  errors.extend(version_errs)
  norm_applies_ver = (
      normalize_version_scope_field(raw_applies_ver, "applies_versions")
      if not version_errs
      else existing.get("applies_versions")
  )
  norm_superseded = (
      normalize_version_scope_field(raw_superseded, "superseded_in")
      if not version_errs
      else existing.get("superseded_in")
  )

  if active == 0:
    if vetted != 1:
      errors.append(
          f"Scar '{scar_id}' with active=0 must set vetted=1."
      )
    if override != 0:
      errors.append(
          f"Scar '{scar_id}' with active=0 must set override=0."
      )
    if cleaned_notes:
      errors.append(
          f"Scar '{scar_id}' with active=0 must leave override_notes empty or null."
      )
    if record.get("target_namespace") is not None:
      errors.append(
          f"Scar '{scar_id}' with active=0 cannot set 'target_namespace'."
      )
    if record.get("target_domain") is not None:
      errors.append(
          f"Scar '{scar_id}' with active=0 cannot set 'target_domain'."
      )
    if "languages" in record and record["languages"] is not None:
      existing_langs = [
          str(x).strip().lower()
          for x in _parse_json_list_field(existing.get("languages"))
          if str(x).strip()
      ]
      norm_langs, lang_errs = _validate_and_normalize_languages(
          record["languages"], scar_id
      )
      if lang_errs:
        errors.extend(lang_errs)
      elif norm_langs != existing_langs:
        errors.append(
            f"Scar '{scar_id}' with active=0 cannot mutate 'languages'."
        )
    if errors:
      return None, errors
    return {
        "id": scar_id,
        "ignore_only": True,
        "rename_requested": False,
        "active": 0,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
        "lifecycle": norm_lifecycle,
        "enforced_by": norm_enforced,
    }, []

  if override == 1 and not cleaned_notes:
    errors.append(
        f"Scar '{scar_id}' with override=1 requires non-empty 'override_notes'."
    )
  if override == 0 and cleaned_notes:
    errors.append(
        f"Scar '{scar_id}' with override=0 must leave 'override_notes' empty or null."
    )

  raw_data = {
      "raw_wound": existing.get("raw_wound") or "",
      "raw_trap": existing.get("raw_trap") or "",
      "raw_circuit_breaker": existing.get("raw_circuit_breaker") or "",
      "raw_reflex": existing.get("raw_reflex") or "",
  }
  has_raw_cb = bool(str(raw_data["raw_circuit_breaker"]).strip())

  cb_raw = record.get("circuit_breaker")
  if not has_raw_cb and override == 0 and cb_raw is None:
    cb_for_validation: Any = ""
  else:
    cb_for_validation = cb_raw

  candidate_for_prose = {
      "id": scar_id,
      "wound": record.get("wound"),
      "trap": record.get("trap"),
      "circuit_breaker": cb_for_validation,
      "reflex": record.get("reflex"),
  }
  errors.extend(
      validator.validate(
          candidate_for_prose,
          raw_data=raw_data,
          enforce_raw_parity=(override == 0),
      )
  )
  errors.extend(
      validate_socratic_probe(record.get("socratic_probe"), scar_id=scar_id)
  )

  normalized_keywords: Optional[List[str]] = None
  if "keywords" in record and record["keywords"] is not None:
    kw_errors = validate_keywords(record["keywords"], scar_id=scar_id)
    errors.extend(kw_errors)
    if not kw_errors:
      normalized_keywords = _normalize_keywords(record["keywords"])
  else:
    existing_keywords = _parse_json_list_field(existing.get("keywords"))
    if not existing_keywords:
      errors.append(
          f"Scar '{scar_id}' requires non-empty 'keywords' list."
      )

  normalized_languages: Optional[List[str]] = None
  languages_invalid = False
  if "languages" in record and record["languages"] is not None:
    norm_langs, lang_errors = _validate_and_normalize_languages(
        record["languages"], scar_id
    )
    errors.extend(lang_errors)
    if lang_errors:
      languages_invalid = True
    else:
      normalized_languages = norm_langs

  rename_spec, rename_errors = _resolve_rename_request(
      record,
      existing,
      normalized_languages,
      scar_id,
      languages_invalid=languages_invalid,
  )
  errors.extend(rename_errors)

  if errors:
    return None, errors

  assert rename_spec is not None
  cb_clean = (
      str(cb_for_validation).strip()
      if isinstance(cb_for_validation, str)
      else ""
  )
  return {
      "id": scar_id,
      "ignore_only": False,
      "wound": str(record["wound"]).strip(),
      "trap": str(record["trap"]).strip(),
      "circuit_breaker": cb_clean if cb_clean else None,
      "reflex": str(record["reflex"]).strip(),
      "socratic_probe": str(record["socratic_probe"]).strip(),
      "keywords": normalized_keywords,
      "languages": normalized_languages,
      "rename_requested": rename_spec["rename_requested"],
      "target_domain": rename_spec["target_domain"],
      "effective_languages": rename_spec["effective_languages"],
      "active": 1,
      "vetted": vetted,
      "override": override,
      "override_notes": cleaned_notes if override == 1 else None,
      "lifecycle": norm_lifecycle,
      "enforced_by": norm_enforced,
      "license": norm_license,
      "reference_source": norm_ref_source,
      "reference_url": norm_ref_url,
      "applies_versions": norm_applies_ver,
      "superseded_in": norm_superseded,
  }, []


def _validate_record_batch(
    cur: sqlite3.Cursor,
    records: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[str]]:
  """Validate a sequence of candidate records and collect normalized updates."""
  validator = ScarCandidateValidator()
  normalized_updates: List[Dict[str, Any]] = []
  errors: List[str] = []
  seen_ids = set()
  for idx, record in enumerate(records):
    if not isinstance(record, dict):
      errors.append(f"Record[{idx}] must be a JSON object.")
      continue
    raw_id = record.get("id")
    scar_id = str(raw_id or "").strip() if isinstance(raw_id, str) else ""
    if scar_id:
      if scar_id in seen_ids:
        errors.append(f"Duplicate scar id '{scar_id}' in candidate batch.")
        continue
      seen_ids.add(scar_id)
    norm, rec_errors = _validate_single_record(cur, record, validator, idx)
    if rec_errors:
      errors.extend(rec_errors)
    elif norm is not None:
      normalized_updates.append(norm)
  return normalized_updates, errors


def validate_maintenance_records(
    cur: sqlite3.Cursor,
    records: Sequence[Dict[str, Any]],
) -> List[str]:
  """Validate a sequence of maintainer scar candidate records against SQLite.

  Args:
    cur: Open SQLite cursor on an initialized scars database.
    records: Sequence of candidate record dictionaries.

  Returns:
    List of actionable validation error strings (empty when all records pass).
  """
  _, errors = _validate_record_batch(cur, records)
  return errors


class MaintainScarsScript(BaseScript):
  """Template Method CLI for interactive maintainer scar processing and vetting."""

  def __init__(self) -> None:
    """Initialize MaintainScarsScript with default CLI state."""
    super().__init__()
    self.command: str = ""
    self.db_path: str = ""
    self.upstream_dir: Optional[str] = None
    self.scars_dir: Optional[str] = None
    self.input_path: Optional[str] = None
    self.mode: str = "all"
    self.limit: Optional[int] = None
    self.no_vacuum: bool = False
    self.scars_lifecycle: str = LIFECYCLE_ACTIVE
    self.query_text: str = ""
    self.query_category: Optional[str] = None
    self.query_language: Optional[str] = None
    self.automate_scar_id: Optional[str] = None
    self.automate_lifecycle: str = LIFECYCLE_AUTOMATED
    self.enforced_by: Optional[str] = None
    self.d_cost: Optional[float] = None
    self.n_runs: Optional[float] = None
    self.c_cost: Optional[float] = None
    self.telemetry_db: Optional[str] = None
    self.soak_ticket: Optional[str] = None
    self.soak_run_id: Optional[str] = None
    self.soak_status: Optional[str] = None
    self.soak_invariant: Optional[str] = None
    self.stats_tier: str = "all"
    self.workspace_dir: Optional[str] = None
    self.agent: Optional[str] = None
    self.home_dir: Optional[str] = None
    self.plugin_root: Optional[str] = None
    self.raw_db_path: Optional[str] = None
    self.conn: Optional[sqlite3.Connection] = None
    self.kf_repo: str = "hedges333/makeflow-skill"
    self.kf_issue: Optional[int] = None
    self.kf_comments_json: Optional[str] = None
    self.kf_include_local_db: bool = False
    self.kf_min_irrelevant: int = 2
    self.kf_output_format: str = "json"
    self.deferred_ticket: Optional[str] = None
    self.deferred_output_format: str = "text"
    self.ac_tier: str = "all"
    self.ac_threshold: Optional[int] = None
    self.ac_min_cited: int = 0
    self.ac_sort: str = "exposed"
    self.ac_output_format: str = "text"

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parse CLI subcommand and flags for ``maintain_scars.py``.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = ScriptArgumentParser(
        prog="maintain_scars.py",
        description=(
            "Deterministic maintainer CLI for pending inspection, JSON "
            "validation, atomic saving, and FTS5 finalization of synthetic scars."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def _add_json_dir_args(subparser: argparse.ArgumentParser) -> None:
      subparser.add_argument(
          "--upstream-dir",
          default=None,
          help=(
              "Optional directory containing upstream per-scar JSON files "
              "(defaults to skills/makeflow/data/scars_upstream when targeting the bundled DB)."
          ),
      )
      subparser.add_argument(
          "--scars-dir",
          default=None,
          help=(
              "Optional directory containing Makeflow per-scar JSON files "
              "(defaults to skills/makeflow/data/scars when targeting the bundled DB)."
          ),
      )

    pending_p = subparsers.add_parser(
        "pending",
        help="Emit pending processing, override reconciliation, and unvetted scars as JSON.",
    )
    pending_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    _add_json_dir_args(pending_p)
    pending_p.add_argument(
        "--mode",
        choices=("all", "reconcile", "unprocessed", "unvetted"),
        default="all",
        help="Filter which pending queues to return (default: all).",
    )
    pending_p.add_argument(
        "--limit",
        type=_parse_positive_limit,
        default=None,
        help="Optional maximum number of rows returned per queue.",
    )

    validate_p = subparsers.add_parser(
        "validate",
        help="Validate a candidate JSON file without modifying SQLite.",
    )
    validate_p.add_argument(
        "--input",
        required=True,
        help="Path to candidate JSON file (single object, list, or {'scars': [...]}).",
    )
    validate_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    _add_json_dir_args(validate_p)

    save_p = subparsers.add_parser(
        "save",
        help="Validate and atomically save candidate JSON records into JSON source files and SQLite.",
    )
    save_p.add_argument(
        "--input",
        required=True,
        help="Path to candidate JSON file (single object, list, or {'scars': [...]}).",
    )
    save_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    _add_json_dir_args(save_p)
    save_p.add_argument(
        "--no-vacuum",
        action="store_true",
        default=False,
        help="Skip SQLite VACUUM during batch saves (run finalize at session end).",
    )

    finalize_p = subparsers.add_parser(
        "finalize",
        help="Rebuild scars_fts, vacuum, and update meta.db_size_bytes without mutating scars rows.",
    )
    finalize_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    _add_json_dir_args(finalize_p)

    def _parse_query_lifecycle_arg(raw_val: str) -> str:
      try:
        return normalize_lifecycle(raw_val, allow_all=True)
      except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc

    def _parse_enforced_lifecycle_arg(raw_val: str) -> str:
      try:
        norm = normalize_lifecycle(raw_val)
      except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
      if norm not in ENFORCED_SCAR_LIFECYCLES:
        allowed = ", ".join(ENFORCED_SCAR_LIFECYCLES)
        raise argparse.ArgumentTypeError(
            f"Invalid lifecycle '{raw_val}'. Expected one of: {allowed}."
        )
      return norm

    query_p = subparsers.add_parser(
        "query",
        help="Query scars by operational lifecycle (supports --scars=dormant for regression checks).",
    )
    query_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    query_p.add_argument(
        "--scars",
        dest="scars_lifecycle",
        type=_parse_query_lifecycle_arg,
        choices=VALID_QUERY_LIFECYCLES,
        default=LIFECYCLE_ACTIVE,
        help="Lifecycle cohort to query: active, hybrid, automated, dormant, or all (default: active).",
    )
    query_p.add_argument(
        "--query",
        dest="query_text",
        default="",
        help="Optional keyword or scar ID search filter.",
    )
    query_p.add_argument(
        "--category",
        default=None,
        help="Optional canonical category code or alias filter.",
    )
    query_p.add_argument(
        "--language",
        default=None,
        help="Optional normalized language filter.",
    )
    query_p.add_argument(
        "--limit",
        type=_parse_positive_limit,
        default=None,
        help="Optional maximum number of scars to return (unbounded when omitted).",
    )

    auto_p = subparsers.add_parser(
        "automate",
        help="Transition an active scar to deterministic enforcement (automated or hybrid, D < N * C).",
    )
    auto_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    _add_json_dir_args(auto_p)
    auto_p.add_argument(
        "--id",
        dest="scar_id",
        required=True,
        help="Canonical scar ID to transition.",
    )
    auto_p.add_argument(
        "--lifecycle",
        dest="automate_lifecycle",
        type=_parse_enforced_lifecycle_arg,
        choices=(LIFECYCLE_AUTOMATED, LIFECYCLE_HYBRID),
        default=LIFECYCLE_AUTOMATED,
        help="Target enforced lifecycle: automated (default) or hybrid.",
    )
    auto_p.add_argument(
        "--enforced-by",
        required=True,
        help="Deterministic lint, test, schema gate, or hook reference enforcing the scar.",
    )
    auto_p.add_argument(
        "--d-cost",
        type=float,
        default=None,
        help="Optional deterministic implementation cost D for D < N * C evaluation.",
    )
    auto_p.add_argument(
        "--n-runs",
        type=float,
        default=None,
        help="Optional expected future runs N for D < N * C evaluation.",
    )
    auto_p.add_argument(
        "--c-cost",
        type=float,
        default=None,
        help="Optional per-run prose cost C for D < N * C evaluation.",
    )
    auto_p.add_argument(
        "--pack",
        default=None,
        help="Optional Scar Pack ID or directory path (edits pack scar JSON and rebuilds SQLite).",
    )
    auto_p.add_argument("--workspace", default=None, help="Optional repository root for pack resolution.")
    auto_p.add_argument("--agent", default=None, help="Optional active agent override.")
    auto_p.add_argument("--home", default=None, help="Optional home directory override.")
    auto_p.add_argument("--plugin-root", default=None, help="Optional Makeflow plugin root override.")
    auto_p.add_argument(
        "--no-vacuum",
        action="store_true",
        default=False,
        help="Skip SQLite VACUUM during automation.",
    )

    soak_p = subparsers.add_parser(
        "soak",
        help="Update post-merge soak health for a completed ticket in scar_telemetry.db.",
    )
    soak_p.add_argument("--ticket", default=None, help="Completed ticket ID (for example GH-394).")
    soak_p.add_argument("--run-id", default=None, help="Optional exact telemetry run_id.")
    soak_p.add_argument(
        "--status",
        required=True,
        choices=VALID_SOAK_UPDATE_STATUSES,
        help="Post-merge soak status: healthy, hotfix, or rollback.",
    )
    soak_p.add_argument(
        "--invariant",
        "--monitored-invariant",
        dest="soak_invariant",
        default=None,
        help="Optional monitored invariant description or verification note.",
    )
    soak_p.add_argument("--workspace", default=None, help="Optional repository root for disambiguation.")
    soak_p.add_argument("--telemetry-db", default=None, help="Optional explicit scar_telemetry.db path.")
    soak_p.add_argument("--agent", default=None, help="Optional active agent override.")
    soak_p.add_argument("--home", default=None, help="Optional home directory override.")

    stats_p = subparsers.add_parser(
        "stats",
        help="Aggregate cross-repo N_exposed, W_soak, Axis 1/3a/3b, and zero-exposure scar metrics locally.",
    )
    stats_p.add_argument(
        "--tier",
        choices=VALID_STATS_TIERS,
        default="all",
        help="Source tier filter: core-md, bundled, pack-bundled, pack-local, user, project, custom, or all (default: all).",
    )
    stats_p.add_argument("--telemetry-db", default=None, help="Optional explicit scar_telemetry.db path.")
    stats_p.add_argument("--db-path", default=None, help="Optional explicit bundled scars_registry.db path.")
    stats_p.add_argument("--workspace", default=None, help="Optional repository root for project scar discovery.")
    stats_p.add_argument("--agent", default=None, help="Optional active agent override.")
    stats_p.add_argument("--home", default=None, help="Optional home directory override.")
    stats_p.add_argument("--plugin-root", default=None, help="Optional Makeflow plugin root override.")

    deferred_p = subparsers.add_parser(
        "deferred-regrets",
        help="List unreviewed autopilot-deferred regret summaries strictly read-only for optional offline triage.",
    )
    deferred_p.add_argument("--ticket", default=None, help="Optional ticket ID filter (for example GH-663).")
    deferred_p.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json"),
        default="text",
        help="Output format: text (default) or json.",
    )
    deferred_p.add_argument("--telemetry-db", default=None, help="Optional explicit scar_telemetry.db path.")
    deferred_p.add_argument("--agent", default=None, help="Optional active agent override.")
    deferred_p.add_argument("--home", default=None, help="Optional home directory override.")

    ac_p = subparsers.add_parser(
        "automation-candidates",
        help="Rank all non-enforced active SQLite scars in scar_telemetry.db offline and read-only.",
    )
    ac_p.add_argument(
        "--tier",
        choices=VALID_GLOBAL_AUTOMATION_TIERS,
        default="all",
        help="SQLite tier filter: all (default), bundled, pack-bundled, pack-local, user, project, or custom.",
    )
    ac_p.add_argument(
        "--threshold",
        type=_parse_positive_limit,
        default=None,
        help="Optional exposure threshold override (defaults to scars.automationExposureThreshold).",
    )
    ac_p.add_argument(
        "--min-cited",
        dest="min_cited",
        type=_parse_non_negative_int,
        default=0,
        help="Minimum N_cited count required to include a scar (default: 0).",
    )
    ac_p.add_argument(
        "--sort",
        choices=VALID_AUTOMATION_SORT_KEYS,
        default="exposed",
        help="Sort order: exposed (default), cited, or regressions.",
    )
    ac_p.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json"),
        default="text",
        help="Output format: text (default) or json.",
    )
    ac_p.add_argument("--telemetry-db", default=None, help="Optional explicit scar_telemetry.db path.")
    ac_p.add_argument("--pack", default=None, help="Optional Scar Pack ID or directory path filter.")
    ac_p.add_argument("--db-path", default=None, help="Optional explicit bundled scars_registry.db path.")
    ac_p.add_argument("--workspace", default=None, help="Optional repository root for project scar discovery.")
    ac_p.add_argument("--agent", default=None, help="Optional active agent override.")
    ac_p.add_argument("--home", default=None, help="Optional home directory override.")
    ac_p.add_argument("--plugin-root", default=None, help="Optional Makeflow plugin root override.")

    kf_p = subparsers.add_parser(
        "keyword-feedback",
        help=(
            "Aggregate per-query scar relevance counters from tracking issue "
            "comments or local telemetry to highlight noisy happy-path keywords."
        ),
    )
    kf_p.add_argument(
        "--repo",
        default="hedges333/makeflow-skill",
        help="GitHub owner/repo slug hosting the relevance tracking issue.",
    )
    kf_p.add_argument(
        "--issue",
        type=_parse_positive_limit,
        default=None,
        help="Explicit tracking issue number (auto-discovered when omitted).",
    )
    kf_p.add_argument(
        "--comments-json",
        default=None,
        help="Optional local JSON file containing tracking issue comments (skips gh).",
    )
    kf_p.add_argument(
        "--include-local-db",
        action="store_true",
        default=False,
        help=(
            "Include local user scar_telemetry.db relevance counters "
            "(runs local-only unless --issue or --comments-json is also provided)."
        ),
    )
    kf_p.add_argument("--telemetry-db", default=None, help="Optional explicit scar_telemetry.db path.")
    kf_p.add_argument("--agent", default=None, help="Optional active agent override.")
    kf_p.add_argument("--home", default=None, help="Optional home directory override.")
    kf_p.add_argument(
        "--min-irrelevant",
        type=_parse_positive_limit,
        default=2,
        help="Minimum irrelevant count for zero-relevant noisy keyword candidates (default: 2).",
    )
    kf_p.add_argument(
        "--format",
        dest="output_format",
        choices=("json", "markdown"),
        default="json",
        help="Output format: json (default) or markdown.",
    )
    _add_json_dir_args(kf_p)

    parsed = parser.parse_args(self.raw_args)
    self.command = parsed.command
    self.raw_db_path = getattr(parsed, "db_path", None)
    self.db_path = (
        resolve_scars_db_path(db_path=self.raw_db_path)
        if self.command
        not in (
            "soak",
            "stats",
            "keyword-feedback",
            "deferred-regrets",
            "automation-candidates",
        )
        else (self.raw_db_path or "")
    )
    bundled_db = resolve_scars_db_path(db_path=None)
    targeting_bundled = bool(self.db_path) and os.path.realpath(
        self.db_path
    ) == os.path.realpath(bundled_db)
    raw_up_dir = getattr(parsed, "upstream_dir", None)
    raw_mf_dir = getattr(parsed, "scars_dir", None)
    if self.command in ("pending", "validate", "save", "automate", "finalize"):
      if raw_up_dir is not None:
        cleaned_up = str(raw_up_dir).strip()
        self.upstream_dir = (
            os.path.abspath(os.path.expanduser(cleaned_up))
            if cleaned_up
            else None
        )
      elif targeting_bundled and os.path.isdir(DEFAULT_UPSTREAM_SCARS_JSON_DIR):
        self.upstream_dir = os.path.abspath(DEFAULT_UPSTREAM_SCARS_JSON_DIR)
      else:
        self.upstream_dir = None

      if raw_mf_dir is not None:
        cleaned_mf = str(raw_mf_dir).strip()
        self.scars_dir = (
            os.path.abspath(os.path.expanduser(cleaned_mf))
            if cleaned_mf
            else None
        )
      elif self.upstream_dir is not None and targeting_bundled:
        self.scars_dir = os.path.abspath(DEFAULT_SCARS_JSON_DIR)
      else:
        self.scars_dir = None
    else:
      self.upstream_dir = None
      self.scars_dir = None
    self.input_path = getattr(parsed, "input", None)
    self.mode = getattr(parsed, "mode", "all")
    self.limit = getattr(parsed, "limit", None)
    self.no_vacuum = bool(getattr(parsed, "no_vacuum", False))
    self.scars_lifecycle = getattr(parsed, "scars_lifecycle", LIFECYCLE_ACTIVE)
    self.query_text = getattr(parsed, "query_text", "")
    self.query_category = getattr(parsed, "category", None)
    self.query_language = getattr(parsed, "language", None)
    self.automate_scar_id = getattr(parsed, "scar_id", None)
    self.automate_lifecycle = getattr(
        parsed, "automate_lifecycle", LIFECYCLE_AUTOMATED
    )
    self.enforced_by = getattr(parsed, "enforced_by", None)
    self.d_cost = getattr(parsed, "d_cost", None)
    self.n_runs = getattr(parsed, "n_runs", None)
    self.c_cost = getattr(parsed, "c_cost", None)
    self.telemetry_db = getattr(parsed, "telemetry_db", None)
    self.soak_ticket = getattr(parsed, "ticket", None)
    self.soak_run_id = getattr(parsed, "run_id", None)
    self.soak_status = getattr(parsed, "status", None)
    self.soak_invariant = getattr(parsed, "soak_invariant", None)
    self.stats_tier = getattr(parsed, "tier", "all")
    self.workspace_dir = getattr(parsed, "workspace", None)
    self.agent = getattr(parsed, "agent", None)
    self.home_dir = getattr(parsed, "home", None)
    self.plugin_root = getattr(parsed, "plugin_root", None)
    self.pack_ref = getattr(parsed, "pack", None)
    if self.command == "deferred-regrets":
      self.deferred_ticket = getattr(parsed, "ticket", None)
      self.deferred_output_format = str(getattr(parsed, "output_format", "text"))
    elif self.command == "automation-candidates":
      self.ac_tier = str(getattr(parsed, "tier", "all"))
      self.ac_threshold = getattr(parsed, "threshold", None)
      self.ac_min_cited = int(getattr(parsed, "min_cited", 0))
      self.ac_sort = str(getattr(parsed, "sort", "exposed"))
      self.ac_output_format = str(getattr(parsed, "output_format", "text"))
    if self.command == "keyword-feedback":
      self.kf_repo = str(getattr(parsed, "repo", "hedges333/makeflow-skill")).strip()
      self.kf_issue = getattr(parsed, "issue", None)
      self.kf_comments_json = getattr(parsed, "comments_json", None)
      self.kf_include_local_db = bool(getattr(parsed, "include_local_db", False))
      self.kf_min_irrelevant = int(getattr(parsed, "min_irrelevant", 2))
      self.kf_output_format = str(getattr(parsed, "output_format", "json"))
      raw_kf_scars = getattr(parsed, "scars_dir", None)
      raw_kf_up = getattr(parsed, "upstream_dir", None)
      self.scars_dir = (
          os.path.abspath(os.path.expanduser(str(raw_kf_scars).strip()))
          if raw_kf_scars and str(raw_kf_scars).strip()
          else (
              os.path.abspath(DEFAULT_SCARS_JSON_DIR)
              if os.path.isdir(DEFAULT_SCARS_JSON_DIR)
              else None
          )
      )
      self.upstream_dir = (
          os.path.abspath(os.path.expanduser(str(raw_kf_up).strip()))
          if raw_kf_up and str(raw_kf_up).strip()
          else (
              os.path.abspath(DEFAULT_UPSTREAM_SCARS_JSON_DIR)
              if os.path.isdir(DEFAULT_UPSTREAM_SCARS_JSON_DIR)
              else None
          )
      )

  def _handle_pending(self, cur: sqlite3.Cursor) -> int:
    """Emit structured JSON listing pending queues and pipeline counts."""
    counts = count_scar_pipeline_status(cur)
    include_reconcile = self.mode in ("all", "reconcile")
    include_processing = self.mode in ("all", "unprocessed")
    include_unvetted = self.mode in ("all", "unvetted")

    reconcile_rows = (
        [_format_pending_row(r) for r in select_scars_needing_reconciliation(cur)]
        if include_reconcile
        else []
    )
    processing_rows = (
        [_format_pending_row(r) for r in select_scars_needing_processing(cur)]
        if include_processing
        else []
    )
    unvetted_rows = (
        [_format_pending_row(r) for r in select_unvetted_complete_scars(cur)]
        if include_unvetted
        else []
    )

    if self.limit is not None:
      reconcile_rows = reconcile_rows[: self.limit]
      processing_rows = processing_rows[: self.limit]
      unvetted_rows = unvetted_rows[: self.limit]

    payload = {
        "db_path": self.db_path,
        "counts": counts,
        "automation_prompt": build_automation_prompt(),
        "needs_reconciliation": reconcile_rows,
        "needs_processing": processing_rows,
        "unvetted_complete": unvetted_rows,
    }
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _validate_from_input(
      self, cur: sqlite3.Cursor
  ) -> Tuple[Optional[List[Dict[str, Any]]], List[str], int]:
    """Load and validate candidate records from ``self.input_path``."""
    assert self.input_path is not None
    try:
      records = load_candidate_records(self.input_path)
    except ValueError as exc:
      return None, [str(exc)], 0

    normalized_updates, errors = _validate_record_batch(cur, records)
    return normalized_updates if not errors else None, errors, len(records)

  def _handle_validate(self, cur: sqlite3.Cursor) -> int:
    """Validate candidate JSON records and print structured JSON result."""
    _, errors, checked = self._validate_from_input(cur)
    result = {
        "valid": len(errors) == 0,
        "checked": checked,
        "errors": errors,
    }
    self.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return 0 if not errors else 1

  def _handle_save(
      self,
      conn: sqlite3.Connection,
      cur: sqlite3.Cursor,
      has_fts5: bool,
  ) -> int:
    """Validate and atomically commit candidate JSON records into SQLite."""
    updates, errors, checked = self._validate_from_input(cur)
    if errors or not updates:
      result = {
          "valid": False,
          "checked": checked,
          "saved": [],
          "renamed": {},
          "count": 0,
          "errors": errors,
      }
      self.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
      return 1

    saved_ids: List[str] = []
    renamed_map: Dict[str, str] = {}
    cur.execute("BEGIN TRANSACTION")
    try:
      cur.execute("SELECT id FROM scars WHERE id IS NOT NULL")
      reserved_ids: Set[str] = {
          str(r[0]).strip() for r in cur.fetchall() if r and str(r[0]).strip()
      }

      for upd in updates:
        scar_id = upd["id"]
        if upd["ignore_only"]:
          cur.execute(
              """
              UPDATE scars
              SET active = 0,
                  vetted = 1,
                  override = 0,
                  override_notes = NULL,
                  lifecycle = ?,
                  enforced_by = ?
              WHERE id = ?
              """,
              (upd["lifecycle"], upd["enforced_by"], scar_id),
          )
          saved_ids.append(scar_id)
          continue

        final_id = scar_id
        set_clauses = [
            "wound = ?",
            "trap = ?",
            "circuit_breaker = ?",
            "reflex = ?",
            "socratic_probe = ?",
            "active = ?",
            "vetted = ?",
            "override = ?",
            "override_notes = ?",
            "lifecycle = ?",
            "enforced_by = ?",
            "license = ?",
            "reference_source = ?",
            "reference_url = ?",
            "applies_versions = ?",
            "superseded_in = ?",
        ]
        params: List[Any] = [
            upd["wound"],
            upd["trap"],
            upd["circuit_breaker"],
            upd["reflex"],
            upd["socratic_probe"],
            upd["active"],
            upd["vetted"],
            upd["override"],
            upd["override_notes"],
            upd["lifecycle"],
            upd["enforced_by"],
            upd["license"],
            upd["reference_source"],
            upd["reference_url"],
            upd["applies_versions"],
            upd["superseded_in"],
        ]

        if upd["keywords"] is not None:
          set_clauses.append("keywords = ?")
          params.append(json.dumps(upd["keywords"]))

        if upd["languages"] is not None:
          set_clauses.append("languages = ?")
          params.append(json.dumps(upd["languages"]))

        if upd["rename_requested"]:
          target_domain = upd["target_domain"]
          eff_langs = upd["effective_languages"]
          primary_lang = select_primary_language(eff_langs, domain=target_domain)
          desired_prefix = (
              f"SCAR-LANG-{primary_lang.upper()}-{target_domain}"
              if primary_lang
              else f"SCAR-{target_domain}"
          )
          if extract_id_namespace_prefix(scar_id) != desired_prefix:
            final_id = compute_canonical_scar_id(
                raw_id=scar_id,
                domain=target_domain,
                languages=eff_langs,
                reserved_ids=reserved_ids,
            )
            renamed_map[scar_id] = final_id
            set_clauses.insert(0, "id = ?")
            params.insert(0, final_id)
          set_clauses.extend(["category = ?", "category_slug = ?"])
          params.extend([target_domain, target_domain.lower()])

        params.append(scar_id)
        cur.execute(
            f"UPDATE scars SET {', '.join(set_clauses)} WHERE id = ?",
            tuple(params),
        )
        saved_ids.append(final_id)

      enrich_scars_cursor(cur, scar_ids=saved_ids)
      if has_fts5:
        populate_scars_fts(cur)
      conn.commit()
    except Exception as exc:  # pylint: disable=broad-except
      conn.rollback()
      self.stderr.write(f"Error: Failed to save scar records: {exc}\n")
      return 1

    if not self.no_vacuum:
      conn.execute("VACUUM")
    db_size = update_db_size_meta(conn, self.db_path)
    payload = {
        "valid": True,
        "db_path": self.db_path,
        "saved": saved_ids,
        "renamed": renamed_map,
        "count": len(saved_ids),
        "db_size_bytes": db_size,
    }
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_finalize(
      self,
      conn: sqlite3.Connection,
      cur: sqlite3.Cursor,
      has_fts5: bool,
  ) -> int:
    """Rebuild FTS5, vacuum, and update meta.db_size_bytes without mutating scars rows."""
    cur.execute("BEGIN TRANSACTION")
    try:
      if has_fts5:
        populate_scars_fts(cur)
      conn.commit()
    except Exception as exc:  # pylint: disable=broad-except
      conn.rollback()
      self.stderr.write(f"Error: Failed to finalize scars database: {exc}\n")
      return 1

    conn.execute("VACUUM")
    db_size = update_db_size_meta(conn, self.db_path)
    counts = count_scar_pipeline_status(cur)
    payload = {
        "db_path": self.db_path,
        "db_size_bytes": db_size,
        "counts": counts,
    }
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_query(self, conn: sqlite3.Connection, cur: sqlite3.Cursor) -> int:
    """Query scars by operational lifecycle cohort read-only and emit JSON."""
    if self.limit is not None:
      eff_limit = self.limit
    else:
      cur.execute("SELECT COUNT(*) FROM scars")
      eff_limit = max(1, int(cur.fetchone()[0]))
    qfilter = ScarQueryFilter(
        query=self.query_text or "",
        category=self.query_category,
        language=self.query_language,
        limit=eff_limit,
        lifecycle=self.scars_lifecycle,
    )
    scars_out = _query_scars_connection(conn, query_filter=qfilter)
    payload = {
        "db_path": self.db_path,
        "lifecycle": self.scars_lifecycle,
        "totalResults": len(scars_out),
        "scars": scars_out,
    }
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_pack_automate(self) -> int:
    """Graduate one Scar Pack scar via source JSON edit and ``build_pack_scars()``."""
    from lib.packs.management import (
        automate_pack_scar,
        resolve_pack_directory,
    )
    from lib.packs.manifest import PackValidationError

    try:
      clean_pack = _require_non_blank_optional_str(self.pack_ref, "--pack")
      clean_ws = _require_non_blank_optional_str(self.workspace_dir, "--workspace")
      clean_agent = _require_non_blank_optional_str(self.agent, "--agent")
      clean_home = _require_non_blank_optional_str(self.home_dir, "--home")
      clean_plugin = _require_non_blank_optional_str(self.plugin_root, "--plugin-root")
    except ValueError as exc:
      self.stderr.write(f"Error: {exc}\n")
      return 1
    if not clean_pack:
      self.stderr.write("Error: --pack must be a non-empty pack ID or directory path.\n")
      return 1
    scar_id = str(self.automate_scar_id or "").strip()
    metrics = (self.d_cost, self.n_runs, self.c_cost)
    assessment = None
    if any(m is not None for m in metrics):
      if any(m is None for m in metrics):
        self.stderr.write(
            "Error: Provide all three --d-cost, --n-runs, and --c-cost flags together.\n"
        )
        return 1
      try:
        assessment = evaluate_automation_crossover(
            self.d_cost, self.n_runs, self.c_cost
        ).to_dict()
      except ValueError as exc:
        self.stderr.write(f"Error: {exc}\n")
        return 1

    try:
      _, pack_dir = resolve_pack_directory(
          clean_pack,
          workspace_dir=clean_ws,
          agent=clean_agent,
          home_dir=clean_home,
          plugin_root=clean_plugin,
      )
      result = automate_pack_scar(
          pack_dir,
          scar_id,
          self.enforced_by or "",
          lifecycle=self.automate_lifecycle,
      )
    except (PackValidationError, ValueError) as exc:
      self.stderr.write(f"Error: {exc}\n")
      return 1
    except Exception as exc:  # pylint: disable=broad-except
      self.stderr.write(f"Error: Failed to automate pack scar '{scar_id}': {exc}\n")
      return 1

    payload: Dict[str, Any] = {
        "id": result["id"],
        "packId": result["packId"],
        "packDir": result["packDir"],
        "scarJsonPath": result["scarJsonPath"],
        "db_path": result["dbPath"],
        "lifecycle": result["lifecycle"],
        "enforced_by": result["enforcedBy"],
        "automation_prompt": build_automation_prompt(result["id"]),
        "db_size_bytes": result["dbSizeBytes"],
    }
    if assessment is not None:
      payload["assessment"] = assessment
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_automate(
      self,
      conn: sqlite3.Connection,
      cur: sqlite3.Cursor,
      has_fts5: bool,
  ) -> int:
    """Automate one scar to deterministic enforcement (D < N * C) atomically."""
    del cur, has_fts5
    scar_id = str(self.automate_scar_id or "").strip()
    metrics = (self.d_cost, self.n_runs, self.c_cost)
    assessment = None
    if any(m is not None for m in metrics):
      if any(m is None for m in metrics):
        self.stderr.write(
            "Error: Provide all three --d-cost, --n-runs, and --c-cost flags together.\n"
        )
        return 1
      try:
        assessment = evaluate_automation_crossover(
            self.d_cost, self.n_runs, self.c_cost
        ).to_dict()
      except ValueError as exc:
        self.stderr.write(f"Error: {exc}\n")
        return 1

    try:
      result = automate_scar_in_db(
          self.db_path,
          scar_id,
          self.enforced_by,
          lifecycle=self.automate_lifecycle,
          conn=conn,
          vacuum=not self.no_vacuum,
      )
    except ValueError as exc:
      self.stderr.write(f"Error: {exc}\n")
      return 1
    except Exception as exc:  # pylint: disable=broad-except
      self.stderr.write(f"Error: Failed to automate scar '{scar_id}': {exc}\n")
      return 1

    payload: Dict[str, Any] = {
        "id": result["id"],
        "db_path": self.db_path,
        "lifecycle": result["lifecycle"],
        "enforced_by": result["enforced_by"],
        "automation_prompt": build_automation_prompt(result["id"]),
        "db_size_bytes": result["db_size_bytes"],
    }
    if assessment is not None:
      payload["assessment"] = assessment
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_soak(self) -> int:
    """Update post-merge soak health in user-local ``scar_telemetry.db``."""
    telemetry_path = resolve_telemetry_db_path(
        telemetry_db=self.telemetry_db,
        agent=self.agent,
        home_dir=self.home_dir,
    )
    repo_fp = (
        compute_repo_fingerprint(self.workspace_dir)
        if self.workspace_dir
        else None
    )
    receipt = ScarTelemetryStore(telemetry_path).update_soak(
        soak_status=self.soak_status or "",
        ticket_id=self.soak_ticket,
        run_id=self.soak_run_id,
        repo_fingerprint=repo_fp,
        soak_invariant=self.soak_invariant,
    )
    self.stdout.write(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_stats(self) -> int:
    """Emit cross-repo local telemetry statistics and zero-exposure scars."""
    telemetry_path = resolve_telemetry_db_path(
        telemetry_db=self.telemetry_db,
        agent=self.agent,
        home_dir=self.home_dir,
    )
    known = collect_known_scars_by_tier(
        workspace_dir=self.workspace_dir,
        agent=self.agent,
        home_dir=self.home_dir,
        plugin_root=self.plugin_root,
        bundled_db_override=self.raw_db_path,
    )
    stats = ScarTelemetryStore(
        telemetry_path, plugin_root=self.plugin_root
    ).compute_stats(
        tier=self.stats_tier,
        known_scars_by_tier=known,
    )
    self.stdout.write(json.dumps(stats, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_deferred_regrets(self) -> int:
    """List unreviewed autopilot-deferred regret items strictly read-only."""
    telemetry_path = resolve_telemetry_db_path(
        telemetry_db=self.telemetry_db,
        agent=self.agent,
        home_dir=self.home_dir,
    )
    items = ScarTelemetryStore(telemetry_path).list_deferred_regrets(
        ticket_id=self.deferred_ticket,
    )
    if self.deferred_output_format == "json":
      payload = {
          "dbPath": telemetry_path,
          "ticketFilter": self.deferred_ticket,
          "totalDeferred": len(items),
          "items": items,
      }
      self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
      return 0

    lines: List[str] = [
        f"Autopilot-Deferred Regret Items ({len(items)})",
        f"Telemetry DB: {telemetry_path}",
    ]
    if self.deferred_ticket:
      lines.append(f"Ticket Filter: {self.deferred_ticket}")
    if not items:
      lines.append("No autopilot-deferred regret items found.")
    else:
      for idx, item in enumerate(items, start=1):
        summary_text = item["summary"] or "(No summary recorded in legacy row.)"
        ref_suffix = f" [ref: {item['reference']}]" if item["reference"] else ""
        lines.append(
            f"{idx}. {item['ticketId']} ({item['completedAt']}, soak={item['soakStatus']}){ref_suffix}: {summary_text}"
        )
      lines.append(
          "Next step: Save any generalizable lesson with 'python3 scripts/scar_miner.py save' "
          "or inspect candidates via 'python3 scripts/maintain_scars.py automation-candidates'."
      )
    self.stdout.write("\n".join(lines) + "\n")
    return 0

  def _handle_automation_candidates(self) -> int:
    """Rank all non-enforced active SQLite scars across scar_telemetry.db read-only."""
    try:
      clean_tel_db = _require_non_blank_optional_str(self.telemetry_db, "--telemetry-db")
      clean_ws = _require_non_blank_optional_str(self.workspace_dir, "--workspace")
      clean_agent = _require_non_blank_optional_str(self.agent, "--agent")
      clean_home = _require_non_blank_optional_str(self.home_dir, "--home")
      clean_plugin = _require_non_blank_optional_str(self.plugin_root, "--plugin-root")
      clean_db_path = _require_non_blank_optional_str(self.raw_db_path, "--db-path")
      clean_pack = _require_non_blank_optional_str(self.pack_ref, "--pack")
    except ValueError as exc:
      self.stderr.write(f"Error: {exc}\n")
      return 1

    if clean_pack is not None:
      from lib.packs.management import (
          evaluate_pack_automation_candidates,
          format_pack_automation_candidates,
          resolve_pack_directory,
      )
      from lib.packs.manifest import PackValidationError

      if self.ac_tier not in ("all", "pack-bundled", "pack-local"):
        self.stderr.write(
            f"Error: Incompatible --tier '{self.ac_tier}' with --pack '{clean_pack}'. "
            "Omit --tier or use 'all', 'pack-bundled', or 'pack-local'.\n"
        )
        return 1
      try:
        _, pack_dir = resolve_pack_directory(
            clean_pack,
            workspace_dir=clean_ws,
            agent=clean_agent,
            home_dir=clean_home,
            plugin_root=clean_plugin,
        )
        result = evaluate_pack_automation_candidates(
            pack_dir,
            threshold=self.ac_threshold,
            min_cited=self.ac_min_cited,
            sort_by=self.ac_sort,
            telemetry_db=clean_tel_db,
            workspace_dir=clean_ws,
            agent=clean_agent,
            home_dir=clean_home,
            plugin_root=clean_plugin,
        )
      except (PackValidationError, ValueError) as exc:
        self.stderr.write(f"Error: {exc}\n")
        return 1

      if self.ac_output_format == "json":
        payload = dict(result)
        payload["dbPath"] = result["telemetryDbPath"]
        payload["tier"] = "pack" if self.ac_tier == "all" else self.ac_tier
        self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        return 0
      self.stdout.write(format_pack_automation_candidates(result))
      return 0

    telemetry_path = resolve_telemetry_db_path(
        telemetry_db=clean_tel_db,
        agent=clean_agent,
        home_dir=clean_home,
    )
    ctx = PathContext(
        workspace_dir=clean_ws if clean_ws else "",
        agent=clean_agent,
        home_dir=clean_home,
        plugin_root=clean_plugin,
    )
    cfg = resolve_workflow_config(context=ctx)
    eff_threshold = resolve_automation_exposure_threshold(
        cfg, override=self.ac_threshold
    )
    locations = resolve_scar_locations(context=ctx, config=cfg)

    from lib.scars.sanitizer import collect_configured_and_bundled_pack_databases

    bundled_db = locations.bundled_db
    db_paths: List[str] = list(locations.existing_databases)
    pack_dbs: List[str] = list(locations.pack_databases)
    seen_real = {os.path.realpath(p) for p in db_paths if p}

    for pdb in collect_configured_and_bundled_pack_databases(
        context=ctx, config=cfg, plugin_root=clean_plugin
    ):
      real_pdb = os.path.realpath(pdb)
      if real_pdb not in seen_real:
        seen_real.add(real_pdb)
        db_paths.append(pdb)
      if pdb not in pack_dbs:
        pack_dbs.append(pdb)

    if clean_db_path:
      override_bundled = os.path.abspath(os.path.expanduser(clean_db_path))
      orig_bundled_real = os.path.realpath(locations.bundled_db) if locations.bundled_db else ""
      db_paths = [
          p for p in db_paths if not orig_bundled_real or os.path.realpath(p) != orig_bundled_real
      ]
      if os.path.isfile(override_bundled):
        db_paths.append(override_bundled)
      bundled_db = override_bundled

    telemetry_metrics = ScarTelemetryStore(
        telemetry_path, plugin_root=clean_plugin
    ).get_scar_exposure_metrics(
        tier="all"
    )
    evaluator = SessionAutomationEvaluator(
        threshold=eff_threshold,
        db_paths=db_paths,
        project_db=locations.project_db,
        user_db=locations.user_db,
        bundled_db=bundled_db,
        pack_databases=pack_dbs,
        plugin_root=clean_plugin,
        telemetry_metrics=telemetry_metrics,
    )
    report = evaluator.evaluate_global(
        tier=self.ac_tier,
        min_cited=self.ac_min_cited,
        sort_by=self.ac_sort,
    )
    if self.ac_output_format == "json":
      payload = report.to_dict()
      payload["dbPath"] = telemetry_path
      payload["tier"] = self.ac_tier
      payload["minCited"] = self.ac_min_cited
      payload["sortBy"] = self.ac_sort
      self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
      return 0

    self.stdout.write(
        render_automation_candidates_text(
            report,
            telemetry_db_path=telemetry_path,
            tier=self.ac_tier,
            min_cited=self.ac_min_cited,
            sort_by=self.ac_sort,
        )
    )
    return 0

  def _fetch_tracking_issue_comments(self) -> Tuple[Optional[int], List[Dict[str, Any]]]:
    """Fetch tracking issue comments via ``gh`` CLI or local ``--comments-json``."""
    if self.kf_comments_json:
      path = os.path.abspath(os.path.expanduser(self.kf_comments_json))
      with open(path, "r", encoding="utf-8") as fh:
        loaded = json.load(fh)
      if isinstance(loaded, dict) and isinstance(loaded.get("comments"), list):
        return self.kf_issue, [c for c in loaded["comments"] if isinstance(c, dict)]
      if isinstance(loaded, list):
        return self.kf_issue, [c for c in loaded if isinstance(c, dict)]
      raise ValueError(
          f"Comments JSON file '{path}' must be a list of comment objects or {{'comments': [...]}}."
      )

    resolved_issue = self.kf_issue
    if resolved_issue is None:
      try:
        list_res = subprocess.run(
            [
                "gh",
                "issue",
                "list",
                "--repo",
                self.kf_repo,
                "--state",
                "open",
                "--search",
                RELEVANCE_TRACKING_ISSUE_TITLE,
                "--json",
                "number,title,labels",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
      except (subprocess.TimeoutExpired, OSError) as exc:
        raise RuntimeError(f"gh issue list failed: {exc}") from exc
      if list_res.returncode != 0:
        detail = (list_res.stderr or list_res.stdout or "unknown error").strip()
        raise RuntimeError(f"gh issue list failed: {detail}")
      try:
        issues = json.loads(list_res.stdout or "[]")
      except (ValueError, TypeError) as exc:
        raise RuntimeError(
            f"gh issue list returned invalid JSON: {exc}"
        ) from exc
      if isinstance(issues, list):
        resolved_issue = match_tracking_issue_number(issues)
      if resolved_issue is None:
        raise RuntimeError(
            f"No open tracking issue matching '{RELEVANCE_TRACKING_ISSUE_TITLE}' was found on "
            f"'{self.kf_repo}'. Pass --issue <number> or --comments-json <file>."
        )

    try:
      view_res = subprocess.run(
          [
              "gh",
              "issue",
              "view",
              str(resolved_issue),
              "--repo",
              self.kf_repo,
              "--json",
              "comments",
          ],
          capture_output=True,
          text=True,
          check=False,
          timeout=30,
      )
    except (subprocess.TimeoutExpired, OSError) as exc:
      raise RuntimeError(f"gh issue view failed: {exc}") from exc
    if view_res.returncode != 0:
      detail = (view_res.stderr or view_res.stdout or "unknown error").strip()
      raise RuntimeError(f"gh issue view failed: {detail}")
    try:
      parsed = json.loads(view_res.stdout or "{}")
    except (ValueError, TypeError) as exc:
      raise RuntimeError(f"gh issue view returned invalid JSON: {exc}") from exc
    raw_comments = parsed.get("comments") if isinstance(parsed, dict) else []
    return resolved_issue, (
        [c for c in raw_comments if isinstance(c, dict)]
        if isinstance(raw_comments, list)
        else []
    )

  def _handle_keyword_feedback(self) -> int:
    """Aggregate tracking issue and optional local telemetry keyword relevance."""
    deltas: List[Any] = []
    blocks_parsed = 0
    blocks_skipped = 0
    resolved_issue: Optional[int] = self.kf_issue

    if self.kf_comments_json or not self.kf_include_local_db or self.kf_issue is not None:
      resolved_issue, comments = self._fetch_tracking_issue_comments()
      comment_deltas, blocks_parsed, blocks_skipped = parse_relevance_comment_blocks(
          comments
      )
      deltas.extend(comment_deltas)

    if self.kf_include_local_db:
      telemetry_path = resolve_telemetry_db_path(
          telemetry_db=self.telemetry_db,
          agent=self.agent,
          home_dir=self.home_dir,
      )
      local_rows = ScarTelemetryStore(telemetry_path).get_query_relevance_stats(
          min_irrelevant=0
      )
      deltas.extend(local_rows)

    report = aggregate_relevance_feedback(
        deltas,
        scars_dir=self.scars_dir,
        upstream_dir=self.upstream_dir,
        min_irrelevant=self.kf_min_irrelevant,
    )
    report["repo"] = self.kf_repo
    report["issue_number"] = resolved_issue
    report["blocks_parsed"] = blocks_parsed
    report["blocks_skipped"] = blocks_skipped

    if self.kf_output_format == "markdown":
      self.stdout.write(render_keyword_feedback_markdown(report))
      return 0
    self.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _load_json_backed_memory_db(
      self,
  ) -> Tuple[
      Optional[sqlite3.Connection],
      Dict[str, Tuple[str, Dict[str, Any]]],
      Dict[str, Tuple[str, Dict[str, Any]]],
      List[str],
  ]:
    """Load Makeflow and upstream JSON source trees into an in-memory SQLite DB."""
    assert self.upstream_dir is not None
    up_loaded, errors = load_upstream_scar_json_files(
        self.upstream_dir, allow_empty=True
    )
    mf_loaded: List[Tuple[str, Dict[str, Any]]] = []
    if self.scars_dir is not None:
      mf_loaded, mf_errors = load_scar_json_files(self.scars_dir)
      errors.extend(mf_errors)
    if errors:
      return None, {}, {}, errors

    up_by_id: Dict[str, Tuple[str, Dict[str, Any]]] = {
        str(rec["id"]).strip(): (rel, format_canonical_upstream_scar_json(rec))
        for rel, rec in up_loaded
    }
    mf_by_id: Dict[str, Tuple[str, Dict[str, Any]]] = {
        str(rec["id"]).strip(): (rel, dict(rec)) for rel, rec in mf_loaded
    }

    mem_conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(mem_conn)
      cur = mem_conn.cursor()
      cur.execute("BEGIN TRANSACTION")
      for _, rec in mf_loaded:
        upsert_scar(
            ":memory:",
            compile_scar_record(rec),
            conn=mem_conn,
            rebuild_fts=False,
            commit=False,
        )
      for _, rec in up_loaded:
        upsert_scar(
            ":memory:",
            compile_upstream_scar_record(rec),
            conn=mem_conn,
            rebuild_fts=False,
            commit=False,
        )
      mem_conn.commit()
    except Exception:
      mem_conn.close()
      raise
    return mem_conn, up_by_id, mf_by_id, []

  def _compile_json_changes_to_db(
      self,
      *,
      updated_upstream: Optional[List[Dict[str, Any]]] = None,
      removed_ids: Optional[Sequence[str]] = None,
      vacuum: bool = True,
  ) -> int:
    """Rebuild SQLite deterministically from JSON trees and return db_size_bytes."""
    assert self.upstream_dir is not None
    if self.scars_dir is not None:
      res = build_scars_db(
          self.db_path,
          self.scars_dir,
          upstream_dir=self.upstream_dir,
          vacuum=vacuum,
          allow_empty_upstream=True,
      )
      return res.db_size_bytes

    parent_dir = os.path.dirname(os.path.abspath(self.db_path))
    if parent_dir:
      os.makedirs(parent_dir, exist_ok=True)
    conn = sqlite3.connect(self.db_path)
    try:
      has_fts5 = init_scars_db_schema(conn)
      cur = conn.cursor()
      cur.execute("BEGIN TRANSACTION")
      if removed_ids:
        for old_id in removed_ids:
          cur.execute("DELETE FROM scars WHERE id = ?", (old_id,))
      records_to_upsert = updated_upstream
      if records_to_upsert is None:
        up_loaded, up_errs = load_upstream_scar_json_files(
            self.upstream_dir, allow_empty=True
        )
        if up_errs:
          raise ValueError("\n".join(up_errs))
        records_to_upsert = [rec for _, rec in up_loaded]
      for rec in sorted(records_to_upsert, key=lambda r: str(r["id"])):
        upsert_scar(
            self.db_path,
            compile_upstream_scar_record(rec),
            conn=conn,
            rebuild_fts=False,
            commit=False,
        )
      if has_fts5:
        populate_scars_fts(cur)
      cur.execute("SELECT COUNT(*) FROM scars")
      total_count = int(cur.fetchone()[0])
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('total_scars', ?)",
          (str(total_count),),
      )
      conn.commit()
      if vacuum:
        conn.execute("VACUUM")
      return update_db_size_meta(conn, self.db_path)
    except Exception:
      conn.rollback()
      raise
    finally:
      conn.close()

  def _handle_json_pending(self) -> int:
    """Run ``pending`` read-only against JSON source files."""
    mem_conn, _, _, errs = self._load_json_backed_memory_db()
    if errs or mem_conn is None:
      self.stderr.write("Error: " + "\n".join(errs) + "\n")
      return 1
    try:
      return self._handle_pending(mem_conn.cursor())
    finally:
      mem_conn.close()

  def _handle_json_validate(self) -> int:
    """Run ``validate`` read-only against JSON source files."""
    mem_conn, _, _, errs = self._load_json_backed_memory_db()
    if errs or mem_conn is None:
      self.stderr.write("Error: " + "\n".join(errs) + "\n")
      return 1
    try:
      return self._handle_validate(mem_conn.cursor())
    finally:
      mem_conn.close()

  def _handle_json_save(self) -> int:
    """Validate candidates, write updated JSON source files atomically, and rebuild SQLite."""
    assert self.upstream_dir is not None
    mem_conn, up_by_id, mf_by_id, load_errs = self._load_json_backed_memory_db()
    if load_errs or mem_conn is None:
      self.stderr.write("Error: " + "\n".join(load_errs) + "\n")
      return 1
    try:
      updates, errors, checked = self._validate_from_input(mem_conn.cursor())
    finally:
      mem_conn.close()

    if errors or not updates:
      result = {
          "valid": False,
          "checked": checked,
          "saved": [],
          "renamed": {},
          "count": 0,
          "errors": errors,
      }
      self.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
      return 1

    reserved_ids: Set[str] = set(up_by_id.keys()) | set(mf_by_id.keys())
    if self.scars_dir is None and os.path.isfile(self.db_path):
      ro_conn = sqlite3.connect(readonly_sqlite_uri(self.db_path), uri=True)
      try:
        ro_cur = ro_conn.cursor()
        ro_cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
        )
        if ro_cur.fetchone() is not None:
          ro_cur.execute("SELECT id FROM scars WHERE id IS NOT NULL")
          for (row_id,) in ro_cur.fetchall():
            if row_id and str(row_id).strip():
              reserved_ids.add(str(row_id).strip())
      finally:
        ro_conn.close()
    saved_ids: List[str] = []
    renamed_map: Dict[str, str] = {}
    up_writes: List[Tuple[str, Dict[str, Any]]] = []
    mf_writes: List[Tuple[str, Dict[str, Any]]] = []
    post_errors: List[str] = []

    for upd in updates:
      scar_id = upd["id"]
      if scar_id in up_by_id:
        old_rel, existing = up_by_id[scar_id]
        updated = dict(existing)
        if upd["ignore_only"]:
          updated.update({
              "active": 0,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
              "lifecycle": upd["lifecycle"],
              "enforced_by": upd["enforced_by"],
          })
          final_id = scar_id
        else:
          final_id = scar_id
          updated.update({
              "wound": upd["wound"],
              "trap": upd["trap"],
              "circuit_breaker": upd["circuit_breaker"],
              "reflex": upd["reflex"],
              "socratic_probe": upd["socratic_probe"],
              "active": upd["active"],
              "vetted": upd["vetted"],
              "override": upd["override"],
              "override_notes": upd["override_notes"],
              "lifecycle": upd["lifecycle"],
              "enforced_by": upd["enforced_by"],
              "license": upd["license"],
              "reference_source": upd["reference_source"],
              "reference_url": upd["reference_url"],
              "applies_versions": upd["applies_versions"],
              "superseded_in": upd["superseded_in"],
          })
          if upd["keywords"] is not None:
            updated["keywords"] = list(upd["keywords"])
          if upd["languages"] is not None:
            updated["languages"] = list(upd["languages"])
          if upd["rename_requested"]:
            target_domain = upd["target_domain"]
            eff_langs = upd["effective_languages"]
            primary_lang = select_primary_language(
                eff_langs, domain=target_domain
            )
            desired_prefix = (
                f"SCAR-LANG-{primary_lang.upper()}-{target_domain}"
                if primary_lang
                else f"SCAR-{target_domain}"
            )
            if extract_id_namespace_prefix(scar_id) != desired_prefix:
              final_id = compute_canonical_scar_id(
                  raw_id=scar_id,
                  domain=target_domain,
                  languages=eff_langs,
                  reserved_ids=reserved_ids,
              )
              renamed_map[scar_id] = final_id
              updated["id"] = final_id
            updated["category"] = target_domain

          meta = extract_scar_metadata({
              "id": updated["id"],
              "original_id": updated.get("original_id"),
              "title": updated["title"],
              "category": updated["category"],
              "category_slug": updated["category"].lower(),
              "workflow_phases": updated.get("workflow_phases") or [],
              "ss_targets": updated.get("ss_targets") or [],
              "applies_when": updated.get("applies_when") or "",
              "raw_wound": updated.get("raw_wound") or "",
              "raw_trap": updated.get("raw_trap") or "",
              "raw_circuit_breaker": updated.get("raw_circuit_breaker") or "",
              "raw_reflex": updated.get("raw_reflex") or "",
              "wound": updated.get("wound"),
              "trap": updated.get("trap"),
              "circuit_breaker": updated.get("circuit_breaker"),
              "reflex": updated.get("reflex"),
              "socratic_probe": updated.get("socratic_probe"),
              "keywords": updated.get("keywords") or [],
              "languages": updated.get("languages") or [],
          })
          updated["keywords"] = meta["keywords"]
          updated["languages"] = meta["languages"]
          updated["frameworks"] = meta["frameworks"]
          updated["diagnostic_codes"] = meta["diagnostic_codes"]
          updated["workflow_phases"] = meta["workflow_phases"]
          updated["mf_targets"] = meta["mf_targets"]

        canonical = format_canonical_upstream_scar_json(updated)
        val_errs = validate_upstream_scar_json_record(canonical)
        if val_errs:
          post_errors.extend(val_errs)
          continue
        up_writes.append((old_rel, canonical))
        saved_ids.append(final_id)
      elif scar_id in mf_by_id and self.scars_dir is not None:
        old_rel, existing_mf = mf_by_id[scar_id]
        updated_mf = dict(existing_mf)
        final_id = scar_id
        if upd["ignore_only"]:
          updated_mf.update({
              "active": 0,
              "vetted": 1,
              "lifecycle": upd["lifecycle"],
              "enforced_by": upd["enforced_by"],
          })
        else:
          updated_mf.update({
              "wound": upd["wound"],
              "trap": upd["trap"],
              "circuit_breaker": upd["circuit_breaker"] or "",
              "reflex": upd["reflex"],
              "socratic_probe": upd["socratic_probe"],
              "active": upd["active"],
              "vetted": upd["vetted"],
              "lifecycle": upd["lifecycle"],
              "enforced_by": upd["enforced_by"],
              "license": upd["license"],
              "reference_source": upd["reference_source"],
              "reference_url": upd["reference_url"],
              "applies_versions": upd["applies_versions"],
              "superseded_in": upd["superseded_in"],
          })
          if upd["keywords"] is not None:
            updated_mf["keywords"] = list(upd["keywords"])
          if upd["languages"] is not None:
            updated_mf["languages"] = list(upd["languages"])
          if upd["rename_requested"]:
            target_domain = upd["target_domain"]
            eff_langs = upd["effective_languages"]
            primary_lang = select_primary_language(
                eff_langs, domain=target_domain
            )
            desired_prefix = (
                f"SCAR-LANG-{primary_lang.upper()}-{target_domain}"
                if primary_lang
                else f"SCAR-{target_domain}"
            )
            if extract_id_namespace_prefix(scar_id) != desired_prefix:
              final_id = compute_canonical_scar_id(
                  raw_id=scar_id,
                  domain=target_domain,
                  languages=eff_langs,
                  reserved_ids=reserved_ids,
              )
              renamed_map[scar_id] = final_id
              updated_mf["id"] = final_id
            updated_mf["category"] = target_domain
            mf_meta = extract_scar_metadata({
                "id": updated_mf["id"],
                "original_id": updated_mf.get("original_id"),
                "title": updated_mf["title"],
                "category": updated_mf["category"],
                "category_slug": updated_mf["category"].lower(),
                "workflow_phases": updated_mf.get("workflow_phases") or [],
                "ss_targets": updated_mf.get("ss_targets"),
                "applies_when": updated_mf.get("applies_when") or "",
                "raw_wound": updated_mf.get("wound") or "",
                "raw_trap": updated_mf.get("trap") or "",
                "raw_circuit_breaker": updated_mf.get("circuit_breaker") or "",
                "raw_reflex": updated_mf.get("reflex") or "",
                "wound": updated_mf.get("wound"),
                "trap": updated_mf.get("trap"),
                "circuit_breaker": updated_mf.get("circuit_breaker"),
                "reflex": updated_mf.get("reflex"),
                "socratic_probe": updated_mf.get("socratic_probe"),
                "keywords": updated_mf.get("keywords") or [],
                "languages": updated_mf.get("languages") or [],
            })
            updated_mf["keywords"] = mf_meta["keywords"]
            updated_mf["languages"] = mf_meta["languages"]
            updated_mf["frameworks"] = mf_meta["frameworks"]
            updated_mf["diagnostic_codes"] = mf_meta["diagnostic_codes"]
            updated_mf["workflow_phases"] = mf_meta["workflow_phases"]
            updated_mf["mf_targets"] = mf_meta["mf_targets"]
        formatted_mf = format_canonical_scar_json(updated_mf)
        mf_errs = validate_scar_json_record(formatted_mf)
        if mf_errs:
          post_errors.extend(mf_errs)
          continue
        mf_writes.append((old_rel, formatted_mf))
        saved_ids.append(final_id)
      else:
        post_errors.append(
            f"Scar '{scar_id}' does not exist in JSON source trees."
        )

    if post_errors:
      result = {
          "valid": False,
          "checked": checked,
          "saved": [],
          "renamed": {},
          "count": 0,
          "errors": post_errors,
      }
      self.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
      return 1

    try:
      for old_rel, canonical in up_writes:
        new_rel = write_upstream_scar_json(self.upstream_dir, canonical)
        if old_rel != new_rel:
          old_abs = os.path.join(self.upstream_dir, *old_rel.split("/"))
          if os.path.isfile(old_abs):
            os.unlink(old_abs)
      if self.scars_dir is not None:
        for old_rel, formatted_mf in mf_writes:
          written_rel = write_makeflow_scar_json(self.scars_dir, formatted_mf)
          if old_rel != written_rel:
            old_abs = os.path.join(self.scars_dir, *old_rel.split("/"))
            if os.path.isfile(old_abs):
              os.unlink(old_abs)
      db_size = self._compile_json_changes_to_db(
          updated_upstream=[rec for _, rec in up_writes]
          if self.scars_dir is None
          else None,
          removed_ids=list(renamed_map.keys()),
          vacuum=not self.no_vacuum,
      )
    except Exception as exc:  # pylint: disable=broad-except
      self.stderr.write(f"Error: Failed to save scar records: {exc}\n")
      return 1

    payload = {
        "valid": True,
        "db_path": self.db_path,
        "saved": saved_ids,
        "renamed": renamed_map,
        "count": len(saved_ids),
        "db_size_bytes": db_size,
    }
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_json_automate(self) -> int:
    """Automate one scar in its JSON source file and rebuild SQLite deterministically."""
    assert self.upstream_dir is not None
    scar_id = str(self.automate_scar_id or "").strip()
    mem_conn, up_by_id, mf_by_id, load_errs = self._load_json_backed_memory_db()
    if mem_conn is not None:
      mem_conn.close()
    if load_errs:
      self.stderr.write("Error: " + "\n".join(load_errs) + "\n")
      return 1

    if scar_id not in up_by_id and scar_id not in mf_by_id:
      self.stderr.write(
          f"Error: Scar '{scar_id}' does not exist in JSON source trees.\n"
      )
      return 1

    target_lifecycle = self.automate_lifecycle
    errs = validate_lifecycle_enforcement(
        target_lifecycle, self.enforced_by, scar_id=scar_id
    )
    if errs:
      self.stderr.write("Error: " + "; ".join(errs) + "\n")
      return 1
    norm_enforced = normalize_enforced_by(self.enforced_by)

    metrics = (self.d_cost, self.n_runs, self.c_cost)
    assessment = None
    if any(m is not None for m in metrics):
      if any(m is None for m in metrics):
        self.stderr.write(
            "Error: Provide all three --d-cost, --n-runs, and --c-cost flags together.\n"
        )
        return 1
      try:
        assessment = evaluate_automation_crossover(
            self.d_cost, self.n_runs, self.c_cost
        ).to_dict()
      except ValueError as exc:
        self.stderr.write(f"Error: {exc}\n")
        return 1

    updated_up: Optional[List[Dict[str, Any]]] = None
    formatted_mf_grad: Optional[Dict[str, Any]] = None
    if scar_id in up_by_id:
      _, existing = up_by_id[scar_id]
      updated = dict(existing)
      updated["lifecycle"] = target_lifecycle
      updated["enforced_by"] = norm_enforced
      updated["vetted"] = 1
      canonical = format_canonical_upstream_scar_json(updated)
      val_errs = validate_upstream_scar_json_record(canonical)
      if val_errs:
        self.stderr.write("Error: " + "; ".join(val_errs) + "\n")
        return 1
      updated_up = [canonical]
    elif self.scars_dir is not None:
      _, existing_mf = mf_by_id[scar_id]
      updated_mf = dict(existing_mf)
      updated_mf["lifecycle"] = target_lifecycle
      updated_mf["enforced_by"] = norm_enforced
      updated_mf["vetted"] = 1
      formatted_mf_grad = format_canonical_scar_json(updated_mf)
      val_errs = validate_scar_json_record(formatted_mf_grad)
      if val_errs:
        self.stderr.write("Error: " + "; ".join(val_errs) + "\n")
        return 1

    try:
      if updated_up is not None:
        write_upstream_scar_json(self.upstream_dir, updated_up[0])
      elif formatted_mf_grad is not None and self.scars_dir is not None:
        write_makeflow_scar_json(self.scars_dir, formatted_mf_grad)

      db_size = self._compile_json_changes_to_db(
          updated_upstream=updated_up if self.scars_dir is None else None,
          vacuum=not self.no_vacuum,
      )
    except Exception as exc:  # pylint: disable=broad-except
      self.stderr.write(f"Error: Failed to automate scar '{scar_id}': {exc}\n")
      return 1

    payload: Dict[str, Any] = {
        "id": scar_id,
        "db_path": self.db_path,
        "lifecycle": target_lifecycle,
        "enforced_by": norm_enforced,
        "automation_prompt": build_automation_prompt(scar_id),
        "db_size_bytes": db_size,
    }
    if assessment is not None:
      payload["assessment"] = assessment
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def _handle_json_finalize(self) -> int:
    """Compile SQLite deterministically from JSON, vacuum, and print status counts."""
    try:
      db_size = self._compile_json_changes_to_db(vacuum=True)
    except Exception as exc:  # pylint: disable=broad-except
      self.stderr.write(f"Error: Failed to finalize scars database: {exc}\n")
      return 1

    ro_uri = readonly_sqlite_uri(self.db_path)
    conn = sqlite3.connect(ro_uri, uri=True)
    try:
      counts = count_scar_pipeline_status(conn.cursor())
    finally:
      conn.close()
    payload = {
        "db_path": self.db_path,
        "db_size_bytes": db_size,
        "counts": counts,
    }
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def run(self) -> int:
    """Execute the requested maintainer subcommand against JSON source trees or SQLite.

    Opens SQLite strictly read-only for ``pending``, ``validate``, and ``query``.
    When ``upstream_dir`` is active, reads and writes per-scar JSON source files
    and rebuilds SQLite deterministically. Routes ``soak``, ``stats``,
    ``deferred-regrets``, ``automation-candidates``, and ``keyword-feedback`` to
    user-local ``scar_telemetry.db`` independently of ``scars_registry.db``.

    Returns:
      Process exit code (0 on success, 1 on missing DB or validation/IO error).
    """
    if self.command == "soak":
      return self._handle_soak()
    if self.command == "stats":
      return self._handle_stats()
    if self.command == "deferred-regrets":
      return self._handle_deferred_regrets()
    if self.command == "automation-candidates":
      return self._handle_automation_candidates()
    if self.command == "keyword-feedback":
      return self._handle_keyword_feedback()
    if self.command == "automate" and self.pack_ref is not None:
      return self._handle_pack_automate()

    if self.upstream_dir is not None and self.command in (
        "pending",
        "validate",
        "save",
        "automate",
        "finalize",
    ):
      if self.command == "pending":
        return self._handle_json_pending()
      if self.command == "validate":
        return self._handle_json_validate()
      if self.command == "save":
        return self._handle_json_save()
      if self.command == "automate":
        return self._handle_json_automate()
      return self._handle_json_finalize()

    if not os.path.isfile(self.db_path):
      self.stderr.write(
          f"Error: Scars database not found at '{self.db_path}'.\n"
      )
      return 1

    if self.command in ("pending", "validate", "query"):
      ro_uri = readonly_sqlite_uri(self.db_path)
      try:
        self.conn = sqlite3.connect(ro_uri, uri=True)
        cur = self.conn.cursor()
        if self.command == "pending":
          return self._handle_pending(cur)
        if self.command == "query":
          return self._handle_query(self.conn, cur)
        return self._handle_validate(cur)
      except sqlite3.Error as exc:
        self.stderr.write(
            f"Error: Failed to read scars database '{self.db_path}': {exc}\n"
        )
        return 1

    self.conn = sqlite3.connect(self.db_path)
    has_fts5 = init_scars_db_schema(self.conn)
    cur = self.conn.cursor()

    if self.command == "save":
      return self._handle_save(self.conn, cur, has_fts5)
    if self.command == "automate":
      return self._handle_automate(self.conn, cur, has_fts5)
    if self.command == "finalize":
      return self._handle_finalize(self.conn, cur, has_fts5)

    self.stderr.write(f"Error: Unknown subcommand '{self.command}'.\n")
    return 1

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

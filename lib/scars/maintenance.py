"""Deterministic CLI library for interactive synthetic scar maintenance and local telemetry (GH-357, GH-378, GH-391, GH-394).

Provides ``MaintainScarsScript`` (``BaseScript`` Template Method) with eight
subcommands for maintainer ``agy`` sessions on ``skills/makeflow/data/scars_registry.db``
and user-local ``scar_telemetry.db``:

- ``pending``: Lists counts, ``graduation_prompt`` (``D < N * C``),
  ``needs_reconciliation`` (changed upstream overrides), ``needs_processing``
  (unprocessed or probe-missing scars), and ``unvetted_complete`` rows
  (including ``languages``, ``lifecycle``, ``enforced_by``, ``license``,
  ``reference_source``, and ``reference_url``) as structured JSON.
- ``query``: Opens SQLite read-only and queries scars by operational lifecycle
  cohort (``--scars=active|dormant|graduated|all``) for post-model-upgrade
  regression audits.
- ``graduate``: Evaluates optional ``D < N * C`` crossover metrics and flips
  a scar atomically to ``lifecycle = 'graduated'`` with a required
  ``enforced_by`` reference so hot prompt queries exclude it.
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
  Axis 1 failure rates, Axis 3a/3b counts, and zero-exposure scars across
  tiers with zero network transfer.
"""

import argparse
import json
import os
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
import urllib.parse

from lib.base_script import BaseScript, ScriptArgumentParser
from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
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
    LIFECYCLE_ACTIVE,
    LIFECYCLE_GRADUATED,
    VALID_QUERY_LIFECYCLES,
    ScarQueryFilter,
    build_graduation_prompt,
    count_scar_pipeline_status,
    enrich_scars_cursor,
    evaluate_graduation_crossover,
    init_scars_db_schema,
    normalize_enforced_by,
    normalize_lifecycle,
    normalize_provenance_field,
    populate_scars_fts,
    resolve_scars_db_path,
    select_scar_row_by_id,
    select_scars_needing_processing,
    select_scars_needing_reconciliation,
    select_unvetted_complete_scars,
    update_db_size_meta,
    validate_lifecycle_enforcement,
    validate_provenance_fields,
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

  existing_lifecycle = str(existing.get("lifecycle") or LIFECYCLE_ACTIVE).strip().lower() or LIFECYCLE_ACTIVE
  existing_enforced = existing.get("enforced_by")
  raw_lifecycle = record.get("lifecycle") if "lifecycle" in record else existing_lifecycle
  if "enforced_by" in record:
    raw_enforced = record.get("enforced_by")
  elif "lifecycle" in record and str(raw_lifecycle or "").strip().lower() != existing_lifecycle:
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
    self.input_path: Optional[str] = None
    self.mode: str = "all"
    self.limit: Optional[int] = None
    self.no_vacuum: bool = False
    self.scars_lifecycle: str = LIFECYCLE_ACTIVE
    self.query_text: str = ""
    self.query_category: Optional[str] = None
    self.query_language: Optional[str] = None
    self.grad_scar_id: Optional[str] = None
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

    pending_p = subparsers.add_parser(
        "pending",
        help="Emit pending processing, override reconciliation, and unvetted scars as JSON.",
    )
    pending_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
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

    save_p = subparsers.add_parser(
        "save",
        help="Validate and atomically save candidate JSON records into SQLite.",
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
        choices=VALID_QUERY_LIFECYCLES,
        default=LIFECYCLE_ACTIVE,
        help="Lifecycle cohort to query: active, dormant, graduated, or all (default: active).",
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

    grad_p = subparsers.add_parser(
        "graduate",
        help="Graduate an active scar to deterministic enforcement (D < N * C) out of hot queries.",
    )
    grad_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    grad_p.add_argument(
        "--id",
        dest="scar_id",
        required=True,
        help="Canonical scar ID to graduate.",
    )
    grad_p.add_argument(
        "--enforced-by",
        required=True,
        help="Deterministic lint, test, schema gate, or hook reference enforcing the scar.",
    )
    grad_p.add_argument(
        "--d-cost",
        type=float,
        default=None,
        help="Optional deterministic implementation cost D for D < N * C evaluation.",
    )
    grad_p.add_argument(
        "--n-runs",
        type=float,
        default=None,
        help="Optional expected future runs N for D < N * C evaluation.",
    )
    grad_p.add_argument(
        "--c-cost",
        type=float,
        default=None,
        help="Optional per-run prose cost C for D < N * C evaluation.",
    )
    grad_p.add_argument(
        "--no-vacuum",
        action="store_true",
        default=False,
        help="Skip SQLite VACUUM during graduation.",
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
        help="Source tier filter: core-md, bundled, user, project, custom, or all (default: all).",
    )
    stats_p.add_argument("--telemetry-db", default=None, help="Optional explicit scar_telemetry.db path.")
    stats_p.add_argument("--db-path", default=None, help="Optional explicit bundled scars_registry.db path.")
    stats_p.add_argument("--workspace", default=None, help="Optional repository root for project scar discovery.")
    stats_p.add_argument("--agent", default=None, help="Optional active agent override.")
    stats_p.add_argument("--home", default=None, help="Optional home directory override.")
    stats_p.add_argument("--plugin-root", default=None, help="Optional Makeflow plugin root override.")

    parsed = parser.parse_args(self.raw_args)
    self.command = parsed.command
    self.raw_db_path = getattr(parsed, "db_path", None)
    self.db_path = (
        resolve_scars_db_path(db_path=self.raw_db_path)
        if self.command not in ("soak", "stats")
        else (self.raw_db_path or "")
    )
    self.input_path = getattr(parsed, "input", None)
    self.mode = getattr(parsed, "mode", "all")
    self.limit = getattr(parsed, "limit", None)
    self.no_vacuum = bool(getattr(parsed, "no_vacuum", False))
    self.scars_lifecycle = getattr(parsed, "scars_lifecycle", LIFECYCLE_ACTIVE)
    self.query_text = getattr(parsed, "query_text", "")
    self.query_category = getattr(parsed, "category", None)
    self.query_language = getattr(parsed, "language", None)
    self.grad_scar_id = getattr(parsed, "scar_id", None)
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
        "graduation_prompt": build_graduation_prompt(),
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

  def _handle_graduate(
      self,
      conn: sqlite3.Connection,
      cur: sqlite3.Cursor,
      has_fts5: bool,
  ) -> int:
    """Graduate one scar to deterministic enforcement (D < N * C) atomically."""
    scar_id = str(self.grad_scar_id or "").strip()
    existing = select_scar_row_by_id(cur, scar_id)
    if existing is None:
      self.stderr.write(
          f"Error: Scar '{scar_id}' does not exist in '{self.db_path}'.\n"
      )
      return 1

    errs = validate_lifecycle_enforcement(
        LIFECYCLE_GRADUATED, self.enforced_by, scar_id=scar_id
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
        assessment = evaluate_graduation_crossover(
            self.d_cost, self.n_runs, self.c_cost
        ).to_dict()
      except ValueError as exc:
        self.stderr.write(f"Error: {exc}\n")
        return 1

    cur.execute("BEGIN TRANSACTION")
    try:
      cur.execute(
          """
          UPDATE scars
          SET lifecycle = ?,
              enforced_by = ?,
              vetted = 1
          WHERE id = ?
          """,
          (LIFECYCLE_GRADUATED, norm_enforced, scar_id),
      )
      if has_fts5:
        populate_scars_fts(cur)
      conn.commit()
    except Exception as exc:  # pylint: disable=broad-except
      conn.rollback()
      self.stderr.write(f"Error: Failed to graduate scar '{scar_id}': {exc}\n")
      return 1

    if not self.no_vacuum:
      conn.execute("VACUUM")
    db_size = update_db_size_meta(conn, self.db_path)
    payload: Dict[str, Any] = {
        "id": scar_id,
        "db_path": self.db_path,
        "lifecycle": LIFECYCLE_GRADUATED,
        "enforced_by": norm_enforced,
        "graduation_prompt": build_graduation_prompt(scar_id),
        "db_size_bytes": db_size,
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
    stats = ScarTelemetryStore(telemetry_path).compute_stats(
        tier=self.stats_tier,
        known_scars_by_tier=known,
    )
    self.stdout.write(json.dumps(stats, indent=2, ensure_ascii=False) + "\n")
    return 0

  def run(self) -> int:
    """Execute the requested maintainer subcommand against SQLite.

    Opens the SQLite file in read-only URI mode for ``pending``,
    ``validate``, and ``query`` so inspection and validation never mutate
    the database. Routes ``soak`` and ``stats`` to user-local
    ``scar_telemetry.db`` independently of ``scars_registry.db``.

    Returns:
      Process exit code (0 on success, 1 on missing DB or validation/IO error).
    """
    if self.command == "soak":
      return self._handle_soak()
    if self.command == "stats":
      return self._handle_stats()

    if not os.path.isfile(self.db_path):
      self.stderr.write(
          f"Error: Scars database not found at '{self.db_path}'.\n"
      )
      return 1

    if self.command in ("pending", "validate", "query"):
      ro_uri = f"file:{urllib.parse.quote(self.db_path, safe='/')}?mode=ro"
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
    if self.command == "graduate":
      return self._handle_graduate(self.conn, cur, has_fts5)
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

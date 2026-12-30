"""Deterministic per-scar JSON compiler and parity checker for bundled scars (GH-477, GH-507).

Loads, validates, and compiles Makeflow-owned bundled synthetic scar JSON files
under ``skills/makeflow/data/scars/<lang>/<SCAR-ID>.json`` and upstream
``syntheticscars.org`` per-scar JSON files under
``skills/makeflow/data/scars_upstream/<lang>/<SCAR-ID>.json`` into
``skills/makeflow/data/scars_registry.db`` completely and deterministically.
"""

import argparse
from dataclasses import dataclass
import json
import os
import re
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from lib.base_script import BaseScript, ScriptArgumentParser
from lib.config.defaults import PLUGIN_ROOT
from lib.reference_manuals import FRAMEWORK_PARENT_LANGUAGES
from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.indexing import upsert_scar
from lib.scars.metadata import extract_scar_metadata
from lib.scars.ontology import (
    DOMAIN_CATEGORY_ONTOLOGY,
    TARGET_INT_TO_PHASE_LABEL,
    compute_makeflow_targets,
    extract_id_namespace_prefix,
    is_framework_scar_id,
    parse_canonical_framework_namespace,
    parse_canonical_scar_namespace,
    select_primary_language,
)
from lib.scars.paths import resolve_scars_db_path
from lib.scars.schema import (
    LIFECYCLE_ACTIVE,
    RAW_HASH_VERSION,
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
from lib.scars.upstream_json import (
    DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    atomic_write_json,
    compile_upstream_scar_record,
    has_control_chars,
    load_sync_meta,
    load_upstream_scar_json_files,
    merge_ordered_unique,
    normalize_scar_keywords,
    readonly_sqlite_uri,
    validate_scar_binary_int,
    validate_scar_languages,
    validate_scar_string_list,
)

DEFAULT_SCARS_JSON_DIR = os.path.join(
    PLUGIN_ROOT, "skills", "makeflow", "data", "scars"
)

CANONICAL_SCAR_JSON_FIELDS: Tuple[str, ...] = (
    "id",
    "original_id",
    "title",
    "category",
    "languages",
    "frameworks",
    "diagnostic_codes",
    "mf_targets",
    "workflow_phases",
    "ss_targets",
    "applies_when",
    "wound",
    "trap",
    "circuit_breaker",
    "reflex",
    "socratic_probe",
    "keywords",
    "license",
    "reference_source",
    "reference_url",
    "lifecycle",
    "enforced_by",
    "active",
    "vetted",
)

OPTIONAL_SCAR_JSON_FIELDS: Tuple[str, ...] = (
    "applies_versions",
    "superseded_in",
    "applications",
)

_ALLOWED_SCAR_JSON_KEYS = frozenset(CANONICAL_SCAR_JSON_FIELDS) | frozenset(
    OPTIONAL_SCAR_JSON_FIELDS
)
_CANONICAL_SCAR_ID_RE = re.compile(
    r"\ASCAR-(?:(?:LANG|FW)-[A-Z0-9]+-)?[A-Z0-9]+-\d{4}\Z"
)
_PACK_SCAR_ID_RE = re.compile(
    r"\ASCAR-(?:[A-Z0-9]+-)+\d{4}\Z"
)
_SQLITE_IN_CHUNK_SIZE = 500


def _validate_targets_and_phases(
    record: Dict[str, Any],
    domain: Optional[str],
    scar_id: str,
) -> List[str]:
  """Validate mf_targets and workflow_phases types and canonical alignment."""
  errors: List[str] = []
  raw_targets = record.get("mf_targets")
  raw_phases = record.get("workflow_phases")

  valid_targets: Optional[List[int]] = None
  if raw_targets is not None:
    if not isinstance(raw_targets, list) or not raw_targets:
      errors.append(
          f"Scar '{scar_id}' field 'mf_targets' must be a non-empty list of Makeflow target integers."
      )
    else:
      parsed_targets: List[int] = []
      for idx, item in enumerate(raw_targets):
        if isinstance(item, bool) or not isinstance(item, int):
          errors.append(
              f"Scar '{scar_id}' field 'mf_targets[{idx}]' must be an integer, got {item!r}."
          )
        elif item not in TARGET_INT_TO_PHASE_LABEL:
          errors.append(
              f"Scar '{scar_id}' field 'mf_targets[{idx}]' has unknown target {item}."
          )
        else:
          parsed_targets.append(item)
      if not errors:
        if parsed_targets != sorted(set(parsed_targets)):
          errors.append(
              f"Scar '{scar_id}' field 'mf_targets' must be sorted and deduplicated."
          )
        else:
          valid_targets = parsed_targets

  valid_phases: Optional[List[str]] = None
  if raw_phases is not None:
    phases_list, phase_errs = validate_scar_string_list(
        raw_phases, "workflow_phases", scar_id
    )
    if phase_errs:
      errors.extend(phase_errs)
    elif not phases_list:
      errors.append(
          f"Scar '{scar_id}' field 'workflow_phases' must be a non-empty list of phase strings."
      )
    else:
      valid_phases = phases_list

  valid_ss_targets: Optional[List[str]] = None
  raw_ss_targets = record.get("ss_targets")
  if raw_ss_targets is not None:
    ss_list, ss_errs = validate_scar_string_list(
        raw_ss_targets, "ss_targets", scar_id
    )
    if ss_errs:
      errors.extend(ss_errs)
    elif not ss_list:
      errors.append(
          f"Scar '{scar_id}' field 'ss_targets' must be a non-empty list of phase strings."
      )
    else:
      valid_ss_targets = ss_list

  if raw_targets is None and raw_phases is None:
    errors.append(
        f"Scar '{scar_id}' must provide 'mf_targets' or 'workflow_phases'."
    )
    return errors

  if errors or domain is None:
    return errors

  seed_phases: Any = (
      valid_ss_targets
      if valid_ss_targets is not None
      else (valid_phases if valid_phases is not None else valid_targets)
  )
  expected_ints, expected_labels = compute_makeflow_targets(
      seed_phases, domain=domain
  )
  if valid_targets is not None and valid_targets != expected_ints:
    errors.append(
        f"Scar '{scar_id}' field 'mf_targets' {valid_targets!r} does not match "
        f"canonical targets {expected_ints!r}."
    )
  if valid_phases is not None and valid_phases != expected_labels:
    errors.append(
        f"Scar '{scar_id}' field 'workflow_phases' {valid_phases!r} does not match "
        f"canonical phases {expected_labels!r}."
    )
  return errors


def validate_scar_json_record(
    record: Any,
    *,
    file_path: Optional[str] = None,
    scars_dir: Optional[str] = None,
    validator: Optional[ScarCandidateValidator] = None,
    pack_mode: bool = False,
) -> List[str]:
  """Validate one Makeflow or Scar Pack JSON scar object against schema, ontology, and prose rules.

  Args:
    record: Decoded JSON object representing one synthetic scar.
    file_path: Optional path to the JSON source file for filename-to-ID parity.
    scars_dir: Optional root scars directory for primary-language subdirectory
      parity when ``pack_mode`` is False.
    validator: Optional shared ``ScarCandidateValidator`` instance.
    pack_mode: When True, validates external/custom Scar Pack records (allowing
      flat ``scars/<SCAR-ID>.json`` or nested layouts, pack-scoped
      ``SCAR-<PREFIX>-<NNNN>`` IDs, and non-permissive pack licenses).

  Returns:
    List of actionable validation error strings (empty when valid).
  """
  if not isinstance(record, dict):
    loc = f" in '{file_path}'" if file_path else ""
    return [f"Scar JSON record{loc} must be a JSON object."]

  errors: List[str] = []
  raw_id = record.get("id")
  if not isinstance(raw_id, str) or not raw_id.strip():
    errors.append("Scar JSON record missing non-empty string 'id'.")
    scar_id = "<unknown>"
  else:
    if has_control_chars(raw_id):
      errors.append(
          f"Scar '{raw_id.strip()}' field 'id' must not contain control characters."
      )
    elif raw_id != raw_id.strip():
      errors.append(
          f"Scar '{raw_id.strip()}' field 'id' must not have leading or trailing whitespace."
      )
    scar_id = raw_id.strip()

  unknown_keys = sorted(
      key for key in record.keys() if key not in _ALLOWED_SCAR_JSON_KEYS
  )
  for bad_key in unknown_keys:
    errors.append(f"Scar '{scar_id}' contains unknown key '{bad_key}'.")

  ns_lang: Optional[str] = None
  ns_framework: Optional[str] = None
  ns_domain: Optional[str] = None
  if scar_id != "<unknown>":
    if pack_mode:
      if not _PACK_SCAR_ID_RE.fullmatch(scar_id):
        errors.append(
            f"Scar '{scar_id}' has invalid pack scar ID format. Expected "
            "'SCAR-<NAMESPACE>-<NNNN>'."
        )
    elif not _CANONICAL_SCAR_ID_RE.fullmatch(scar_id):
      errors.append(
          f"Scar '{scar_id}' has invalid canonical ID format. Expected "
          "'SCAR-{DOMAIN}-{NNNN}', 'SCAR-LANG-{LANG}-{DOMAIN}-{NNNN}', or "
          "'SCAR-FW-{FRAMEWORK}-{DOMAIN}-{NNNN}'."
      )
    else:
      try:
        ns_lang, ns_framework, ns_domain = parse_canonical_scar_namespace(
            extract_id_namespace_prefix(scar_id)
        )
      except ValueError as exc:
        errors.append(f"Scar '{scar_id}' ID namespace error: {exc}")

  raw_orig = record.get("original_id")
  if raw_orig is not None:
    if (
        not isinstance(raw_orig, str)
        or not raw_orig.strip()
        or has_control_chars(raw_orig)
    ):
      errors.append(
          f"Scar '{scar_id}' field 'original_id' must be null or a single-line non-empty string."
      )

  raw_title = record.get("title")
  if (
      not isinstance(raw_title, str)
      or not raw_title.strip()
      or has_control_chars(raw_title)
  ):
    errors.append(
        f"Scar '{scar_id}' field 'title' must be a single-line non-empty string."
    )

  raw_cat = record.get("category")
  norm_category: Optional[str] = None
  if not isinstance(raw_cat, str) or not raw_cat.strip():
    errors.append(
        f"Scar '{scar_id}' field 'category' must be a non-empty canonical domain code."
    )
  else:
    cand_cat = raw_cat.strip().upper()
    if cand_cat not in DOMAIN_CATEGORY_ONTOLOGY:
      errors.append(
          f"Scar '{scar_id}' field 'category' contains unknown domain '{raw_cat}'."
      )
    else:
      norm_category = cand_cat
      if ns_domain is not None and norm_category != ns_domain:
        errors.append(
            f"Scar '{scar_id}' field 'category' ('{norm_category}') conflicts "
            f"with ID namespace domain '{ns_domain}'."
        )

  norm_langs, lang_errs = validate_scar_languages(
      record.get("languages"), scar_id
  )
  errors.extend(lang_errs)
  primary_lang: Optional[str] = None
  if norm_langs is not None and norm_category is not None:
    if ns_framework is not None:
      allowed_parents = FRAMEWORK_PARENT_LANGUAGES.get(ns_framework)
      if not allowed_parents:
        errors.append(
            f"Scar '{scar_id}' framework '{ns_framework}' has no declared "
            "parent languages in FRAMEWORK_PARENT_LANGUAGES."
        )
      else:
        invalid_parents = [
            lang for lang in norm_langs if lang not in allowed_parents
        ]
        if invalid_parents:
          errors.append(
              f"Scar '{scar_id}' field 'languages' contains non-parent "
              f"language(s) {invalid_parents!r} for framework '{ns_framework}' "
              f"(allowed parent languages: {list(allowed_parents)!r})."
          )
    else:
      primary_lang = select_primary_language(norm_langs, domain=norm_category)
      if ns_domain is not None and primary_lang != ns_lang:
        errors.append(
            f"Scar '{scar_id}' ID language namespace ({ns_lang!r}) conflicts "
            f"with primary language ({primary_lang!r}) for languages {norm_langs!r}."
        )

  if file_path is not None and scar_id != "<unknown>":
    actual_name = os.path.basename(file_path)
    expected_name = f"{scar_id}.json"
    if actual_name != expected_name:
      errors.append(
          f"Scar '{scar_id}' filename mismatch: expected '{expected_name}', "
          f"got '{actual_name}'."
      )
    if (
        not pack_mode
        and scars_dir is not None
        and norm_langs is not None
        and norm_category is not None
    ):
      if ns_framework is not None:
        expected_rel = f"frameworks/{ns_framework}/{expected_name}"
      else:
        expected_dir = primary_lang or "universal"
        expected_rel = f"{expected_dir}/{expected_name}"
      rel_path = os.path.relpath(
          os.path.abspath(file_path), os.path.abspath(scars_dir)
      ).replace(os.sep, "/")
      if rel_path != expected_rel:
        errors.append(
            f"Scar '{scar_id}' directory mismatch: expected '{expected_rel}', "
            f"got '{rel_path}'."
        )

  fw_list, fw_errs = validate_scar_string_list(
      record.get("frameworks"), "frameworks", scar_id
  )
  errors.extend(fw_errs)
  if ns_framework is not None and not fw_errs:
    norm_fws = [fw.strip().lower() for fw in (fw_list or []) if fw.strip()]
    if norm_fws != [ns_framework]:
      errors.append(
          f"Scar '{scar_id}' field 'frameworks' must equal {[ns_framework]!r} "
          f"for framework scar IDs, got {norm_fws!r}."
      )
  _, diag_errs = validate_scar_string_list(
      record.get("diagnostic_codes"), "diagnostic_codes", scar_id
  )
  errors.extend(diag_errs)
  errors.extend(
      validate_applications_field(record.get("applications"), scar_id=scar_id)
  )

  raw_applies = record.get("applies_when")
  if raw_applies is not None and not isinstance(raw_applies, str):
    errors.append(
        f"Scar '{scar_id}' field 'applies_when' must be a string."
    )

  errors.extend(_validate_targets_and_phases(record, norm_category, scar_id))

  cb_raw = record.get("circuit_breaker")
  if cb_raw is None:
    cb_val: Any = ""
  else:
    cb_val = cb_raw
  if not isinstance(cb_val, str):
    errors.append(
        f"Scar '{scar_id}' field 'circuit_breaker' must be a string."
    )
    cb_for_validator = ""
  else:
    cb_for_validator = cb_val.strip()

  wound_str = (
      record["wound"].strip() if isinstance(record.get("wound"), str) else ""
  )
  trap_str = (
      record["trap"].strip() if isinstance(record.get("trap"), str) else ""
  )
  reflex_str = (
      record["reflex"].strip() if isinstance(record.get("reflex"), str) else ""
  )

  active_validator = validator or ScarCandidateValidator()
  prose_candidate = {
      "id": scar_id,
      "wound": record.get("wound"),
      "trap": record.get("trap"),
      "circuit_breaker": cb_for_validator,
      "reflex": record.get("reflex"),
      "raw_wound": wound_str,
      "raw_trap": trap_str,
      "raw_circuit_breaker": cb_for_validator,
      "raw_reflex": reflex_str,
      "applies_versions": record.get("applies_versions"),
      "superseded_in": record.get("superseded_in"),
  }
  errors.extend(
      active_validator.validate(prose_candidate, enforce_raw_parity=True)
  )
  errors.extend(
      validate_socratic_probe(record.get("socratic_probe"), scar_id=scar_id)
  )
  errors.extend(validate_keywords(record.get("keywords"), scar_id=scar_id))
  errors.extend(
      validate_provenance_fields(
          record.get("license"),
          record.get("reference_source"),
          record.get("reference_url"),
          scar_id=scar_id,
          require_permissive_license=not pack_mode,
      )
  )
  errors.extend(
      validate_lifecycle_enforcement(
          record.get("lifecycle", LIFECYCLE_ACTIVE),
          record.get("enforced_by"),
          scar_id=scar_id,
      )
  )
  _, active_errs = validate_scar_binary_int(record, "active", scar_id, default=1)
  errors.extend(active_errs)
  _, vetted_errs = validate_scar_binary_int(record, "vetted", scar_id, default=1)
  errors.extend(vetted_errs)

  return errors


def load_scar_json_files(
    scars_dir: str,
    *,
    pack_mode: bool = False,
) -> Tuple[List[Tuple[str, Dict[str, Any]]], List[str]]:
  """Load and validate all per-scar JSON files under ``scars_dir`` deterministically.

  Walks ``scars_dir`` in sorted directory and filename order, validates every
  ``*.json`` file against schema, ontology, filename/ID parity, directory
  parity, and SPDX license provenance rules, and rejects duplicate IDs.

  Args:
    scars_dir: Directory containing scar JSON source files.
    pack_mode: When True, validates Scar Pack records without bundled directory
      or permissive-only license restrictions.

  Returns:
    Tuple of ``(loaded_entries, errors)`` where ``loaded_entries`` is a list of
    ``(relative_posix_path, scar_dict)`` tuples sorted by ``scar_id`` ascending.
  """
  if not os.path.isdir(scars_dir):
    return [], [f"Scars JSON directory not found: '{scars_dir}'."]

  json_files: List[Tuple[str, str]] = []
  for current_root, dirs, files in os.walk(scars_dir):
    dirs.sort()
    files.sort()
    for fname in files:
      if fname.endswith(".json"):
        abs_path = os.path.join(current_root, fname)
        rel_path = os.path.relpath(abs_path, scars_dir).replace(os.sep, "/")
        json_files.append((rel_path, abs_path))

  json_files.sort(key=lambda item: item[0])
  if not json_files:
    return [], [f"No *.json scar files found in '{scars_dir}'."]
  validator = ScarCandidateValidator()
  loaded: List[Tuple[str, Dict[str, Any]]] = []
  errors: List[str] = []
  seen_ids: Dict[str, str] = {}

  for rel_path, abs_path in json_files:
    try:
      with open(abs_path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    except (OSError, ValueError) as exc:
      errors.append(f"Failed to parse JSON '{rel_path}': {exc}")
      continue

    rec_errors = validate_scar_json_record(
        data,
        file_path=abs_path,
        scars_dir=scars_dir,
        validator=validator,
        pack_mode=pack_mode,
    )
    if rec_errors:
      errors.extend(rec_errors)

    if isinstance(data, dict) and isinstance(data.get("id"), str):
      scar_id = data["id"].strip()
      if scar_id:
        if scar_id in seen_ids:
          errors.append(
              f"Duplicate scar id '{scar_id}' in '{rel_path}' "
              f"(already defined in '{seen_ids[scar_id]}')."
          )
          continue
        seen_ids[scar_id] = rel_path
    if not rec_errors and isinstance(data, dict):
      loaded.append((rel_path, data))

  loaded.sort(key=lambda item: (str(item[1]["id"]).strip(), item[0]))
  return loaded, errors


def compile_scar_record(
    record: Dict[str, Any],
    *,
    source: str = "makeflow",
) -> Dict[str, Any]:
  """Compile a validated JSON scar record into canonical SQLite column values.

  Produces deterministic column values, ``4fields-v1`` ``raw_hash``, preserved
  curated ``languages`` and ``keywords``, optional version scope fields, and
  enriched metadata fields ready for ``upsert_scar`` and drift parity checks.

  Args:
    record: Validated Makeflow or Scar Pack JSON scar dictionary.
    source: Stored SQLite ``source`` label (defaults to ``"makeflow"``).

  Returns:
    Dictionary containing canonical SQLite column values for ``scars``.
  """
  scar_id = str(record["id"]).strip()
  raw_orig = record.get("original_id")
  original_id = (
      raw_orig.strip()
      if isinstance(raw_orig, str) and raw_orig.strip()
      else None
  )
  title = str(record["title"]).strip()
  category = str(record["category"]).strip().upper()
  category_slug = category.lower()
  applies_when = str(record.get("applies_when") or "").strip()

  wound = str(record["wound"]).strip()
  trap = str(record["trap"]).strip()
  circuit_breaker = str(record.get("circuit_breaker") or "").strip()
  reflex = str(record["reflex"]).strip()
  socratic_probe = str(record["socratic_probe"]).strip()
  raw_hash = compute_raw_fields_hash(wound, trap, circuit_breaker, reflex)

  keywords = normalize_scar_keywords(record["keywords"])
  languages = [
      str(lang).strip().lower()
      for lang in record["languages"]
      if str(lang).strip()
  ]
  explicit_frameworks = [
      str(fw).strip()
      for fw in (record.get("frameworks") or [])
      if str(fw).strip()
  ]
  explicit_diag = [
      str(dc).strip()
      for dc in (record.get("diagnostic_codes") or [])
      if str(dc).strip()
  ]

  explicit_ss_targets = [
      str(t).strip()
      for t in (record.get("ss_targets") or [])
      if str(t).strip()
  ]
  seed_phases: Any = (
      explicit_ss_targets
      if explicit_ss_targets
      else (
          record.get("workflow_phases")
          if record.get("workflow_phases") is not None
          else record.get("mf_targets")
      )
  )
  mf_targets, workflow_phases = compute_makeflow_targets(
      seed_phases, domain=category
  )
  resolved_ss_targets = explicit_ss_targets if explicit_ss_targets else workflow_phases

  meta = extract_scar_metadata({
      "id": scar_id,
      "original_id": original_id,
      "title": title,
      "category": category,
      "category_slug": category_slug,
      "workflow_phases": workflow_phases,
      "ss_targets": resolved_ss_targets,
      "applies_when": applies_when,
      "raw_wound": wound,
      "raw_trap": trap,
      "raw_circuit_breaker": circuit_breaker,
      "raw_reflex": reflex,
      "wound": wound,
      "trap": trap,
      "circuit_breaker": circuit_breaker,
      "reflex": reflex,
      "socratic_probe": socratic_probe,
      "keywords": keywords,
      "languages": languages,
  })

  if is_framework_scar_id(scar_id):
    frameworks = [
        fw.lower() for fw in merge_ordered_unique([], explicit_frameworks)
    ]
  else:
    frameworks = merge_ordered_unique(meta["frameworks"], explicit_frameworks)
  diagnostic_codes = merge_ordered_unique(
      meta["diagnostic_codes"], explicit_diag
  )
  lifecycle = normalize_lifecycle(record.get("lifecycle", LIFECYCLE_ACTIVE))
  enforced_by = normalize_enforced_by(record.get("enforced_by"))
  license_val = normalize_provenance_field(record.get("license"), "license")
  reference_source = normalize_provenance_field(
      record.get("reference_source"), "reference_source"
  )
  reference_url = normalize_provenance_field(
      record.get("reference_url"), "reference_url"
  )
  applies_versions = normalize_version_scope_field(
      record.get("applies_versions"), "applies_versions"
  )
  superseded_in = normalize_version_scope_field(
      record.get("superseded_in"), "superseded_in"
  )
  applications = normalize_applications_list(record.get("applications"))
  active = 1 if record.get("active") is None else int(record["active"])
  vetted = 1 if record.get("vetted") is None else int(record["vetted"])
  norm_source = str(source or "makeflow").strip().lower() or "makeflow"

  return {
      "id": scar_id,
      "ss_id": None,
      "original_id": original_id,
      "title": title,
      "category": category,
      "category_slug": category_slug,
      "visibility": "public",
      "workflow_phases": meta["workflow_phases"],
      "ss_targets": resolved_ss_targets,
      "mf_targets": meta["mf_targets"],
      "applies_when": applies_when,
      "graduation_status": "graduated",
      "raw_wound": wound,
      "raw_trap": trap,
      "raw_circuit_breaker": circuit_breaker,
      "raw_reflex": reflex,
      "raw_hash": raw_hash,
      "wound": wound,
      "trap": trap,
      "circuit_breaker": circuit_breaker,
      "reflex": reflex,
      "socratic_probe": socratic_probe,
      "source": norm_source,
      "keywords": meta["keywords"],
      "languages": meta["languages"],
      "frameworks": frameworks,
      "diagnostic_codes": diagnostic_codes,
      "active": active,
      "vetted": vetted,
      "override": 0,
      "override_notes": None,
      "lifecycle": lifecycle,
      "enforced_by": enforced_by,
      "license": license_val,
      "reference_source": reference_source,
      "reference_url": reference_url,
      "applies_versions": applies_versions,
      "superseded_in": superseded_in,
      "applications": applications,
  }


@dataclass(frozen=True)
class ScarBuildResult:
  """Immutable summary returned by ``build_scars_db``.

  Attributes:
    db_path: Absolute path to the compiled SQLite scars database.
    scars_dir: Absolute path to the Makeflow JSON scars source directory.
    upserted_count: Number of ``source = 'makeflow'`` scars compiled from JSON.
    pruned_ids: Sorted tuple of stale ``source = 'makeflow'`` IDs deleted.
    total_scars: Total row count in ``scars`` after compilation.
    db_size_bytes: Final SQLite file size recorded in ``meta.db_size_bytes``.
    upstream_dir: Optional absolute path to the upstream JSON scars directory.
    upstream_upserted_count: Number of ``source = 'upstream'`` scars compiled.
    upstream_pruned_ids: Sorted tuple of stale ``source = 'upstream'`` IDs deleted.
  """

  db_path: str
  scars_dir: str
  upserted_count: int
  pruned_ids: Tuple[str, ...]
  total_scars: int
  db_size_bytes: int
  upstream_dir: Optional[str] = None
  upstream_upserted_count: int = 0
  upstream_pruned_ids: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this build summary to a JSON-ready dictionary.

    Returns:
      Dictionary with ``db_path``, ``scars_dir``, ``upserted``, ``pruned``,
      ``total_scars``, ``db_size_bytes``, and optional upstream build stats.
    """
    payload: Dict[str, Any] = {
        "db_path": self.db_path,
        "scars_dir": self.scars_dir,
        "upserted": self.upserted_count,
        "pruned": list(self.pruned_ids),
        "total_scars": self.total_scars,
        "db_size_bytes": self.db_size_bytes,
    }
    if self.upstream_dir is not None:
      payload["upstream_dir"] = self.upstream_dir
      payload["upstream_upserted"] = self.upstream_upserted_count
      payload["upstream_pruned"] = list(self.upstream_pruned_ids)
    return payload


@dataclass(frozen=True)
class ScarParityReport:
  """Immutable result returned by read-only ``check_scars_db_parity``.

  Attributes:
    db_path: Absolute path to the inspected SQLite scars database.
    scars_dir: Absolute path to the Makeflow JSON scars source directory.
    in_sync: True strictly when JSON and SQLite rows and FTS5 match 1-to-1.
    json_count: Number of valid Makeflow JSON scar files loaded.
    db_makeflow_count: Number of ``source = 'makeflow'`` rows stored in SQLite.
    validation_errors: Tuple of JSON schema or missing-DB error diagnostics.
    collisions: Tuple of IDs colliding across scar trees or sources.
    missing_in_db: Sorted tuple of Makeflow JSON scar IDs missing from SQLite.
    stale_in_db: Sorted tuple of ``source = 'makeflow'`` DB IDs lacking JSON.
    mismatched: Sorted tuple of Makeflow ``(scar_id, drifted_column_names)`` pairs.
    fts_drift: Sorted tuple of scar IDs drifted in ``scars_fts``.
    upstream_dir: Optional absolute path to the upstream JSON scars directory.
    upstream_json_count: Number of valid upstream JSON scar files loaded.
    db_upstream_count: Number of ``source = 'upstream'`` rows stored in SQLite.
    upstream_missing_in_db: Sorted tuple of upstream JSON IDs missing from SQLite.
    upstream_stale_in_db: Sorted tuple of ``source = 'upstream'`` DB IDs lacking JSON.
    upstream_mismatched: Sorted tuple of upstream ``(scar_id, drifted_column_names)`` pairs.
    unexpected_in_db: Sorted tuple of unexpected non-makeflow/non-upstream IDs in DB.
    meta_drift: Sorted tuple of drifted ``_sync_meta.json`` keys (``etag``, ``last_synced_at``).
  """

  db_path: str
  scars_dir: str
  in_sync: bool
  json_count: int
  db_makeflow_count: int
  validation_errors: Tuple[str, ...] = ()
  collisions: Tuple[str, ...] = ()
  missing_in_db: Tuple[str, ...] = ()
  stale_in_db: Tuple[str, ...] = ()
  mismatched: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()
  fts_drift: Tuple[str, ...] = ()
  upstream_dir: Optional[str] = None
  upstream_json_count: int = 0
  db_upstream_count: int = 0
  upstream_missing_in_db: Tuple[str, ...] = ()
  upstream_stale_in_db: Tuple[str, ...] = ()
  upstream_mismatched: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()
  unexpected_in_db: Tuple[str, ...] = ()
  meta_drift: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this parity report into a JSON-ready dictionary.

    Returns:
      Dictionary reporting sync status, counts, and structured drift details.
    """
    payload: Dict[str, Any] = {
        "db_path": self.db_path,
        "scars_dir": self.scars_dir,
        "in_sync": self.in_sync,
        "json_count": self.json_count,
        "db_makeflow_count": self.db_makeflow_count,
        "validation_errors": list(self.validation_errors),
        "collisions": list(self.collisions),
        "missing_in_db": list(self.missing_in_db),
        "stale_in_db": list(self.stale_in_db),
        "mismatched": {sid: list(cols) for sid, cols in self.mismatched},
        "fts_drift": list(self.fts_drift),
    }
    if self.upstream_dir is not None:
      payload["upstream_dir"] = self.upstream_dir
      payload["upstream_json_count"] = self.upstream_json_count
      payload["db_upstream_count"] = self.db_upstream_count
      payload["upstream_missing_in_db"] = list(self.upstream_missing_in_db)
      payload["upstream_stale_in_db"] = list(self.upstream_stale_in_db)
      payload["upstream_mismatched"] = {
          sid: list(cols) for sid, cols in self.upstream_mismatched
      }
      payload["unexpected_in_db"] = list(self.unexpected_in_db)
      payload["meta_drift"] = list(self.meta_drift)
    return payload


_PARITY_JSON_LIST_COLS = frozenset({
    "workflow_phases",
    "ss_targets",
    "mf_targets",
    "keywords",
    "languages",
    "frameworks",
    "applications",
    "diagnostic_codes",
})

_PARITY_COMPARE_COLS: Tuple[str, ...] = (
    "ss_id",
    "original_id",
    "title",
    "category",
    "category_slug",
    "visibility",
    "workflow_phases",
    "ss_targets",
    "mf_targets",
    "applies_when",
    "graduation_status",
    "raw_wound",
    "raw_trap",
    "raw_circuit_breaker",
    "raw_reflex",
    "raw_hash",
    "wound",
    "trap",
    "circuit_breaker",
    "reflex",
    "socratic_probe",
    "source",
    "keywords",
    "languages",
    "frameworks",
    "diagnostic_codes",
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
    "applications",
)


def _decode_parity_column(col_name: str, raw_val: Any) -> Any:
  """Normalize a stored SQLite column value for deterministic parity comparison."""
  if col_name in _PARITY_JSON_LIST_COLS:
    if isinstance(raw_val, list):
      return raw_val
    if isinstance(raw_val, str) and raw_val.strip():
      try:
        parsed = json.loads(raw_val)
        if isinstance(parsed, list):
          return parsed
      except ValueError:
        return raw_val
    return []
  return raw_val


def _diff_compiled_row(
    expected: Dict[str, Any],
    actual: Dict[str, Any],
) -> Tuple[str, ...]:
  """Return sorted column names where a stored DB row diverges from compiled JSON."""
  drifted: List[str] = []
  for col in _PARITY_COMPARE_COLS:
    exp_val = expected.get(col)
    act_val = _decode_parity_column(col, actual.get(col))
    if act_val != exp_val:
      drifted.append(col)
  return tuple(drifted)


def _check_fts_parity(
    cur: sqlite3.Cursor,
    compiled_by_id: Dict[str, Dict[str, Any]],
    *,
    include_upstream: bool = False,
    expected_source: str = "makeflow",
) -> Tuple[str, ...]:
  """Compare ``scars_fts`` entries read-only against compiled records."""
  cur.execute(
      "SELECT name FROM sqlite_master WHERE type='table' AND name='scars_fts'"
  )
  if cur.fetchone() is None:
    return tuple(sorted(compiled_by_id.keys()))

  cur.execute("PRAGMA table_info(scars_fts)")
  fts_cols = {str(r[1]).strip().lower() for r in cur.fetchall() if len(r) > 1}
  has_fts_apps = "applications" in fts_cols
  apps_select = "applications, " if has_fts_apps else ""

  if include_upstream:
    cur.execute(
        f"""
        SELECT id, title, category, applies_when,
               wound, trap, reflex, socratic_probe,
               keywords, languages, frameworks, {apps_select}diagnostic_codes,
               workflow_phases, original_id
        FROM scars_fts
        WHERE LOWER(COALESCE(source, 'upstream')) IN ('makeflow', 'upstream')
        """
    )
  else:
    cur.execute(
        f"""
        SELECT id, title, category, applies_when,
               wound, trap, reflex, socratic_probe,
               keywords, languages, frameworks, {apps_select}diagnostic_codes,
               workflow_phases, original_id
        FROM scars_fts
        WHERE LOWER(COALESCE(source, '')) = ?
        """,
        (expected_source.strip().lower(),),
    )
  fts_rows: Dict[str, Dict[str, Any]] = {}
  drifted: Set[str] = set()
  for row in cur.fetchall():
    row_dict = dict(row)
    sid = str(row_dict.get("id") or "")
    if sid in fts_rows:
      drifted.add(sid)
    fts_rows[sid] = row_dict

  for sid in fts_rows:
    if sid not in compiled_by_id:
      drifted.add(sid)

  for sid, expected in compiled_by_id.items():
    actual_fts = fts_rows.get(sid)
    if actual_fts is None:
      drifted.add(sid)
      continue
    expected_wound = (
        expected["wound"]
        if expected["wound"] is not None
        else (expected.get("raw_wound") or "")
    )
    expected_trap = (
        expected["trap"]
        if expected["trap"] is not None
        else (expected.get("raw_trap") or "")
    )
    expected_reflex = (
        expected["reflex"]
        if expected["reflex"] is not None
        else (expected.get("raw_reflex") or "")
    )
    expected_fts = {
        "title": expected["title"],
        "category": expected["category"],
        "applies_when": expected["applies_when"],
        "wound": expected_wound,
        "trap": expected_trap,
        "reflex": expected_reflex,
        "socratic_probe": expected["socratic_probe"] or "",
        "keywords": json.dumps(expected["keywords"]),
        "languages": json.dumps(expected["languages"]),
        "frameworks": json.dumps(expected["frameworks"]),
        "diagnostic_codes": json.dumps(expected["diagnostic_codes"]),
        "workflow_phases": json.dumps(expected["workflow_phases"]),
        "original_id": expected["original_id"] or "",
    }
    expected_apps = expected.get("applications") or []
    if has_fts_apps:
      expected_fts["applications"] = json.dumps(expected_apps)
    elif expected_apps:
      drifted.add(sid)
      continue
    for key, exp_val in expected_fts.items():
      if actual_fts.get(key) != exp_val:
        drifted.add(sid)
        break

  return tuple(sorted(drifted))


def _diff_row_sets(
    compiled_by_id: Dict[str, Dict[str, Any]],
    db_rows: Dict[str, Dict[str, Any]],
) -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[Tuple[str, Tuple[str, ...]], ...]]:
  """Compute missing, stale, and mismatched column diffs between compiled and DB rows."""
  missing = tuple(sorted(sid for sid in compiled_by_id if sid not in db_rows))
  stale = tuple(sorted(sid for sid in db_rows if sid not in compiled_by_id))
  mismatched_pairs: List[Tuple[str, Tuple[str, ...]]] = []
  for sid in sorted(compiled_by_id.keys()):
    if sid not in db_rows:
      continue
    drifted_cols = _diff_compiled_row(compiled_by_id[sid], db_rows[sid])
    if drifted_cols:
      mismatched_pairs.append((sid, drifted_cols))
  return missing, stale, tuple(mismatched_pairs)


def check_scars_db_parity(
    db_path: str,
    scars_dir: str,
    *,
    upstream_dir: Optional[str] = None,
    pack_mode: bool = False,
) -> ScarParityReport:
  """Verify 1-to-1 parity between JSON source files and SQLite read-only.

  Opens ``db_path`` strictly with SQLite ``?mode=ro`` URI semantics so checking
  drift never creates or mutates the database file. When ``upstream_dir`` is
  provided, verifies 1-to-1 parity across both Makeflow and upstream scar trees
  and all corresponding ``scars_fts`` entries. When ``pack_mode`` is True,
  validates and compares Scar Pack JSON sources against ``source = 'pack'``
  SQLite rows.

  Args:
    db_path: Filesystem path to the SQLite scars registry database.
    scars_dir: Directory containing Makeflow or Scar Pack JSON scar files.
    upstream_dir: Optional directory containing ``<lang>/<SCAR-ID>.json``
      upstream scars.
    pack_mode: When True, checks Scar Pack JSON files against pack DB rows.

  Returns:
    Frozen ``ScarParityReport`` detailing validation, row, and FTS5 parity.
  """
  abs_db_path = os.path.abspath(os.path.expanduser(db_path))
  abs_scars_dir = os.path.abspath(os.path.expanduser(scars_dir))
  abs_upstream_dir = (
      os.path.abspath(os.path.expanduser(upstream_dir))
      if upstream_dir is not None
      else None
  )

  loaded, errors = load_scar_json_files(abs_scars_dir, pack_mode=pack_mode)
  up_loaded: List[Tuple[str, Dict[str, Any]]] = []
  if abs_upstream_dir is not None:
    up_loaded, up_errors = load_upstream_scar_json_files(abs_upstream_dir)
    errors.extend(up_errors)

  if errors:
    return ScarParityReport(
        db_path=abs_db_path,
        scars_dir=abs_scars_dir,
        in_sync=False,
        json_count=len(loaded),
        db_makeflow_count=0,
        validation_errors=tuple(errors),
        upstream_dir=abs_upstream_dir,
        upstream_json_count=len(up_loaded),
    )

  if not os.path.isfile(abs_db_path):
    return ScarParityReport(
        db_path=abs_db_path,
        scars_dir=abs_scars_dir,
        in_sync=False,
        json_count=len(loaded),
        db_makeflow_count=0,
        validation_errors=(f"Scars database not found at '{abs_db_path}'.",),
        upstream_dir=abs_upstream_dir,
        upstream_json_count=len(up_loaded),
    )

  expected_source = "pack" if pack_mode else "makeflow"
  compiled_records = [
      compile_scar_record(rec, source=expected_source) for _, rec in loaded
  ]
  compiled_by_id = {rec["id"]: rec for rec in compiled_records}
  up_compiled_by_id: Dict[str, Dict[str, Any]] = {}
  cross_collisions: List[str] = []

  if abs_upstream_dir is not None:
    up_compiled = [compile_upstream_scar_record(rec) for _, rec in up_loaded]
    up_compiled_by_id = {rec["id"]: rec for rec in up_compiled}
    for dup_id in sorted(set(compiled_by_id) & set(up_compiled_by_id)):
      cross_collisions.append(
          f"Cross-tree ID collision: scar '{dup_id}' exists in both Makeflow and upstream JSON directories."
      )
    collisions = tuple(cross_collisions)
  elif pack_mode:
    collisions = ()
  else:
    collisions = tuple(
        _find_non_makeflow_collisions(abs_db_path, sorted(compiled_by_id.keys()))
    )

  conn = sqlite3.connect(readonly_sqlite_uri(abs_db_path), uri=True)
  try:
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return ScarParityReport(
          db_path=abs_db_path,
          scars_dir=abs_scars_dir,
          in_sync=False,
          json_count=len(compiled_by_id),
          db_makeflow_count=0,
          validation_errors=("SQLite database is missing 'scars' table.",),
          upstream_dir=abs_upstream_dir,
          upstream_json_count=len(up_compiled_by_id),
      )

    if pack_mode:
      cur.execute("SELECT * FROM scars ORDER BY id ASC")
    else:
      cur.execute(
          "SELECT * FROM scars WHERE LOWER(COALESCE(source, '')) = 'makeflow' "
          "ORDER BY id ASC"
      )
    db_rows = {str(row["id"]): dict(row) for row in cur.fetchall()}
    missing_in_db, stale_in_db, mismatched = _diff_row_sets(
        compiled_by_id, db_rows
    )

    up_db_rows: Dict[str, Dict[str, Any]] = {}
    up_missing: Tuple[str, ...] = ()
    up_stale: Tuple[str, ...] = ()
    up_mismatched: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()
    unexpected_in_db: Tuple[str, ...] = ()
    meta_drift: Tuple[str, ...] = ()

    if abs_upstream_dir is not None:
      cur.execute(
          "SELECT * FROM scars WHERE LOWER(COALESCE(source, 'upstream')) = 'upstream' "
          "ORDER BY id ASC"
      )
      up_db_rows = {str(row["id"]): dict(row) for row in cur.fetchall()}
      up_missing, up_stale, up_mismatched = _diff_row_sets(
          up_compiled_by_id, up_db_rows
      )
      cur.execute(
          "SELECT id FROM scars "
          "WHERE LOWER(COALESCE(source, 'upstream')) NOT IN ('makeflow', 'upstream') "
          "ORDER BY id ASC"
      )
      unexpected_in_db = tuple(str(row["id"]) for row in cur.fetchall())

      expected_sync_meta = load_sync_meta(abs_upstream_dir)
      if expected_sync_meta:
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='meta'"
        )
        if cur.fetchone() is None:
          meta_drift = tuple(sorted(expected_sync_meta.keys()))
        else:
          cur.execute(
              "SELECT key, value FROM meta WHERE key IN ('etag', 'last_synced_at')"
          )
          actual_meta = {
              str(row["key"]): str(row["value"] or "")
              for row in cur.fetchall()
          }
          meta_drift = tuple(
              sorted(
                  k
                  for k, exp_v in expected_sync_meta.items()
                  if actual_meta.get(k) != exp_v
              )
          )

      combined_expected = {**compiled_by_id, **up_compiled_by_id}
      fts_drift = _check_fts_parity(cur, combined_expected, include_upstream=True)
    else:
      fts_drift = _check_fts_parity(
          cur,
          compiled_by_id,
          include_upstream=False,
          expected_source=expected_source,
      )
  finally:
    conn.close()

  in_sync = (
      not collisions
      and not missing_in_db
      and not stale_in_db
      and not mismatched
      and not up_missing
      and not up_stale
      and not up_mismatched
      and not unexpected_in_db
      and not meta_drift
      and not fts_drift
  )
  return ScarParityReport(
      db_path=abs_db_path,
      scars_dir=abs_scars_dir,
      in_sync=in_sync,
      json_count=len(compiled_by_id),
      db_makeflow_count=len(db_rows),
      collisions=collisions,
      missing_in_db=missing_in_db,
      stale_in_db=stale_in_db,
      mismatched=mismatched,
      fts_drift=fts_drift,
      upstream_dir=abs_upstream_dir,
      upstream_json_count=len(up_compiled_by_id),
      db_upstream_count=len(up_db_rows),
      upstream_missing_in_db=up_missing,
      upstream_stale_in_db=up_stale,
      upstream_mismatched=up_mismatched,
      unexpected_in_db=unexpected_in_db,
      meta_drift=meta_drift,
  )


def _find_non_makeflow_collisions(
    db_path: str,
    scar_ids: Sequence[str],
) -> List[str]:
  """Check read-only if any JSON scar ID collides with a non-makeflow DB row."""
  if not scar_ids or not os.path.isfile(db_path):
    return []
  conn = sqlite3.connect(readonly_sqlite_uri(db_path), uri=True)
  try:
    cur = conn.cursor()
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return []
    collisions: List[str] = []
    for start in range(0, len(scar_ids), _SQLITE_IN_CHUNK_SIZE):
      chunk = scar_ids[start : start + _SQLITE_IN_CHUNK_SIZE]
      placeholders = ", ".join(["?"] * len(chunk))
      cur.execute(
          f"SELECT id, COALESCE(source, 'upstream') FROM scars "
          f"WHERE id IN ({placeholders}) "
          f"AND LOWER(COALESCE(source, 'upstream')) != 'makeflow' "
          f"ORDER BY id ASC",
          tuple(chunk),
      )
      collisions.extend(
          f"Scar '{row[0]}' collides with existing source='{row[1]}' row in '{db_path}'."
          for row in cur.fetchall()
      )
    return sorted(set(collisions))
  finally:
    conn.close()


def _read_existing_ids_by_source(db_path: str) -> Tuple[List[str], List[str]]:
  """Inspect an existing DB read-only to report pruned makeflow and upstream IDs."""
  if not os.path.isfile(db_path):
    return [], []
  try:
    conn = sqlite3.connect(readonly_sqlite_uri(db_path), uri=True)
    try:
      cur = conn.cursor()
      cur.execute(
          "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
      )
      if cur.fetchone() is None:
        return [], []
      cur.execute(
          "SELECT id FROM scars WHERE LOWER(COALESCE(source, '')) = 'makeflow' ORDER BY id ASC"
      )
      mf_ids = [str(r[0]) for r in cur.fetchall()]
      cur.execute(
          "SELECT id FROM scars WHERE LOWER(COALESCE(source, 'upstream')) = 'upstream' ORDER BY id ASC"
      )
      up_ids = [str(r[0]) for r in cur.fetchall()]
      return mf_ids, up_ids
    finally:
      conn.close()
  except sqlite3.Error:
    return [], []


def build_scars_db(
    db_path: str,
    scars_dir: str,
    *,
    upstream_dir: Optional[str] = None,
    vacuum: bool = True,
    allow_empty_upstream: bool = False,
    pack_mode: bool = False,
) -> ScarBuildResult:
  """Validate JSON scars and deterministically compile them into SQLite.

  When ``upstream_dir`` is provided, compiles a complete database from scratch
  out of both Makeflow and upstream JSON trees into an atomic temporary SQLite
  file and promotes it via ``os.replace``, even if ``db_path`` does not exist
  yet. When ``upstream_dir`` is None, compiles Makeflow scars (or Scar Pack
  scars when ``pack_mode`` is True) while keeping rows and FTS5 synchronized.

  Args:
    db_path: Filesystem path to the target SQLite scars registry database.
    scars_dir: Directory containing Makeflow or Scar Pack JSON scar files.
    upstream_dir: Optional directory containing ``<lang>/<SCAR-ID>.json``
      upstream scars and optional ``_sync_meta.json``.
    vacuum: When True (default), executes SQLite ``VACUUM`` before updating
      ``meta.db_size_bytes``.
    allow_empty_upstream: When True, permits zero JSON files in ``upstream_dir``.
    pack_mode: When True, compiles Scar Pack JSON files with ``source='pack'``
      and relaxes bundled-only layout and permissive-license restrictions.

  Returns:
    Frozen ``ScarBuildResult`` summarizing upserted, pruned, and final DB stats.

  Raises:
    ValueError: If any JSON scar fails validation or IDs collide across trees.
  """
  abs_db_path = os.path.abspath(os.path.expanduser(db_path))
  abs_scars_dir = os.path.abspath(os.path.expanduser(scars_dir))
  abs_upstream_dir = (
      os.path.abspath(os.path.expanduser(upstream_dir))
      if upstream_dir is not None
      else None
  )

  loaded, errors = load_scar_json_files(abs_scars_dir, pack_mode=pack_mode)
  up_loaded: List[Tuple[str, Dict[str, Any]]] = []
  if abs_upstream_dir is not None:
    up_loaded, up_errors = load_upstream_scar_json_files(
        abs_upstream_dir, allow_empty=allow_empty_upstream
    )
    errors.extend(up_errors)
  if errors:
    raise ValueError("\n".join(errors))

  target_source = "pack" if pack_mode else "makeflow"
  compiled_records = [
      compile_scar_record(rec, source=target_source) for _, rec in loaded
  ]
  compiled_ids = [rec["id"] for rec in compiled_records]

  if abs_upstream_dir is not None:
    up_compiled_records = [
        compile_upstream_scar_record(rec) for _, rec in up_loaded
    ]
    up_compiled_ids = [rec["id"] for rec in up_compiled_records]
    cross_collisions = sorted(set(compiled_ids) & set(up_compiled_ids))
    if cross_collisions:
      details = "\n".join(
          f"Cross-tree ID collision: scar '{sid}' exists in both Makeflow and upstream JSON directories."
          for sid in cross_collisions
      )
      raise ValueError(details)

    prev_mf_ids, prev_up_ids = _read_existing_ids_by_source(abs_db_path)
    mf_id_set = set(compiled_ids)
    up_id_set = set(up_compiled_ids)
    pruned_ids = tuple(sid for sid in prev_mf_ids if sid not in mf_id_set)
    up_pruned_ids = tuple(sid for sid in prev_up_ids if sid not in up_id_set)

    parent_dir = os.path.dirname(abs_db_path)
    if parent_dir:
      os.makedirs(parent_dir, exist_ok=True)
    tmp_db_path = os.path.join(
        parent_dir, f".{os.path.basename(abs_db_path)}.{os.getpid()}.tmp"
    )
    if os.path.exists(tmp_db_path):
      os.unlink(tmp_db_path)

    all_records = sorted(
        [*compiled_records, *up_compiled_records],
        key=lambda rec: str(rec["id"]),
    )
    sync_meta = load_sync_meta(abs_upstream_dir)

    conn: Optional[sqlite3.Connection] = None
    try:
      conn = sqlite3.connect(tmp_db_path)
      has_fts5 = init_scars_db_schema(conn)
      cur = conn.cursor()
      cur.execute("BEGIN TRANSACTION")
      for rec in all_records:
        upsert_scar(
            tmp_db_path,
            rec,
            conn=conn,
            rebuild_fts=False,
            commit=False,
        )
      if has_fts5:
        populate_scars_fts(cur)

      cur.execute("SELECT COUNT(*) FROM scars")
      total_scars = int(cur.fetchone()[0])
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('raw_hash_version', ?)",
          (RAW_HASH_VERSION,),
      )
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('total_scars', ?)",
          (str(total_scars),),
      )
      if "etag" in sync_meta:
        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('etag', ?)",
            (sync_meta["etag"],),
        )
      if "last_synced_at" in sync_meta:
        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('last_synced_at', ?)",
            (sync_meta["last_synced_at"],),
        )
      conn.commit()
      if vacuum:
        conn.execute("VACUUM")
      db_size_bytes = update_db_size_meta(conn, tmp_db_path)
      conn.close()
      conn = None
      os.replace(tmp_db_path, abs_db_path)
      return ScarBuildResult(
          db_path=abs_db_path,
          scars_dir=abs_scars_dir,
          upserted_count=len(compiled_records),
          pruned_ids=pruned_ids,
          total_scars=total_scars,
          db_size_bytes=db_size_bytes,
          upstream_dir=abs_upstream_dir,
          upstream_upserted_count=len(up_compiled_records),
          upstream_pruned_ids=up_pruned_ids,
      )
    except Exception:
      if conn is not None:
        try:
          conn.rollback()
        except sqlite3.Error:
          pass
        try:
          conn.close()
        except sqlite3.Error:
          pass
      if os.path.exists(tmp_db_path):
        try:
          os.unlink(tmp_db_path)
        except OSError:
          pass
      raise

  if not pack_mode:
    collision_errors = _find_non_makeflow_collisions(abs_db_path, compiled_ids)
    if collision_errors:
      raise ValueError("\n".join(collision_errors))

  parent_dir = os.path.dirname(abs_db_path)
  if parent_dir:
    os.makedirs(parent_dir, exist_ok=True)

  conn = sqlite3.connect(abs_db_path)
  try:
    has_fts5 = init_scars_db_schema(conn)
    cur = conn.cursor()
    cur.execute("BEGIN TRANSACTION")
    try:
      for rec in compiled_records:
        upsert_scar(
            abs_db_path,
            rec,
            conn=conn,
            rebuild_fts=False,
            commit=False,
        )

      if pack_mode:
        cur.execute("SELECT id FROM scars ORDER BY id ASC")
      else:
        cur.execute(
            "SELECT id FROM scars "
            "WHERE LOWER(COALESCE(source, '')) = 'makeflow' ORDER BY id ASC"
        )
      existing_makeflow_ids = [str(row[0]) for row in cur.fetchall()]
      compiled_id_set = set(compiled_ids)
      pruned_ids = tuple(
          sid for sid in existing_makeflow_ids if sid not in compiled_id_set
      )
      if pruned_ids:
        for start in range(0, len(pruned_ids), _SQLITE_IN_CHUNK_SIZE):
          chunk = pruned_ids[start : start + _SQLITE_IN_CHUNK_SIZE]
          placeholders = ", ".join(["?"] * len(chunk))
          if pack_mode:
            cur.execute(
                f"DELETE FROM scars WHERE id IN ({placeholders})",
                chunk,
            )
          else:
            cur.execute(
                f"DELETE FROM scars WHERE LOWER(COALESCE(source, '')) = 'makeflow' "
                f"AND id IN ({placeholders})",
                chunk,
            )

      if has_fts5:
        populate_scars_fts(cur)

      cur.execute("SELECT COUNT(*) FROM scars")
      total_scars = int(cur.fetchone()[0])
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('raw_hash_version', ?)",
          (RAW_HASH_VERSION,),
      )
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('total_scars', ?)",
          (str(total_scars),),
      )
      conn.commit()
    except Exception:
      conn.rollback()
      raise

    if vacuum:
      conn.execute("VACUUM")
    db_size_bytes = update_db_size_meta(conn, abs_db_path)
    return ScarBuildResult(
        db_path=abs_db_path,
        scars_dir=abs_scars_dir,
        upserted_count=len(compiled_records),
        pruned_ids=pruned_ids,
        total_scars=total_scars,
        db_size_bytes=db_size_bytes,
    )
  finally:
    conn.close()


def format_canonical_scar_json(row: Dict[str, Any]) -> Dict[str, Any]:
  """Convert one ``source = 'makeflow'`` scar row or dict into canonical JSON order.

  Args:
    row: Mapping representing a Makeflow-owned scar row or dictionary.

  Returns:
    Dictionary ordered strictly by ``CANONICAL_SCAR_JSON_FIELDS``.
  """
  languages = _decode_parity_column("languages", row.get("languages"))
  frameworks = _decode_parity_column("frameworks", row.get("frameworks"))
  diag_codes = _decode_parity_column(
      "diagnostic_codes", row.get("diagnostic_codes")
  )
  mf_targets = _decode_parity_column("mf_targets", row.get("mf_targets"))
  workflow_phases = _decode_parity_column(
      "workflow_phases", row.get("workflow_phases")
  )
  ss_targets = _decode_parity_column("ss_targets", row.get("ss_targets"))
  if not isinstance(ss_targets, list) or not ss_targets:
    ss_targets = list(workflow_phases) if isinstance(workflow_phases, list) else []
  keywords = _decode_parity_column("keywords", row.get("keywords"))
  raw_orig = row.get("original_id")
  original_id = (
      str(raw_orig).strip()
      if raw_orig is not None and str(raw_orig).strip()
      else None
  )
  payload = {
      "id": str(row["id"]).strip(),
      "original_id": original_id,
      "title": str(row.get("title") or "").strip(),
      "category": str(row.get("category") or "").strip().upper(),
      "languages": list(languages) if isinstance(languages, list) else [],
      "frameworks": list(frameworks) if isinstance(frameworks, list) else [],
      "diagnostic_codes": (
          list(diag_codes) if isinstance(diag_codes, list) else []
      ),
      "mf_targets": list(mf_targets) if isinstance(mf_targets, list) else [],
      "workflow_phases": (
          list(workflow_phases) if isinstance(workflow_phases, list) else []
      ),
      "ss_targets": list(ss_targets),
      "applies_when": str(row.get("applies_when") or "").strip(),
      "wound": str(row.get("wound") or "").strip(),
      "trap": str(row.get("trap") or "").strip(),
      "circuit_breaker": str(row.get("circuit_breaker") or "").strip(),
      "reflex": str(row.get("reflex") or "").strip(),
      "socratic_probe": str(row.get("socratic_probe") or "").strip(),
      "keywords": list(keywords) if isinstance(keywords, list) else [],
      "license": normalize_provenance_field(row.get("license"), "license"),
      "reference_source": normalize_provenance_field(
          row.get("reference_source"), "reference_source"
      ),
      "reference_url": normalize_provenance_field(
          row.get("reference_url"), "reference_url"
      ),
      "lifecycle": normalize_lifecycle(row.get("lifecycle")),
      "enforced_by": normalize_enforced_by(row.get("enforced_by")),
      "active": int(1 if row.get("active") is None else row["active"]),
      "vetted": int(1 if row.get("vetted") is None else row["vetted"]),
  }
  applies_versions = normalize_version_scope_field(
      row.get("applies_versions"), "applies_versions"
  )
  superseded_in = normalize_version_scope_field(
      row.get("superseded_in"), "superseded_in"
  )
  if applies_versions is not None:
    payload["applies_versions"] = applies_versions
  if superseded_in is not None:
    payload["superseded_in"] = superseded_in
  raw_apps = _decode_parity_column("applications", row.get("applications"))
  applications = normalize_applications_list(raw_apps if isinstance(raw_apps, list) else None)
  if applications:
    payload["applications"] = applications
  return payload


def write_makeflow_scar_json(scars_dir: str, row: Dict[str, Any]) -> str:
  """Format and atomically write one Makeflow scar JSON file under ``scars_dir``.

  Args:
    scars_dir: Root directory for Makeflow per-scar JSON files.
    row: Makeflow scar dictionary or SQLite row mapping.

  Returns:
    Relative POSIX path written under ``scars_dir``.
  """
  payload = format_canonical_scar_json(row)
  if is_framework_scar_id(payload["id"]):
    fw_key, _ = parse_canonical_framework_namespace(
        extract_id_namespace_prefix(payload["id"])
    )
    rel_path = f"frameworks/{fw_key}/{payload['id']}.json"
    abs_target = os.path.join(
        os.path.abspath(os.path.expanduser(scars_dir)),
        "frameworks",
        fw_key,
        f"{payload['id']}.json",
    )
  else:
    primary_lang = (
        select_primary_language(payload["languages"], domain=payload["category"])
        or "universal"
    )
    rel_path = f"{primary_lang}/{payload['id']}.json"
    abs_target = os.path.join(
        os.path.abspath(os.path.expanduser(scars_dir)),
        primary_lang,
        f"{payload['id']}.json",
    )
  atomic_write_json(abs_target, payload)
  return rel_path


def export_makeflow_scars_to_json(db_path: str, scars_dir: str) -> List[str]:
  """Export all ``source = 'makeflow'`` SQLite rows into canonical per-scar JSON files.

  Opens ``db_path`` read-only and writes formatted JSON files to
  ``<scars_dir>/<lang>/<SCAR-ID>.json`` with deterministic key ordering.

  Args:
    db_path: Path to the SQLite scars registry database.
    scars_dir: Destination root directory for per-scar JSON source files.

  Returns:
    Sorted list of written relative POSIX file paths under ``scars_dir``.

  Raises:
    ValueError: If ``db_path`` does not exist on disk.
  """
  abs_db_path = os.path.abspath(os.path.expanduser(db_path))
  abs_scars_dir = os.path.abspath(os.path.expanduser(scars_dir))
  if not os.path.isfile(abs_db_path):
    raise ValueError(f"Scars database not found at '{abs_db_path}'.")

  conn = sqlite3.connect(readonly_sqlite_uri(abs_db_path), uri=True)
  try:
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM scars WHERE LOWER(COALESCE(source, '')) = 'makeflow' "
        "ORDER BY id ASC"
    )
    rows = [dict(row) for row in cur.fetchall()]
  finally:
    conn.close()

  written: List[str] = []
  for row in rows:
    written.append(write_makeflow_scar_json(abs_scars_dir, row))

  written.sort()
  return written


class BuildScarsDbScript(BaseScript):
  """Template Method CLI compiling Makeflow and upstream JSON scars into SQLite."""

  def __init__(self) -> None:
    """Initialize BuildScarsDbScript with default CLI state."""
    super().__init__()
    self.db_path: str = ""
    self.scars_dir: str = ""
    self.upstream_dir: Optional[str] = None
    self.check_only: bool = False

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parse CLI flags for ``build_scars_db.py``.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = ScriptArgumentParser(
        prog="build_scars_db.py",
        description=(
            "Validate and deterministically compile Makeflow and upstream "
            "per-scar JSON source files into skills/makeflow/data/scars_registry.db."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )
    parser.add_argument(
        "--scars-dir",
        default=DEFAULT_SCARS_JSON_DIR,
        help="Directory containing <lang>/<SCAR-ID>.json Makeflow source files.",
    )
    parser.add_argument(
        "--upstream-dir",
        default=None,
        help=(
            "Optional directory containing <lang>/<SCAR-ID>.json upstream source files "
            "(defaults to skills/makeflow/data/scars_upstream when using the default scars dir)."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Read-only drift check mode; exit non-zero if SQLite diverges from JSON.",
    )
    parsed = parser.parse_args(self.raw_args)
    self.db_path = resolve_scars_db_path(db_path=parsed.db_path)
    self.scars_dir = os.path.abspath(os.path.expanduser(parsed.scars_dir))
    if parsed.upstream_dir is not None:
      cleaned_up = str(parsed.upstream_dir).strip()
      self.upstream_dir = (
          os.path.abspath(os.path.expanduser(cleaned_up)) if cleaned_up else None
      )
    elif os.path.realpath(self.scars_dir) == os.path.realpath(
        DEFAULT_SCARS_JSON_DIR
    ):
      self.upstream_dir = os.path.abspath(DEFAULT_UPSTREAM_SCARS_JSON_DIR)
    else:
      self.upstream_dir = None
    self.check_only = bool(parsed.check)

  def run(self) -> int:
    """Execute scar compilation or read-only parity verification.

    Returns:
      Process exit code (0 on success, 1 on validation, drift, or DB error).
    """
    if self.check_only:
      report = check_scars_db_parity(
          self.db_path, self.scars_dir, upstream_dir=self.upstream_dir
      )
      self.stdout.write(
          json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n"
      )
      return 0 if report.in_sync else 1

    try:
      result = build_scars_db(
          self.db_path, self.scars_dir, upstream_dir=self.upstream_dir
      )
    except ValueError as exc:
      self.stderr.write(f"Error: {exc}\n")
      return 1
    self.stdout.write(
        json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n"
    )
    return 0

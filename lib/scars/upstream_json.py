"""Per-scar JSON schema, validator, compiler, atomic store, and exporter for upstream scars (GH-507).

Owns the canonical per-scar JSON source-of-truth contract for ``source = 'upstream'``
scars under ``skills/makeflow/data/scars_upstream/<lang>/<SCAR-ID>.json`` plus
sync metadata in ``skills/makeflow/data/scars_upstream/_sync_meta.json``.
Shared by ``lib/scars/builder.py``, ``lib/scars/sync.py``, and
``lib/scars/maintenance.py``.
"""

import json
import os
import re
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
import urllib.parse

from lib.config.defaults import PLUGIN_ROOT
from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.metadata import extract_scar_metadata
from lib.scars.ontology import (
    DOMAIN_CATEGORY_ONTOLOGY,
    TARGET_INT_TO_PHASE_LABEL,
    VALID_SCAR_LANGUAGES,
    extract_id_namespace_prefix,
    parse_canonical_namespace,
    select_primary_language,
)
from lib.scars.schema import (
    LIFECYCLE_ACTIVE,
    compute_raw_fields_hash,
    normalize_applications_list,
    normalize_enforced_by,
    normalize_lifecycle,
    normalize_provenance_field,
    normalize_version_scope_field,
    validate_applications_field,
    validate_lifecycle_enforcement,
    validate_provenance_fields,
    validate_version_scope_fields,
)

DEFAULT_UPSTREAM_SCARS_JSON_DIR = os.path.join(
    PLUGIN_ROOT, "skills", "makeflow", "data", "scars_upstream"
)

SYNC_META_FILENAME = "_sync_meta.json"

CANONICAL_UPSTREAM_SCAR_JSON_FIELDS: Tuple[str, ...] = (
    "id",
    "ss_id",
    "original_id",
    "title",
    "category",
    "visibility",
    "languages",
    "frameworks",
    "diagnostic_codes",
    "mf_targets",
    "workflow_phases",
    "ss_targets",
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
    "keywords",
    "active",
    "vetted",
    "override",
    "override_notes",
    "lifecycle",
    "enforced_by",
    "license",
    "reference_source",
    "reference_url",
)

OPTIONAL_UPSTREAM_SCAR_JSON_FIELDS: Tuple[str, ...] = (
    "applies_versions",
    "superseded_in",
    "applications",
)

_ALLOWED_UPSTREAM_SCAR_JSON_KEYS = frozenset(
    CANONICAL_UPSTREAM_SCAR_JSON_FIELDS
) | frozenset(OPTIONAL_UPSTREAM_SCAR_JSON_FIELDS)
_CANONICAL_SCAR_ID_RE = re.compile(
    r"^SCAR-(?:LANG-[A-Z0-9]+-)?[A-Z0-9]+-\d{4}$"
)


def has_control_chars(value: str) -> bool:
  """Return True when a string contains newline, carriage return, or NUL bytes.

  Args:
    value: String to inspect for control characters.

  Returns:
    True when ``\\n``, ``\\r``, or ``\\x00`` is present, False otherwise.
  """
  return "\n" in value or "\r" in value or "\x00" in value


def readonly_sqlite_uri(db_path: str) -> str:
  """Build a read-only SQLite URI for ``db_path``.

  Args:
    db_path: Filesystem path to an existing SQLite database.

  Returns:
    Percent-encoded ``file:<abs_path>?mode=ro`` URI string.
  """
  quoted = urllib.parse.quote(os.path.abspath(db_path), safe="/")
  return f"file:{quoted}?mode=ro"


def _decode_json_list(raw_val: Any) -> List[Any]:
  """Decode a SQLite JSON array column or Python list into a native list."""
  if isinstance(raw_val, list):
    return list(raw_val)
  if isinstance(raw_val, str) and raw_val.strip():
    try:
      parsed = json.loads(raw_val)
      if isinstance(parsed, list):
        return parsed
    except ValueError:
      return [raw_val]
  return []


def validate_scar_string_list(
    raw_value: Any,
    field_name: str,
    scar_id: str,
    *,
    allow_empty_items: bool = False,
) -> Tuple[List[str], List[str]]:
  """Validate a JSON list of single-line strings.

  Args:
    raw_value: Candidate JSON field value (list or None).
    field_name: Field name used in diagnostic messages.
    scar_id: Scar identifier used in diagnostic messages.
    allow_empty_items: When True, preserves empty string items (such as
      upstream ``ss_targets = [""]``).

  Returns:
    Tuple of ``(cleaned_list, errors)``.
  """
  if raw_value is None:
    return [], []
  if not isinstance(raw_value, list):
    return [], [
        f"Scar '{scar_id}' field '{field_name}' must be a list of strings."
    ]
  errors: List[str] = []
  cleaned: List[str] = []
  seen: Set[str] = set()
  for idx, item in enumerate(raw_value):
    if not isinstance(item, str):
      errors.append(
          f"Scar '{scar_id}' field '{field_name}[{idx}]' must be a string."
      )
      continue
    if has_control_chars(item):
      errors.append(
          f"Scar '{scar_id}' field '{field_name}[{idx}]' must be a single line without control characters."
      )
      continue
    stripped = item.strip()
    if not stripped and not allow_empty_items:
      errors.append(
          f"Scar '{scar_id}' field '{field_name}[{idx}]' must be a non-empty string."
      )
      continue
    if allow_empty_items:
      cleaned.append(item)
    elif stripped not in seen:
      seen.add(stripped)
      cleaned.append(stripped)
  return cleaned, errors


def validate_scar_languages(
    raw_languages: Any,
    scar_id: str,
) -> Tuple[Optional[List[str]], List[str]]:
  """Validate and normalize scar languages against ``VALID_SCAR_LANGUAGES``.

  Args:
    raw_languages: Candidate language list from a scar JSON record.
    scar_id: Scar identifier used in diagnostic messages.

  Returns:
    Tuple of ``(normalized_languages_or_none, errors)``.
  """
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


def validate_scar_binary_int(
    record: Dict[str, Any],
    field_name: str,
    scar_id: str,
    default: int,
) -> Tuple[int, List[str]]:
  """Validate an integer 0/1 flag while strictly rejecting booleans.

  Args:
    record: Scar JSON dictionary.
    field_name: Binary flag key name (for example ``active`` or ``vetted``).
    scar_id: Scar identifier used in diagnostic messages.
    default: Default integer value when field is omitted or None.

  Returns:
    Tuple of ``(validated_int, errors)``.
  """
  if field_name not in record or record[field_name] is None:
    return default, []
  val = record[field_name]
  if isinstance(val, bool) or not isinstance(val, int) or val not in (0, 1):
    return default, [
        f"Scar '{scar_id}' field '{field_name}' must be integer 0 or 1, got {val!r}."
    ]
  return val, []


def normalize_scar_keywords(keywords: Sequence[str]) -> List[str]:
  """Strip and case-insensitively deduplicate scar keywords.

  Args:
    keywords: Sequence of candidate keyword phrases.

  Returns:
    Deduplicated list preserving original casing and order.
  """
  seen: Set[str] = set()
  normalized: List[str] = []
  for raw_kw in keywords:
    cleaned = str(raw_kw).strip()
    low = cleaned.lower()
    if cleaned and low not in seen:
      seen.add(low)
      normalized.append(cleaned)
  return normalized


def merge_ordered_unique(
    primary: Sequence[str],
    extras: Sequence[str],
) -> List[str]:
  """Merge two string sequences preserving order and uniqueness.

  Args:
    primary: First sequence of string entries.
    extras: Additional entries appended when not already present.

  Returns:
    Ordered deduplicated list of non-empty stripped strings.
  """
  merged: List[str] = []
  seen: Set[str] = set()
  for val in (*primary, *extras):
    cleaned = str(val or "").strip()
    if cleaned and cleaned not in seen:
      seen.add(cleaned)
      merged.append(cleaned)
  return merged


def _optional_str_or_none(value: Any) -> Optional[str]:
  """Preserve None as None and return stripped string when non-None."""
  if value is None:
    return None
  return str(value).strip()


def atomic_write_json(abs_path: str, payload: Dict[str, Any]) -> None:
  """Write formatted JSON atomically using a sibling temp file and ``os.replace``.

  Args:
    abs_path: Target destination filesystem path.
    payload: JSON-serializable dictionary to write with 2-space indentation.
  """
  parent = os.path.dirname(os.path.abspath(abs_path))
  if parent:
    os.makedirs(parent, exist_ok=True)
  tmp_path = os.path.join(
      parent, f".{os.path.basename(abs_path)}.{os.getpid()}.tmp"
  )
  try:
    with open(tmp_path, "w", encoding="utf-8") as handle:
      json.dump(payload, handle, indent=2, ensure_ascii=False)
      handle.write("\n")
    os.replace(tmp_path, abs_path)
  except Exception:
    if os.path.exists(tmp_path):
      try:
        os.unlink(tmp_path)
      except OSError:
        pass
    raise


def upstream_scar_json_relpath(record: Dict[str, Any]) -> str:
  """Compute canonical ``<primary_lang>/<SCAR-ID>.json`` relative POSIX path.

  Args:
    record: Upstream scar dictionary containing ``id``, ``category``, and
      ``languages``.

  Returns:
    Relative POSIX path under ``skills/makeflow/data/scars_upstream/``.
  """
  scar_id = str(record["id"]).strip()
  category = str(record.get("category") or "").strip().upper()
  languages = _decode_json_list(record.get("languages"))
  norm_langs = [str(x).strip().lower() for x in languages if str(x).strip()]
  primary_lang = (
      select_primary_language(norm_langs, domain=category) or "universal"
  )
  return f"{primary_lang}/{scar_id}.json"


def format_canonical_upstream_scar_json(row: Dict[str, Any]) -> Dict[str, Any]:
  """Convert one upstream scar dict or SQLite row into canonical JSON field order.

  Args:
    row: Mapping representing a ``source = 'upstream'`` SQLite row or scar dict.

  Returns:
    Dictionary ordered strictly by ``CANONICAL_UPSTREAM_SCAR_JSON_FIELDS``.
  """
  languages = _decode_json_list(row.get("languages"))
  frameworks = _decode_json_list(row.get("frameworks"))
  diag_codes = _decode_json_list(row.get("diagnostic_codes"))
  mf_targets = _decode_json_list(row.get("mf_targets"))
  workflow_phases = _decode_json_list(row.get("workflow_phases"))
  ss_targets = _decode_json_list(row.get("ss_targets"))
  keywords = _decode_json_list(row.get("keywords"))

  raw_orig = row.get("original_id")
  original_id = (
      str(raw_orig).strip()
      if raw_orig is not None and str(raw_orig).strip()
      else None
  )
  raw_notes = row.get("override_notes")
  override_notes = (
      str(raw_notes).strip()
      if raw_notes is not None and str(raw_notes).strip()
      else None
  )
  raw_ss_id = row.get("ss_id")
  ss_id = (
      str(raw_ss_id).strip()
      if raw_ss_id is not None and str(raw_ss_id).strip()
      else ""
  )

  raw_vis = row.get("visibility")
  visibility = str(raw_vis).strip() if raw_vis is not None else "public"

  payload = {
      "id": str(row["id"]).strip(),
      "ss_id": ss_id,
      "original_id": original_id,
      "title": str(row.get("title") or "").strip(),
      "category": str(row.get("category") or "").strip().upper(),
      "visibility": visibility,
      "languages": [str(x).strip().lower() for x in languages if str(x).strip()],
      "frameworks": [str(x).strip() for x in frameworks if str(x).strip()],
      "diagnostic_codes": [
          str(x).strip() for x in diag_codes if str(x).strip()
      ],
      "mf_targets": [int(x) for x in mf_targets],
      "workflow_phases": [
          str(x).strip() for x in workflow_phases if str(x).strip()
      ],
      "ss_targets": [str(x) for x in ss_targets],
      "applies_when": str(row.get("applies_when") or "").strip(),
      "graduation_status": str(row.get("graduation_status") or "").strip(),
      "raw_wound": str(row.get("raw_wound") or ""),
      "raw_trap": str(row.get("raw_trap") or ""),
      "raw_circuit_breaker": str(row.get("raw_circuit_breaker") or ""),
      "raw_reflex": str(row.get("raw_reflex") or ""),
      "raw_hash": str(
          row.get("raw_hash")
          or compute_raw_fields_hash(
              row.get("raw_wound"),
              row.get("raw_trap"),
              row.get("raw_circuit_breaker"),
              row.get("raw_reflex"),
          )
      ),
      "wound": _optional_str_or_none(row.get("wound")),
      "trap": _optional_str_or_none(row.get("trap")),
      "circuit_breaker": _optional_str_or_none(row.get("circuit_breaker")),
      "reflex": _optional_str_or_none(row.get("reflex")),
      "socratic_probe": _optional_str_or_none(row.get("socratic_probe")),
      "keywords": [str(x).strip() for x in keywords if str(x).strip()],
      "active": int(1 if row.get("active") is None else row["active"]),
      "vetted": int(0 if row.get("vetted") is None else row["vetted"]),
      "override": int(0 if row.get("override") is None else row["override"]),
      "override_notes": override_notes,
      "lifecycle": normalize_lifecycle(row.get("lifecycle")),
      "enforced_by": normalize_enforced_by(row.get("enforced_by")),
      "license": normalize_provenance_field(row.get("license"), "license"),
      "reference_source": normalize_provenance_field(
          row.get("reference_source"), "reference_source"
      ),
      "reference_url": normalize_provenance_field(
          row.get("reference_url"), "reference_url"
      ),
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
  raw_apps = _decode_json_list(row.get("applications"))
  applications = normalize_applications_list(raw_apps)
  if applications:
    payload["applications"] = applications
  return payload


def validate_upstream_scar_json_record(
    record: Any,
    *,
    file_path: Optional[str] = None,
    upstream_dir: Optional[str] = None,
    validator: Optional[ScarCandidateValidator] = None,
) -> List[str]:
  """Validate one upstream per-scar JSON object against schema, curation, and prose rules.

  Accepts active complete scars, overridden scars (``override = 1`` with
  non-empty ``override_notes``), inactive scars (``active = 0, vetted = 1``),
  hybrid, automated, or dormant lifecycle scars, and newly synced unprocessed
  scars (``active = 1, vetted = 0, override = 0`` with ``null`` curated prose).

  Args:
    record: Decoded JSON object representing one upstream synthetic scar.
    file_path: Optional path to the JSON source file for filename-to-ID parity.
    upstream_dir: Optional root ``skills/makeflow/data/scars_upstream`` path for
      primary-language subdirectory parity.
    validator: Optional shared ``ScarCandidateValidator`` instance.

  Returns:
    List of actionable validation error strings (empty when valid).
  """
  if not isinstance(record, dict):
    loc = f" in '{file_path}'" if file_path else ""
    return [f"Upstream scar JSON record{loc} must be a JSON object."]

  errors: List[str] = []
  raw_id = record.get("id")
  if not isinstance(raw_id, str) or not raw_id.strip():
    errors.append("Upstream scar JSON record missing non-empty string 'id'.")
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

  raw_ss_id = record.get("ss_id")
  if (
      not isinstance(raw_ss_id, str)
      or not raw_ss_id.strip()
      or has_control_chars(raw_ss_id)
  ):
    errors.append(
        f"Scar '{scar_id}' field 'ss_id' must be a single-line non-empty string."
    )

  unknown_keys = sorted(
      key for key in record.keys() if key not in _ALLOWED_UPSTREAM_SCAR_JSON_KEYS
  )
  for bad_key in unknown_keys:
    errors.append(f"Scar '{scar_id}' contains unknown key '{bad_key}'.")

  ns_lang: Optional[str] = None
  ns_domain: Optional[str] = None
  if scar_id != "<unknown>":
    if not _CANONICAL_SCAR_ID_RE.match(scar_id):
      errors.append(
          f"Scar '{scar_id}' has invalid canonical ID format. Expected "
          "'SCAR-{DOMAIN}-{NNNN}' or 'SCAR-LANG-{LANG}-{DOMAIN}-{NNNN}'."
      )
    else:
      try:
        ns_lang, ns_domain = parse_canonical_namespace(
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

  raw_vis = record.get("visibility")
  if raw_vis is not None and (
      not isinstance(raw_vis, str) or has_control_chars(raw_vis)
  ):
    errors.append(
        f"Scar '{scar_id}' field 'visibility' must be a single-line string."
    )

  raw_grad = record.get("graduation_status")
  if raw_grad is not None and (
      not isinstance(raw_grad, str) or has_control_chars(raw_grad)
  ):
    errors.append(
        f"Scar '{scar_id}' field 'graduation_status' must be a single-line string."
    )

  norm_langs, lang_errs = validate_scar_languages(
      record.get("languages"), scar_id
  )
  errors.extend(lang_errs)
  primary_lang: Optional[str] = None
  if norm_langs is not None and norm_category is not None:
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
        upstream_dir is not None
        and norm_langs is not None
        and norm_category is not None
    ):
      expected_dir = primary_lang or "universal"
      rel_path = os.path.relpath(
          os.path.abspath(file_path), os.path.abspath(upstream_dir)
      ).replace(os.sep, "/")
      expected_rel = f"{expected_dir}/{expected_name}"
      if rel_path != expected_rel:
        errors.append(
            f"Scar '{scar_id}' directory mismatch: expected '{expected_rel}', "
            f"got '{rel_path}'."
        )

  _, fw_errs = validate_scar_string_list(
      record.get("frameworks"), "frameworks", scar_id
  )
  errors.extend(fw_errs)
  _, diag_errs = validate_scar_string_list(
      record.get("diagnostic_codes"), "diagnostic_codes", scar_id
  )
  errors.extend(diag_errs)
  ss_targets_list, ss_errs = validate_scar_string_list(
      record.get("ss_targets"), "ss_targets", scar_id, allow_empty_items=True
  )
  errors.extend(ss_errs)

  raw_applies = record.get("applies_when")
  if raw_applies is not None and not isinstance(raw_applies, str):
    errors.append(
        f"Scar '{scar_id}' field 'applies_when' must be a string."
    )

  raw_targets = record.get("mf_targets")
  valid_targets: Optional[List[int]] = None
  if raw_targets is not None:
    if not isinstance(raw_targets, list) or not raw_targets:
      errors.append(
          f"Scar '{scar_id}' field 'mf_targets' must be a non-empty list of Makeflow target integers."
      )
    else:
      parsed_targets: List[int] = []
      target_bad = False
      for idx, item in enumerate(raw_targets):
        if isinstance(item, bool) or not isinstance(item, int):
          errors.append(
              f"Scar '{scar_id}' field 'mf_targets[{idx}]' must be an integer, got {item!r}."
          )
          target_bad = True
        elif item not in TARGET_INT_TO_PHASE_LABEL:
          errors.append(
              f"Scar '{scar_id}' field 'mf_targets[{idx}]' has unknown target {item}."
          )
          target_bad = True
        else:
          parsed_targets.append(item)
      if not target_bad:
        if parsed_targets != sorted(set(parsed_targets)):
          errors.append(
              f"Scar '{scar_id}' field 'mf_targets' must be sorted and deduplicated."
          )
        else:
          valid_targets = parsed_targets

  raw_phases = record.get("workflow_phases")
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

  raw_fields_valid = True
  for raw_col in ("raw_wound", "raw_trap", "raw_circuit_breaker", "raw_reflex"):
    raw_val = record.get(raw_col)
    if raw_val is not None and not isinstance(raw_val, str):
      errors.append(f"Scar '{scar_id}' field '{raw_col}' must be a string.")
      raw_fields_valid = False

  raw_wound = str(record.get("raw_wound") or "") if raw_fields_valid else ""
  raw_trap = str(record.get("raw_trap") or "") if raw_fields_valid else ""
  raw_cb = (
      str(record.get("raw_circuit_breaker") or "") if raw_fields_valid else ""
  )
  raw_reflex = str(record.get("raw_reflex") or "") if raw_fields_valid else ""

  expected_hash = compute_raw_fields_hash(
      raw_wound, raw_trap, raw_cb, raw_reflex
  )
  recorded_hash = record.get("raw_hash")
  if raw_fields_valid:
    if not isinstance(recorded_hash, str) or recorded_hash != expected_hash:
      errors.append(
          f"Scar '{scar_id}' field 'raw_hash' mismatch: expected '{expected_hash}', "
          f"got {recorded_hash!r}."
      )

  for prose_col in (
      "wound",
      "trap",
      "circuit_breaker",
      "reflex",
      "socratic_probe",
  ):
    val = record.get(prose_col)
    if val is not None and not isinstance(val, str):
      errors.append(
          f"Scar '{scar_id}' field '{prose_col}' must be a string or null."
      )

  active, active_errs = validate_scar_binary_int(
      record, "active", scar_id, default=1
  )
  errors.extend(active_errs)
  vetted, vetted_errs = validate_scar_binary_int(
      record, "vetted", scar_id, default=0
  )
  errors.extend(vetted_errs)
  override, override_errs = validate_scar_binary_int(
      record, "override", scar_id, default=0
  )
  errors.extend(override_errs)

  raw_notes = record.get("override_notes")
  if raw_notes is not None and not isinstance(raw_notes, str):
    errors.append(
        f"Scar '{scar_id}' field 'override_notes' must be a string or null."
    )
    cleaned_notes = ""
  else:
    cleaned_notes = raw_notes.strip() if isinstance(raw_notes, str) else ""

  if not active_errs and not vetted_errs and not override_errs:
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
            f"Scar '{scar_id}' with active=0 must leave 'override_notes' empty or null."
        )
    else:
      if override == 1 and not cleaned_notes:
        errors.append(
            f"Scar '{scar_id}' with override=1 requires non-empty 'override_notes'."
        )
      if override == 0 and cleaned_notes:
        errors.append(
            f"Scar '{scar_id}' with override=0 must leave 'override_notes' empty or null."
        )

  errors.extend(
      validate_provenance_fields(
          record.get("license"),
          record.get("reference_source"),
          record.get("reference_url"),
          scar_id=scar_id,
          require_permissive_license=False,
      )
  )
  errors.extend(
      validate_lifecycle_enforcement(
          record.get("lifecycle", LIFECYCLE_ACTIVE),
          record.get("enforced_by"),
          scar_id=scar_id,
      )
  )
  errors.extend(
      validate_version_scope_fields(
          record.get("applies_versions"),
          record.get("superseded_in"),
          scar_id=scar_id,
      )
  )
  errors.extend(
      validate_applications_field(record.get("applications"), scar_id=scar_id)
  )

  # Check target/phase alignment against canonical extract_scar_metadata()
  if (
      not ss_errs
      and norm_category is not None
      and norm_langs is not None
      and (valid_targets is not None or valid_phases is not None)
  ):
    probe_meta = extract_scar_metadata({
        "id": scar_id,
        "original_id": raw_orig,
        "title": raw_title if isinstance(raw_title, str) else "",
        "category": norm_category,
        "category_slug": norm_category.lower(),
        "workflow_phases": valid_phases or [],
        "ss_targets": ss_targets_list,
        "applies_when": raw_applies if isinstance(raw_applies, str) else "",
        "raw_wound": raw_wound,
        "raw_trap": raw_trap,
        "raw_circuit_breaker": raw_cb,
        "raw_reflex": raw_reflex,
        "languages": norm_langs,
    })
    if valid_targets is not None and valid_targets != probe_meta["mf_targets"]:
      errors.append(
          f"Scar '{scar_id}' field 'mf_targets' {valid_targets!r} does not match "
          f"canonical targets {probe_meta['mf_targets']!r}."
      )
    if (
        valid_phases is not None
        and valid_phases != probe_meta["workflow_phases"]
    ):
      errors.append(
          f"Scar '{scar_id}' field 'workflow_phases' {valid_phases!r} does not match "
          f"canonical phases {probe_meta['workflow_phases']!r}."
      )

  # Validate curated prose, probe, and keywords on active scars.
  if not active_errs and not vetted_errs and not override_errs and active == 1:
    wound_val = record.get("wound")
    trap_val = record.get("trap")
    cb_val = record.get("circuit_breaker")
    reflex_val = record.get("reflex")
    probe_val = record.get("socratic_probe")

    has_wound = isinstance(wound_val, str) and bool(wound_val.strip())
    has_trap = isinstance(trap_val, str) and bool(trap_val.strip())
    has_reflex = isinstance(reflex_val, str) and bool(reflex_val.strip())
    has_probe = isinstance(probe_val, str) and bool(probe_val.strip())
    has_raw_cb = bool(raw_cb.strip())
    has_cb = isinstance(cb_val, str) and bool(cb_val.strip())

    prose_complete = (
        has_wound
        and has_trap
        and has_reflex
        and has_probe
        and (override == 1 or not has_raw_cb or has_cb)
    )

    if not prose_complete:
      if vetted != 0:
        errors.append(
            f"Scar '{scar_id}' with incomplete or unprocessed prose must have vetted=0."
        )
      if override != 0:
        errors.append(
            f"Scar '{scar_id}' with incomplete or unprocessed prose must have override=0."
        )
      _, kw_list_errs = validate_scar_string_list(
          record.get("keywords"), "keywords", scar_id
      )
      errors.extend(kw_list_errs)
    else:
      cb_for_val: Any = (
          ""
          if (cb_val is None and not has_raw_cb and override == 0)
          else cb_val
      )
      active_validator = validator or ScarCandidateValidator()
      raw_data = {
          "raw_wound": raw_wound,
          "raw_trap": raw_trap,
          "raw_circuit_breaker": raw_cb,
          "raw_reflex": raw_reflex,
      }
      candidate = {
          "id": scar_id,
          "wound": wound_val,
          "trap": trap_val,
          "circuit_breaker": cb_for_val,
          "reflex": reflex_val,
      }
      errors.extend(
          active_validator.validate(
              candidate,
              raw_data=raw_data,
              enforce_raw_parity=(override == 0),
          )
      )
      errors.extend(validate_socratic_probe(probe_val, scar_id=scar_id))
      errors.extend(validate_keywords(record.get("keywords"), scar_id=scar_id))
  else:
    _, kw_list_errs = validate_scar_string_list(
        record.get("keywords"), "keywords", scar_id
    )
    errors.extend(kw_list_errs)

  return errors


def load_upstream_scar_json_files(
    upstream_dir: str,
    *,
    allow_empty: bool = False,
) -> Tuple[List[Tuple[str, Dict[str, Any]]], List[str]]:
  """Load and validate all upstream per-scar JSON files under ``upstream_dir``.

  Skips top-level ``_sync_meta.json``, validates every scar file against
  upstream schema, ontology, filename/directory parity, and prose rules, and
  rejects duplicate ``id`` and duplicate ``ss_id`` entries.

  Args:
    upstream_dir: Directory containing ``<lang>/<SCAR-ID>.json`` upstream scars.
    allow_empty: When True, return ``([], [])`` if ``upstream_dir`` does not
      exist or contains zero scar files (used by initial sync). Defaults to
      False (fail closed).

  Returns:
    Tuple of ``(loaded_entries, errors)`` sorted by ``id`` ascending.
  """
  if not os.path.isdir(upstream_dir):
    if allow_empty:
      return [], []
    return [], [f"Upstream scars JSON directory not found: '{upstream_dir}'."]

  json_files: List[Tuple[str, str]] = []
  for current_root, dirs, files in os.walk(upstream_dir):
    dirs.sort()
    files.sort()
    for fname in files:
      if not fname.endswith(".json"):
        continue
      abs_path = os.path.join(current_root, fname)
      rel_path = os.path.relpath(abs_path, upstream_dir).replace(os.sep, "/")
      if rel_path == SYNC_META_FILENAME:
        continue
      json_files.append((rel_path, abs_path))

  json_files.sort(key=lambda item: item[0])
  if not json_files:
    if allow_empty:
      return [], []
    return [], [f"No *.json upstream scar files found in '{upstream_dir}'."]

  validator = ScarCandidateValidator()
  loaded: List[Tuple[str, Dict[str, Any]]] = []
  errors: List[str] = []
  seen_ids: Dict[str, str] = {}
  seen_ss_ids: Dict[str, str] = {}

  for rel_path, abs_path in json_files:
    try:
      with open(abs_path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    except (OSError, ValueError) as exc:
      errors.append(f"Failed to parse upstream JSON '{rel_path}': {exc}")
      continue

    rec_errors = validate_upstream_scar_json_record(
        data,
        file_path=abs_path,
        upstream_dir=upstream_dir,
        validator=validator,
    )
    if rec_errors:
      errors.extend(rec_errors)

    dup_found = False
    if isinstance(data, dict):
      raw_id = data.get("id")
      if isinstance(raw_id, str) and raw_id.strip():
        scar_id = raw_id.strip()
        if scar_id in seen_ids:
          errors.append(
              f"Duplicate upstream scar id '{scar_id}' in '{rel_path}' "
              f"(already defined in '{seen_ids[scar_id]}')."
          )
          dup_found = True
        else:
          seen_ids[scar_id] = rel_path
      raw_ss_id = data.get("ss_id")
      if isinstance(raw_ss_id, str) and raw_ss_id.strip():
        ss_id = raw_ss_id.strip()
        if ss_id in seen_ss_ids:
          errors.append(
              f"Duplicate ss_id '{ss_id}' in '{rel_path}' "
              f"(already defined in '{seen_ss_ids[ss_id]}')."
          )
          dup_found = True
        else:
          seen_ss_ids[ss_id] = rel_path

    if not rec_errors and not dup_found and isinstance(data, dict):
      loaded.append((rel_path, data))

  loaded.sort(key=lambda item: (str(item[1]["id"]).strip(), item[0]))
  return loaded, errors


def compile_upstream_scar_record(record: Dict[str, Any]) -> Dict[str, Any]:
  """Compile a validated upstream JSON scar record into canonical SQLite columns.

  Preserves ``ss_id``, ``visibility``, ``graduation_status``, ``raw_*``,
  ``raw_hash``, nullable curated prose (``wound``, ``trap``,
  ``circuit_breaker``, ``reflex``, ``socratic_probe``), ``override``,
  ``override_notes``, ``lifecycle``, ``enforced_by``, and provenance fields.

  Args:
    record: Validated upstream JSON scar dictionary.

  Returns:
    Dictionary containing canonical SQLite column values for ``scars``.
  """
  scar_id = str(record["id"]).strip()
  ss_id = str(record["ss_id"]).strip()
  raw_orig = record.get("original_id")
  original_id = (
      raw_orig.strip()
      if isinstance(raw_orig, str) and raw_orig.strip()
      else None
  )
  title = str(record["title"]).strip()
  category = str(record["category"]).strip().upper()
  category_slug = category.lower()
  raw_vis = record.get("visibility")
  visibility = str(raw_vis).strip() if raw_vis is not None else "public"
  applies_when = str(record.get("applies_when") or "").strip()
  graduation_status = str(record.get("graduation_status") or "").strip()

  raw_wound = str(record.get("raw_wound") or "")
  raw_trap = str(record.get("raw_trap") or "")
  raw_cb = str(record.get("raw_circuit_breaker") or "")
  raw_reflex = str(record.get("raw_reflex") or "")
  raw_hash = compute_raw_fields_hash(raw_wound, raw_trap, raw_cb, raw_reflex)

  wound = _optional_str_or_none(record.get("wound"))
  trap = _optional_str_or_none(record.get("trap"))
  circuit_breaker = _optional_str_or_none(record.get("circuit_breaker"))
  reflex = _optional_str_or_none(record.get("reflex"))
  socratic_probe = _optional_str_or_none(record.get("socratic_probe"))

  keywords = normalize_scar_keywords(record.get("keywords") or [])
  languages = [
      str(lang).strip().lower()
      for lang in (record.get("languages") or [])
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
  ss_targets = [str(t) for t in (record.get("ss_targets") or [])]

  meta = extract_scar_metadata({
      "id": scar_id,
      "original_id": original_id,
      "title": title,
      "category": category,
      "category_slug": category_slug,
      "workflow_phases": record.get("workflow_phases") or [],
      "ss_targets": ss_targets,
      "applies_when": applies_when,
      "raw_wound": raw_wound,
      "raw_trap": raw_trap,
      "raw_circuit_breaker": raw_cb,
      "raw_reflex": raw_reflex,
      "wound": wound,
      "trap": trap,
      "circuit_breaker": circuit_breaker,
      "reflex": reflex,
      "socratic_probe": socratic_probe,
      "keywords": keywords,
      "languages": languages,
  })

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
  vetted = 0 if record.get("vetted") is None else int(record["vetted"])
  override = 0 if record.get("override") is None else int(record["override"])
  raw_notes = record.get("override_notes")
  override_notes = (
      raw_notes.strip()
      if isinstance(raw_notes, str) and raw_notes.strip()
      else None
  )

  return {
      "id": scar_id,
      "ss_id": ss_id,
      "original_id": original_id,
      "title": title,
      "category": category,
      "category_slug": category_slug,
      "visibility": visibility,
      "workflow_phases": meta["workflow_phases"],
      "ss_targets": ss_targets,
      "mf_targets": meta["mf_targets"],
      "applies_when": applies_when,
      "graduation_status": graduation_status,
      "raw_wound": raw_wound,
      "raw_trap": raw_trap,
      "raw_circuit_breaker": raw_cb,
      "raw_reflex": raw_reflex,
      "raw_hash": raw_hash,
      "wound": wound,
      "trap": trap,
      "circuit_breaker": circuit_breaker,
      "reflex": reflex,
      "socratic_probe": socratic_probe,
      "source": "upstream",
      "keywords": meta["keywords"],
      "languages": meta["languages"],
      "frameworks": frameworks,
      "diagnostic_codes": diagnostic_codes,
      "active": active,
      "vetted": vetted,
      "override": override,
      "override_notes": override_notes,
      "lifecycle": lifecycle,
      "enforced_by": enforced_by,
      "license": license_val,
      "reference_source": reference_source,
      "reference_url": reference_url,
      "applies_versions": applies_versions,
      "superseded_in": superseded_in,
      "applications": applications,
  }


def write_upstream_scar_json(upstream_dir: str, row: Dict[str, Any]) -> str:
  """Format and atomically write one upstream scar JSON file under ``upstream_dir``.

  Args:
    upstream_dir: Root directory for upstream per-scar JSON files.
    row: Upstream scar dictionary or SQLite row mapping.

  Returns:
    Relative POSIX path written under ``upstream_dir``.
  """
  payload = format_canonical_upstream_scar_json(row)
  rel_path = upstream_scar_json_relpath(payload)
  abs_target = os.path.join(
      os.path.abspath(os.path.expanduser(upstream_dir)),
      *rel_path.split("/"),
  )
  atomic_write_json(abs_target, payload)
  return rel_path


def delete_upstream_scar_json(
    upstream_dir: str,
    scar_id: str,
    *,
    languages: Optional[Sequence[str]] = None,
    category: Optional[str] = None,
) -> bool:
  """Remove an upstream per-scar JSON file from ``upstream_dir`` if present.

  Uses ``languages`` and ``category`` to compute the direct path when provided,
  falling back to a bounded directory scan for ``<scar_id>.json``.

  Args:
    upstream_dir: Root directory for upstream per-scar JSON files.
    scar_id: Canonical scar ID to remove.
    languages: Optional language list to compute direct subdirectory path.
    category: Optional domain category code for primary language selection.

  Returns:
    True if a matching JSON file was deleted, False otherwise.
  """
  abs_dir = os.path.abspath(os.path.expanduser(upstream_dir))
  if not os.path.isdir(abs_dir):
    return False
  clean_id = str(scar_id or "").strip()
  if not clean_id:
    return False

  if languages is not None and category is not None:
    rel = upstream_scar_json_relpath({
        "id": clean_id,
        "languages": list(languages),
        "category": category,
    })
    direct = os.path.join(abs_dir, *rel.split("/"))
    if os.path.isfile(direct):
      os.unlink(direct)
      return True

  target_name = f"{clean_id}.json"
  for current_root, dirs, files in os.walk(abs_dir):
    dirs.sort()
    if target_name in files:
      os.unlink(os.path.join(current_root, target_name))
      return True
  return False


def load_sync_meta(upstream_dir: str) -> Dict[str, str]:
  """Load optional upstream sync metadata (``etag``, ``last_synced_at``).

  Args:
    upstream_dir: Root directory for upstream per-scar JSON files.

  Returns:
    Dictionary containing string ``etag`` and ``last_synced_at`` when present,
    or an empty dict when ``_sync_meta.json`` is absent or unreadable.
  """
  meta_path = os.path.join(
      os.path.abspath(os.path.expanduser(upstream_dir)), SYNC_META_FILENAME
  )
  if not os.path.isfile(meta_path):
    return {}
  try:
    with open(meta_path, "r", encoding="utf-8") as handle:
      parsed = json.load(handle)
  except (OSError, ValueError):
    return {}
  if not isinstance(parsed, dict):
    return {}
  result: Dict[str, str] = {}
  for key in ("etag", "last_synced_at"):
    val = parsed.get(key)
    if isinstance(val, str):
      result[key] = val
  return result


def write_sync_meta(
    upstream_dir: str,
    *,
    etag: str = "",
    last_synced_at: str = "",
) -> str:
  """Atomically write ``_sync_meta.json`` inside ``upstream_dir``.

  Args:
    upstream_dir: Root directory for upstream per-scar JSON files.
    etag: Last HTTP ETag received from ``syntheticscars.org``.
    last_synced_at: ISO-8601 UTC timestamp of the last sync.

  Returns:
    Absolute path to the written ``_sync_meta.json`` file.
  """
  abs_dir = os.path.abspath(os.path.expanduser(upstream_dir))
  meta_path = os.path.join(abs_dir, SYNC_META_FILENAME)
  atomic_write_json(
      meta_path,
      {
          "etag": str(etag or ""),
          "last_synced_at": str(last_synced_at or ""),
      },
  )
  return meta_path


def export_upstream_scars_to_json(
    db_path: str,
    upstream_dir: str,
) -> List[str]:
  """Export all ``source = 'upstream'`` rows and sync metadata from SQLite read-only.

  Opens ``db_path`` strictly with ``?mode=ro`` URI semantics and writes every
  ``source = 'upstream'`` row to ``<upstream_dir>/<lang>/<SCAR-ID>.json`` in
  canonical key order plus ``_sync_meta.json`` when ``meta.etag`` or
  ``meta.last_synced_at`` is stored.

  Args:
    db_path: Path to the SQLite scars registry database.
    upstream_dir: Destination root directory for upstream JSON source files.

  Returns:
    Sorted list of written relative POSIX scar file paths under ``upstream_dir``.

  Raises:
    ValueError: If ``db_path`` does not exist on disk.
  """
  abs_db_path = os.path.abspath(os.path.expanduser(db_path))
  abs_upstream_dir = os.path.abspath(os.path.expanduser(upstream_dir))
  if not os.path.isfile(abs_db_path):
    raise ValueError(f"Scars database not found at '{abs_db_path}'.")

  conn = sqlite3.connect(readonly_sqlite_uri(abs_db_path), uri=True)
  try:
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM scars WHERE LOWER(COALESCE(source, 'upstream')) = 'upstream' "
        "ORDER BY id ASC"
    )
    rows = [dict(row) for row in cur.fetchall()]
    meta_vals: Dict[str, str] = {}
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='meta'"
    )
    if cur.fetchone() is not None:
      cur.execute(
          "SELECT key, value FROM meta WHERE key IN ('etag', 'last_synced_at')"
      )
      for key, val in cur.fetchall():
        if val is not None:
          meta_vals[str(key)] = str(val)
  finally:
    conn.close()

  written: List[str] = []
  for row in rows:
    written.append(write_upstream_scar_json(abs_upstream_dir, row))

  if meta_vals:
    write_sync_meta(
        abs_upstream_dir,
        etag=meta_vals.get("etag", ""),
        last_synced_at=meta_vals.get("last_synced_at", ""),
    )

  written.sort()
  return written

"""User-local and project-local SQLite scar database manager (GH-191).

Provides canonical user-editable JSON formatting, strict RFC 8259 JSON parsing,
full Makeflow scar validation, editor launching via ``tempfile.TemporaryDirectory``,
tier-guarded SQLite CRUD operations, and ``ManageScarsScript`` (``BaseScript``).
"""

from dataclasses import dataclass
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, TextIO, Tuple

from lib.base_script import BaseScript, ScriptArgumentParser
from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.config.normalizers import expand_user_path
from lib.config.scar_locations import ScarLocations, resolve_scar_locations
from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.indexing import delete_scar_from_db, upsert_scar
from lib.scars.miner import validate_scar_id
from lib.scars.ontology import (
    DOMAIN_CATEGORY_ONTOLOGY,
    TARGET_INT_TO_PHASE_LABEL,
    UPSTREAM_CATEGORY_MAP,
)
from lib.scars.query import build_fts_bm25_sql, select_scar_row_by_id
from lib.scars.schema import (
    LIFECYCLE_ACTIVE,
    _TIER_SCOPE_PREFIXES,
    init_scars_db_schema,
    next_tier_scar_id,
    normalize_enforced_by,
    normalize_lifecycle,
    normalize_provenance_field,
    normalize_version_scope_field,
    populate_scars_fts,
    update_db_size_meta,
    validate_lifecycle_enforcement,
    validate_provenance_fields,
    validate_version_scope_fields,
)
from lib.scars.upstream_json import (
    has_control_chars,
    readonly_sqlite_uri,
    validate_scar_binary_int,
    validate_scar_languages,
    validate_scar_string_list,
)

USER_SCAR_JSON_FIELDS: Tuple[str, ...] = (
    "id",
    "title",
    "category",
    "languages",
    "frameworks",
    "diagnostic_codes",
    "mf_targets",
    "workflow_phases",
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
)

OPTIONAL_USER_SCAR_JSON_FIELDS: Tuple[str, ...] = (
    "applies_versions",
    "superseded_in",
)

_ALLOWED_USER_SCAR_KEYS = frozenset(USER_SCAR_JSON_FIELDS) | frozenset(
    OPTIONAL_USER_SCAR_JSON_FIELDS
)
_PHASE_TARGET_RE = re.compile(r"\btarget\s+(\d+)\b", re.IGNORECASE)
_SEARCH_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")


def _extract_phase_target_ints(workflow_phases: Sequence[str]) -> Optional[List[int]]:
  """Extract sorted unique target integers from canonical workflow_phases labels."""
  found: Set[int] = set()
  for label in workflow_phases:
    match = _PHASE_TARGET_RE.search(str(label or ""))
    if not match:
      return None
    target_num = int(match.group(1))
    if target_num not in TARGET_INT_TO_PHASE_LABEL:
      return None
    found.add(target_num)
  return sorted(found) if found else []


def _reject_json_constant(token: str) -> Any:
  """Reject non-standard NaN and Infinity JSON constants (SCAR-LANG-PYTHON-WIRE-0001)."""
  raise ValueError(f"Non-standard JSON constant '{token}' is not allowed.")


def parse_strict_json(raw_text: str) -> Any:
  """Parse UTF-8 JSON strictly per RFC 8259 without accepting NaN or Infinity.

  Args:
    raw_text: Raw JSON text string to decode.

  Returns:
    Decoded Python JSON structure.

  Raises:
    ValueError: If JSON syntax is invalid or contains ``NaN`` or ``Infinity``.
  """
  try:
    return json.loads(raw_text, parse_constant=_reject_json_constant)
  except json.JSONDecodeError as exc:
    raise ValueError(
        f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}."
    ) from exc


def serialize_pretty_json(payload: Any) -> str:
  """Serialize a Python object into strict RFC 8259 pretty-printed JSON.

  Args:
    payload: JSON-serializable Python object.

  Returns:
    UTF-8 string indented by two spaces with a trailing newline.

  Raises:
    ValueError: If ``payload`` contains ``NaN``, ``Infinity``, or unserializable
      values.
  """
  return (
      json.dumps(
          payload,
          indent=2,
          ensure_ascii=False,
          allow_nan=False,
      )
      + "\n"
  )


def _decode_json_list(raw_val: Any) -> List[Any]:
  """Decode a JSON-encoded SQLite list column or Python list into a native list."""
  if isinstance(raw_val, list):
    return list(raw_val)
  if isinstance(raw_val, tuple):
    return list(raw_val)
  if isinstance(raw_val, str) and raw_val.strip():
    try:
      parsed = json.loads(raw_val)
      if isinstance(parsed, list):
        return parsed
    except (json.JSONDecodeError, TypeError, ValueError):
      return [raw_val.strip()]
  return []


def _decode_int_list(raw_val: Any) -> List[int]:
  """Decode a JSON-encoded SQLite integer list into a list of integers."""
  result: List[int] = []
  for item in _decode_json_list(raw_val):
    if isinstance(item, bool):
      continue
    try:
      result.append(int(item))
    except (TypeError, ValueError):
      continue
  return result


def resolve_user_category(raw_category: Any) -> str:
  """Resolve a canonical domain code or recognized prose alias strictly.

  Args:
    raw_category: Candidate category code or alias string.

  Returns:
    Canonical uppercase category code in ``DOMAIN_CATEGORY_ONTOLOGY``.

  Raises:
    ValueError: If ``raw_category`` is empty or not a known domain code/alias.
  """
  if not isinstance(raw_category, str) or not raw_category.strip():
    raise ValueError("Field 'category' must be a non-empty canonical domain code.")
  if has_control_chars(raw_category):
    raise ValueError("Field 'category' must be a single line without control characters.")
  key = raw_category.strip().upper().replace("-", "_")
  if key in DOMAIN_CATEGORY_ONTOLOGY:
    return key
  if key in UPSTREAM_CATEGORY_MAP:
    return UPSTREAM_CATEGORY_MAP[key]
  raise ValueError(
      f"Field 'category' contains unknown domain '{raw_category}'. "
      "Use a canonical Makeflow domain code such as ARCH, DB, SEC, TEST, or TOOL."
  )


def format_user_scar_json(row: Mapping[str, Any]) -> Dict[str, Any]:
  """Format one SQLite scar row or mapping into canonical user-editable JSON order.

  Args:
    row: Mapping representing a committed SQLite scar row or record dict.

  Returns:
    Dictionary ordered strictly by ``USER_SCAR_JSON_FIELDS``.
  """
  raw_id = row.get("id")
  clean_id = (
      str(raw_id).strip()
      if raw_id is not None and str(raw_id).strip()
      else None
  )
  raw_active = row.get("active")
  active_val = 1 if raw_active is None else int(raw_active)

  formatted = {
      "id": clean_id,
      "title": str(row.get("title") or "").strip(),
      "category": str(row.get("category") or "").strip().upper(),
      "languages": [str(x) for x in _decode_json_list(row.get("languages"))],
      "frameworks": [str(x) for x in _decode_json_list(row.get("frameworks"))],
      "diagnostic_codes": [
          str(x) for x in _decode_json_list(row.get("diagnostic_codes"))
      ],
      "mf_targets": _decode_int_list(row.get("mf_targets")),
      "workflow_phases": [
          str(x) for x in _decode_json_list(row.get("workflow_phases"))
      ],
      "applies_when": str(row.get("applies_when") or "").strip(),
      "wound": str(row.get("wound") or "").strip(),
      "trap": str(row.get("trap") or "").strip(),
      "circuit_breaker": str(row.get("circuit_breaker") or "").strip(),
      "reflex": str(row.get("reflex") or "").strip(),
      "socratic_probe": str(row.get("socratic_probe") or "").strip(),
      "keywords": [str(x) for x in _decode_json_list(row.get("keywords"))],
      "license": normalize_provenance_field(row.get("license"), "license"),
      "reference_source": normalize_provenance_field(
          row.get("reference_source"), "reference_source"
      ),
      "reference_url": normalize_provenance_field(
          row.get("reference_url"), "reference_url"
      ),
      "lifecycle": normalize_lifecycle(row.get("lifecycle")),
      "enforced_by": normalize_enforced_by(row.get("enforced_by")),
      "active": active_val,
  }
  applies_versions = normalize_version_scope_field(
      row.get("applies_versions"), "applies_versions"
  )
  superseded_in = normalize_version_scope_field(
      row.get("superseded_in"), "superseded_in"
  )
  if applies_versions is not None:
    formatted["applies_versions"] = applies_versions
  if superseded_in is not None:
    formatted["superseded_in"] = superseded_in
  return formatted


def build_new_scar_template(
    *,
    category: str = "ARCH",
    scar_id: Optional[str] = None,
    languages: Optional[List[str]] = None,
) -> Dict[str, Any]:
  """Build a canonical starter JSON template for authoring a new user/project scar.

  Args:
    category: Initial canonical domain code or alias (default ``"ARCH"``).
    scar_id: Optional explicit scar ID (default ``None`` for auto-allocation).
    languages: Optional initial list of language tags (default ``["universal"]``).

  Returns:
    Dictionary ordered strictly by ``USER_SCAR_JSON_FIELDS``.

  Raises:
    ValueError: If ``category`` is unrecognized or ``scar_id`` is invalid.
  """
  norm_category = resolve_user_category(category)
  clean_id = validate_scar_id(scar_id) if scar_id is not None else None
  clean_langs = list(languages) if languages else ["universal"]
  return {
      "id": clean_id,
      "title": "",
      "category": norm_category,
      "languages": clean_langs,
      "frameworks": [],
      "diagnostic_codes": [],
      "mf_targets": [15, 20, 30],
      "workflow_phases": [
          TARGET_INT_TO_PHASE_LABEL[15],
          TARGET_INT_TO_PHASE_LABEL[20],
          TARGET_INT_TO_PHASE_LABEL[30],
      ],
      "applies_when": "",
      "wound": "",
      "trap": "",
      "circuit_breaker": "",
      "reflex": "",
      "socratic_probe": "",
      "keywords": [],
      "license": None,
      "reference_source": None,
      "reference_url": None,
      "lifecycle": LIFECYCLE_ACTIVE,
      "enforced_by": None,
      "active": 1,
  }


def _validate_mf_targets(raw_targets: Any, scar_id: str) -> List[str]:
  """Validate optional Makeflow integer target list."""
  if raw_targets is None:
    return []
  if not isinstance(raw_targets, list):
    return [
        f"Scar '{scar_id}' field 'mf_targets' must be a list of valid Makeflow target integers."
    ]
  errors: List[str] = []
  for idx, item in enumerate(raw_targets):
    if isinstance(item, bool) or not isinstance(item, int):
      errors.append(
          f"Scar '{scar_id}' field 'mf_targets[{idx}]' must be an integer, got {item!r}."
      )
    elif item not in TARGET_INT_TO_PHASE_LABEL:
      valid_vals = ", ".join(str(k) for k in sorted(TARGET_INT_TO_PHASE_LABEL))
      errors.append(
          f"Scar '{scar_id}' field 'mf_targets[{idx}]' has unknown target {item}. "
          f"Expected one of: {valid_vals}."
      )
  return errors


def validate_user_scar_payload(
    payload: Any,
    *,
    require_id: bool = False,
    validator: Optional[ScarCandidateValidator] = None,
) -> List[str]:
  """Validate a user-edited scar JSON object against schema, domain, and prose rules.

  Enforces canonical JSON keys, domain ontology, valid languages, lifecycle and
  ``enforced_by`` invariants, provenance URL format (allowing any user/project
  ``license``), Simple English sentence limits, and Socratic probe rules.

  Args:
    payload: Decoded JSON object representing one user or project scar.
    require_id: When True, require a non-empty valid ``id`` (used on ``edit``).
    validator: Optional shared ``ScarCandidateValidator`` instance.

  Returns:
    List of actionable validation diagnostic strings (empty when valid).
  """
  if not isinstance(payload, dict):
    return ["Scar JSON payload must be a JSON object."]

  errors: List[str] = []
  raw_id = payload.get("id")
  if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()):
    if require_id:
      errors.append("Scar field 'id' must be a non-empty valid scar identifier.")
    scar_id = "<new>"
  else:
    try:
      scar_id = validate_scar_id(raw_id)
    except ValueError as exc:
      errors.append(f"Scar field 'id' error: {exc}")
      scar_id = str(raw_id).strip() or "<invalid>"

  for bad_key in sorted(k for k in payload.keys() if k not in _ALLOWED_USER_SCAR_KEYS):
    errors.append(f"Scar '{scar_id}' contains unknown key '{bad_key}'.")

  raw_title = payload.get("title")
  if (
      not isinstance(raw_title, str)
      or not raw_title.strip()
      or has_control_chars(raw_title)
  ):
    errors.append(
        f"Scar '{scar_id}' field 'title' must be a single-line non-empty string."
    )

  raw_applies = payload.get("applies_when")
  if raw_applies is not None:
    if not isinstance(raw_applies, str) or has_control_chars(raw_applies):
      errors.append(
          f"Scar '{scar_id}' field 'applies_when' must be a single-line string."
      )

  try:
    resolve_user_category(payload.get("category"))
  except ValueError as exc:
    errors.append(f"Scar '{scar_id}' {exc}")

  if "languages" in payload and payload["languages"] is not None:
    _, lang_errs = validate_scar_languages(payload["languages"], scar_id)
    errors.extend(lang_errs)

  for list_field in ("frameworks", "diagnostic_codes", "workflow_phases"):
    if list_field in payload and payload[list_field] is not None:
      _, list_errs = validate_scar_string_list(
          payload[list_field], list_field, scar_id
      )
      errors.extend(list_errs)

  if "mf_targets" in payload and payload["mf_targets"] is not None:
    mf_target_errs = _validate_mf_targets(payload["mf_targets"], scar_id)
    errors.extend(mf_target_errs)
    if (
        not mf_target_errs
        and isinstance(payload["mf_targets"], list)
        and payload["mf_targets"]
        and isinstance(payload.get("workflow_phases"), list)
        and payload["workflow_phases"]
        and all(isinstance(p, str) for p in payload["workflow_phases"])
    ):
      expected_targets = sorted({int(t) for t in payload["mf_targets"]})
      phase_targets = _extract_phase_target_ints(payload["workflow_phases"])
      if phase_targets is not None and phase_targets != expected_targets:
        errors.append(
            f"Scar '{scar_id}' fields 'mf_targets' ({expected_targets}) and "
            f"'workflow_phases' ({phase_targets}) conflict. Update both to match "
            "or clear one list to derive from the other."
        )

  if "keywords" in payload and payload["keywords"] is not None:
    kw_val = payload["keywords"]
    if not isinstance(kw_val, list):
      errors.append(
          f"Scar '{scar_id}' field 'keywords' must be a list of single-line strings."
      )
    elif kw_val:
      errors.extend(validate_keywords(kw_val, scar_id=scar_id))

  _, active_errs = validate_scar_binary_int(payload, "active", scar_id, 1)
  errors.extend(active_errs)

  errors.extend(
      validate_lifecycle_enforcement(
          payload.get("lifecycle", LIFECYCLE_ACTIVE),
          payload.get("enforced_by"),
          scar_id=scar_id,
      )
  )
  errors.extend(
      validate_provenance_fields(
          payload.get("license"),
          payload.get("reference_source"),
          payload.get("reference_url"),
          scar_id=scar_id,
          require_permissive_license=False,
      )
  )
  errors.extend(
      validate_version_scope_fields(
          payload.get("applies_versions"),
          payload.get("superseded_in"),
          scar_id=scar_id,
      )
  )

  candidate_validator = validator or ScarCandidateValidator()
  candidate_input = {
      "id": scar_id,
      "wound": payload.get("wound"),
      "trap": payload.get("trap"),
      "circuit_breaker": payload.get("circuit_breaker", ""),
      "reflex": payload.get("reflex"),
      "socratic_probe": payload.get("socratic_probe"),
  }
  for err in candidate_validator.validate(
      candidate_input, enforce_raw_parity=False
  ):
    if err not in errors:
      errors.append(err)
  for err in validate_socratic_probe(
      payload.get("socratic_probe"), scar_id=scar_id
  ):
    if err not in errors:
      errors.append(err)

  return errors


_TIER_SOURCE_MAP: Dict[str, str] = {
    "project": "local",
    "local": "local",
    "user": "user",
    "custom": "custom",
}


class UserScarValidationError(ValueError):
  """Raised when one or more user-edited scar JSON records fail validation."""

  def __init__(self, errors: Sequence[str]) -> None:
    """Initialize with an immutable tuple of actionable validation errors.

    Args:
      errors: Sequence of human-readable diagnostic strings.
    """
    self.errors: Tuple[str, ...] = tuple(str(e) for e in errors if str(e).strip())
    super().__init__("; ".join(self.errors) or "Invalid scar payload.")


def _count_scars_readonly(db_path: str) -> int:
  """Count scar rows in ``db_path`` strictly read-only without creating files."""
  if not db_path or not os.path.isfile(db_path):
    return 0
  conn = sqlite3.connect(readonly_sqlite_uri(db_path), uri=True)
  try:
    conn.execute("PRAGMA foreign_keys = ON")
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return 0
    cur.execute("SELECT COUNT(*) FROM scars")
    row = cur.fetchone()
    return int(row[0]) if row else 0
  except sqlite3.Error:
    return 0
  finally:
    conn.close()


def _select_scar_readonly(db_path: str, scar_id: str) -> Optional[Dict[str, Any]]:
  """Read one scar row from ``db_path`` strictly read-only."""
  if not db_path or not os.path.isfile(db_path):
    return None
  conn = sqlite3.connect(readonly_sqlite_uri(db_path), uri=True)
  try:
    conn.execute("PRAGMA foreign_keys = ON")
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return None
    row = select_scar_row_by_id(cur, scar_id)
    return format_user_scar_json(row) if row is not None else None
  finally:
    conn.close()


def _load_existing_ids_readonly(db_path: str) -> Set[str]:
  """Read all existing uppercase scar IDs from ``db_path`` strictly read-only."""
  if not db_path or not os.path.isfile(db_path):
    return set()
  conn = sqlite3.connect(readonly_sqlite_uri(db_path), uri=True)
  try:
    conn.execute("PRAGMA foreign_keys = ON")
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return set()
    cur.execute("SELECT id FROM scars WHERE id IS NOT NULL")
    return {
        str(r[0]).strip().upper()
        for r in cur.fetchall()
        if r and str(r[0]).strip()
    }
  except sqlite3.Error:
    return set()
  finally:
    conn.close()


def _matches_user_filters(
    formatted: Mapping[str, Any],
    *,
    norm_category: Optional[str],
    norm_lang: Optional[str],
    norm_lifecycle: str,
    include_inactive: bool,
) -> bool:
  """Evaluate category, language, lifecycle, and active filters on one formatted row."""
  if not include_inactive and int(formatted["active"]) != 1:
    return False
  if norm_category and formatted["category"] != norm_category:
    return False
  if norm_lifecycle != "all" and formatted["lifecycle"] != norm_lifecycle:
    return False
  if norm_lang:
    row_langs = {lang.lower() for lang in formatted["languages"]}
    if norm_lang not in row_langs:
      return False
  return True


def _select_all_scars_readonly(
    db_path: str,
    *,
    category: Optional[str] = None,
    language: Optional[str] = None,
    lifecycle: str = "all",
    include_inactive: bool = False,
) -> List[Dict[str, Any]]:
  """Read all matching scars from ``db_path`` strictly read-only."""
  if not db_path or not os.path.isfile(db_path):
    return []
  norm_category = resolve_user_category(category) if category else None
  norm_lang = str(language or "").strip().lower() or None
  norm_lifecycle = normalize_lifecycle(lifecycle, default="all", allow_all=True)

  conn = sqlite3.connect(readonly_sqlite_uri(db_path), uri=True)
  try:
    conn.execute("PRAGMA foreign_keys = ON")
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return []
    cur.execute("SELECT id FROM scars ORDER BY id ASC")
    ids = [str(r[0]) for r in cur.fetchall() if r and r[0]]
    results: List[Dict[str, Any]] = []
    for scar_id in ids:
      raw_row = select_scar_row_by_id(cur, scar_id)
      if raw_row is None:
        continue
      formatted = format_user_scar_json(raw_row)
      if _matches_user_filters(
          formatted,
          norm_category=norm_category,
          norm_lang=norm_lang,
          norm_lifecycle=norm_lifecycle,
          include_inactive=include_inactive,
      ):
        results.append(formatted)
    return results
  finally:
    conn.close()


def _search_scars_readonly(
    db_path: str,
    query: str,
    *,
    category: Optional[str] = None,
    language: Optional[str] = None,
    lifecycle: str = "all",
    include_inactive: bool = False,
) -> List[Dict[str, Any]]:
  """Search scars in ``db_path`` strictly read-only honoring ``include_inactive``."""
  if not db_path or not os.path.isfile(db_path):
    return []
  clean_query = str(query or "").strip()
  if not clean_query:
    return _select_all_scars_readonly(
        db_path,
        category=category,
        language=language,
        lifecycle=lifecycle,
        include_inactive=include_inactive,
    )
  norm_category = resolve_user_category(category) if category else None
  norm_lang = str(language or "").strip().lower() or None
  norm_lifecycle = normalize_lifecycle(lifecycle, default="all", allow_all=True)

  conn = sqlite3.connect(readonly_sqlite_uri(db_path), uri=True)
  try:
    conn.execute("PRAGMA foreign_keys = ON")
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return []

    matched_ids: List[str] = []
    cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scars_fts'"
    )
    has_fts = cur.fetchone() is not None
    tokens = _SEARCH_TOKEN_RE.findall(clean_query)
    if has_fts and tokens:
      fts_expr = " AND ".join(
          f'"{tok.replace(chr(34), "")}"' for tok in tokens if tok
      )
      if fts_expr:
        try:
          cur.execute("PRAGMA table_info(scars_fts)")
          fts_columns = [str(r[1]) for r in cur.fetchall() if r and r[1]]
          bm25_sql, bm25_params = build_fts_bm25_sql(fts_columns)
          cur.execute(
              f"SELECT fts.id FROM scars_fts fts WHERE scars_fts MATCH ? "
              f"ORDER BY {bm25_sql}, fts.id ASC",
              (fts_expr, *bm25_params),
          )
          matched_ids = [str(r[0]) for r in cur.fetchall() if r and r[0]]
        except sqlite3.OperationalError:
          matched_ids = []

    if not matched_ids:
      needle = f"%{clean_query.lower()}%"
      cur.execute(
          """
          SELECT id FROM scars
          WHERE LOWER(COALESCE(id, '')) LIKE ?
             OR LOWER(COALESCE(title, '')) LIKE ?
             OR LOWER(COALESCE(category, '')) LIKE ?
             OR LOWER(COALESCE(applies_when, '')) LIKE ?
             OR LOWER(COALESCE(wound, '')) LIKE ?
             OR LOWER(COALESCE(trap, '')) LIKE ?
             OR LOWER(COALESCE(reflex, '')) LIKE ?
             OR LOWER(COALESCE(socratic_probe, '')) LIKE ?
             OR LOWER(COALESCE(keywords, '')) LIKE ?
             OR LOWER(COALESCE(languages, '')) LIKE ?
             OR LOWER(COALESCE(frameworks, '')) LIKE ?
          ORDER BY id ASC
          """,
          (needle,) * 11,
      )
      matched_ids = [str(r[0]) for r in cur.fetchall() if r and r[0]]

    results: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for scar_id in matched_ids:
      if scar_id in seen:
        continue
      seen.add(scar_id)
      raw_row = select_scar_row_by_id(cur, scar_id)
      if raw_row is None:
        continue
      formatted = format_user_scar_json(raw_row)
      if _matches_user_filters(
          formatted,
          norm_category=norm_category,
          norm_lang=norm_lang,
          norm_lifecycle=norm_lifecycle,
          include_inactive=include_inactive,
      ):
        results.append(formatted)
    return results
  finally:
    conn.close()


def _build_upsert_record(
    payload: Mapping[str, Any],
    *,
    scar_id: str,
    source_label: str,
) -> Dict[str, Any]:
  """Convert a validated user JSON payload into an ``upsert_scar`` record dict."""
  domain = resolve_user_category(payload["category"])
  raw_langs = payload.get("languages")
  languages = (
      [str(x).strip().lower() for x in raw_langs if str(x).strip()]
      if isinstance(raw_langs, list) and raw_langs
      else ["universal"]
  )
  raw_phases = payload.get("workflow_phases")
  workflow_phases = (
      [str(x).strip() for x in raw_phases if str(x).strip()]
      if isinstance(raw_phases, list)
      else []
  )
  raw_targets = payload.get("mf_targets")
  explicit_mf_targets = (
      sorted({
          int(t)
          for t in raw_targets
          if not isinstance(t, bool) and isinstance(t, int) and t in TARGET_INT_TO_PHASE_LABEL
      })
      if isinstance(raw_targets, list) and raw_targets
      else []
  )
  if explicit_mf_targets and not workflow_phases:
    workflow_phases = [
        TARGET_INT_TO_PHASE_LABEL[t] for t in explicit_mf_targets
    ]
  if "keywords" in payload and isinstance(payload.get("keywords"), list):
    keywords: Optional[List[str]] = [
        str(x).strip() for x in payload["keywords"] if str(x).strip()
    ]
  else:
    keywords = None
  raw_frameworks = payload.get("frameworks")
  frameworks = (
      [str(x).strip() for x in raw_frameworks if str(x).strip()]
      if isinstance(raw_frameworks, list)
      else []
  )
  raw_diag = payload.get("diagnostic_codes")
  diagnostic_codes = (
      [str(x).strip() for x in raw_diag if str(x).strip()]
      if isinstance(raw_diag, list)
      else []
  )
  raw_active = payload.get("active")
  active_val = 1 if raw_active is None else int(raw_active)

  return {
      "id": scar_id,
      "title": str(payload["title"]).strip(),
      "category": domain,
      "category_slug": domain.lower(),
      "visibility": source_label,
      "mf_targets": explicit_mf_targets,
      "workflow_phases": workflow_phases,
      "applies_when": str(payload.get("applies_when") or "").strip(),
      "graduation_status": source_label,
      "wound": str(payload["wound"]).strip(),
      "trap": str(payload["trap"]).strip(),
      "circuit_breaker": str(payload.get("circuit_breaker") or "").strip(),
      "reflex": str(payload["reflex"]).strip(),
      "socratic_probe": str(payload["socratic_probe"]).strip(),
      "source": source_label,
      "keywords": keywords,
      "languages": languages,
      "frameworks": frameworks,
      "diagnostic_codes": diagnostic_codes,
      "license": normalize_provenance_field(payload.get("license"), "license"),
      "reference_source": normalize_provenance_field(
          payload.get("reference_source"), "reference_source"
      ),
      "reference_url": normalize_provenance_field(
          payload.get("reference_url"), "reference_url"
      ),
      "applies_versions": normalize_version_scope_field(
          payload.get("applies_versions"), "applies_versions"
      ),
      "superseded_in": normalize_version_scope_field(
          payload.get("superseded_in"), "superseded_in"
      ),
      "lifecycle": normalize_lifecycle(payload.get("lifecycle", LIFECYCLE_ACTIVE)),
      "enforced_by": normalize_enforced_by(payload.get("enforced_by")),
      "active": active_val,
      "vetted": 1,
  }


def _allocate_batch_id(
    db_path: str,
    domain: str,
    tier: str,
    reserved_ids: Set[str],
) -> str:
  """Allocate the next unused tier scar ID considering both SQLite and in-flight batch IDs."""
  blocked = _load_existing_ids_readonly(db_path) | {
      str(x).strip().upper() for x in reserved_ids if str(x).strip()
  }
  base_id = next_tier_scar_id(db_path, domain, tier=tier)
  if base_id.upper() not in blocked:
    return base_id
  scope_prefix = _TIER_SCOPE_PREFIXES[tier]
  prefix = f"SCAR-{scope_prefix}-{domain}"
  seq = 1
  while True:
    cand = f"{prefix}-{seq:04d}"
    if cand.upper() not in blocked:
      return cand
    seq += 1


class UserScarDatabaseManager:
  """Repository facade for managing user-local, project-local, and custom SQLite scar DBs.

  Resolves target tier paths via ``resolve_scar_locations()``, refuses writes to
  the bundled Tier 1 registry, keeps read operations strictly read-only without
  creating empty DB files, and delegates writes to ``lib/scars/indexing.py``.
  """

  def __init__(
      self,
      *,
      tier: str = "project",
      workspace_dir: Optional[str] = None,
      agent: Optional[str] = None,
      home_dir: Optional[str] = None,
      custom_db: Optional[str] = None,
      plugin_root: Optional[str] = None,
  ) -> None:
    """Initialize manager anchored to one target scar storage tier.

    Args:
      tier: Target tier (``project``, ``local``, ``user``, or ``custom``).
      workspace_dir: Optional project root directory (defaults to CWD for
        ``project`` tier).
      agent: Optional active agent override for user-wide DB resolution.
      home_dir: Optional home directory override for hermetic testing.
      custom_db: Required SQLite database path when ``tier == "custom"``.
      plugin_root: Optional Makeflow plugin root override.

    Raises:
      ValueError: If ``tier`` is unrecognized or required path arguments are
        missing or invalid.
    """
    cleaned_tier = str(tier or "project").strip().lower()
    if cleaned_tier not in _TIER_SOURCE_MAP:
      valid = ", ".join(sorted(_TIER_SOURCE_MAP.keys()))
      raise ValueError(
          f"Unsupported scar tier '{tier}'. Expected one of: {valid}."
      )
    self.tier: str = "project" if cleaned_tier == "local" else cleaned_tier
    self.source_label: str = _TIER_SOURCE_MAP[cleaned_tier]

    eff_workspace = (
        workspace_dir if workspace_dir is not None else safe_getcwd()
    )
    self.locations: ScarLocations = resolve_scar_locations(
        workspace_dir=eff_workspace,
        agent=agent,
        home_dir=home_dir,
        plugin_root=plugin_root,
        include_packs=False,
    )
    if self.tier == "project":
      if not self.locations.project_db:
        raise ValueError(
            "Cannot resolve project-local scar database without a workspace directory."
        )
      self.target_db: str = self.locations.project_db
    elif self.tier == "user":
      self.target_db = self.locations.user_db
    else:
      if not isinstance(custom_db, str) or not custom_db.strip() or "\x00" in custom_db:
        raise ValueError(
            "Tier 'custom' requires a non-empty --custom-db SQLite file path."
        )
      self.target_db = safe_abspath(
          expand_user_path(custom_db.strip(), home_dir=home_dir)
      )

  def ensure_writable(self) -> None:
    """Verify the target database is writable and not the bundled Tier 1 registry.

    Raises:
      ValueError: If ``target_db`` resolves to the bundled Tier 1 scars database.
    """
    if os.path.realpath(self.target_db) == os.path.realpath(
        self.locations.bundled_db
    ):
      raise ValueError(
          f"Refusing to mutate bundled Tier 1 scars database '{self.locations.bundled_db}'. "
          "Target --tier project, --tier user, or a separate --custom-db file instead."
      )

  def describe_paths(self) -> Dict[str, Any]:
    """Return resolved scar database paths, existence flags, and scar counts read-only.

    Returns:
      Structured path inventory dictionary without creating missing DB files.
    """
    entries: List[Dict[str, Any]] = []
    seen_real: Set[str] = set()
    ordered = (
        ("project", self.locations.project_db),
        ("user", self.locations.user_db),
        ("bundled", self.locations.bundled_db),
    )
    for label, path in ordered:
      if not path:
        continue
      real_key = os.path.realpath(path)
      seen_real.add(real_key)
      exists = os.path.isfile(path)
      entries.append({
          "tier": label,
          "path": path,
          "exists": exists,
          "scarCount": _count_scars_readonly(path) if exists else 0,
          "writable": label != "bundled",
      })
    for cfg_path in self.locations.databases:
      real_key = os.path.realpath(cfg_path)
      if real_key in seen_real:
        continue
      seen_real.add(real_key)
      exists = os.path.isfile(cfg_path)
      entries.append({
          "tier": "custom",
          "path": cfg_path,
          "exists": exists,
          "scarCount": _count_scars_readonly(cfg_path) if exists else 0,
          "writable": True,
      })
    return {
        "tier": self.tier,
        "targetDb": self.target_db,
        "projectDb": self.locations.project_db,
        "userDb": self.locations.user_db,
        "bundledDb": self.locations.bundled_db,
        "databases": entries,
    }

  def list_scars(
      self,
      *,
      query: Optional[str] = None,
      category: Optional[str] = None,
      language: Optional[str] = None,
      lifecycle: str = "all",
      include_inactive: bool = False,
  ) -> List[Dict[str, Any]]:
    """List scars in the target database strictly read-only.

    Args:
      query: Optional keyword or scar ID FTS5 search string.
      category: Optional domain code or alias filter.
      language: Optional language tag filter.
      lifecycle: Optional lifecycle filter (default ``"all"``).
      include_inactive: When True, include rows with ``active = 0``.

    Returns:
      List of canonical user scar JSON dictionaries (empty when DB is absent).
    """
    if not os.path.isfile(self.target_db):
      return []
    if query and str(query).strip():
      return _search_scars_readonly(
          self.target_db,
          str(query).strip(),
          category=category,
          language=language,
          lifecycle=lifecycle,
          include_inactive=include_inactive,
      )

    return _select_all_scars_readonly(
        self.target_db,
        category=category,
        language=language,
        lifecycle=lifecycle,
        include_inactive=include_inactive,
    )

  def get_scar(
      self,
      scar_id: str,
      *,
      include_lower_tiers: bool = False,
  ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Load one scar read-only from the target DB or optionally lower-precedence tiers.

    Args:
      scar_id: Canonical scar identifier.
      include_lower_tiers: When True, fall back to existing lower-precedence
        configured databases (including bundled Tier 1) if absent in target DB.

    Returns:
      Tuple ``(formatted_scar_dict, source_db_path)`` or ``(None, None)``.

    Raises:
      ValueError: If ``scar_id`` is malformed.
    """
    clean_id = validate_scar_id(scar_id)
    found = _select_scar_readonly(self.target_db, clean_id)
    if found is not None:
      return found, self.target_db

    if not include_lower_tiers:
      return None, None

    target_real = os.path.realpath(self.target_db)
    configured = list(self.locations.databases)
    target_idx: Optional[int] = None
    for idx, db_path in enumerate(configured):
      if os.path.realpath(db_path) == target_real:
        target_idx = idx
        break

    if target_idx is not None:
      lower_candidates = configured[target_idx + 1 :]
    else:
      lower_candidates = [self.locations.bundled_db]

    for db_path in lower_candidates:
      if not db_path or not os.path.isfile(db_path):
        continue
      if os.path.realpath(db_path) == target_real:
        continue
      lower = _select_scar_readonly(db_path, clean_id)
      if lower is not None:
        return lower, db_path
    return None, None

  def save_scar_payload(
      self,
      payload: Mapping[str, Any],
      *,
      expected_id: Optional[str] = None,
      allow_id_change: bool = False,
  ) -> Dict[str, Any]:
    """Validate and upsert one user-edited scar JSON object into ``target_db``.

    Args:
      payload: User-editable scar JSON dictionary.
      expected_id: Optional scar ID that must remain unchanged on ``edit``.
      allow_id_change: When True, permits changing ``id`` relative to
        ``expected_id``.

    Returns:
      Receipt dictionary from ``upsert_scar`` with ``id``, ``db_path``,
      ``category``, ``source``, ``lifecycle``, and ``updated``.

    Raises:
      ValueError: If targeting ``bundled_db`` or invalid path arguments.
      UserScarValidationError: If validation fails or ``expected_id`` mismatches.
    """
    self.ensure_writable()
    errors = validate_user_scar_payload(
        payload, require_id=expected_id is not None
    )
    if errors:
      raise UserScarValidationError(errors)

    raw_id = payload.get("id")
    if raw_id is not None and str(raw_id).strip():
      final_id = validate_scar_id(raw_id)
    else:
      domain = resolve_user_category(payload["category"])
      final_id = next_tier_scar_id(self.target_db, domain, tier=self.tier)

    if expected_id is not None:
      clean_expected = validate_scar_id(expected_id)
      if not allow_id_change and final_id != clean_expected:
        raise UserScarValidationError([
            f"Scar ID cannot be changed during edit (expected '{clean_expected}', got '{final_id}')."
        ])

    record = _build_upsert_record(
        payload, scar_id=final_id, source_label=self.source_label
    )
    return upsert_scar(
        self.target_db,
        record,
        preserve_explicit_targets=bool(record.get("mf_targets")),
    )

  def delete_scar(
      self,
      scar_id: str,
      *,
      vacuum: bool = False,
  ) -> Dict[str, Any]:
    """Delete one scar from ``target_db`` atomically and rebuild FTS5.

    Args:
      scar_id: Existing scar identifier to delete.
      vacuum: When True, runs ``VACUUM`` after deletion.

    Returns:
      Deletion receipt from ``delete_scar_from_db``.

    Raises:
      ValueError: If targeting ``bundled_db``, ``scar_id`` is invalid, or the
        scar or database does not exist.
    """
    self.ensure_writable()
    clean_id = validate_scar_id(scar_id)
    return delete_scar_from_db(self.target_db, clean_id, vacuum=vacuum)

  def export_scars(
      self,
      scar_id: Optional[str] = None,
      *,
      include_inactive: bool = True,
  ) -> List[Dict[str, Any]]:
    """Export one scar or all scars from ``target_db`` as canonical JSON dicts.

    Args:
      scar_id: Optional single scar ID to export.
      include_inactive: When True (default), include inactive scars.

    Returns:
      List of canonical user scar JSON dictionaries.

    Raises:
      ValueError: If ``scar_id`` is invalid or not found in ``target_db``.
    """
    if scar_id is not None:
      clean_id = validate_scar_id(scar_id)
      found = _select_scar_readonly(self.target_db, clean_id)
      if found is None:
        raise ValueError(
            f"Scar '{clean_id}' not found in '{self.target_db}'."
        )
      return [found]
    return _select_all_scars_readonly(
        self.target_db,
        lifecycle="all",
        include_inactive=include_inactive,
    )

  def import_scars(self, records: Sequence[Any]) -> Dict[str, Any]:
    """Validate and upsert a batch of scar JSON records atomically.

    Validates every record and checks for duplicate explicit IDs before opening
    or creating ``target_db`` so partial failures leave SQLite untouched.

    Args:
      records: Sequence of user scar JSON objects to validate and upsert.

    Returns:
      Summary dictionary with ``dbPath``, ``imported``, ``updated``, ``created``,
      and ``ids``.

    Raises:
      ValueError: If targeting ``bundled_db`` or ``records`` is empty.
      UserScarValidationError: If any record fails validation or duplicates an ID.
    """
    self.ensure_writable()
    if not records:
      raise ValueError("Import payload contains zero scar records.")

    validator = ScarCandidateValidator()
    all_errors: List[str] = []
    seen_explicit: Set[str] = set()
    for idx, item in enumerate(records, start=1):
      errs = validate_user_scar_payload(item, require_id=False, validator=validator)
      for err in errs:
        all_errors.append(f"Record {idx}: {err}")
      if isinstance(item, dict):
        raw_id = item.get("id")
        if isinstance(raw_id, str) and raw_id.strip():
          try:
            norm_id = validate_scar_id(raw_id)
            if norm_id in seen_explicit:
              all_errors.append(
                  f"Record {idx}: duplicate scar ID '{norm_id}' in import batch."
              )
            seen_explicit.add(norm_id)
          except ValueError:
            pass
    if all_errors:
      raise UserScarValidationError(all_errors)

    reserved_ids: Set[str] = (
        _load_existing_ids_readonly(self.target_db) | seen_explicit
    )
    prepared: List[Dict[str, Any]] = []
    for item in records:
      raw_id = item.get("id")
      if raw_id is not None and str(raw_id).strip():
        final_id = validate_scar_id(raw_id)
      else:
        domain = resolve_user_category(item["category"])
        final_id = _allocate_batch_id(
            self.target_db, domain, self.tier, reserved_ids
        )
        reserved_ids.add(final_id.upper())
      prepared.append(
          _build_upsert_record(
              item, scar_id=final_id, source_label=self.source_label
          )
      )

    parent_dir = os.path.dirname(self.target_db)
    if parent_dir:
      os.makedirs(parent_dir, exist_ok=True)
    conn = sqlite3.connect(self.target_db)
    try:
      conn.execute("PRAGMA foreign_keys = ON")
      has_fts5 = init_scars_db_schema(conn)
      cur = conn.cursor()
      created = 0
      updated = 0
      ids: List[str] = []
      cur.execute("BEGIN TRANSACTION")
      try:
        for rec in prepared:
          receipt = upsert_scar(
              self.target_db,
              rec,
              conn=conn,
              rebuild_fts=False,
              commit=False,
              preserve_explicit_targets=bool(rec.get("mf_targets")),
          )
          ids.append(receipt["id"])
          if receipt["updated"]:
            updated += 1
          else:
            created += 1
        if has_fts5:
          populate_scars_fts(cur)
        conn.commit()
      except Exception:
        if conn.in_transaction:
          conn.rollback()
        raise
      update_db_size_meta(conn, self.target_db)
      return {
          "dbPath": self.target_db,
          "imported": len(ids),
          "created": created,
          "updated": updated,
          "ids": ids,
      }
    finally:
      conn.close()


class EditorLauncher:
  """Resolves and invokes the user's preferred text editor without a shell.

  Resolves command priority ``--editor`` > ``$VISUAL`` > ``$EDITOR`` > OS
  default (``notepad`` on Windows, ``vi`` on POSIX) and accepts an injected
  ``runner`` callable for hermetic unit testing.
  """

  def __init__(
      self,
      editor: Optional[str] = None,
      *,
      env: Optional[Mapping[str, str]] = None,
      runner: Optional[Callable[[List[str]], int]] = None,
  ) -> None:
    """Initialize EditorLauncher with optional command override and test seam.

    Args:
      editor: Optional explicit editor command string (for example ``"code --wait"``).
      env: Optional environment mapping (defaults to ``os.environ``).
      runner: Optional callable receiving ``argv: List[str]`` and returning an
        integer exit status (used for hermetic tests).
    """
    self.editor = editor
    self.env: Mapping[str, str] = env if env is not None else os.environ
    self.runner = runner

  def resolve_command(self) -> List[str]:
    """Resolve the editor command into an explicit ``argv`` token list.

    Returns:
      Non-empty list of command arguments suitable for ``subprocess.run``.

    Raises:
      ValueError: If the configured editor string is malformed or tokenizes empty.
    """
    raw_cmd = ""
    for candidate in (
        self.editor,
        self.env.get("VISUAL"),
        self.env.get("EDITOR"),
    ):
      if isinstance(candidate, str) and candidate.strip():
        raw_cmd = candidate.strip()
        break
    if not raw_cmd:
      raw_cmd = "notepad" if os.name == "nt" else "vi"
    tokens = shlex.split(raw_cmd, posix=(os.name != "nt"))
    if not tokens:
      raise ValueError("Resolved editor command is empty.")
    return tokens

  def open(self, file_path: str) -> int:
    """Launch the resolved editor on ``file_path`` and return its exit code.

    Args:
      file_path: Absolute path to the temporary JSON file to edit.

    Returns:
      Integer process exit code returned by the editor.

    Raises:
      ValueError: If the editor binary cannot be found or command resolution fails.
    """
    argv = [*self.resolve_command(), file_path]
    if self.runner is not None:
      return int(self.runner(argv))
    try:
      proc = subprocess.run(argv, check=False, shell=False)
    except FileNotFoundError as exc:
      raise ValueError(
          f"Editor executable '{argv[0]}' not found. Set --editor, $VISUAL, or $EDITOR."
      ) from exc
    return int(proc.returncode)


@dataclass(frozen=True)
class EditorSessionResult:
  """Immutable outcome of an interactive pretty-printed JSON editor session.

  Attributes:
    status: One of ``"saved"``, ``"unchanged"``, ``"aborted"``, or ``"error"``.
    payload: Validated scar JSON dictionary when ``status == "saved"``, else None.
    errors: Tuple of actionable error messages when validation or editor failed.
  """

  status: str
  payload: Optional[Dict[str, Any]]
  errors: Tuple[str, ...] = ()


def _sanitize_temp_filename(filename: str) -> str:
  """Return a safe basename ending in ``.json`` for temporary editor files."""
  base = os.path.basename(str(filename or "scar.json").strip())
  if not base or base in (".", ".."):
    base = "scar.json"
  if not base.endswith(".json"):
    base = f"{base}.json"
  return base


def _prompt_reedit_choice(stdin: TextIO, stderr: TextIO) -> bool:
  """Prompt the user on TTY whether to re-edit or abort after validation errors."""
  while True:
    stderr.write("Validation failed. [r]e-edit or [a]bort? ")
    stderr.flush()
    line = stdin.readline()
    if not line:
      return False
    choice = line.strip().lower()
    if choice in ("r", "re-edit", "reedit"):
      return True
    if choice in ("a", "abort", "q", "quit"):
      return False
    stderr.write("Enter 'r' to re-edit or 'a' to abort.\n")


def edit_scar_in_editor(
    initial_payload: Mapping[str, Any],
    launcher: EditorLauncher,
    *,
    filename: str = "scar.json",
    require_id: bool = False,
    expected_id: Optional[str] = None,
    abort_if_unchanged: bool = True,
    is_tty: bool = False,
    stdin: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> EditorSessionResult:
  """Edit one scar via a pretty-printed temporary JSON file with validation recovery.

  Writes pretty-printed JSON inside ``tempfile.TemporaryDirectory()`` and closes
  the write handle before invoking ``launcher.open()`` (``SCAR-LANG-PYTHON-STORAGE-0002``).
  On JSON syntax or validation errors, prints diagnostics to ``stderr`` and
  prompts ``[r]e-edit`` or ``[a]bort`` when ``is_tty`` is True, preserving user
  edits across retries. Fails closed when ``is_tty`` is False.

  Args:
    initial_payload: Initial scar JSON mapping serialized into the temp file.
    launcher: ``EditorLauncher`` instance used to open the temp JSON file.
    filename: Suggested basename for the temp file inside ``TemporaryDirectory``.
    require_id: When True, require a non-empty valid ``id`` field.
    expected_id: Optional scar ID that must remain unchanged during edit.
    abort_if_unchanged: When True (default), return ``status="unchanged"`` if
      file text matches the initial pretty-printed JSON.
    is_tty: When True, offer interactive ``[r]e-edit / [a]bort`` recovery on
      validation failures.
    stdin: Input stream used for TTY prompts (defaults to ``sys.stdin``).
    stderr: Diagnostic stream used for errors and prompts (defaults to ``sys.stderr``).

  Returns:
    Frozen ``EditorSessionResult`` describing the session outcome.
  """
  in_stream = stdin if stdin is not None else sys.stdin
  err_stream = stderr if stderr is not None else sys.stderr
  safe_name = _sanitize_temp_filename(filename)
  initial_text = serialize_pretty_json(initial_payload)
  norm_expected_id = validate_scar_id(expected_id) if expected_id is not None else None

  with tempfile.TemporaryDirectory(prefix="makeflow_scar_edit_") as tmpdir:
    json_path = os.path.join(tmpdir, safe_name)
    with open(json_path, "w", encoding="utf-8") as fh:
      fh.write(initial_text)

    while True:
      exit_code = launcher.open(json_path)
      if exit_code != 0:
        msg = f"Editor exited with status {exit_code}; aborted without saving."
        err_stream.write(f"Error: {msg}\n")
        return EditorSessionResult(status="error", payload=None, errors=(msg,))

      if not os.path.isfile(json_path):
        msg = "Temporary JSON file was deleted; aborted without saving."
        err_stream.write(f"Error: {msg}\n")
        return EditorSessionResult(status="error", payload=None, errors=(msg,))

      with open(json_path, "r", encoding="utf-8") as fh:
        edited_text = fh.read()

      if abort_if_unchanged and edited_text == initial_text:
        return EditorSessionResult(status="unchanged", payload=None, errors=())

      errors: List[str] = []
      parsed: Any = None
      try:
        parsed = parse_strict_json(edited_text)
      except ValueError as exc:
        errors.append(str(exc))

      if not errors:
        errors.extend(
            validate_user_scar_payload(parsed, require_id=require_id)
        )
        if not errors and norm_expected_id is not None:
          raw_id = parsed.get("id")
          actual_id = validate_scar_id(raw_id)
          if actual_id != norm_expected_id:
            errors.append(
                f"Scar ID cannot be changed during edit (expected '{norm_expected_id}', got '{actual_id}')."
            )

      if not errors:
        return EditorSessionResult(status="saved", payload=parsed, errors=())

      err_stream.write("Validation errors:\n")
      for err in errors:
        err_stream.write(f"  - {err}\n")

      if not is_tty:
        return EditorSessionResult(
            status="error", payload=None, errors=tuple(errors)
        )

      if not _prompt_reedit_choice(in_stream, err_stream):
        return EditorSessionResult(
            status="aborted", payload=None, errors=tuple(errors)
        )


def _atomic_write_utf8(
    file_path: str,
    content: str,
    *,
    home_dir: Optional[str] = None,
) -> str:
  """Write UTF-8 text atomically within the target file's parent directory."""
  abs_path = safe_abspath(expand_user_path(file_path, home_dir=home_dir))
  parent = os.path.dirname(abs_path)
  if parent:
    os.makedirs(parent, exist_ok=True)
  tmp_fd, tmp_path = tempfile.mkstemp(
      dir=parent or ".", prefix=".tmp_manage_scars_", suffix=".tmp"
  )
  try:
    with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
      fh.write(content)
    os.replace(tmp_path, abs_path)
  except Exception:
    if os.path.exists(tmp_path):
      try:
        os.unlink(tmp_path)
      except OSError:
        pass
    raise
  return abs_path


def load_user_scar_json_file(
    file_path: str,
    *,
    home_dir: Optional[str] = None,
) -> List[Any]:
  """Load one or more scar JSON objects from ``file_path`` strictly per RFC 8259.

  Accepts a single scar JSON object, a JSON array of objects, or
  ``{"scars": [...]}``.

  Args:
    file_path: Path to the input JSON file.
    home_dir: Optional home directory override for tilde expansion.

  Returns:
    List of decoded candidate scar objects.

  Raises:
    ValueError: If the file cannot be read, JSON is invalid, or top-level
      structure is unsupported.
  """
  if not isinstance(file_path, str) or not file_path.strip():
    raise ValueError("Input JSON file path must be a non-empty string.")
  abs_path = safe_abspath(expand_user_path(file_path.strip(), home_dir=home_dir))
  if not os.path.isfile(abs_path):
    raise ValueError(f"JSON file not found: '{abs_path}'.")
  with open(abs_path, "r", encoding="utf-8") as fh:
    parsed = parse_strict_json(fh.read())
  if isinstance(parsed, dict):
    if "scars" in parsed and isinstance(parsed["scars"], list):
      return list(parsed["scars"])
    return [parsed]
  if isinstance(parsed, list):
    return list(parsed)
  raise ValueError(
      "JSON file must contain a scar object, an array of objects, or {'scars': [...]}."
  )


def _add_tier_args(parser: ScriptArgumentParser) -> None:
  """Register shared tier and path resolution arguments on subcommand parsers."""
  parser.add_argument(
      "--tier",
      choices=("project", "user", "custom"),
      default="project",
      help="Target scar database tier (default: project).",
  )
  parser.add_argument(
      "--workspace",
      default=None,
      help="Project root directory for project-local DB resolution.",
  )
  parser.add_argument(
      "--agent",
      default=None,
      help="Agent flavor override for user-local DB resolution.",
  )
  parser.add_argument(
      "--home",
      default=None,
      help="Home directory override.",
  )
  parser.add_argument(
      "--custom-db",
      default=None,
      help="Custom SQLite database path when --tier custom is selected.",
  )
  parser.add_argument(
      "--plugin-root",
      default=None,
      help="Optional Makeflow plugin root override.",
  )


def _format_list_table(scars: Sequence[Mapping[str, Any]]) -> str:
  """Render scars as a compact aligned plain-text table."""
  if not scars:
    return "No scars found.\n"
  headers = ("ID", "CATEGORY", "LIFECYCLE", "ACTIVE", "TITLE")
  rows = [
      (
          str(s.get("id") or ""),
          str(s.get("category") or ""),
          str(s.get("lifecycle") or ""),
          "yes" if int(s.get("active", 1)) == 1 else "no",
          str(s.get("title") or ""),
      )
      for s in scars
  ]
  widths = [
      max(len(headers[i]), max(len(r[i]) for r in rows))
      for i in range(len(headers) - 1)
  ]
  lines = [
      f"{headers[0]:<{widths[0]}}  {headers[1]:<{widths[1]}}  "
      f"{headers[2]:<{widths[2]}}  {headers[3]:<{widths[3]}}  {headers[4]}",
      f"{'-' * widths[0]}  {'-' * widths[1]}  {'-' * widths[2]}  "
      f"{'-' * widths[3]}  {'-' * len(headers[4])}",
  ]
  for r in rows:
    lines.append(
        f"{r[0]:<{widths[0]}}  {r[1]:<{widths[1]}}  "
        f"{r[2]:<{widths[2]}}  {r[3]:<{widths[3]}}  {r[4]}"
    )
  return "\n".join(lines) + "\n"


def _format_paths_text(info: Mapping[str, Any]) -> str:
  """Render resolved scar database paths as plain text."""
  lines = [
      f"Active tier: {info['tier']}",
      f"Target DB:   {info['targetDb']}",
      "",
      "Databases:",
  ]
  for item in info.get("databases", []):
    state = f"exists ({item['scarCount']} scars)" if item["exists"] else "missing"
    access = "writable" if item["writable"] else "read-only"
    lines.append(f"  - [{item['tier']}] {item['path']} ({state}, {access})")
  return "\n".join(lines) + "\n"


class ManageScarsScript(BaseScript):
  """BaseScript CLI for managing user-local and project-local SQLite scar databases."""

  def __init__(
      self,
      *,
      editor_runner: Optional[Callable[[List[str]], int]] = None,
      is_tty: Optional[bool] = None,
  ) -> None:
    """Initialize ManageScarsScript with optional injected test seams.

    Args:
      editor_runner: Optional callable injected into ``EditorLauncher`` for
        hermetic unit tests.
      is_tty: Optional explicit TTY flag overriding ``stdin.isatty()``.
    """
    super().__init__()
    self.editor_runner = editor_runner
    self.is_tty_override = is_tty
    self.parsed_args: Any = None

  def _is_interactive_tty(self) -> bool:
    """Return True when the active input stream is an interactive TTY."""
    if self.is_tty_override is not None:
      return bool(self.is_tty_override)
    isatty_fn = getattr(self.stdin, "isatty", None)
    return bool(callable(isatty_fn) and isatty_fn())

  def _build_parser(self) -> ScriptArgumentParser:
    """Construct the subcommand CLI parser."""
    parser = ScriptArgumentParser(
        prog="manage_scars.py",
        description=(
            "Manage scars in user-local, project-local, or custom SQLite scar "
            "databases via pretty-printed temporary JSON files in your editor."
        ),
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    paths_p = subparsers.add_parser(
        "paths",
        help="Show resolved project-local, user-local, custom, and bundled scar DB paths.",
    )
    _add_tier_args(paths_p)
    paths_p.add_argument(
        "--format",
        choices=("json", "text"),
        default="json",
        help="Output format (default: json).",
    )

    list_p = subparsers.add_parser(
        "list",
        help="List or search scars in the selected SQLite database.",
    )
    _add_tier_args(list_p)
    list_p.add_argument("--query", default=None, help="Optional FTS5 search query.")
    list_p.add_argument("--category", default=None, help="Optional domain category filter.")
    list_p.add_argument("--language", default=None, help="Optional language filter.")
    list_p.add_argument(
        "--lifecycle",
        default="all",
        help="Optional lifecycle filter (active, hybrid, automated, dormant, all).",
    )
    list_p.add_argument(
        "--include-inactive",
        action="store_true",
        help="Include rows with active = 0.",
    )
    list_p.add_argument(
        "--format",
        choices=("table", "json"),
        default="table",
        help="Output format (default: table).",
    )

    show_p = subparsers.add_parser(
        "show",
        help="Print one scar as pretty-printed canonical JSON.",
    )
    show_p.add_argument("scar_id", help="Canonical scar identifier to display.")
    _add_tier_args(show_p)
    show_p.add_argument(
        "--include-lower-tiers",
        action="store_true",
        help="Fall back to lower-precedence configured databases when absent.",
    )

    add_p = subparsers.add_parser(
        "add",
        help="Create a new scar in your editor (or from a JSON file) and save to SQLite.",
    )
    _add_tier_args(add_p)
    add_p.add_argument(
        "--category",
        default="ARCH",
        help="Initial canonical domain category for the template (default: ARCH).",
    )
    add_p.add_argument(
        "--id",
        dest="scar_id",
        default=None,
        help="Optional explicit scar ID instead of auto-allocating.",
    )
    add_p.add_argument(
        "--language",
        dest="languages",
        action="append",
        default=None,
        help="Repeatable initial language tag (default: universal).",
    )
    add_p.add_argument(
        "--editor",
        default=None,
        help="Explicit editor command overriding $VISUAL and $EDITOR.",
    )
    add_p.add_argument(
        "--from-file",
        default=None,
        help="Optional path to a JSON file to validate and save without opening an editor.",
    )

    edit_p = subparsers.add_parser(
        "edit",
        help="Edit an existing scar in your editor via a pretty-printed temporary JSON file.",
    )
    edit_p.add_argument("scar_id", help="Canonical scar identifier to edit.")
    _add_tier_args(edit_p)
    edit_p.add_argument(
        "--override",
        action="store_true",
        help="Copy from a lower-precedence database (including bundled Tier 1) to override locally.",
    )
    edit_p.add_argument(
        "--editor",
        default=None,
        help="Explicit editor command overriding $VISUAL and $EDITOR.",
    )
    edit_p.add_argument(
        "--from-file",
        default=None,
        help="Optional path to a replacement JSON file to validate and save without opening an editor.",
    )

    delete_p = subparsers.add_parser(
        "delete",
        help="Delete a scar from the selected SQLite database and rebuild FTS5.",
    )
    delete_p.add_argument("scar_id", help="Canonical scar identifier to delete.")
    _add_tier_args(delete_p)
    delete_p.add_argument(
        "--yes",
        action="store_true",
        help="Confirm deletion without an interactive prompt (required in non-TTY mode).",
    )
    delete_p.add_argument(
        "--vacuum",
        action="store_true",
        help="Run SQLite VACUUM after deleting the scar.",
    )

    validate_p = subparsers.add_parser(
        "validate",
        help="Validate one or more scar JSON records from a file without modifying SQLite.",
    )
    validate_p.add_argument("input_file", help="Path to JSON file to validate.")

    export_p = subparsers.add_parser(
        "export",
        help="Export one scar or all scars from the selected database as pretty-printed JSON.",
    )
    _add_tier_args(export_p)
    export_p.add_argument(
        "--id",
        dest="scar_id",
        default=None,
        help="Optional single scar ID to export.",
    )
    export_p.add_argument(
        "--output",
        default=None,
        help="Optional output file path (writes to stdout when omitted).",
    )
    export_p.add_argument(
        "--exclude-inactive",
        action="store_true",
        help="Omit rows with active = 0 from full database exports.",
    )

    import_p = subparsers.add_parser(
        "import",
        help="Validate and atomically import one or more scars from a JSON file.",
    )
    import_p.add_argument("input_file", help="Path to JSON file to import.")
    _add_tier_args(import_p)

    return parser

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parse CLI arguments using ``ScriptArgumentParser``.

    Args:
      args: Optional list of CLI argument strings.
    """
    super().parse_args(args)
    self.parsed_args = self._build_parser().parse_args(self.raw_args)

  def _make_manager(self) -> UserScarDatabaseManager:
    """Construct a ``UserScarDatabaseManager`` from parsed CLI arguments."""
    ns = self.parsed_args
    return UserScarDatabaseManager(
        tier=ns.tier,
        workspace_dir=ns.workspace,
        agent=ns.agent,
        home_dir=ns.home,
        custom_db=ns.custom_db,
        plugin_root=ns.plugin_root,
    )

  def _handle_paths(self) -> int:
    """Execute the ``paths`` subcommand."""
    info = self._make_manager().describe_paths()
    if self.parsed_args.format == "text":
      self.stdout.write(_format_paths_text(info))
    else:
      self.stdout.write(serialize_pretty_json(info))
    return 0

  def _handle_list(self) -> int:
    """Execute the ``list`` subcommand."""
    ns = self.parsed_args
    mgr = self._make_manager()
    scars = mgr.list_scars(
        query=ns.query,
        category=ns.category,
        language=ns.language,
        lifecycle=ns.lifecycle,
        include_inactive=bool(ns.include_inactive),
    )
    if ns.format == "json":
      self.stdout.write(
          serialize_pretty_json({
              "tier": mgr.tier,
              "dbPath": mgr.target_db,
              "count": len(scars),
              "scars": scars,
          })
      )
    else:
      self.stdout.write(_format_list_table(scars))
    return 0

  def _handle_show(self) -> int:
    """Execute the ``show`` subcommand."""
    ns = self.parsed_args
    mgr = self._make_manager()
    found, _ = mgr.get_scar(
        ns.scar_id, include_lower_tiers=bool(ns.include_lower_tiers)
    )
    if found is None:
      self.stderr.write(
          f"Error: Scar '{validate_scar_id(ns.scar_id)}' not found in '{mgr.target_db}'.\n"
      )
      return 1
    self.stdout.write(serialize_pretty_json(found))
    return 0

  def _handle_add(self) -> int:
    """Execute the ``add`` subcommand."""
    ns = self.parsed_args
    mgr = self._make_manager()
    mgr.ensure_writable()
    if ns.from_file:
      records = load_user_scar_json_file(ns.from_file, home_dir=ns.home)
      if len(records) != 1:
        self.stderr.write(
            "Error: --from-file on 'add' must contain exactly one scar JSON object.\n"
        )
        return 1
      payload = records[0]
      if ns.scar_id and isinstance(payload, dict) and not payload.get("id"):
        payload = dict(payload)
        payload["id"] = ns.scar_id
      receipt = mgr.save_scar_payload(payload)
      self.stdout.write(serialize_pretty_json(receipt))
      return 0

    template = build_new_scar_template(
        category=ns.category,
        scar_id=ns.scar_id,
        languages=ns.languages,
    )
    launcher = EditorLauncher(editor=ns.editor, runner=self.editor_runner)
    result = edit_scar_in_editor(
        template,
        launcher,
        filename=f"{ns.scar_id or 'new_scar'}.json",
        require_id=False,
        abort_if_unchanged=True,
        is_tty=self._is_interactive_tty(),
        stdin=self.stdin,
        stderr=self.stderr,
    )
    if result.status == "unchanged":
      self.stderr.write("No changes made; aborted without saving.\n")
      return 0
    if result.status != "saved" or result.payload is None:
      return 1
    receipt = mgr.save_scar_payload(result.payload)
    self.stdout.write(serialize_pretty_json(receipt))
    return 0

  def _handle_edit(self) -> int:
    """Execute the ``edit`` subcommand."""
    ns = self.parsed_args
    mgr = self._make_manager()
    mgr.ensure_writable()
    clean_id = validate_scar_id(ns.scar_id)

    found, source_db = mgr.get_scar(
        clean_id, include_lower_tiers=bool(ns.override)
    )
    if found is None:
      lower_match, _ = (
          (None, None)
          if ns.override
          else mgr.get_scar(clean_id, include_lower_tiers=True)
      )
      if lower_match is not None:
        self.stderr.write(
            f"Error: Scar '{clean_id}' not found in '{mgr.target_db}'. "
            "Pass --override to copy it from a lower-precedence database and edit locally.\n"
        )
      else:
        self.stderr.write(
            f"Error: Scar '{clean_id}' not found in '{mgr.target_db}'.\n"
        )
      return 1

    if ns.from_file:
      records = load_user_scar_json_file(ns.from_file, home_dir=ns.home)
      if len(records) != 1:
        self.stderr.write(
            "Error: --from-file on 'edit' must contain exactly one scar JSON object.\n"
        )
        return 1
      receipt = mgr.save_scar_payload(records[0], expected_id=clean_id)
      self.stdout.write(serialize_pretty_json(receipt))
      return 0

    if source_db and os.path.realpath(source_db) != os.path.realpath(mgr.target_db):
      self.stderr.write(
          f"Copying '{clean_id}' from '{source_db}' to override in '{mgr.target_db}'.\n"
      )
    launcher = EditorLauncher(editor=ns.editor, runner=self.editor_runner)
    result = edit_scar_in_editor(
        found,
        launcher,
        filename=f"{clean_id}.json",
        require_id=True,
        expected_id=clean_id,
        abort_if_unchanged=True,
        is_tty=self._is_interactive_tty(),
        stdin=self.stdin,
        stderr=self.stderr,
    )
    if result.status == "unchanged":
      self.stderr.write("No changes made; aborted without saving.\n")
      return 0
    if result.status != "saved" or result.payload is None:
      return 1
    receipt = mgr.save_scar_payload(result.payload, expected_id=clean_id)
    self.stdout.write(serialize_pretty_json(receipt))
    return 0

  def _handle_delete(self) -> int:
    """Execute the ``delete`` subcommand."""
    ns = self.parsed_args
    mgr = self._make_manager()
    mgr.ensure_writable()
    clean_id = validate_scar_id(ns.scar_id)

    if not ns.yes:
      if not self._is_interactive_tty():
        self.stderr.write(
            f"Error: Deleting '{clean_id}' in non-interactive mode requires --yes.\n"
        )
        return 1
      self.stderr.write(
          f"Delete scar '{clean_id}' from '{mgr.target_db}'? [y/N]: "
      )
      self.stderr.flush()
      answer = self.stdin.readline().strip().lower()
      if answer not in ("y", "yes"):
        self.stderr.write("Deletion aborted.\n")
        return 0

    receipt = mgr.delete_scar(clean_id, vacuum=bool(ns.vacuum))
    self.stdout.write(serialize_pretty_json(receipt))
    return 0

  def _handle_validate(self) -> int:
    """Execute the ``validate`` subcommand strictly read-only."""
    records = load_user_scar_json_file(self.parsed_args.input_file)
    validator = ScarCandidateValidator()
    errors: List[str] = []
    seen_ids: Set[str] = set()
    for idx, item in enumerate(records, start=1):
      for err in validate_user_scar_payload(
          item, require_id=False, validator=validator
      ):
        errors.append(f"Record {idx}: {err}")
      if isinstance(item, dict):
        raw_id = item.get("id")
        if isinstance(raw_id, str) and raw_id.strip():
          try:
            norm_id = validate_scar_id(raw_id)
            if norm_id in seen_ids:
              errors.append(
                  f"Record {idx}: duplicate scar ID '{norm_id}' in file."
              )
            seen_ids.add(norm_id)
          except ValueError:
            pass
    report = {
        "valid": len(errors) == 0,
        "checked": len(records),
        "errors": errors,
    }
    self.stdout.write(serialize_pretty_json(report))
    return 0 if report["valid"] else 1

  def _handle_export(self) -> int:
    """Execute the ``export`` subcommand."""
    ns = self.parsed_args
    mgr = self._make_manager()
    scars = mgr.export_scars(
        scar_id=ns.scar_id,
        include_inactive=not bool(ns.exclude_inactive),
    )
    payload: Any = scars[0] if ns.scar_id is not None else {"scars": scars}
    rendered = serialize_pretty_json(payload)
    if ns.output:
      out_path = _atomic_write_utf8(ns.output, rendered, home_dir=ns.home)
      self.stdout.write(
          serialize_pretty_json({
              "exported": len(scars),
              "outputPath": out_path,
          })
      )
    else:
      self.stdout.write(rendered)
    return 0

  def _handle_import(self) -> int:
    """Execute the ``import`` subcommand."""
    ns = self.parsed_args
    mgr = self._make_manager()
    records = load_user_scar_json_file(ns.input_file, home_dir=ns.home)
    receipt = mgr.import_scars(records)
    self.stdout.write(serialize_pretty_json(receipt))
    return 0

  def run(self) -> int:
    """Dispatch the selected subcommand and return its exit code.

    Returns:
      Zero on success, non-zero on validation or operational errors.
    """
    handlers: Dict[str, Callable[[], int]] = {
        "paths": self._handle_paths,
        "list": self._handle_list,
        "show": self._handle_show,
        "add": self._handle_add,
        "edit": self._handle_edit,
        "delete": self._handle_delete,
        "validate": self._handle_validate,
        "export": self._handle_export,
        "import": self._handle_import,
    }
    return handlers[self.parsed_args.subcommand]()

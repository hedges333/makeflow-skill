"""Deterministic CLI library for interactive synthetic scar maintenance (GH-357).

Provides ``MaintainScarsScript`` (``BaseScript`` Template Method) with four
subcommands for maintainer ``agy`` sessions on ``skills/makeflow/data/scars_registry.db``:

- ``pending``: Lists counts, ``needs_reconciliation`` (changed upstream overrides),
  ``needs_processing`` (unprocessed or probe-missing scars), and
  ``unvetted_complete`` rows as structured JSON.
- ``validate``: Validates candidate JSON records against Simple English rules,
  raw-span parity (for non-overrides), ``socratic_probe`` rules, happy-path
  ``keywords``, curation invariants, and immutable upstream column guards.
- ``save``: Re-validates atomically, commits mutable columns only, enriches
  metadata, rebuilds ``scars_fts``, vacuums (unless ``--no-vacuum``), and
  updates ``meta.db_size_bytes``.
- ``finalize``: Re-enriches rows, rebuilds ``scars_fts``, vacuums, updates
  ``meta.db_size_bytes``, and prints status counts as JSON.
"""

import argparse
import json
import os
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Tuple
import urllib.parse

from lib.base_script import BaseScript, ScriptArgumentParser
from lib.scar_candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars_db import (
    count_scar_pipeline_status,
    enrich_scars_cursor,
    init_scars_db_schema,
    populate_scars_fts,
    resolve_scars_db_path,
    select_scar_row_by_id,
    select_scars_needing_processing,
    select_scars_needing_reconciliation,
    select_unvetted_complete_scars,
    update_db_size_meta,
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
        "active",
        "vetted",
        "override",
        "override_notes",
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
    if errors:
      return None, errors
    return {
        "id": scar_id,
        "ignore_only": True,
        "active": 0,
        "vetted": 1,
        "override": 0,
        "override_notes": None,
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

  if errors:
    return None, errors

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
      "active": 1,
      "vetted": vetted,
      "override": override,
      "override_notes": cleaned_notes if override == 1 else None,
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
        help="Enrich metadata, rebuild scars_fts, vacuum, and update meta.db_size_bytes.",
    )
    finalize_p.add_argument(
        "--db-path",
        default=None,
        help="Optional path to SQLite scars registry database.",
    )

    parsed = parser.parse_args(self.raw_args)
    self.command = parsed.command
    self.db_path = resolve_scars_db_path(db_path=parsed.db_path)
    self.input_path = getattr(parsed, "input", None)
    self.mode = getattr(parsed, "mode", "all")
    self.limit = getattr(parsed, "limit", None)
    self.no_vacuum = bool(getattr(parsed, "no_vacuum", False))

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
          "count": 0,
          "errors": errors,
      }
      self.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
      return 1

    saved_ids: List[str] = []
    cur.execute("BEGIN TRANSACTION")
    try:
      for upd in updates:
        scar_id = upd["id"]
        if upd["ignore_only"]:
          cur.execute(
              """
              UPDATE scars
              SET active = 0,
                  vetted = 1,
                  override = 0,
                  override_notes = NULL
              WHERE id = ?
              """,
              (scar_id,),
          )
        elif upd["keywords"] is not None:
          cur.execute(
              """
              UPDATE scars
              SET wound = ?,
                  trap = ?,
                  circuit_breaker = ?,
                  reflex = ?,
                  socratic_probe = ?,
                  keywords = ?,
                  active = ?,
                  vetted = ?,
                  override = ?,
                  override_notes = ?
              WHERE id = ?
              """,
              (
                  upd["wound"],
                  upd["trap"],
                  upd["circuit_breaker"],
                  upd["reflex"],
                  upd["socratic_probe"],
                  json.dumps(upd["keywords"]),
                  upd["active"],
                  upd["vetted"],
                  upd["override"],
                  upd["override_notes"],
                  scar_id,
              ),
          )
        else:
          cur.execute(
              """
              UPDATE scars
              SET wound = ?,
                  trap = ?,
                  circuit_breaker = ?,
                  reflex = ?,
                  socratic_probe = ?,
                  active = ?,
                  vetted = ?,
                  override = ?,
                  override_notes = ?
              WHERE id = ?
              """,
              (
                  upd["wound"],
                  upd["trap"],
                  upd["circuit_breaker"],
                  upd["reflex"],
                  upd["socratic_probe"],
                  upd["active"],
                  upd["vetted"],
                  upd["override"],
                  upd["override_notes"],
                  scar_id,
              ),
          )
        saved_ids.append(scar_id)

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
    """Enrich all scars, rebuild FTS5, vacuum, and update meta.db_size_bytes."""
    cur.execute("BEGIN TRANSACTION")
    try:
      enriched_count = enrich_scars_cursor(cur)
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
        "enriched": enriched_count,
        "db_size_bytes": db_size,
        "counts": counts,
    }
    self.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0

  def run(self) -> int:
    """Execute the requested maintainer subcommand against SQLite.

    Opens the SQLite file in read-only URI mode for ``pending`` and
    ``validate`` so inspection and validation never mutate the database.

    Returns:
      Process exit code (0 on success, 1 on missing DB or validation/IO error).
    """
    if not os.path.isfile(self.db_path):
      self.stderr.write(
          f"Error: Scars database not found at '{self.db_path}'.\n"
      )
      return 1

    if self.command in ("pending", "validate"):
      ro_uri = f"file:{urllib.parse.quote(self.db_path, safe='/')}?mode=ro"
      try:
        self.conn = sqlite3.connect(ro_uri, uri=True)
        cur = self.conn.cursor()
        if self.command == "pending":
          return self._handle_pending(cur)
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

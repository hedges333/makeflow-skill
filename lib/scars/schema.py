"""SQLite schema DDL, migrations, raw-hash digest, and tier ID allocation (GH-317).

Owns canonical ``scars`` column definitions, pipeline SQL predicates, FTS5
table creation and rebuild helpers, curation-column migrations, raw-hash
backfills, and collision-free tier-scoped scar ID allocation.
"""

import hashlib
import json
import os
import re
import sqlite3
from typing import Any, Dict, Optional, Set, Tuple

from lib.config.normalizers import expand_user_path
from lib.scars.ontology import normalize_domain_category

DEFAULT_REGISTRY_URL = "https://syntheticscars.org/registry.json"
RAW_HASH_VERSION = "4fields-v1"

_CURATION_COLUMN_DEFS: Tuple[Tuple[str, str], ...] = (
    ("active", "INTEGER NOT NULL DEFAULT 1"),
    ("vetted", "INTEGER NOT NULL DEFAULT 0"),
    ("override", "INTEGER NOT NULL DEFAULT 0"),
    ("override_notes", "TEXT"),
)

_SCARS_COLUMN_DEFS: Tuple[Tuple[str, str], ...] = (
    ("id", "TEXT NOT NULL PRIMARY KEY"),
    ("ss_id", "TEXT"),
    ("title", "TEXT"),
    ("category", "TEXT"),
    ("category_slug", "TEXT"),
    ("visibility", "TEXT"),
    ("workflow_phases", "TEXT"),
    ("ss_targets", "TEXT"),
    ("mf_targets", "TEXT"),
    ("applies_when", "TEXT"),
    ("graduation_status", "TEXT"),
    ("raw_wound", "TEXT"),
    ("raw_trap", "TEXT"),
    ("raw_circuit_breaker", "TEXT"),
    ("raw_reflex", "TEXT"),
    ("raw_hash", "TEXT"),
    ("wound", "TEXT"),
    ("trap", "TEXT"),
    ("circuit_breaker", "TEXT"),
    ("reflex", "TEXT"),
    ("socratic_probe", "TEXT"),
    ("source", "TEXT DEFAULT 'upstream'"),
    ("original_id", "TEXT"),
    ("keywords", "TEXT"),
    ("languages", "TEXT"),
    ("frameworks", "TEXT"),
    ("diagnostic_codes", "TEXT"),
    *_CURATION_COLUMN_DEFS,
)

_SIMPLE_ENGLISH_COMPLETE_SQL = (
    "wound IS NOT NULL AND TRIM(wound) != '' "
    "AND trap IS NOT NULL AND TRIM(trap) != '' "
    "AND reflex IS NOT NULL AND TRIM(reflex) != '' "
    "AND (COALESCE(override, 0) = 1 "
    "OR raw_circuit_breaker IS NULL "
    "OR TRIM(raw_circuit_breaker) = '' "
    "OR (circuit_breaker IS NOT NULL AND TRIM(circuit_breaker) != ''))"
)

_NEEDS_IMPORTER_SQL = (
    "(wound IS NULL OR TRIM(wound) = '' "
    "OR trap IS NULL OR TRIM(trap) = '' "
    "OR reflex IS NULL OR TRIM(reflex) = '' "
    "OR (raw_circuit_breaker IS NOT NULL "
    "AND TRIM(raw_circuit_breaker) != '' "
    "AND (circuit_breaker IS NULL OR TRIM(circuit_breaker) = ''))) "
    "AND COALESCE(active, 1) = 1 AND COALESCE(override, 0) = 0"
)

_NEEDS_PROBE_WRITER_SQL = (
    f"({_SIMPLE_ENGLISH_COMPLETE_SQL}) "
    "AND (socratic_probe IS NULL OR TRIM(socratic_probe) = '') "
    "AND COALESCE(active, 1) = 1 AND COALESCE(override, 0) = 0"
)

_COMPLETE_SCAR_SQL = (
    f"({_SIMPLE_ENGLISH_COMPLETE_SQL}) "
    "AND socratic_probe IS NOT NULL AND TRIM(socratic_probe) != ''"
)

_NEEDS_PROCESSING_SQL = (
    f"(({_NEEDS_IMPORTER_SQL}) OR ({_NEEDS_PROBE_WRITER_SQL}))"
)

_NEEDS_RECONCILIATION_SQL = (
    "COALESCE(active, 1) = 1 "
    "AND COALESCE(override, 0) = 1 "
    "AND COALESCE(vetted, 0) = 0"
)

_UNVETTED_COMPLETE_SQL = (
    f"({_COMPLETE_SCAR_SQL}) "
    "AND COALESCE(active, 1) = 1 "
    "AND COALESCE(override, 0) = 0 "
    "AND COALESCE(vetted, 0) = 0"
)

_TIER_SCOPE_PREFIXES: Dict[str, str] = {
    "project": "LOCAL",
    "local": "LOCAL",
    "user": "USER",
    "custom": "CUSTOM",
}


def compute_raw_fields_hash(
    raw_wound: Any,
    raw_trap: Any,
    raw_circuit_breaker: Any,
    raw_reflex: Any,
) -> str:
  """Computes a deterministic SHA-256 digest over the four raw prose fields.

  Args:
    raw_wound: Raw upstream wound text.
    raw_trap: Raw upstream trap text.
    raw_circuit_breaker: Raw upstream circuit breaker text.
    raw_reflex: Raw upstream reflex text.

  Returns:
    Hex-encoded SHA-256 digest of the canonical 4-field JSON list.
  """
  canonical = json.dumps(
      [
          str(raw_wound or ""),
          str(raw_trap or ""),
          str(raw_circuit_breaker or ""),
          str(raw_reflex or ""),
      ],
      ensure_ascii=False,
      separators=(",", ":"),
  )
  return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def next_tier_scar_id(
    db_path: str,
    category: str,
    tier: str = "project",
) -> str:
  """Allocates the next unused tier-scoped 4-digit scar ID in ``db_path``.

  Reads existing ``scars.id`` values when ``db_path`` exists without creating
  an empty database file on disk.

  Args:
    db_path: Filesystem path to the target SQLite scars database.
    category: Canonical domain category code or prose alias.
    tier: Storage tier name (``project``, ``local``, ``user``, or ``custom``).

  Returns:
    Unique scar identifier such as ``SCAR-LOCAL-DATA-0001``.

  Raises:
    ValueError: If ``tier`` is unrecognized.
  """
  cleaned_tier = str(tier or "project").strip().lower()
  if cleaned_tier not in _TIER_SCOPE_PREFIXES:
    valid = ", ".join(sorted(_TIER_SCOPE_PREFIXES.keys()))
    raise ValueError(
        f"Unsupported scar tier '{tier}'. Expected one of: {valid}."
    )
  scope_prefix = _TIER_SCOPE_PREFIXES[cleaned_tier]
  domain = normalize_domain_category(category)
  prefix = f"SCAR-{scope_prefix}-{domain}"

  existing: Set[str] = set()
  norm_db_path = (
      os.path.abspath(expand_user_path(db_path))
      if db_path and db_path.strip()
      else ""
  )
  if norm_db_path and os.path.isfile(norm_db_path):
    conn = None
    try:
      conn = sqlite3.connect(norm_db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
      )
      if cur.fetchone():
        cur.execute("SELECT id FROM scars WHERE id IS NOT NULL")
        existing = {
            str(r[0]).strip().upper()
            for r in cur.fetchall()
            if r and str(r[0]).strip()
        }
    except sqlite3.Error:
      existing = set()
    finally:
      if conn:
        conn.close()

  seq = 1
  while True:
    candidate = f"{prefix}-{seq:04d}"
    if candidate.upper() not in existing:
      return candidate
    seq += 1


def _serialize_json_list_field(
    raw_value: Any, default_none: bool = False
) -> Optional[str]:
  """Serializes a list or JSON string field for SQLite storage."""
  if raw_value is None:
    return None if default_none else "[]"
  if isinstance(raw_value, str):
    stripped = raw_value.strip()
    if not stripped:
      return None if default_none else "[]"
    try:
      parsed = json.loads(stripped)
      if isinstance(parsed, list):
        return json.dumps(parsed)
    except (json.JSONDecodeError, ValueError, TypeError):
      pass
    return json.dumps([stripped])
  if isinstance(raw_value, (list, tuple)):
    return json.dumps(list(raw_value))
  return None if default_none else "[]"


def populate_scars_fts(cur: sqlite3.Cursor) -> None:
  """Rebuilds ``scars_fts`` from ``scars`` rows and optimizes the FTS5 index.

  Args:
    cur: Open SQLite cursor on a connection with an initialized ``scars_fts`` table.
  """
  cur.execute("DELETE FROM scars_fts")
  cur.execute(
      """
      INSERT INTO scars_fts (
          id, ss_id, title, category, applies_when,
          wound, trap, reflex, socratic_probe,
          keywords, languages, frameworks, diagnostic_codes, workflow_phases,
          source, original_id
      )
      SELECT
          id,
          COALESCE(ss_id, ''),
          title,
          category,
          applies_when,
          COALESCE(wound, raw_wound, ''),
          COALESCE(trap, raw_trap, ''),
          COALESCE(reflex, raw_reflex, ''),
          COALESCE(socratic_probe, ''),
          COALESCE(keywords, '[]'),
          COALESCE(languages, '[]'),
          COALESCE(frameworks, '[]'),
          COALESCE(diagnostic_codes, '[]'),
          COALESCE(workflow_phases, '[]'),
          source,
          COALESCE(original_id, '')
      FROM scars
      """
  )
  cur.execute("INSERT INTO scars_fts(scars_fts) VALUES('optimize')")


def _rebuild_scars_not_null_table(
    cur: sqlite3.Cursor, existing_cols: Set[str]
) -> None:
  """Atomically rebuilds legacy ``scars`` table so ``id`` enforces ``NOT NULL``."""
  col_defs_sql = ",\n            ".join(
      f"{col_name} {col_def}" for col_name, col_def in _SCARS_COLUMN_DEFS
  )
  cur.execute("DROP TABLE IF EXISTS scars__rebuild_tmp")
  cur.execute(
      f"CREATE TABLE scars__rebuild_tmp (\n            {col_defs_sql}\n        )"
  )
  copy_cols = [
      col_name
      for col_name, _ in _SCARS_COLUMN_DEFS
      if col_name in existing_cols
  ]
  copy_cols_sql = ", ".join(copy_cols)
  cur.execute(
      f"INSERT INTO scars__rebuild_tmp ({copy_cols_sql}) "
      f"SELECT {copy_cols_sql} FROM scars WHERE id IS NOT NULL AND TRIM(id) != ''"
  )
  cur.execute("DROP TABLE scars")
  cur.execute("ALTER TABLE scars__rebuild_tmp RENAME TO scars")


def _migrate_missing_curation_columns(conn: sqlite3.Connection) -> bool:
  """Adds missing curation columns to a legacy ``scars`` table in place."""
  try:
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(scars)")
    existing_cols = {r[1] for r in cur.fetchall()}
    added = False
    for col_name, col_def in _CURATION_COLUMN_DEFS:
      if col_name not in existing_cols:
        cur.execute(f"ALTER TABLE scars ADD COLUMN {col_name} {col_def}")
        added = True
    if added:
      conn.commit()
    return added
  except sqlite3.OperationalError:
    return False


def init_scars_db_schema(conn: sqlite3.Connection) -> bool:
  """Initializes ``meta``, ``scars``, indexes, and ``scars_fts`` virtual table.

  Args:
    conn: Open SQLite connection to initialize or migrate in place.

  Returns:
    True when FTS5 virtual table support is available and initialized.
  """
  cur = conn.cursor()
  cur.execute(
      """
      CREATE TABLE IF NOT EXISTS meta (
          key TEXT PRIMARY KEY,
          value TEXT
      )
      """
  )
  col_defs_sql = ",\n            ".join(
      f"{col_name} {col_def}" for col_name, col_def in _SCARS_COLUMN_DEFS
  )
  cur.execute(
      f"""
      CREATE TABLE IF NOT EXISTS scars (
          {col_defs_sql}
      )
      """
  )

  cur.execute("PRAGMA table_info(scars)")
  table_info = cur.fetchall()
  existing_cols = {r[1] for r in table_info}
  id_info = next((r for r in table_info if r[1] == "id"), None)
  if id_info is not None and int(id_info[3] or 0) == 0:
    _rebuild_scars_not_null_table(cur, existing_cols)
    cur.execute("PRAGMA table_info(scars)")
    existing_cols = {r[1] for r in cur.fetchall()}

  for col_name, col_def in _SCARS_COLUMN_DEFS[1:]:
    if col_name not in existing_cols:
      cur.execute(f"ALTER TABLE scars ADD COLUMN {col_name} {col_def}")

  cur.execute(
      "CREATE UNIQUE INDEX IF NOT EXISTS idx_scars_ss_id "
      "ON scars(ss_id) WHERE ss_id IS NOT NULL"
  )

  cur.execute(
      """
      UPDATE scars
      SET raw_wound = COALESCE(raw_wound, wound),
          raw_trap = COALESCE(raw_trap, trap),
          raw_circuit_breaker = COALESCE(raw_circuit_breaker, circuit_breaker),
          raw_reflex = COALESCE(raw_reflex, reflex)
      WHERE raw_wound IS NULL
      """
  )

  has_fts5 = False
  try:
    cur.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='scars_fts'"
    )
    fts_row = cur.fetchone()
    if fts_row:
      fts_sql = str(fts_row[0] or "").lower()
      fts_sql_norm = re.sub(r"\s+", " ", fts_sql)
      cur.execute("PRAGMA table_info(scars_fts)")
      fts_cols = {r[1] for r in cur.fetchall()}
      required_fts_cols = {
          "id",
          "ss_id",
          "title",
          "category",
          "applies_when",
          "wound",
          "trap",
          "reflex",
          "socratic_probe",
          "keywords",
          "languages",
          "frameworks",
          "diagnostic_codes",
          "workflow_phases",
          "source",
          "original_id",
      }
      if (
          not required_fts_cols.issubset(fts_cols)
          or "id unindexed" in fts_sql_norm
          or "original_id unindexed" in fts_sql_norm
          or "porter unicode61" not in fts_sql_norm
      ):
        cur.execute("DROP TABLE scars_fts")

    cur.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS scars_fts USING fts5(
            id,
            ss_id,
            title,
            category,
            applies_when,
            wound,
            trap,
            reflex,
            socratic_probe,
            keywords,
            languages,
            frameworks,
            diagnostic_codes,
            workflow_phases,
            source UNINDEXED,
            original_id,
            tokenize='porter unicode61'
        )
        """
    )
    cur.execute("SELECT COUNT(*) FROM scars_fts")
    fts_count = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM scars")
    total_count = cur.fetchone()[0]
    if fts_count == 0 and total_count > 0:
      populate_scars_fts(cur)
    has_fts5 = True
  except sqlite3.OperationalError:
    has_fts5 = False

  conn.commit()
  return has_fts5


def update_db_size_meta(conn: sqlite3.Connection, db_path: str) -> int:
  """Records current SQLite database file byte size into ``meta.db_size_bytes``.

  Args:
    conn: Open SQLite connection.
    db_path: Filesystem path to the SQLite file.

  Returns:
    Measured file size in bytes (0 when file does not exist on disk).
  """
  file_size = os.path.getsize(db_path) if os.path.isfile(db_path) else 0
  cur = conn.cursor()
  cur.execute(
      "INSERT OR REPLACE INTO meta (key, value) VALUES ('db_size_bytes', ?)",
      (str(file_size),),
  )
  conn.commit()
  return file_size


def backfill_raw_hashes_if_needed(conn: sqlite3.Connection) -> int:
  """Performs lossless one-time 4-field ``raw_hash`` backfill tracked in ``meta``.

  Recomputes ``raw_hash`` over ``(raw_wound, raw_trap, raw_circuit_breaker,
  raw_reflex)`` for all existing rows when ``meta.raw_hash_version`` differs
  from ``RAW_HASH_VERSION``. Leaves all transformed prose columns untouched.

  Args:
    conn: Open SQLite connection with initialized schema.

  Returns:
    Number of rows whose ``raw_hash`` was backfilled (0 if already current).
  """
  cur = conn.cursor()
  cur.execute("SELECT value FROM meta WHERE key = 'raw_hash_version'")
  row = cur.fetchone()
  if row and row[0] == RAW_HASH_VERSION:
    return 0

  cur.execute(
      "SELECT id, raw_wound, raw_trap, raw_circuit_breaker, raw_reflex FROM scars"
  )
  rows = cur.fetchall()
  updates = [
      (compute_raw_fields_hash(r[1], r[2], r[3], r[4]), r[0]) for r in rows
  ]
  cur.executemany("UPDATE scars SET raw_hash = ? WHERE id = ?", updates)
  cur.execute(
      "INSERT OR REPLACE INTO meta (key, value) VALUES ('raw_hash_version', ?)",
      (RAW_HASH_VERSION,),
  )
  conn.commit()
  return len(updates)

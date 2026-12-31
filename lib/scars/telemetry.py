"""User-local SQLite scar telemetry store for cross-repo exposure, soak, and Tri-Axis tracking (GH-394).

Stores per-ticket execution runs, multi-tier scar exposures (``N_exposed``),
post-merge soak outcomes (``W_soak``), and Tri-Axis triage events inside
``<agent_plugin_data>/scar_telemetry.db`` without mutating read-only bundled
assets, polluting shareable ``scars_registry.db`` catalogs, or dirtying
consumer Git repositories.
"""

from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sqlite3
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple
import urllib.parse

from lib.config.agent_paths import AgentPathRegistry, PathContext, safe_abspath
from lib.config.defaults import PLUGIN_ROOT
from lib.config.normalizers import expand_user_path
from lib.config.scar_locations import resolve_scar_locations
from lib.scars.closeout import (
    DEFERRED_AXIS,
    VALID_TRI_AXIS,
    ScarMiningReceipt,
)
from lib.scars.sanitizer import (
    collect_configured_and_bundled_pack_databases,
    is_bundled_export_scar_id,
    is_bundled_pack_db_path,
    is_pack_db_path,
    load_bundled_pack_scar_ids,
)
from lib.scars.spoke_parity import load_core_md_scar_ids
from lib.ticket_state import canonicalize_ticket_id

TELEMETRY_SCHEMA_VERSION = 2

VALID_SOAK_STATUSES: Tuple[str, ...] = (
    "pending",
    "healthy",
    "hotfix",
    "rollback",
)
VALID_SOAK_UPDATE_STATUSES: Tuple[str, ...] = (
    "healthy",
    "hotfix",
    "rollback",
)
VALID_SOURCE_TIERS: Tuple[str, ...] = (
    "core-md",
    "bundled",
    "pack-bundled",
    "pack-local",
    "user",
    "project",
    "custom",
)
VALID_STATS_TIERS: Tuple[str, ...] = (
    *VALID_SOURCE_TIERS,
    "all",
)
VALID_EXPOSURE_KINDS: Tuple[str, ...] = (
    "queried",
    "triggered",
    "cited",
)
VALID_AXIS_DISPOSITIONS: Tuple[str, ...] = (
    "saved",
    "hybrid",
    "automated",
    "dismissed",
    "already_handled",
    "autopilot_deferred",
    "upstream_bug",
)

_CORE_MD_SCAR_ID_RE = re.compile(
    r"\bSCAR-(?:PROC|TEST|GIT|SH|SYS|ENV|DATA|DB|SEC|AUTH|TOOL|HCI|DOC|ARCH|AST)-\d{2,3}\b"
)


def _utc_now_iso() -> str:
  """Return the current UTC timestamp in canonical ISO-8601 format."""
  return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_legacy_source_tier(
    scar_id: Optional[str],
    source_tier: Optional[str],
    *,
    bundled_pack_ids: FrozenSet[str],
) -> Optional[str]:
  """Reclassify legacy ``bundled`` pack telemetry rows on read without mutating disk."""
  if not source_tier or source_tier != "bundled" or not scar_id:
    return source_tier
  upper = scar_id.strip().upper()
  if upper in bundled_pack_ids:
    return "pack-bundled"
  if upper.startswith("SCAR-PACK-"):
    return "pack-local"
  return source_tier


def _classify_scar_tier(
    scar_id: str,
    *,
    core_md_ids: Optional[FrozenSet[str]] = None,
    bundled_pack_ids: Optional[FrozenSet[str]] = None,
    plugin_root: Optional[str] = None,
) -> str:
  """Infer canonical source tier from a scar identifier string."""
  upper = str(scar_id or "").strip().upper()
  if upper.startswith("SCAR-LOCAL-"):
    return "project"
  if upper.startswith("SCAR-USER-"):
    return "user"
  if upper.startswith("SCAR-CUSTOM-"):
    return "custom"
  active_bundled_packs = (
      bundled_pack_ids
      if bundled_pack_ids is not None
      else load_bundled_pack_scar_ids(plugin_root=plugin_root)
  )
  if upper in active_bundled_packs:
    return "pack-bundled"
  if upper.startswith("SCAR-PACK-"):
    return "pack-local"
  active_core = (
      core_md_ids
      if core_md_ids is not None
      else load_core_md_scar_ids(plugin_root=plugin_root)
  )
  if upper in active_core or _CORE_MD_SCAR_ID_RE.fullmatch(upper):
    return "core-md"
  return "bundled"


def _resolve_axis_tier(
    scar_id: Optional[str],
    explicit_tier: str,
    tiers_by_scar: Dict[str, List[str]],
    *,
    core_md_ids: Optional[FrozenSet[str]] = None,
    bundled_pack_ids: Optional[FrozenSet[str]] = None,
    plugin_root: Optional[str] = None,
) -> Optional[str]:
  """Resolve canonical ``source_tier`` for an ``axis_events`` row without misattribution.

  Args:
    scar_id: Normalized uppercase scar identifier, or ``None`` for run-level rows.
    explicit_tier: Lowercase explicit tier supplied by the caller or triage entry.
    tiers_by_scar: Mapping from uppercase scar ID to deduplicated exposed tiers
      observed in the current run.
    core_md_ids: Optional preloaded Tier 1a core-md scar ID set.
    bundled_pack_ids: Optional preloaded bundled Scar Pack scar ID set.
    plugin_root: Optional Makeflow plugin root directory override.

  Returns:
    Explicit valid ``source_tier`` when provided, the sole exposed tier when
    unambiguous, ``None`` when ``scar_id`` is absent or exposed across multiple
    colliding tiers without explicit disambiguation, or ``_classify_scar_tier``
    fallback when ``scar_id`` was not exposed in the run.
  """
  if explicit_tier in VALID_SOURCE_TIERS:
    active_bundled_packs = (
        bundled_pack_ids
        if bundled_pack_ids is not None
        else load_bundled_pack_scar_ids(plugin_root=plugin_root)
    )
    return _normalize_legacy_source_tier(
        scar_id, explicit_tier, bundled_pack_ids=active_bundled_packs
    )
  if not scar_id:
    return None
  exposed_tiers = tiers_by_scar.get(scar_id, ())
  if len(exposed_tiers) == 1:
    return exposed_tiers[0]
  if len(exposed_tiers) > 1:
    return None
  return _classify_scar_tier(
      scar_id,
      core_md_ids=core_md_ids,
      bundled_pack_ids=bundled_pack_ids,
      plugin_root=plugin_root,
  )


def compute_repo_fingerprint(workspace_dir: str) -> str:
  """Compute a non-reversible local SHA-256 fingerprint for a workspace directory.

  The resulting hash groups runs belonging to the same repository locally and
  is never exported in upstream telemetry payloads.

  Args:
    workspace_dir: Path to the project workspace root directory.

  Returns:
    64-character lowercase hexadecimal SHA-256 digest.

  Raises:
    ValueError: If ``workspace_dir`` is empty or not a string.
  """
  if not isinstance(workspace_dir, str) or not workspace_dir.strip():
    raise ValueError("workspace_dir must be a non-empty string path.")
  normalized = os.path.realpath(safe_abspath(expand_user_path(workspace_dir.strip())))
  return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def read_makeflow_version(plugin_root: Optional[str] = None) -> str:
  """Read the installed Makeflow semantic version string from ``plugin.json``.

  Args:
    plugin_root: Optional Makeflow plugin root override (defaults to
      ``PLUGIN_ROOT``).

  Returns:
    Version string from ``plugin.json`` (or ``"unknown"`` when unreadable).
  """
  root = (
      safe_abspath(expand_user_path(plugin_root))
      if isinstance(plugin_root, str) and plugin_root.strip()
      else PLUGIN_ROOT
  )
  manifest_path = os.path.join(root, "plugin.json")
  if not os.path.isfile(manifest_path):
    return "unknown"
  try:
    with open(manifest_path, "r", encoding="utf-8") as fh:
      data = json.load(fh)
    version = str(data.get("version") or "").strip() if isinstance(data, dict) else ""
    return version or "unknown"
  except (OSError, ValueError, TypeError):
    return "unknown"


def init_telemetry_db_schema(conn: sqlite3.Connection) -> None:
  """Initialize ``meta``, ``ticket_runs``, ``scar_exposures``, and ``axis_events`` tables.

  Args:
    conn: Open SQLite connection to initialize idempotently.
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
  cur.execute(
      """
      CREATE TABLE IF NOT EXISTS ticket_runs (
          run_id TEXT PRIMARY KEY,
          repo_fingerprint TEXT NOT NULL,
          ticket_id TEXT NOT NULL,
          makeflow_version TEXT NOT NULL,
          completed_at TEXT NOT NULL,
          critic_rounds INTEGER NOT NULL DEFAULT 0,
          critic_blockers INTEGER NOT NULL DEFAULT 0,
          bot_findings_accepted INTEGER NOT NULL DEFAULT 0,
          soak_status TEXT NOT NULL DEFAULT 'pending',
          soak_invariant TEXT,
          soak_updated_at TEXT
      )
      """
  )
  cur.execute(
      """
      CREATE TABLE IF NOT EXISTS scar_exposures (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          run_id TEXT NOT NULL,
          scar_id TEXT NOT NULL,
          source_tier TEXT NOT NULL,
          exposure_kind TEXT NOT NULL,
          UNIQUE(run_id, scar_id, source_tier, exposure_kind),
          FOREIGN KEY (run_id) REFERENCES ticket_runs(run_id) ON DELETE CASCADE
      )
      """
  )
  cur.execute(
      """
      CREATE TABLE IF NOT EXISTS axis_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          run_id TEXT NOT NULL,
          scar_id TEXT,
          source_tier TEXT,
          axis TEXT NOT NULL,
          disposition TEXT NOT NULL,
          recorded_at TEXT NOT NULL,
          summary TEXT,
          reference TEXT,
          FOREIGN KEY (run_id) REFERENCES ticket_runs(run_id) ON DELETE CASCADE
      )
      """
  )
  # Idempotent additive migration for legacy scar_telemetry.db files (SCAR-SCHEMA-0006, SCAR-DB-0004).
  cur.execute("PRAGMA table_info(axis_events)")
  axis_cols = {
      str(row[1]).strip().lower() for row in cur.fetchall() if len(row) > 1
  }
  if "summary" not in axis_cols:
    cur.execute("ALTER TABLE axis_events ADD COLUMN summary TEXT")
  if "reference" not in axis_cols:
    cur.execute("ALTER TABLE axis_events ADD COLUMN reference TEXT")
  cur.execute(
      "CREATE INDEX IF NOT EXISTS idx_ticket_runs_ticket "
      "ON ticket_runs(ticket_id, completed_at)"
  )
  cur.execute(
      "CREATE INDEX IF NOT EXISTS idx_ticket_runs_repo_ticket "
      "ON ticket_runs(repo_fingerprint, ticket_id)"
  )
  cur.execute(
      "CREATE INDEX IF NOT EXISTS idx_scar_exposures_scar_tier "
      "ON scar_exposures(scar_id, source_tier)"
  )
  cur.execute(
      "CREATE INDEX IF NOT EXISTS idx_scar_exposures_run "
      "ON scar_exposures(run_id)"
  )
  cur.execute(
      "CREATE INDEX IF NOT EXISTS idx_axis_events_run "
      "ON axis_events(run_id)"
  )
  cur.execute(
      "CREATE INDEX IF NOT EXISTS idx_axis_events_axis_disp "
      "ON axis_events(axis, disposition)"
  )
  cur.execute(
      """
      CREATE TABLE IF NOT EXISTS scar_query_relevance (
          query_term TEXT NOT NULL,
          scar_id TEXT NOT NULL,
          relevant_count INTEGER NOT NULL DEFAULT 0,
          irrelevant_count INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (query_term, scar_id)
      )
      """
  )
  cur.execute(
      """
      CREATE TABLE IF NOT EXISTS run_query_relevance (
          run_id TEXT NOT NULL,
          query_term TEXT NOT NULL,
          scar_id TEXT NOT NULL,
          relevant_count INTEGER NOT NULL DEFAULT 0,
          irrelevant_count INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY (run_id, query_term, scar_id),
          FOREIGN KEY (run_id) REFERENCES ticket_runs(run_id) ON DELETE CASCADE
      )
      """
  )
  cur.execute(
      "CREATE INDEX IF NOT EXISTS idx_scar_query_relevance_scar "
      "ON scar_query_relevance(scar_id)"
  )
  cur.execute(
      "CREATE INDEX IF NOT EXISTS idx_run_query_relevance_run "
      "ON run_query_relevance(run_id)"
  )
  cur.execute(
      "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
      (str(TELEMETRY_SCHEMA_VERSION),),
  )
  conn.commit()


def _read_sqlite_scar_ids_readonly(db_path: Optional[str]) -> Set[str]:
  """Read operationally active scar IDs from an existing SQLite registry read-only."""
  if not db_path or not os.path.isfile(db_path):
    return set()
  ro_uri = f"file:{urllib.parse.quote(os.path.abspath(db_path), safe='/')}?mode=ro"
  conn = None
  try:
    conn = sqlite3.connect(ro_uri, uri=True)
    cur = conn.cursor()
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return set()
    cur.execute("PRAGMA table_info(scars)")
    cols = {str(row[1]).strip().lower() for row in cur.fetchall() if len(row) > 1}
    where_parts = ["id IS NOT NULL"]
    if "active" in cols:
      where_parts.append("COALESCE(active, 1) = 1")
    if "lifecycle" in cols:
      where_parts.append(
          "COALESCE(LOWER(NULLIF(TRIM(lifecycle), '')), 'active') IN ('active', 'hybrid')"
      )
    cur.execute(f"SELECT id FROM scars WHERE {' AND '.join(where_parts)}")
    return {
        str(row[0]).strip().upper()
        for row in cur.fetchall()
        if row and str(row[0]).strip()
    }
  except sqlite3.Error:
    return set()
  finally:
    if conn is not None:
      conn.close()


def _read_core_md_scar_ids(process_scar_files: Sequence[str]) -> Set[str]:
  """Extract canonical 4-digit Tier 1a core process scar IDs via spoke_parity."""
  from lib.scars.spoke_parity import extract_core_md_scar_ids_from_files

  return extract_core_md_scar_ids_from_files(process_scar_files)


def collect_known_scars_by_tier(
    *,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    bundled_db_override: Optional[str] = None,
) -> Dict[str, List[str]]:
  """Collect known scar IDs grouped by source tier for zero-exposure analysis.

  Opens all SQLite registries strictly in read-only URI mode and scans Tier 1a
  Markdown spokes without modifying any file.

  Args:
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root directory override.
    bundled_db_override: Optional explicit bundled SQLite registry path.

  Returns:
    Mapping from tier name (``core-md``, ``bundled``, ``pack-bundled``,
    ``pack-local``, ``user``, ``project``, ``custom``) to sorted lists of
    uppercase scar IDs.
  """
  ctx = PathContext(
      workspace_dir=workspace_dir if workspace_dir else "",
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  locations = resolve_scar_locations(context=ctx)
  bundled_path = bundled_db_override or locations.bundled_db
  known: Dict[str, Set[str]] = {
      "core-md": _read_core_md_scar_ids(locations.process_scar_files),
      "bundled": _read_sqlite_scar_ids_readonly(bundled_path),
      "pack-bundled": set(),
      "pack-local": set(),
      "user": _read_sqlite_scar_ids_readonly(locations.user_db),
      "project": _read_sqlite_scar_ids_readonly(locations.project_db),
      "custom": set(),
  }
  known_real = {
      os.path.realpath(p)
      for p in (bundled_path, locations.user_db, locations.project_db)
      if p
  }
  pack_real = {
      os.path.realpath(p) for p in locations.pack_databases if p
  }
  for pdb in collect_configured_and_bundled_pack_databases(
      context=ctx, plugin_root=plugin_root
  ):
    if is_bundled_pack_db_path(pdb, plugin_root=plugin_root):
      known["pack-bundled"].update(_read_sqlite_scar_ids_readonly(pdb))
    else:
      known["pack-local"].update(_read_sqlite_scar_ids_readonly(pdb))
    pack_real.add(os.path.realpath(pdb))

  for db_path in locations.existing_databases:
    real_db = os.path.realpath(db_path)
    if real_db in known_real:
      continue
    if is_bundled_pack_db_path(db_path, plugin_root=plugin_root):
      known["pack-bundled"].update(_read_sqlite_scar_ids_readonly(db_path))
    elif real_db in pack_real or is_pack_db_path(db_path, plugin_root=plugin_root):
      known["pack-local"].update(_read_sqlite_scar_ids_readonly(db_path))
    else:
      known["custom"].update(_read_sqlite_scar_ids_readonly(db_path))
  return {tier: sorted(ids) for tier, ids in known.items()}


def resolve_telemetry_db_path(
    *,
    telemetry_db: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
) -> str:
  """Resolve the active user-local ``scar_telemetry.db`` filesystem path.

  Args:
    telemetry_db: Optional explicit SQLite telemetry file path override.
    agent: Optional active agent identifier override.
    home_dir: Optional home directory override for isolated tests.

  Returns:
    Normalized absolute path to ``scar_telemetry.db``.

  Raises:
    ValueError: If an explicit ``telemetry_db`` contains null bytes or points
      to an existing directory.
  """
  if telemetry_db is not None and str(telemetry_db).strip():
    raw = str(telemetry_db).strip()
    if "\x00" in raw:
      raise ValueError("telemetry_db must not contain embedded null bytes.")
    resolved = safe_abspath(expand_user_path(raw, home_dir=home_dir))
  else:
    profile = AgentPathRegistry(home_dir=home_dir).get_profile(agent)
    resolved = profile.telemetry_db_path
  if os.path.isdir(resolved):
    raise ValueError(
        f"Telemetry database path '{resolved}' exists and is a directory."
    )
  return resolved


class ScarTelemetryStore:
  """SQLite repository for user-local cross-repo scar telemetry (GH-394)."""

  def __init__(
      self,
      db_path: str,
      *,
      plugin_root: Optional[str] = None,
  ) -> None:
    """Initialize ScarTelemetryStore pointing at ``db_path``.

    Args:
      db_path: Filesystem path to ``scar_telemetry.db``.
      plugin_root: Optional Makeflow plugin root directory override for bundled
        Scar Pack verification and legacy tier classification.

    Raises:
      ValueError: If ``db_path`` is empty, contains null bytes, or is a directory.
    """
    if not isinstance(db_path, str) or not db_path.strip():
      raise ValueError("db_path must be a non-empty string path.")
    if "\x00" in db_path:
      raise ValueError("db_path must not contain embedded null bytes.")
    abs_path = safe_abspath(expand_user_path(db_path.strip()))
    if os.path.isdir(abs_path):
      raise ValueError(
          f"Telemetry database path '{abs_path}' exists and is a directory."
      )
    self.db_path = abs_path
    self.plugin_root = plugin_root

  def _connect_rw(self) -> sqlite3.Connection:
    """Create parent directory if needed, open read-write connection, and ensure schema."""
    parent = os.path.dirname(self.db_path)
    if parent:
      os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(self.db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    init_telemetry_db_schema(conn)
    return conn

  def _connect_ro(self) -> Optional[sqlite3.Connection]:
    """Open existing telemetry database read-only, or return None if absent."""
    if not os.path.isfile(self.db_path):
      return None
    ro_uri = f"file:{urllib.parse.quote(self.db_path, safe='/')}?mode=ro"
    return sqlite3.connect(ro_uri, uri=True)

  def _deterministic_run_id(
      self, repo_fingerprint: str, ticket_id: str, completed_at: str
  ) -> str:
    """Build a deterministic run ID for idempotent closeout re-ingestion."""
    key = (
        f"{repo_fingerprint}:{ticket_id}"
        if ticket_id
        else f"{repo_fingerprint}:anon:{completed_at}"
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]

  def compute_run_id(
      self,
      repo_fingerprint: str,
      ticket_id: str,
      completed_at: str = "",
  ) -> str:
    """Compute the deterministic telemetry ``run_id`` for a repo and ticket.

    Args:
      repo_fingerprint: Local hashed repository identifier.
      ticket_id: Canonical or raw ticket identifier string.
      completed_at: Optional UTC timestamp fallback when ``ticket_id`` is empty.

    Returns:
      32-character hexadecimal run identifier string.
    """
    raw_ticket = (
        canonicalize_ticket_id(ticket_id)
        if ticket_id and str(ticket_id).strip()
        else ""
    )
    return self._deterministic_run_id(
        str(repo_fingerprint or "").strip(),
        raw_ticket,
        completed_at or _utc_now_iso(),
    )

  def _normalize_relevance_deltas(
      self, deltas: Sequence[Any]
  ) -> Tuple[List[Tuple[str, str, int, int]], int]:
    """Normalize and filter query relevance deltas to bundled SCAR-* IDs only."""
    aggregated: Dict[Tuple[str, str], Tuple[int, int]] = {}
    skipped_private = 0
    for item in deltas:
      if isinstance(item, dict):
        raw_term = item.get("query_term")
        raw_sid = item.get("scar_id")
        raw_rel = item.get("relevant_delta", 0)
        raw_irrel = item.get("irrelevant_delta", 0)
      else:
        raw_term = getattr(item, "query_term", "")
        raw_sid = getattr(item, "scar_id", "")
        raw_rel = getattr(item, "relevant_delta", 0)
        raw_irrel = getattr(item, "irrelevant_delta", 0)

      term = str(raw_term or "").strip().lower()
      sid = str(raw_sid or "").strip().upper()
      if not term or not sid:
        continue
      if not is_bundled_export_scar_id(sid, plugin_root=self.plugin_root):
        skipped_private += 1
        continue
      if (
          isinstance(raw_rel, bool)
          or not isinstance(raw_rel, int)
          or raw_rel < 0
          or isinstance(raw_irrel, bool)
          or not isinstance(raw_irrel, int)
          or raw_irrel < 0
      ):
        continue
      if raw_rel == 0 and raw_irrel == 0:
        continue
      prev_rel, prev_irrel = aggregated.get((term, sid), (0, 0))
      aggregated[(term, sid)] = (prev_rel + raw_rel, prev_irrel + raw_irrel)

    ordered = [
        (term, sid, rel, irrel)
        for (term, sid), (rel, irrel) in sorted(aggregated.items())
    ]
    return ordered, skipped_private

  def _apply_run_query_relevance_tx(
      self,
      cur: sqlite3.Cursor,
      run_id: str,
      rows: Sequence[Tuple[str, str, int, int]],
      now_iso: str,
  ) -> None:
    """Apply idempotent per-run query relevance deltas inside an open transaction."""
    cur.execute(
        "SELECT query_term, scar_id, relevant_count, irrelevant_count "
        "FROM run_query_relevance WHERE run_id = ?",
        (run_id,),
    )
    prior_rows = cur.fetchall()
    for p_term, p_sid, p_rel, p_irrel in prior_rows:
      cur.execute(
          """
          UPDATE scar_query_relevance
          SET relevant_count = MAX(0, relevant_count - ?),
              irrelevant_count = MAX(0, irrelevant_count - ?),
              updated_at = ?
          WHERE query_term = ? AND scar_id = ?
          """,
          (int(p_rel or 0), int(p_irrel or 0), now_iso, p_term, p_sid),
      )
    cur.execute("DELETE FROM run_query_relevance WHERE run_id = ?", (run_id,))

    for term, sid, rel, irrel in rows:
      cur.execute(
          """
          INSERT INTO run_query_relevance (
              run_id, query_term, scar_id, relevant_count, irrelevant_count
          ) VALUES (?, ?, ?, ?, ?)
          """,
          (run_id, term, sid, rel, irrel),
      )
      cur.execute(
          """
          INSERT INTO scar_query_relevance (
              query_term, scar_id, relevant_count, irrelevant_count, updated_at
          ) VALUES (?, ?, ?, ?, ?)
          ON CONFLICT(query_term, scar_id) DO UPDATE SET
              relevant_count = relevant_count + excluded.relevant_count,
              irrelevant_count = irrelevant_count + excluded.irrelevant_count,
              updated_at = excluded.updated_at
          """,
          (term, sid, rel, irrel, now_iso),
      )
    cur.execute(
        "DELETE FROM scar_query_relevance "
        "WHERE relevant_count <= 0 AND irrelevant_count <= 0"
    )

  def record_query_relevance(
      self,
      deltas: Sequence[Any],
      *,
      run_id: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Persist bundled ``(query_term, scar_id)`` relevance deltas in SQLite.

    Excludes ``SCAR-LOCAL-*``, ``SCAR-USER-*``, and ``SCAR-CUSTOM-*`` entries
    strictly. When ``run_id`` is provided, replaces any prior deltas recorded
    for that run idempotently inside one transaction.

    Args:
      deltas: Sequence of ``QueryRelevanceDelta`` objects or dictionaries with
        ``query_term``, ``scar_id``, ``relevant_delta``, and
        ``irrelevant_delta``.
      run_id: Optional existing ``ticket_runs.run_id`` for idempotent
        run-scoped ingestion.

    Returns:
      Summary dictionary with ``dbPath``, ``recorded``, and ``skippedPrivate``.

    Raises:
      ValueError: If ``run_id`` is provided and does not exist in ``ticket_runs``.
    """
    rows, skipped_private = self._normalize_relevance_deltas(deltas)
    now_iso = _utc_now_iso()
    conn = self._connect_rw()
    try:
      cur = conn.cursor()
      cur.execute("BEGIN TRANSACTION")
      if run_id is not None and str(run_id).strip():
        clean_rid = str(run_id).strip()
        cur.execute("SELECT 1 FROM ticket_runs WHERE run_id = ?", (clean_rid,))
        if cur.fetchone() is None:
          raise ValueError(f"Telemetry run '{clean_rid}' does not exist.")
        self._apply_run_query_relevance_tx(cur, clean_rid, rows, now_iso)
      else:
        for term, sid, rel, irrel in rows:
          cur.execute(
              """
              INSERT INTO scar_query_relevance (
                  query_term, scar_id, relevant_count, irrelevant_count, updated_at
              ) VALUES (?, ?, ?, ?, ?)
              ON CONFLICT(query_term, scar_id) DO UPDATE SET
                  relevant_count = relevant_count + excluded.relevant_count,
                  irrelevant_count = irrelevant_count + excluded.irrelevant_count,
                  updated_at = excluded.updated_at
              """,
              (term, sid, rel, irrel, now_iso),
          )
      conn.commit()
    except Exception:
      conn.rollback()
      raise
    finally:
      conn.close()

    return {
        "dbPath": self.db_path,
        "recorded": len(rows),
        "skippedPrivate": skipped_private,
    }

  def get_query_relevance_stats(
      self,
      *,
      min_irrelevant: int = 1,
      only_zero_relevant: bool = False,
  ) -> List[Dict[str, Any]]:
    """Read aggregated ``(query_term, scar_id)`` counters strictly read-only.

    Args:
      min_irrelevant: Minimum ``irrelevant_count`` threshold (default ``1``;
        pass ``0`` to return all rows).
      only_zero_relevant: When True, return only rows where
        ``relevant_count == 0``.

    Returns:
      List of dictionaries ordered by ``irrelevant_count DESC, query_term ASC,
      scar_id ASC``.

    Raises:
      ValueError: If ``min_irrelevant`` is negative or not an integer.
    """
    if isinstance(min_irrelevant, bool) or not isinstance(min_irrelevant, int) or min_irrelevant < 0:
      raise ValueError("min_irrelevant must be a non-negative integer.")
    conn = self._connect_ro()
    if conn is None:
      return []
    try:
      cur = conn.cursor()
      cur.execute(
          "SELECT name FROM sqlite_master WHERE type='table' AND name='scar_query_relevance'"
      )
      if cur.fetchone() is None:
        return []
      where_clauses = ["irrelevant_count >= ?"]
      params: List[Any] = [min_irrelevant]
      if only_zero_relevant:
        where_clauses.append("relevant_count = 0")
      cur.execute(
          f"""
          SELECT query_term, scar_id, relevant_count, irrelevant_count, updated_at
          FROM scar_query_relevance
          WHERE {' AND '.join(where_clauses)}
          ORDER BY irrelevant_count DESC, query_term ASC, scar_id ASC
          """,
          params,
      )
      return [
          {
              "query_term": str(row[0]),
              "scar_id": str(row[1]),
              "relevant_count": int(row[2] or 0),
              "irrelevant_count": int(row[3] or 0),
              "updated_at": str(row[4] or ""),
          }
          for row in cur.fetchall()
      ]
    finally:
      conn.close()

  def ingest_receipt(
      self,
      receipt: ScarMiningReceipt,
      *,
      repo_fingerprint: str,
      makeflow_version: str = "unknown",
      run_id: Optional[str] = None,
      cited_scar_ids: Sequence[str] = (),
      query_relevance_deltas: Optional[Sequence[Any]] = None,
  ) -> Dict[str, Any]:
    """Atomically ingest a sealed Target 90 ``ScarMiningReceipt`` into SQLite.

    Re-ingesting the same ``(repo_fingerprint, ticket_id)`` updates the run
    idempotently while preserving any previously recorded post-merge soak
    status.

    Args:
      receipt: Validated ``ScarMiningReceipt`` sealed at Target 90 closeout.
      repo_fingerprint: Local hashed repository identifier (never exported).
      makeflow_version: Installed Makeflow version string from ``plugin.json``.
      run_id: Optional explicit run identifier override.
      cited_scar_ids: Optional sequence of scar IDs explicitly cited during the
        session so ``scar_exposures`` tracks citation rows alongside queried rows.
      query_relevance_deltas: Optional sequence of per-query scar relevance
        deltas to persist idempotently for this run (defaults to
        ``receipt.query_relevance_deltas`` when omitted).

    Returns:
      Structured ingestion summary dictionary with ``runId``, ``ticketId``,
      ``dbPath``, ``exposuresRecorded``, and ``axisEventsRecorded``.

    Raises:
      ValueError: If ``repo_fingerprint`` is empty.
    """
    if not isinstance(repo_fingerprint, str) or not repo_fingerprint.strip():
      raise ValueError("repo_fingerprint must be a non-empty string.")
    if "\n" in repo_fingerprint or "\r" in repo_fingerprint or "\x00" in repo_fingerprint:
      raise ValueError("repo_fingerprint must not contain control characters.")
    clean_fp = repo_fingerprint.strip()
    raw_ticket = (
        canonicalize_ticket_id(receipt.ticket_id)
        if receipt.ticket_id and str(receipt.ticket_id).strip()
        else ""
    )
    clean_ticket = raw_ticket or "UNKNOWN"
    completed_at = receipt.sealed_at or _utc_now_iso()
    clean_version = str(makeflow_version or "unknown").strip() or "unknown"
    eff_run_id = (
        str(run_id).strip()
        if isinstance(run_id, str) and run_id.strip()
        else self._deterministic_run_id(clean_fp, raw_ticket, completed_at)
    )

    core_md_ids = load_core_md_scar_ids(plugin_root=self.plugin_root)
    bundled_pack_ids = load_bundled_pack_scar_ids(plugin_root=self.plugin_root)
    exposures: List[Tuple[str, str, str]] = []
    seen_exposures: Set[Tuple[str, str, str]] = set()
    tiers_by_scar: Dict[str, List[str]] = {}
    for item in receipt.scars_exposed:
      if not isinstance(item, dict):
        continue
      sid = str(item.get("scarId") or item.get("scar_id") or "").strip().upper()
      if not sid:
        continue
      raw_tier = str(
          item.get("sourceTier") or item.get("source_tier") or ""
      ).strip().lower()
      tier = (
          _normalize_legacy_source_tier(
              sid, raw_tier, bundled_pack_ids=bundled_pack_ids
          )
          or raw_tier
          if raw_tier in VALID_SOURCE_TIERS
          else _classify_scar_tier(
              sid,
              core_md_ids=core_md_ids,
              bundled_pack_ids=bundled_pack_ids,
              plugin_root=self.plugin_root,
          )
      )
      raw_kind = str(
          item.get("exposureKind") or item.get("exposure_kind") or "queried"
      ).strip().lower()
      kind = raw_kind if raw_kind in VALID_EXPOSURE_KINDS else "queried"
      tier_list = tiers_by_scar.setdefault(sid, [])
      if tier not in tier_list:
        tier_list.append(tier)
      key = (sid, tier, kind)
      if key not in seen_exposures:
        seen_exposures.add(key)
        exposures.append(key)

    for raw_cited in cited_scar_ids:
      if not isinstance(raw_cited, str) or not raw_cited.strip():
        continue
      sid = raw_cited.strip().upper()
      exposed_tiers = tiers_by_scar.get(sid, ())
      if len(exposed_tiers) == 1:
        tier = exposed_tiers[0]
      elif len(exposed_tiers) > 1:
        continue
      else:
        tier = _classify_scar_tier(
            sid,
            core_md_ids=core_md_ids,
            bundled_pack_ids=bundled_pack_ids,
            plugin_root=self.plugin_root,
        )
      key = (sid, tier, "cited")
      if key not in seen_exposures:
        seen_exposures.add(key)
        exposures.append(key)

    axis_rows: List[
        Tuple[Optional[str], Optional[str], str, str, str, Optional[str], Optional[str]]
    ] = []
    first_axis: Optional[str] = None
    scar_entry_by_key: Dict[Tuple[str, str], Tuple[int, str, str]] = {}
    scar_id_disps = ("saved", "hybrid", "automated")
    for idx, entry in enumerate(receipt.axis_triage):
      ax = str(entry.get("axis") or "").strip().lower()
      if ax in VALID_TRI_AXIS:
        if first_axis is None:
          first_axis = ax
        entry_disp = str(
            entry.get("disposition") or receipt.disposition or ""
        ).strip().lower()
        entry_sid = str(
            entry.get("scarId") or entry.get("scar_id") or ""
        ).strip().upper()
        entry_tier = str(
            entry.get("sourceTier") or entry.get("source_tier") or ""
        ).strip().lower()
        if entry_sid and entry_disp in scar_id_disps:
          valid_tier = entry_tier if entry_tier in VALID_SOURCE_TIERS else ""
          scar_entry_by_key.setdefault(
              (entry_disp, entry_sid), (idx, ax, valid_tier)
          )
    primary_axis = first_axis or "axis1"

    recorded_scar_keys: Set[Tuple[str, str]] = set()
    consumed_triage_indices: Set[int] = set()
    for disp_key, id_seq in (
        ("saved", receipt.saved_scar_ids),
        ("hybrid", receipt.hybrid_scar_ids),
        ("automated", receipt.automated_scar_ids),
    ):
      for sid in id_seq:
        norm_sid = sid.strip().upper()
        if norm_sid:
          matched_entry = scar_entry_by_key.get((disp_key, norm_sid))
          if matched_entry is not None:
            matched_idx, ax_val, explicit_tier = matched_entry
            consumed_triage_indices.add(matched_idx)
          else:
            ax_val, explicit_tier = primary_axis, ""
          tier_val = _resolve_axis_tier(
              norm_sid,
              explicit_tier,
              tiers_by_scar,
              core_md_ids=core_md_ids,
              bundled_pack_ids=bundled_pack_ids,
              plugin_root=self.plugin_root,
          )
          axis_rows.append(
              (
                  norm_sid,
                  tier_val,
                  ax_val,
                  disp_key,
                  completed_at,
                  None,
                  None,
              )
          )
          recorded_scar_keys.add((disp_key, norm_sid))

    for idx, entry in enumerate(receipt.axis_triage):
      if idx in consumed_triage_indices:
        continue
      disp = str(
          entry.get("disposition") or receipt.disposition or "dismissed"
      ).strip().lower()
      is_deferred = (
          disp == "autopilot_deferred"
          or entry.get("autopilotDeferred") is True
      )
      entry_summary = str(entry.get("summary") or "").strip() or None
      entry_ref = str(entry.get("reference") or "").strip() or None
      if is_deferred:
        axis_rows.append(
            (
                None,
                None,
                DEFERRED_AXIS,
                "autopilot_deferred",
                completed_at,
                entry_summary,
                entry_ref,
            )
        )
        continue
      ax = str(entry.get("axis") or "").strip().lower()
      if ax not in VALID_TRI_AXIS:
        continue
      if disp not in VALID_AXIS_DISPOSITIONS:
        continue
      raw_sid = str(entry.get("scarId") or entry.get("scar_id") or "").strip().upper()
      if disp in scar_id_disps and not raw_sid and any(
          k[0] == disp for k in recorded_scar_keys
      ):
        continue
      raw_tier = str(
          entry.get("sourceTier") or entry.get("source_tier") or ""
      ).strip().lower()
      sid_val = raw_sid if raw_sid else None
      tier_val = _resolve_axis_tier(
          sid_val,
          raw_tier,
          tiers_by_scar,
          core_md_ids=core_md_ids,
          bundled_pack_ids=bundled_pack_ids,
          plugin_root=self.plugin_root,
      )
      axis_rows.append(
          (sid_val, tier_val, ax, disp, completed_at, entry_summary, entry_ref)
      )

    conn = self._connect_rw()
    try:
      cur = conn.cursor()
      cur.execute("BEGIN TRANSACTION")
      cur.execute(
          "SELECT soak_status, soak_invariant, soak_updated_at "
          "FROM ticket_runs WHERE run_id = ?",
          (eff_run_id,),
      )
      existing_soak = cur.fetchone()
      soak_status = existing_soak[0] if existing_soak else "pending"
      soak_invariant = existing_soak[1] if existing_soak else None
      soak_updated_at = existing_soak[2] if existing_soak else None

      cur.execute(
          """
          INSERT INTO ticket_runs (
              run_id, repo_fingerprint, ticket_id, makeflow_version,
              completed_at, critic_rounds, critic_blockers,
              bot_findings_accepted, soak_status, soak_invariant,
              soak_updated_at
          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
          ON CONFLICT(run_id) DO UPDATE SET
              makeflow_version = excluded.makeflow_version,
              completed_at = excluded.completed_at,
              critic_rounds = excluded.critic_rounds,
              critic_blockers = excluded.critic_blockers,
              bot_findings_accepted = excluded.bot_findings_accepted
          """,
          (
              eff_run_id,
              clean_fp,
              clean_ticket,
              clean_version,
              completed_at,
              int(receipt.critic_rounds),
              int(receipt.critic_blockers),
              int(receipt.bot_findings_accepted),
              soak_status,
              soak_invariant,
              soak_updated_at,
          ),
      )
      cur.execute("DELETE FROM scar_exposures WHERE run_id = ?", (eff_run_id,))
      cur.executemany(
          """
          INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind)
          VALUES (?, ?, ?, ?)
          """,
          [(eff_run_id, sid, tier, kind) for sid, tier, kind in exposures],
      )
      cur.execute("DELETE FROM axis_events WHERE run_id = ?", (eff_run_id,))
      cur.executemany(
          """
          INSERT INTO axis_events (
              run_id, scar_id, source_tier, axis, disposition, recorded_at,
              summary, reference
          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
          """,
          [
              (eff_run_id, sid, tier, ax, disp, rec_at, summ, ref)
              for sid, tier, ax, disp, rec_at, summ, ref in axis_rows
          ],
      )
      eff_rel_deltas = (
          query_relevance_deltas
          if query_relevance_deltas is not None
          else getattr(receipt, "query_relevance_deltas", ())
      )
      rel_rows, _ = self._normalize_relevance_deltas(eff_rel_deltas)
      self._apply_run_query_relevance_tx(cur, eff_run_id, rel_rows, completed_at)
      conn.commit()
    except Exception:
      conn.rollback()
      raise
    finally:
      conn.close()

    return {
        "runId": eff_run_id,
        "ticketId": clean_ticket,
        "dbPath": self.db_path,
        "exposuresRecorded": len(exposures),
        "axisEventsRecorded": len(axis_rows),
        "queryRelevanceRecorded": len(rel_rows),
    }

  def record_standalone_mcp_exposures(
      self,
      exposed_scars: Sequence[Mapping[str, Any]],
      *,
      session_id: str,
      repo_fingerprint: str = "standalone-mcp",
      makeflow_version: str = "unknown",
      recorded_at: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Idempotently record standalone interactive ``application_mcp`` scar exposures.

    Persists one deterministic ``ticket_runs`` session row keyed by
    ``(repo_fingerprint, session_id)`` and inserts deduplicated ``queried`` rows
    into ``scar_exposures`` via ``INSERT OR IGNORE``. Repeated queries inside the
    same standalone session never inflate ``nExposed``, while distinct sessions
    accumulate exposure counts across runs.

    Args:
      exposed_scars: Sequence of dicts containing ``scarId`` (or ``scar_id``)
        and optional ``sourceTier`` (or ``source_tier``).
      session_id: Non-empty standalone interactive session token.
      repo_fingerprint: Local hashed repository identifier or
        ``"standalone-mcp"`` when outside a workspace.
      makeflow_version: Installed Makeflow version string.
      recorded_at: Optional ISO-8601 UTC timestamp override.

    Returns:
      Dictionary summarizing ``runId``, ``sessionId``, ``ticketId``, ``dbPath``,
      ``exposuresRecorded``, and ``newExposuresInserted``.

    Raises:
      ValueError: If ``session_id`` or ``repo_fingerprint`` is empty or contains
        control characters.
    """
    if not isinstance(session_id, str) or not session_id.strip():
      raise ValueError("session_id must be a non-empty string.")
    if "\n" in session_id or "\r" in session_id or "\x00" in session_id:
      raise ValueError("session_id must not contain control characters.")
    if not isinstance(repo_fingerprint, str) or not repo_fingerprint.strip():
      raise ValueError("repo_fingerprint must be a non-empty string.")
    if "\n" in repo_fingerprint or "\r" in repo_fingerprint or "\x00" in repo_fingerprint:
      raise ValueError("repo_fingerprint must not contain control characters.")

    clean_session = session_id.strip()
    clean_fp = repo_fingerprint.strip()
    clean_ver = str(makeflow_version or "unknown").strip() or "unknown"
    eff_ts = str(recorded_at or "").strip() or _utc_now_iso()
    eff_run_id = hashlib.sha256(
        f"mcp-standalone:{clean_fp}:{clean_session}".encode("utf-8")
    ).hexdigest()[:32]
    ticket_id = f"MCP-STANDALONE-{clean_session[:16].upper()}"

    core_md_ids = load_core_md_scar_ids(plugin_root=self.plugin_root)
    bundled_pack_ids = load_bundled_pack_scar_ids(plugin_root=self.plugin_root)
    exposures: List[Tuple[str, str]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for item in exposed_scars:
      if not isinstance(item, Mapping):
        continue
      sid = str(item.get("scarId") or item.get("scar_id") or "").strip().upper()
      if not sid:
        continue
      raw_tier = str(
          item.get("sourceTier") or item.get("source_tier") or ""
      ).strip().lower()
      tier = (
          _normalize_legacy_source_tier(
              sid, raw_tier, bundled_pack_ids=bundled_pack_ids
          )
          or raw_tier
          if raw_tier in VALID_SOURCE_TIERS
          else _classify_scar_tier(
              sid,
              core_md_ids=core_md_ids,
              bundled_pack_ids=bundled_pack_ids,
              plugin_root=self.plugin_root,
          )
      )
      pair = (sid, tier)
      if pair not in seen_pairs:
        seen_pairs.add(pair)
        exposures.append(pair)

    if not exposures:
      return {
          "runId": eff_run_id,
          "sessionId": clean_session,
          "ticketId": ticket_id,
          "dbPath": self.db_path,
          "exposuresRecorded": 0,
          "newExposuresInserted": 0,
      }

    conn = self._connect_rw()
    inserted_count = 0
    try:
      cur = conn.cursor()
      cur.execute("BEGIN TRANSACTION")
      cur.execute(
          """
          INSERT OR IGNORE INTO ticket_runs (
              run_id, repo_fingerprint, ticket_id, makeflow_version,
              completed_at, critic_rounds, critic_blockers,
              bot_findings_accepted, soak_status
          ) VALUES (?, ?, ?, ?, ?, 0, 0, 0, 'pending')
          """,
          (eff_run_id, clean_fp, ticket_id, clean_ver, eff_ts),
      )
      for sid, tier in exposures:
        cur.execute(
            """
            INSERT OR IGNORE INTO scar_exposures (
                run_id, scar_id, source_tier, exposure_kind
            ) VALUES (?, ?, ?, 'queried')
            """,
            (eff_run_id, sid, tier),
        )
        if cur.rowcount and cur.rowcount > 0:
          inserted_count += int(cur.rowcount)
      conn.commit()
    except Exception:
      conn.rollback()
      raise
    finally:
      conn.close()

    return {
        "runId": eff_run_id,
        "sessionId": clean_session,
        "ticketId": ticket_id,
        "dbPath": self.db_path,
        "exposuresRecorded": len(exposures),
        "newExposuresInserted": inserted_count,
    }

  def record_axis_event(
      self,
      *,
      run_id: str,
      axis: str,
      disposition: str,
      scar_id: Optional[str] = None,
      source_tier: Optional[str] = None,
      recorded_at: Optional[str] = None,
      summary: Optional[str] = None,
      reference: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Append one validated Tri-Axis event to ``axis_events`` for an existing run.

    Args:
      run_id: Target ``ticket_runs.run_id`` identifier.
      axis: Canonical Tri-Axis value (``axis1``, ``axis2``, ``axis3a``, ``axis3b``),
        or ``deferred`` strictly when ``disposition == "autopilot_deferred"``.
      disposition: Canonical disposition (``saved``, ``hybrid``, ``automated``,
        ``dismissed``, ``already_handled``, ``autopilot_deferred``, or
        ``upstream_bug``).
      scar_id: Optional associated scar identifier.
      source_tier: Optional associated source tier.
      recorded_at: Optional UTC ISO-8601 timestamp override.
      summary: Optional concise plain-English summary text.
      reference: Optional ticket or issue reference string.

    Returns:
      Dictionary summarizing the inserted axis event.

    Raises:
      ValueError: If ``axis``, ``disposition``, ``source_tier``, or ``run_id``
        is invalid.
    """
    clean_disp = str(disposition or "").strip().lower()
    if clean_disp not in VALID_AXIS_DISPOSITIONS:
      raise ValueError(
          f"Invalid disposition '{disposition}'. Expected one of: "
          f"{', '.join(VALID_AXIS_DISPOSITIONS)}."
      )
    clean_axis = str(axis or "").strip().lower()
    if clean_disp == "autopilot_deferred":
      if clean_axis != DEFERRED_AXIS:
        raise ValueError(
            f"Invalid axis '{axis}' for disposition='autopilot_deferred'. "
            f"Expected '{DEFERRED_AXIS}'."
        )
    elif clean_axis not in VALID_TRI_AXIS:
      raise ValueError(
          f"Invalid axis '{axis}'. Expected one of: {', '.join(VALID_TRI_AXIS)}."
      )
    clean_summary = str(summary).strip() if summary and str(summary).strip() else None
    clean_reference = (
        str(reference).strip() if reference and str(reference).strip() else None
    )
    norm_sid = str(scar_id).strip().upper() if scar_id and str(scar_id).strip() else None
    norm_tier: Optional[str] = None
    if source_tier is not None and str(source_tier).strip():
      cand_tier = str(source_tier).strip().lower()
      if cand_tier not in VALID_SOURCE_TIERS:
        raise ValueError(
            f"Invalid source_tier '{source_tier}'. Expected one of: "
            f"{', '.join(VALID_SOURCE_TIERS)}."
        )
      norm_tier = cand_tier

    ts = recorded_at or _utc_now_iso()
    conn = self._connect_rw()
    try:
      cur = conn.cursor()
      cur.execute("SELECT 1 FROM ticket_runs WHERE run_id = ?", (run_id,))
      if cur.fetchone() is None:
        raise ValueError(f"Telemetry run '{run_id}' does not exist.")
      bundled_pack_ids = load_bundled_pack_scar_ids(plugin_root=self.plugin_root)
      if norm_tier is not None and norm_sid is not None:
        norm_tier = _normalize_legacy_source_tier(
            norm_sid, norm_tier, bundled_pack_ids=bundled_pack_ids
        )
      if norm_tier is None and norm_sid is not None:
        cur.execute(
            "SELECT DISTINCT LOWER(TRIM(source_tier)) FROM scar_exposures "
            "WHERE run_id = ? AND scar_id = ?",
            (run_id, norm_sid),
        )
        exposed_tiers = list(
            dict.fromkeys(
                _normalize_legacy_source_tier(
                    norm_sid,
                    str(row[0]).strip().lower(),
                    bundled_pack_ids=bundled_pack_ids,
                )
                or str(row[0]).strip().lower()
                for row in cur.fetchall()
                if row and str(row[0] or "").strip()
            )
        )
        norm_tier = _resolve_axis_tier(
            norm_sid,
            "",
            {norm_sid: exposed_tiers} if exposed_tiers else {},
            bundled_pack_ids=bundled_pack_ids,
            plugin_root=self.plugin_root,
        )
      cur.execute(
          """
          INSERT INTO axis_events (
              run_id, scar_id, source_tier, axis, disposition, recorded_at,
              summary, reference
          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
          """,
          (
              run_id,
              norm_sid,
              norm_tier,
              clean_axis,
              clean_disp,
              ts,
              clean_summary,
              clean_reference,
          ),
      )
      conn.commit()
    finally:
      conn.close()

    return {
        "runId": run_id,
        "scarId": norm_sid,
        "sourceTier": norm_tier,
        "axis": clean_axis,
        "disposition": clean_disp,
        "recordedAt": ts,
    }

  def update_soak(
      self,
      *,
      soak_status: str,
      ticket_id: Optional[str] = None,
      run_id: Optional[str] = None,
      repo_fingerprint: Optional[str] = None,
      soak_invariant: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Update post-merge soak health for a completed ticket run locally.

    Args:
      soak_status: Post-merge outcome (``healthy``, ``hotfix``, or ``rollback``).
      ticket_id: Optional ticket identifier (required when ``run_id`` is omitted).
      run_id: Optional exact ``ticket_runs.run_id`` identifier.
      repo_fingerprint: Optional local repository fingerprint to disambiguate
        matching ``ticket_id`` rows across repositories.
      soak_invariant: Optional monitored invariant description or check note.

    Returns:
      Dictionary confirming the updated run and soak state.

    Raises:
      ValueError: If ``soak_status`` is invalid, neither ``run_id`` nor
        ``ticket_id`` is provided, no matching run exists, or multiple repos
        match ``ticket_id`` without disambiguation.
    """
    clean_status = str(soak_status or "").strip().lower()
    if clean_status not in VALID_SOAK_UPDATE_STATUSES:
      raise ValueError(
          f"Invalid soak status '{soak_status}'. Expected one of: "
          f"{', '.join(VALID_SOAK_UPDATE_STATUSES)}."
      )
    clean_run_id = str(run_id or "").strip()
    clean_ticket = canonicalize_ticket_id(ticket_id) if ticket_id and str(ticket_id).strip() else ""
    if not clean_run_id and not clean_ticket:
      raise ValueError("Provide --run-id or --ticket to update soak status.")
    clean_inv = (
        str(soak_invariant).strip()
        if isinstance(soak_invariant, str) and soak_invariant.strip()
        else None
    )

    if not os.path.isfile(self.db_path):
      raise ValueError(
          f"Telemetry database not found at '{self.db_path}'. Complete a ticket closeout first."
      )

    conn = self._connect_rw()
    try:
      cur = conn.cursor()
      if clean_run_id:
        cur.execute(
            "SELECT run_id, ticket_id, soak_invariant FROM ticket_runs WHERE run_id = ?",
            (clean_run_id,),
        )
        rows = cur.fetchall()
      elif repo_fingerprint:
        cur.execute(
            "SELECT run_id, ticket_id, soak_invariant FROM ticket_runs "
            "WHERE UPPER(ticket_id) = UPPER(?) AND repo_fingerprint = ? "
            "ORDER BY completed_at DESC",
            (clean_ticket, repo_fingerprint.strip()),
        )
        rows = cur.fetchall()
      else:
        cur.execute(
            "SELECT run_id, ticket_id, soak_invariant FROM ticket_runs "
            "WHERE UPPER(ticket_id) = UPPER(?) "
            "ORDER BY completed_at DESC",
            (clean_ticket,),
        )
        rows = cur.fetchall()

      if not rows:
        target_label = clean_run_id or clean_ticket
        raise ValueError(
            f"No telemetry run found matching '{target_label}' in '{self.db_path}'."
        )
      if len(rows) > 1 and not clean_run_id and not repo_fingerprint:
        raise ValueError(
            f"Multiple telemetry runs match ticket '{clean_ticket}' across repositories. "
            "Pass --workspace or --run-id to disambiguate."
        )

      target_run_id, resolved_ticket, existing_invariant = (
          rows[0][0],
          rows[0][1],
          rows[0][2],
      )
      effective_invariant = (
          clean_inv if clean_inv is not None else existing_invariant
      )
      updated_at = _utc_now_iso()
      cur.execute(
          """
          UPDATE ticket_runs
          SET soak_status = ?,
              soak_invariant = ?,
              soak_updated_at = ?
          WHERE run_id = ?
          """,
          (clean_status, effective_invariant, updated_at, target_run_id),
      )
      conn.commit()
    finally:
      conn.close()

    return {
        "runId": target_run_id,
        "ticketId": resolved_ticket,
        "dbPath": self.db_path,
        "soakStatus": clean_status,
        "soakInvariant": effective_invariant,
        "soakUpdatedAt": updated_at,
    }

  def _load_telemetry_snapshot_ro(
      self,
      *,
      clean_tier: str,
  ) -> Dict[str, Any]:
    """Load ticket runs, exposures by kind, and axis events strictly read-only."""
    soak_outcomes: Dict[str, int] = {status: 0 for status in VALID_SOAK_STATUSES}
    axis_counts: Dict[str, int] = {ax: 0 for ax in VALID_TRI_AXIS}
    autopilot_deferred_count = 0
    total_runs = 0
    total_critic_rounds = 0
    total_critic_blockers = 0
    total_bot_accepted = 0
    runs_by_id: Dict[str, Dict[str, Any]] = {}
    exposures_by_scar: Dict[Tuple[str, str], Set[str]] = {}
    cited_by_scar: Dict[Tuple[str, str], Set[str]] = {}
    triggered_by_scar: Dict[Tuple[str, str], Set[str]] = {}
    all_exposed_keys: Set[Tuple[str, str]] = set()
    axis_events_by_run: Dict[
        str, List[Tuple[Optional[str], Optional[str], str, str]]
    ] = {}

    conn = self._connect_ro()
    if conn is not None:
      try:
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='ticket_runs'"
        )
        if cur.fetchone() is not None:
          cur.execute(
              """
              SELECT run_id, makeflow_version, critic_rounds, critic_blockers,
                     bot_findings_accepted, soak_status
              FROM ticket_runs
              """
          )
          for row in cur.fetchall():
            total_runs += 1
            rid, ver, c_rounds, c_blockers, b_acc, s_status = row
            norm_soak = (
                str(s_status or "pending").strip().lower()
                if str(s_status or "pending").strip().lower() in soak_outcomes
                else "pending"
            )
            soak_outcomes[norm_soak] += 1
            total_critic_rounds += int(c_rounds or 0)
            total_critic_blockers += int(c_blockers or 0)
            total_bot_accepted += int(b_acc or 0)
            runs_by_id[str(rid)] = {
                "makeflow_version": str(ver or "unknown"),
                "soak_status": norm_soak,
                "critic_blockers": int(c_blockers or 0),
                "bot_findings_accepted": int(b_acc or 0),
            }

          bundled_pack_ids = load_bundled_pack_scar_ids(
              plugin_root=self.plugin_root
          )
          cur.execute(
              "SELECT run_id, scar_id, source_tier, exposure_kind FROM scar_exposures"
          )
          for rid, sid, src_tier, exp_kind in cur.fetchall():
            norm_sid = str(sid or "").strip().upper()
            raw_norm_tier = str(src_tier or "").strip().lower()
            norm_tier = (
                _normalize_legacy_source_tier(
                    norm_sid,
                    raw_norm_tier,
                    bundled_pack_ids=bundled_pack_ids,
                )
                or raw_norm_tier
            )
            norm_kind = str(exp_kind or "queried").strip().lower()
            if not norm_sid:
              continue
            all_exposed_keys.add((norm_sid, norm_tier))
            if clean_tier != "all" and norm_tier != clean_tier:
              continue
            key = (norm_sid, norm_tier)
            run_token = str(rid)
            exposures_by_scar.setdefault(key, set()).add(run_token)
            if norm_kind == "cited":
              cited_by_scar.setdefault(key, set()).add(run_token)
            elif norm_kind == "triggered":
              triggered_by_scar.setdefault(key, set()).add(run_token)

          cur.execute(
              "SELECT run_id, scar_id, source_tier, axis, disposition FROM axis_events"
          )
          for rid, sid, ev_tier, ax, disp in cur.fetchall():
            norm_ax = str(ax or "").strip().lower()
            norm_disp = str(disp or "").strip().lower()
            if norm_disp == "autopilot_deferred" or norm_ax == DEFERRED_AXIS:
              autopilot_deferred_count += 1
              continue
            if norm_ax in axis_counts:
              axis_counts[norm_ax] += 1
            norm_sid = str(sid).strip().upper() if sid and str(sid).strip() else None
            raw_ev_tier = (
                str(ev_tier).strip().lower()
                if ev_tier and str(ev_tier).strip()
                else None
            )
            norm_ev_tier = _normalize_legacy_source_tier(
                norm_sid, raw_ev_tier, bundled_pack_ids=bundled_pack_ids
            )
            axis_events_by_run.setdefault(str(rid), []).append(
                (norm_sid, norm_ev_tier, norm_ax, norm_disp)
            )
      finally:
        conn.close()

    return {
        "soak_outcomes": soak_outcomes,
        "axis_counts": axis_counts,
        "autopilot_deferred_count": autopilot_deferred_count,
        "total_runs": total_runs,
        "total_critic_rounds": total_critic_rounds,
        "total_critic_blockers": total_critic_blockers,
        "total_bot_accepted": total_bot_accepted,
        "runs_by_id": runs_by_id,
        "exposures_by_scar": exposures_by_scar,
        "cited_by_scar": cited_by_scar,
        "triggered_by_scar": triggered_by_scar,
        "all_exposed_keys": all_exposed_keys,
        "axis_events_by_run": axis_events_by_run,
    }

  def _rollup_scar_metrics(
      self,
      snapshot: Dict[str, Any],
      *,
      scar_id_filter: Optional[Set[str]] = None,
  ) -> List[Dict[str, Any]]:
    """Roll up per-scar exposure, citation, trigger, soak, and Axis counts."""
    runs_by_id = snapshot["runs_by_id"]
    exposures_by_scar = snapshot["exposures_by_scar"]
    cited_by_scar = snapshot["cited_by_scar"]
    triggered_by_scar = snapshot["triggered_by_scar"]
    axis_events_by_run = snapshot["axis_events_by_run"]

    rolled: List[Dict[str, Any]] = []
    for (scar_id, source_tier) in sorted(exposures_by_scar.keys()):
      if scar_id_filter is not None and scar_id not in scar_id_filter:
        continue
      run_ids = exposures_by_scar[(scar_id, source_tier)]
      cited_runs = cited_by_scar.get((scar_id, source_tier), set())
      triggered_runs = triggered_by_scar.get((scar_id, source_tier), set())
      n_exposed = len(run_ids)
      soak_pending = 0
      soak_healthy = 0
      soak_hotfix = 0
      soak_rollback = 0
      axis1_regressions = 0
      axis3a_count = 0
      axis3b_count = 0

      for rid in run_ids:
        run_meta = runs_by_id.get(rid, {})
        st = run_meta.get("soak_status", "pending")
        if st == "healthy":
          soak_healthy += 1
        elif st == "hotfix":
          soak_hotfix += 1
        elif st == "rollback":
          soak_rollback += 1
        else:
          soak_pending += 1

        events = axis_events_by_run.get(rid, [])

        def _matches_axis(target_ax: str) -> bool:
          for ev_sid, ev_tier, ax, _ in events:
            if ax != target_ax:
              continue
            if ev_sid is not None and ev_sid == scar_id and ev_tier == source_tier:
              return True
          return False

        if _matches_axis("axis1") or st in ("hotfix", "rollback"):
          axis1_regressions += 1
        if _matches_axis("axis3a"):
          axis3a_count += 1
        if _matches_axis("axis3b"):
          axis3b_count += 1

      failure_rate = round(axis1_regressions / n_exposed, 4) if n_exposed > 0 else 0.0
      rolled.append({
          "scarId": scar_id,
          "sourceTier": source_tier,
          "nExposed": n_exposed,
          "nCited": len(cited_runs),
          "nTriggered": len(triggered_runs),
          "runIds": frozenset(run_ids),
          "citedRunIds": frozenset(cited_runs),
          "triggeredRunIds": frozenset(triggered_runs),
          "soakPending": soak_pending,
          "soakHealthy": soak_healthy,
          "soakHotfix": soak_hotfix,
          "soakRollback": soak_rollback,
          "axis1Regressions": axis1_regressions,
          "axis1FailureRate": failure_rate,
          "axis3aCount": axis3a_count,
          "axis3bCount": axis3b_count,
      })
    return rolled

  def get_scar_exposure_metrics(
      self,
      *,
      scar_ids: Optional[Sequence[str]] = None,
      tier: str = "all",
  ) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Read cumulative exposure, citation, trigger, and soak metrics per scar read-only.

    Returns exact ``runIds``, ``citedRunIds``, and ``triggeredRunIds`` sets so
    callers can merge an active uningested session without double counting.

    Args:
      scar_ids: Optional sequence of scar IDs to filter results to.
      tier: Tier filter (``core-md``, ``bundled``, ``pack-bundled``,
        ``pack-local``, ``user``, ``project``, ``custom``, or ``all``).

    Returns:
      Mapping from ``(scar_id, source_tier)`` to cumulative telemetry metrics.

    Raises:
      ValueError: If ``tier`` is not in ``VALID_STATS_TIERS``.
    """
    clean_tier = str(tier or "all").strip().lower()
    if clean_tier not in VALID_STATS_TIERS:
      raise ValueError(
          f"Invalid tier filter '{tier}'. Expected one of: {', '.join(VALID_STATS_TIERS)}."
      )
    id_filter: Optional[Set[str]] = None
    if scar_ids is not None:
      id_filter = {
          str(sid).strip().upper()
          for sid in scar_ids
          if isinstance(sid, str) and sid.strip()
      }
      if not id_filter:
        return {}
    snapshot = self._load_telemetry_snapshot_ro(clean_tier=clean_tier)
    rolled = self._rollup_scar_metrics(snapshot, scar_id_filter=id_filter)
    return {(row["scarId"], row["sourceTier"]): row for row in rolled}

  def compute_stats(
      self,
      *,
      tier: str = "all",
      known_scars_by_tier: Optional[Dict[str, Sequence[str]]] = None,
  ) -> Dict[str, Any]:
    """Aggregate cross-repo ``N_exposed``, ``W_soak``, Axis 1/3a/3b, and zero-exposure metrics.

    Reads ``scar_telemetry.db`` strictly in read-only mode (and returns clean
    zero counts when the database file does not exist yet).

    Args:
      tier: Tier filter (``core-md``, ``bundled``, ``pack-bundled``,
        ``pack-local``, ``user``, ``project``, ``custom``, or ``all``).
      known_scars_by_tier: Optional mapping of tier names to known scar IDs
        used to compute zero-exposure scars.

    Returns:
      Structured statistics dictionary with ``dbPath``, ``tier``, ``summary``,
      ``scars``, and ``zeroExposureScars``.

    Raises:
      ValueError: If ``tier`` is not in ``VALID_STATS_TIERS``.
    """
    clean_tier = str(tier or "all").strip().lower()
    if clean_tier not in VALID_STATS_TIERS:
      raise ValueError(
          f"Invalid tier filter '{tier}'. Expected one of: {', '.join(VALID_STATS_TIERS)}."
      )

    snapshot = self._load_telemetry_snapshot_ro(clean_tier=clean_tier)
    rolled = self._rollup_scar_metrics(snapshot)
    scar_stats: List[Dict[str, Any]] = [
        {
            k: v
            for k, v in row.items()
            if k not in ("runIds", "citedRunIds", "triggeredRunIds")
        }
        for row in rolled
    ]

    all_exposed_keys = snapshot["all_exposed_keys"]
    zero_exposure: List[Dict[str, str]] = []
    if known_scars_by_tier:
      tiers_to_check = (
          list(VALID_SOURCE_TIERS) if clean_tier == "all" else [clean_tier]
      )
      for t_name in tiers_to_check:
        for sid in sorted(set(known_scars_by_tier.get(t_name, ()))):
          norm_sid = str(sid).strip().upper()
          if norm_sid and (norm_sid, t_name) not in all_exposed_keys:
            zero_exposure.append({"scarId": norm_sid, "sourceTier": t_name})

    axis_counts = snapshot["axis_counts"]
    return {
        "schemaVersion": TELEMETRY_SCHEMA_VERSION,
        "dbPath": self.db_path,
        "tier": clean_tier,
        "summary": {
            "totalRuns": snapshot["total_runs"],
            "uniqueScarsExposed": len(scar_stats),
            "zeroExposureCount": len(zero_exposure),
            "soakOutcomes": snapshot["soak_outcomes"],
            "axisCounts": axis_counts,
            "autopilotDeferredCount": snapshot["autopilot_deferred_count"],
            "axis3aCount": axis_counts["axis3a"],
            "axis3bCount": axis_counts["axis3b"],
            "totalCriticRounds": snapshot["total_critic_rounds"],
            "totalCriticBlockers": snapshot["total_critic_blockers"],
            "totalBotFindingsAccepted": snapshot["total_bot_accepted"],
        },
        "scars": scar_stats,
        "zeroExposureScars": zero_exposure,
    }

  def list_deferred_regrets(
      self,
      *,
      ticket_id: Optional[str] = None,
  ) -> List[Dict[str, Any]]:
    """List unreviewed autopilot-deferred regret summaries strictly read-only.

    Supports legacy ``scar_telemetry.db`` files lacking ``summary`` or
    ``reference`` columns on ``axis_events`` without mutating the database.

    Args:
      ticket_id: Optional ticket identifier filter (case-insensitive).

    Returns:
      List of deferred regret dictionaries ordered newest-run first.
    """
    conn = self._connect_ro()
    if conn is None:
      return []
    try:
      cur = conn.cursor()
      cur.execute(
          "SELECT name FROM sqlite_master WHERE type='table' "
          "AND name IN ('axis_events', 'ticket_runs')"
      )
      present_tables = {str(row[0]) for row in cur.fetchall()}
      if "axis_events" not in present_tables or "ticket_runs" not in present_tables:
        return []
      cur.execute("PRAGMA table_info(axis_events)")
      cols = {str(row[1]).strip().lower() for row in cur.fetchall() if len(row) > 1}
      summary_expr = "ae.summary" if "summary" in cols else "NULL"
      ref_expr = "ae.reference" if "reference" in cols else "NULL"

      where_parts = [
          "(LOWER(ae.disposition) = ? OR LOWER(ae.axis) = ?)"
      ]
      params: List[Any] = ["autopilot_deferred", DEFERRED_AXIS]
      if ticket_id is not None and str(ticket_id).strip():
        clean_ticket = canonicalize_ticket_id(str(ticket_id).strip())
        where_parts.append("UPPER(tr.ticket_id) = UPPER(?)")
        params.append(clean_ticket)

      sql = (
          f"SELECT ae.run_id, tr.ticket_id, tr.completed_at, ae.recorded_at, "
          f"ae.disposition, {summary_expr}, {ref_expr}, tr.soak_status "
          f"FROM axis_events AS ae "
          f"JOIN ticket_runs AS tr ON tr.run_id = ae.run_id "
          f"WHERE {' AND '.join(where_parts)} "
          f"ORDER BY tr.completed_at DESC, ae.id ASC"
      )
      cur.execute(sql, params)
      results: List[Dict[str, Any]] = []
      for row in cur.fetchall():
        results.append({
            "runId": str(row[0] or ""),
            "ticketId": str(row[1] or ""),
            "completedAt": str(row[2] or ""),
            "recordedAt": str(row[3] or ""),
            "disposition": str(row[4] or "autopilot_deferred").strip().lower(),
            "summary": str(row[5] or "").strip(),
            "reference": str(row[6] or "").strip(),
            "soakStatus": str(row[7] or "pending").strip().lower(),
        })
      return results
    finally:
      conn.close()

"""Multi-dimensional SQLite scar query engine, pipeline selectors, and tier shadowing (GH-317).

Provides the frozen ``ScarQueryFilter`` value object, pipeline status counters
and row selectors, FTS5/LIKE query execution with legacy curation column
migration, and namespace-safe cross-tier shadowing (``SCAR-LOCAL-DATA-0002``).
"""

from dataclasses import dataclass
import math
import os
import re
import sqlite3
from types import MappingProxyType
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from lib.config.defaults import (
    DEFAULT_SCAR_INCLUDE_DORMANT,
    DEFAULT_SCAR_QUERY_LIMIT,
)
from lib.config.normalizers import parse_scar_query_limit
from lib.reference_manuals import normalize_framework_key
from lib.scars.metadata import _normalize_workflow_phases, parse_json_list
from lib.scars.ontology import (
    TARGET_INT_TO_PHASE_LABEL,
    expand_query_languages,
    resolve_category_filter_tokens,
    resolve_excluded_category_tokens,
)
from lib.scars.schema import (
    LEGACY_LIFECYCLE_ALIASES,
    LIFECYCLE_ACTIVE,
    LIFECYCLE_AUTOMATED,
    LIFECYCLE_DORMANT,
    LIFECYCLE_HYBRID,
    _COMPLETE_SCAR_SQL,
    _NEEDS_IMPORTER_SQL,
    _NEEDS_PROBE_WRITER_SQL,
    _NEEDS_PROCESSING_SQL,
    _NEEDS_RECONCILIATION_SQL,
    _SCARS_COLUMN_DEFS,
    _UNVETTED_COMPLETE_SQL,
    _migrate_missing_curation_columns,
    normalize_lifecycle,
)


def _normalized_lifecycle_sql(col: str = "s.lifecycle") -> str:
  """Returns a SQLite expression normalizing legacy 'graduated' rows to 'automated'."""
  return (
      f"CASE WHEN LOWER(TRIM(COALESCE({col}, ''))) = 'graduated' "
      f"THEN '{LIFECYCLE_AUTOMATED}' "
      f"ELSE COALESCE(LOWER(NULLIF(TRIM({col}), '')), '{LIFECYCLE_ACTIVE}') END"
  )


def resolve_scar_query_limit(
    config: Optional[Mapping[str, Any]] = None,
) -> Optional[int]:
  """Resolves the effective default scar query limit from workflow config.

  Reads ``config["scars"]["queryLimit"]`` when a workflow configuration mapping
  is provided. Returns a positive integer cap (``>= 1``) when configured, or
  ``None`` (unlimited) when set to ``None``/``0``/``"unlimited"``, omitted, or
  invalid.

  Args:
    config: Optional resolved workflow configuration mapping containing a
      ``scars`` section.

  Returns:
    Positive integer scar query limit, or ``None`` for unlimited results.
  """
  if isinstance(config, Mapping):
    scars_cfg = config.get("scars")
    if isinstance(scars_cfg, Mapping):
      return parse_scar_query_limit(
          scars_cfg.get("queryLimit"), DEFAULT_SCAR_QUERY_LIMIT
      )
  return DEFAULT_SCAR_QUERY_LIMIT


def resolve_scar_include_dormant(
    config: Optional[Mapping[str, Any]] = None,
) -> bool:
  """Resolves the effective default includeDormant flag from workflow config.

  Reads ``config["scars"]["includeDormant"]`` when a workflow configuration
  mapping is provided and validates it as a strict boolean. Falls back to
  ``DEFAULT_SCAR_INCLUDE_DORMANT`` (True) when omitted or invalid.

  Args:
    config: Optional resolved workflow configuration mapping containing a
      ``scars`` section.

  Returns:
    Boolean indicating whether dormant scars are included by default.
  """
  if isinstance(config, Mapping):
    scars_cfg = config.get("scars")
    if isinstance(scars_cfg, Mapping):
      raw = scars_cfg.get("includeDormant")
      if isinstance(raw, bool):
        return raw
  return DEFAULT_SCAR_INCLUDE_DORMANT


@dataclass(frozen=True)
class ScarQueryFilter:
  """Immutable multi-dimensional filter specification for scar registry queries.

  Attributes:
    query: Optional keyword or scar ID search string.
    category: Optional category code or prose alias filter.
    language: Optional normalized language tag filter. Expands superset languages
      through ``expand_query_languages`` (for example ``typescript`` ->
      ``("typescript", "javascript")`` and ``cpp`` -> ``("cpp", "c")``).
    limit: Optional maximum number of matching scars to return (``None`` or
      ``0`` means unlimited; default ``None``).
    source: Optional source filter (``makeflow``, ``upstream``, ``local``,
      ``user``, or ``custom``).
    framework: Optional framework or library filter.
    application: Optional desktop application or external tool slug filter
      (for example ``blender``, ``godot``, or ``kicad``).
    diagnostic_code: Optional compiler or runtime diagnostic code filter.
    workflow_phase: Optional workflow phase label filter.
    mf_target: Optional Makeflow integer target filter.
    exclude_categories: Optional tuple of excluded category tokens.
    include_dormant: When True and ``lifecycle`` is None, include dormant rows
      alongside active and hybrid rows while still excluding automated rows
      (default True).
    lifecycle: Optional explicit lifecycle filter (``active``, ``hybrid``,
      ``automated``, ``dormant``, or ``all``; legacy ``graduated`` normalizes
      to ``automated``). Takes precedence over ``include_dormant`` when set.
    missing_enforcers: Optional tuple of lowercase enforcer tool prefixes (for
      example ``("semgrep",)``) whose ``automated`` scars stay active as prose
      during default or ``active`` hot queries.
  """

  query: str = ""
  category: Optional[str] = None
  language: Optional[str] = None
  limit: Optional[int] = DEFAULT_SCAR_QUERY_LIMIT
  source: Optional[str] = None
  framework: Optional[str] = None
  application: Optional[str] = None
  diagnostic_code: Optional[str] = None
  workflow_phase: Optional[str] = None
  mf_target: Optional[int] = None
  exclude_categories: Tuple[str, ...] = ()
  include_dormant: bool = DEFAULT_SCAR_INCLUDE_DORMANT
  lifecycle: Optional[str] = None
  missing_enforcers: Tuple[str, ...] = ()


def count_scar_pipeline_status(cur: sqlite3.Cursor) -> Dict[str, int]:
  """Counts total, complete, pipeline-pending, and curation-flagged scars.

  Args:
    cur: Open SQLite cursor on an initialized scars database.

  Returns:
    Dictionary with keys ``total``, ``complete``, ``needs_importer``,
    ``needs_probe_writer``, ``needs_processing``, ``needs_reconciliation``,
    ``active``, ``inactive``, ``vetted``, ``unvetted``, ``overridden``,
    ``lifecycle_active``, ``hybrid``, ``automated``, and ``dormant``.
  """
  cur.execute("PRAGMA table_info(scars)")
  cols = {r[1] for r in cur.fetchall()}
  has_lifecycle = "lifecycle" in cols

  cur.execute("SELECT COUNT(*) FROM scars")
  total = int(cur.fetchone()[0])
  cur.execute(f"SELECT COUNT(*) FROM scars WHERE {_COMPLETE_SCAR_SQL}")
  complete = int(cur.fetchone()[0])
  cur.execute(f"SELECT COUNT(*) FROM scars WHERE {_NEEDS_IMPORTER_SQL}")
  needs_importer = int(cur.fetchone()[0])
  cur.execute(f"SELECT COUNT(*) FROM scars WHERE {_NEEDS_PROBE_WRITER_SQL}")
  needs_probe_writer = int(cur.fetchone()[0])
  cur.execute(f"SELECT COUNT(*) FROM scars WHERE {_NEEDS_PROCESSING_SQL}")
  needs_processing = int(cur.fetchone()[0])
  cur.execute(f"SELECT COUNT(*) FROM scars WHERE {_NEEDS_RECONCILIATION_SQL}")
  needs_reconciliation = int(cur.fetchone()[0])
  cur.execute("SELECT COUNT(*) FROM scars WHERE COALESCE(active, 1) = 1")
  active = int(cur.fetchone()[0])
  cur.execute("SELECT COUNT(*) FROM scars WHERE COALESCE(active, 1) = 0")
  inactive = int(cur.fetchone()[0])
  cur.execute("SELECT COUNT(*) FROM scars WHERE COALESCE(vetted, 0) = 1")
  vetted = int(cur.fetchone()[0])
  cur.execute("SELECT COUNT(*) FROM scars WHERE COALESCE(vetted, 0) = 0")
  unvetted = int(cur.fetchone()[0])
  cur.execute("SELECT COUNT(*) FROM scars WHERE COALESCE(override, 0) = 1")
  overridden = int(cur.fetchone()[0])
  if has_lifecycle:
    lc_expr = _normalized_lifecycle_sql("lifecycle")
    cur.execute(
        f"SELECT COUNT(*) FROM scars WHERE {lc_expr} = '{LIFECYCLE_ACTIVE}'"
    )
    lifecycle_active = int(cur.fetchone()[0])
    cur.execute(
        f"SELECT COUNT(*) FROM scars WHERE {lc_expr} = '{LIFECYCLE_HYBRID}'"
    )
    hybrid = int(cur.fetchone()[0])
    cur.execute(
        f"SELECT COUNT(*) FROM scars WHERE {lc_expr} = '{LIFECYCLE_AUTOMATED}'"
    )
    automated = int(cur.fetchone()[0])
    cur.execute(
        f"SELECT COUNT(*) FROM scars WHERE {lc_expr} = '{LIFECYCLE_DORMANT}'"
    )
    dormant = int(cur.fetchone()[0])
  else:
    cur.execute(
        "SELECT COUNT(*) FROM scars "
        "WHERE LOWER(TRIM(COALESCE(graduation_status, ''))) LIKE 'dormant%'"
    )
    dormant = int(cur.fetchone()[0])
    hybrid = 0
    automated = 0
    lifecycle_active = max(0, total - dormant)
  return {
      "total": total,
      "complete": complete,
      "needs_importer": needs_importer,
      "needs_probe_writer": needs_probe_writer,
      "needs_processing": needs_processing,
      "needs_reconciliation": needs_reconciliation,
      "active": active,
      "inactive": inactive,
      "vetted": vetted,
      "unvetted": unvetted,
      "overridden": overridden,
      "lifecycle_active": lifecycle_active,
      "hybrid": hybrid,
      "automated": automated,
      "dormant": dormant,
  }


def select_scars_needing_importer(cur: sqlite3.Cursor) -> List[Dict[str, Any]]:
  """Selects scars needing Simple English transformation ordered by ``id ASC``.

  Args:
    cur: Open SQLite cursor on an initialized scars database.

  Returns:
    List of row dictionaries containing raw and transformed scar fields.
  """
  cur.execute(
      f"""
      SELECT id, ss_id, title, category, applies_when,
             raw_wound, raw_trap, raw_circuit_breaker, raw_reflex,
             wound, trap, circuit_breaker, reflex, socratic_probe
      FROM scars
      WHERE {_NEEDS_IMPORTER_SQL}
      ORDER BY id ASC
      """
  )
  cols = [desc[0] for desc in cur.description]
  return [dict(zip(cols, row)) for row in cur.fetchall()]


def select_scars_needing_probe_writer(
    cur: sqlite3.Cursor,
) -> List[Dict[str, Any]]:
  """Selects scars with complete Simple English fields needing ``socratic_probe``.

  Args:
    cur: Open SQLite cursor on an initialized scars database.

  Returns:
    List of row dictionaries ordered by ``id ASC``.
  """
  cur.execute(
      f"""
      SELECT id, ss_id, title, category, applies_when,
             raw_wound, raw_trap, raw_circuit_breaker, raw_reflex,
             wound, trap, circuit_breaker, reflex, socratic_probe
      FROM scars
      WHERE {_NEEDS_PROBE_WRITER_SQL}
      ORDER BY id ASC
      """
  )
  cols = [desc[0] for desc in cur.description]
  return [dict(zip(cols, row)) for row in cur.fetchall()]


def _pending_lifecycle_cols_sql(cur: sqlite3.Cursor) -> str:
  """Returns SQL projection for lifecycle and provenance columns safe on legacy DBs."""
  cur.execute("PRAGMA table_info(scars)")
  cols = {r[1] for r in cur.fetchall()}
  lc_sql = (
      f"{_normalized_lifecycle_sql('lifecycle')} AS lifecycle"
      if "lifecycle" in cols
      else (
          "CASE WHEN LOWER(TRIM(COALESCE(graduation_status, ''))) LIKE 'dormant%' "
          "THEN 'dormant' ELSE 'active' END AS lifecycle"
      )
  )
  enf_sql = "enforced_by" if "enforced_by" in cols else "NULL AS enforced_by"
  lic_sql = "license" if "license" in cols else "NULL AS license"
  src_sql = (
      "reference_source"
      if "reference_source" in cols
      else "NULL AS reference_source"
  )
  url_sql = (
      "reference_url" if "reference_url" in cols else "NULL AS reference_url"
  )
  av_sql = (
      "applies_versions"
      if "applies_versions" in cols
      else "NULL AS applies_versions"
  )
  sup_sql = (
      "superseded_in" if "superseded_in" in cols else "NULL AS superseded_in"
  )
  return f"{lc_sql}, {enf_sql}, {lic_sql}, {src_sql}, {url_sql}, {av_sql}, {sup_sql}"


def select_scars_needing_processing(
    cur: sqlite3.Cursor,
) -> List[Dict[str, Any]]:
  """Selects active non-overridden scars missing prose or ``socratic_probe``.

  Args:
    cur: Open SQLite cursor on an initialized scars database.

  Returns:
    List of row dictionaries ordered by ``id ASC``.
  """
  lc_cols = _pending_lifecycle_cols_sql(cur)
  cur.execute(
      f"""
      SELECT id, ss_id, title, category, applies_when, source, raw_hash,
             raw_wound, raw_trap, raw_circuit_breaker, raw_reflex,
             wound, trap, circuit_breaker, reflex, socratic_probe,
             keywords, languages, active, vetted, override, override_notes,
             {lc_cols}
      FROM scars
      WHERE {_NEEDS_PROCESSING_SQL}
      ORDER BY id ASC
      """
  )
  cols = [desc[0] for desc in cur.description]
  return [dict(zip(cols, row)) for row in cur.fetchall()]


def select_scars_needing_reconciliation(
    cur: sqlite3.Cursor,
) -> List[Dict[str, Any]]:
  """Selects active overridden scars awaiting reconciliation (``vetted = 0``).

  Args:
    cur: Open SQLite cursor on an initialized scars database.

  Returns:
    List of row dictionaries ordered by ``id ASC`` including both new
    ``raw_*`` fields and preserved overridden fields.
  """
  lc_cols = _pending_lifecycle_cols_sql(cur)
  cur.execute(
      f"""
      SELECT id, ss_id, title, category, applies_when, source, raw_hash,
             raw_wound, raw_trap, raw_circuit_breaker, raw_reflex,
             wound, trap, circuit_breaker, reflex, socratic_probe,
             keywords, languages, active, vetted, override, override_notes,
             {lc_cols}
      FROM scars
      WHERE {_NEEDS_RECONCILIATION_SQL}
      ORDER BY id ASC
      """
  )
  cols = [desc[0] for desc in cur.description]
  return [dict(zip(cols, row)) for row in cur.fetchall()]


def select_unvetted_complete_scars(
    cur: sqlite3.Cursor,
) -> List[Dict[str, Any]]:
  """Selects active complete non-overridden scars awaiting vetting (``vetted = 0``).

  Args:
    cur: Open SQLite cursor on an initialized scars database.

  Returns:
    List of row dictionaries ordered by ``id ASC``.
  """
  lc_cols = _pending_lifecycle_cols_sql(cur)
  cur.execute(
      f"""
      SELECT id, ss_id, title, category, applies_when, source, raw_hash,
             raw_wound, raw_trap, raw_circuit_breaker, raw_reflex,
             wound, trap, circuit_breaker, reflex, socratic_probe,
             keywords, languages, active, vetted, override, override_notes,
             {lc_cols}
      FROM scars
      WHERE {_UNVETTED_COMPLETE_SQL}
      ORDER BY id ASC
      """
  )
  cols = [desc[0] for desc in cur.description]
  return [dict(zip(cols, row)) for row in cur.fetchall()]


def select_scar_row_by_id(
    cur: sqlite3.Cursor,
    scar_id: str,
) -> Optional[Dict[str, Any]]:
  """Selects all canonical ``scars`` columns for a single committed scar ID.

  Args:
    cur: Open SQLite cursor on an initialized scars database.
    scar_id: Canonical Makeflow primary key in ``scars.id``.

  Returns:
    Dictionary containing all available canonical columns when found, or
    ``None`` when no matching row exists.
  """
  cur.execute("PRAGMA table_info(scars)")
  existing_cols = {r[1] for r in cur.fetchall()}
  cols = [col_name for col_name, _ in _SCARS_COLUMN_DEFS if col_name in existing_cols]
  cur.execute(
      f"SELECT {', '.join(cols)} FROM scars WHERE id = ?",
      (scar_id,),
  )
  row = cur.fetchone()
  if row is None:
    return None
  result = dict(zip(cols, row))
  if "lifecycle" not in result:
    grad = str(result.get("graduation_status") or "").strip().lower()
    result["lifecycle"] = "dormant" if grad.startswith("dormant") else "active"
  else:
    raw_lc = str(result.get("lifecycle") or "").strip().lower()
    result["lifecycle"] = LEGACY_LIFECYCLE_ALIASES.get(
        raw_lc, raw_lc or LIFECYCLE_ACTIVE
    )
  if "enforced_by" not in result:
    result["enforced_by"] = None
  for prov_col in (
      "license",
      "reference_source",
      "reference_url",
      "applies_versions",
      "superseded_in",
  ):
    if prov_col not in result:
      result[prov_col] = None
  if "applications" not in result:
    result["applications"] = "[]"
  return result


DEFAULT_FTS_BM25_COLUMN_WEIGHTS: Mapping[str, float] = MappingProxyType({
    "id": 10.0,
    "original_id": 10.0,
    "keywords": 10.0,
    "title": 8.0,
    "diagnostic_codes": 8.0,
    "applies_when": 5.0,
    "languages": 4.0,
    "frameworks": 4.0,
    "applications": 4.0,
    "category": 3.0,
    "workflow_phases": 1.0,
    "wound": 0.5,
    "trap": 0.5,
    "reflex": 0.5,
    "socratic_probe": 0.5,
    "source": 0.0,
})
DEFAULT_FTS_BM25_FALLBACK_WEIGHT: float = 1.0
FTS_HIGH_SIGNAL_COLUMNS: FrozenSet[str] = frozenset({
    "id",
    "original_id",
    "keywords",
    "title",
    "diagnostic_codes",
    "applies_when",
    "languages",
    "frameworks",
    "applications",
    "category",
})


def _validate_bm25_weights(
    column_weights: Optional[Mapping[str, float]] = None,
) -> Dict[str, float]:
  """Merges and validates optional FTS5 BM25 column weight overrides.

  Enforces finite, non-negative numeric weights so invalid overrides fail
  closed with ``ValueError`` before SQL assembly.

  Args:
    column_weights: Optional mapping of lowercase ``scars_fts`` column names to
      non-negative finite float weights overriding
      ``DEFAULT_FTS_BM25_COLUMN_WEIGHTS``.

  Returns:
    Validated column-name to float weight dictionary.

  Raises:
    ValueError: If ``column_weights`` is not a mapping or contains invalid
      column names or non-finite, boolean, or negative weights.
  """
  merged: Dict[str, float] = dict(DEFAULT_FTS_BM25_COLUMN_WEIGHTS)
  if column_weights is None:
    return merged
  if not isinstance(column_weights, Mapping):
    raise ValueError(
        "bm25_weights must be a mapping of column names to non-negative floats."
    )
  for raw_col, raw_weight in column_weights.items():
    if not isinstance(raw_col, str) or not raw_col.strip():
      raise ValueError("bm25_weights keys must be non-empty column name strings.")
    if isinstance(raw_weight, bool) or not isinstance(raw_weight, (int, float)):
      raise ValueError(
          f"bm25_weights[{raw_col!r}] must be a finite non-negative float."
      )
    weight = float(raw_weight)
    if not math.isfinite(weight) or weight < 0.0:
      raise ValueError(
          f"bm25_weights[{raw_col!r}] must be a finite non-negative float."
      )
    merged[raw_col.strip().lower()] = weight
  return merged


def _inspect_fts_columns(cur: sqlite3.Cursor) -> Tuple[str, ...]:
  """Returns live ``scars_fts`` column names in declaration order via PRAGMA."""
  try:
    cur.execute("PRAGMA table_info(scars_fts)")
    return tuple(
        str(row[1]).strip().lower()
        for row in cur.fetchall()
        if row and len(row) > 1 and row[1] is not None and str(row[1]).strip()
    )
  except sqlite3.OperationalError:
    return ()


def build_fts_bm25_sql(
    fts_columns: Sequence[str],
    *,
    column_weights: Optional[Mapping[str, float]] = None,
) -> Tuple[str, Tuple[float, ...]]:
  """Builds a parameterized ``bm25(scars_fts, ...)`` SQL expression for live columns.

  Inspects the live column sequence from ``PRAGMA table_info(scars_fts)`` so
  legacy SQLite databases with fewer FTS5 columns stay backward compatible
  without raising ``sqlite3.OperationalError``.

  Args:
    fts_columns: Ordered sequence of ``scars_fts`` column names.
    column_weights: Optional mapping overriding default per-column weights.

  Returns:
    Tuple of ``(sql_expr, bind_params)``. Falls back to ``("fts.rank", ())``
    when ``fts_columns`` is empty.

  Raises:
    ValueError: If ``column_weights`` contains invalid keys or weights.
  """
  resolved = _validate_bm25_weights(column_weights)
  normalized_cols = [
      str(col).strip().lower()
      for col in fts_columns
      if col is not None and str(col).strip()
  ]
  if not normalized_cols:
    return "fts.rank", ()
  weights = tuple(
      resolved.get(col, DEFAULT_FTS_BM25_FALLBACK_WEIGHT)
      for col in normalized_cols
  )
  placeholders = ", ".join(["?"] * len(weights))
  return f"bm25(scars_fts, {placeholders})", weights


_FTS_TOKEN_RE = re.compile(r"[a-zA-Z0-9_\-]+")
_MIN_FALLBACK_PREFIX_LEN = 4
_QUERY_STOPWORDS: FrozenSet[str] = frozenset({
    "a",
    "about",
    "across",
    "after",
    "all",
    "also",
    "an",
    "and",
    "any",
    "are",
    "as",
    "at",
    "be",
    "been",
    "before",
    "between",
    "but",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "during",
    "each",
    "every",
    "for",
    "from",
    "had",
    "has",
    "have",
    "how",
    "if",
    "in",
    "into",
    "is",
    "it",
    "its",
    "just",
    "may",
    "more",
    "most",
    "must",
    "my",
    "no",
    "not",
    "of",
    "on",
    "only",
    "onto",
    "or",
    "our",
    "over",
    "per",
    "should",
    "so",
    "some",
    "such",
    "than",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "this",
    "those",
    "through",
    "to",
    "under",
    "upon",
    "use",
    "used",
    "using",
    "very",
    "via",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "who",
    "why",
    "will",
    "with",
    "within",
    "without",
    "would",
    "you",
    "your",
})


def _filter_query_stopwords(tokens: Sequence[str]) -> Tuple[str, ...]:
  """Deduplicates tokens case-insensitively and strips common English stopwords.

  Preserves scar IDs and technical identifiers. When every extracted token is a
  stopword, returns the deduplicated raw tokens so explicit stopword queries do
  not degrade to empty searches.
  """
  deduped: List[str] = []
  seen: Set[str] = set()
  for raw_tok in tokens:
    cleaned = raw_tok.replace('"', "").strip()
    if not cleaned:
      continue
    lowered = cleaned.lower()
    if lowered not in seen:
      seen.add(lowered)
      deduped.append(cleaned)
  if not deduped:
    return ()
  content = tuple(tok for tok in deduped if tok.lower() not in _QUERY_STOPWORDS)
  return content if content else tuple(deduped)


def _extract_fts_query_tokens(query: str) -> Tuple[str, ...]:
  """Tokenizes a free-text FTS5 query and strips common English stopwords."""
  return _filter_query_stopwords(_FTS_TOKEN_RE.findall(query))


def _build_fts_token_clause(token: str, *, allow_prefix: bool = True) -> str:
  """Builds a single FTS5 MATCH clause for one sanitized token."""
  cleaned = token.replace('"', "").strip()
  if not cleaned:
    return ""
  if allow_prefix:
    return f'("{cleaned}" OR "{cleaned}"*)'
  return f'"{cleaned}"'


def _sanitize_fts_query(
    query: str,
    *,
    operator: str = "AND",
    allow_short_prefix: Optional[bool] = None,
) -> str:
  """Sanitizes user search query for safe FTS5 MATCH evaluation."""
  tokens = _extract_fts_query_tokens(query)
  if not tokens:
    return ""
  is_or = operator.upper() == "OR"
  short_prefix = (not is_or) if allow_short_prefix is None else allow_short_prefix
  clauses = []
  for tok in tokens:
    clause = _build_fts_token_clause(
        tok,
        allow_prefix=(short_prefix or len(tok) >= _MIN_FALLBACK_PREFIX_LEN),
    )
    if clause:
      clauses.append(clause)
  if not clauses:
    return ""
  if is_or:
    return " OR ".join(clauses)
  return " AND ".join(clauses)


def _compute_quorum_threshold(token_count: int) -> int:
  """Returns minimum distinct matched-token quorum for multi-term fallback."""
  if token_count < 3:
    return max(1, token_count)
  return max(2, (token_count * 2 + 4) // 5)


def _select_quorum_candidates(
    scored_rows: Sequence[Tuple[int, float, Dict[str, Any]]],
    token_count: int,
    *,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
  """Selects and orders candidate scars by tiered multi-term quorum and BM25 rank.

  For ``K >= 3`` content tokens, prefers candidates reaching
  ``quorum = max(2, ceil(K * 0.4))``. When zero candidates reach ``quorum``,
  steps down to the highest non-empty match-count tier ``>= 2``. Falls back to
  1-of-``K`` matches only when zero candidates match 2 or more content tokens.
  Orders selected candidates by ``(matched_token_count DESC, bm25_rank ASC,
  id ASC)`` and applies ``limit`` only after tier selection.
  """
  valid: List[Tuple[int, float, Dict[str, Any]]] = []
  for match_count, raw_rank, row in scored_rows:
    if match_count <= 0:
      continue
    rank_val = float(raw_rank) if math.isfinite(float(raw_rank)) else 0.0
    valid.append((int(match_count), rank_val, row))
  if not valid:
    return []

  quorum = _compute_quorum_threshold(token_count)
  selected = [item for item in valid if item[0] >= quorum]
  if not selected:
    best_count = max(item[0] for item in valid)
    if best_count >= 2:
      selected = [item for item in valid if item[0] == best_count]
    else:
      selected = list(valid)

  selected.sort(key=lambda item: (-item[0], item[1], str(item[2].get("id") or "")))
  if limit is not None:
    selected = selected[:limit]
  return [item[2] for item in selected]


def _count_like_token_matches(
    row: Mapping[str, Any],
    tokens: Sequence[str],
) -> int:
  """Counts distinct query tokens matching searchable text fields on a scar row."""
  text_parts: List[str] = [
      str(row.get("title") or ""),
      str(row.get("wound") or ""),
      str(row.get("trap") or ""),
      str(row.get("reflex") or ""),
      str(row.get("socratic_probe") or ""),
      str(row.get("appliesWhen") or ""),
      str(row.get("id") or ""),
      str(row.get("original_id") or ""),
  ]
  for list_key in ("keywords", "languages", "frameworks", "applications", "diagnostic_codes"):
    raw_items = row.get(list_key)
    if isinstance(raw_items, (list, tuple)):
      text_parts.extend(str(item) for item in raw_items)
  haystack = " ".join(text_parts).lower()
  return sum(1 for tok in tokens if tok in haystack)


def _format_scar_row(row: Any) -> Dict[str, Any]:
  """Formats a SQLite row tuple into a structured scar dictionary."""
  phases = parse_json_list(row[5] or "[]")

  socratic_probe = row[12] if len(row) > 12 and row[12] is not None else ""
  source = row[13] if len(row) > 13 and row[13] is not None else "upstream"
  orig_id = row[14] if len(row) > 14 and row[14] is not None else None
  raw_hash = row[15] if len(row) > 15 and row[15] is not None else None
  keywords = parse_json_list(row[16]) if len(row) > 16 else []
  languages = parse_json_list(row[17]) if len(row) > 17 else []
  frameworks = parse_json_list(row[18]) if len(row) > 18 else []
  diag_codes = parse_json_list(row[19]) if len(row) > 19 else []
  ss_targets = parse_json_list(row[20]) if len(row) > 20 else []
  mf_targets_raw = parse_json_list(row[21]) if len(row) > 21 else []
  mf_targets: List[int] = []
  for item in mf_targets_raw:
    try:
      mf_targets.append(int(item))
    except (TypeError, ValueError):
      continue
  raw_lifecycle = row[22] if len(row) > 22 and row[22] is not None else LIFECYCLE_ACTIVE
  cleaned_lc = str(raw_lifecycle).strip().lower() or LIFECYCLE_ACTIVE
  lifecycle = LEGACY_LIFECYCLE_ALIASES.get(cleaned_lc, cleaned_lc)
  raw_enforced = row[23] if len(row) > 23 and row[23] is not None else None
  enforced_by = (
      str(raw_enforced).strip()
      if raw_enforced is not None and str(raw_enforced).strip()
      else None
  )
  raw_license = row[24] if len(row) > 24 and row[24] is not None else None
  license_val = (
      str(raw_license).strip()
      if raw_license is not None and str(raw_license).strip()
      else None
  )
  raw_ref_source = row[25] if len(row) > 25 and row[25] is not None else None
  reference_source = (
      str(raw_ref_source).strip()
      if raw_ref_source is not None and str(raw_ref_source).strip()
      else None
  )
  raw_ref_url = row[26] if len(row) > 26 and row[26] is not None else None
  reference_url = (
      str(raw_ref_url).strip()
      if raw_ref_url is not None and str(raw_ref_url).strip()
      else None
  )
  raw_applies_ver = row[27] if len(row) > 27 and row[27] is not None else None
  applies_versions = (
      str(raw_applies_ver).strip()
      if raw_applies_ver is not None and str(raw_applies_ver).strip()
      else None
  )
  raw_superseded = row[28] if len(row) > 28 and row[28] is not None else None
  superseded_in = (
      str(raw_superseded).strip()
      if raw_superseded is not None and str(raw_superseded).strip()
      else None
  )
  applications = parse_json_list(row[29]) if len(row) > 29 else []

  return {
      "id": row[0],
      "title": row[1],
      "category": row[2],
      "categorySlug": row[3],
      "visibility": row[4],
      "workflowPhases": phases,
      "workflow_phases": phases,
      "ssTargets": ss_targets,
      "ss_targets": ss_targets,
      "mfTargets": mf_targets,
      "mf_targets": mf_targets,
      "appliesWhen": row[6],
      "graduationStatus": row[7],
      "lifecycle": lifecycle,
      "enforcedBy": enforced_by,
      "enforced_by": enforced_by,
      "license": license_val,
      "referenceSource": reference_source,
      "reference_source": reference_source,
      "referenceUrl": reference_url,
      "reference_url": reference_url,
      "appliesVersions": applies_versions,
      "applies_versions": applies_versions,
      "supersededIn": superseded_in,
      "superseded_in": superseded_in,
      "wound": row[8],
      "trap": row[9],
      "circuitBreaker": row[10],
      "reflex": row[11],
      "socraticProbe": socratic_probe,
      "socratic_probe": socratic_probe,
      "source": source,
      "originalId": orig_id,
      "original_id": orig_id,
      "rawHash": raw_hash,
      "raw_hash": raw_hash,
      "keywords": keywords,
      "languages": languages,
      "frameworks": frameworks,
      "applications": applications,
      "diagnosticCodes": diag_codes,
      "diagnostic_codes": diag_codes,
  }


def format_mcp_scar(
    scar: Mapping[str, Any],
    *,
    include_metadata: bool = False,
) -> Dict[str, Any]:
  """Formats one internal scar row dictionary for MCP ``workflow_query_scars`` responses.

  Emits only the essential agent-facing fields by default (``id``, ``title``,
  ``wound``, ``trap``, non-empty ``circuit_breaker``, ``reflex``,
  ``socratic_probe``, and non-empty ``applications``, ``applies_versions``, or
  ``superseded_in``) with zero ``keywords`` and zero duplicate camelCase keys.
  When ``include_metadata`` is ``True``, emits all 30 canonical snake_case fields
  with fresh list copies and zero duplicate camelCase keys.

  Args:
    scar: Full internal scar dictionary produced by ``query_scars()`` or
      ``_format_scar_row()``.
    include_metadata: When True, include taxonomy, targeting, lifecycle,
      version scope, and provenance metadata fields using canonical snake_case
      keys.

  Returns:
    New dictionary formatted for the MCP wire boundary without mutating
    ``scar``.
  """
  circuit_breaker_raw = (
      scar.get("circuit_breaker")
      if "circuit_breaker" in scar
      else scar.get("circuitBreaker")
  )
  circuit_breaker = "" if circuit_breaker_raw is None else str(circuit_breaker_raw)
  socratic_probe_raw = (
      scar.get("socratic_probe")
      if "socratic_probe" in scar
      else scar.get("socraticProbe")
  )
  socratic_probe = "" if socratic_probe_raw is None else str(socratic_probe_raw)
  applies_versions_raw = (
      scar.get("applies_versions")
      if "applies_versions" in scar
      else scar.get("appliesVersions")
  )
  applies_versions = (
      str(applies_versions_raw).strip()
      if applies_versions_raw is not None and str(applies_versions_raw).strip()
      else None
  )
  superseded_in_raw = (
      scar.get("superseded_in")
      if "superseded_in" in scar
      else scar.get("supersededIn")
  )
  superseded_in = (
      str(superseded_in_raw).strip()
      if superseded_in_raw is not None and str(superseded_in_raw).strip()
      else None
  )

  raw_apps = scar.get("applications")
  applications = (
      [str(a).strip() for a in raw_apps if str(a).strip()]
      if isinstance(raw_apps, (list, tuple))
      else []
  )

  if not include_metadata:
    slim: Dict[str, Any] = {
        "id": scar.get("id", ""),
        "title": scar.get("title", ""),
        "wound": scar.get("wound", ""),
        "trap": scar.get("trap", ""),
    }
    if circuit_breaker.strip():
      slim["circuit_breaker"] = circuit_breaker
    slim["reflex"] = scar.get("reflex", "")
    slim["socratic_probe"] = socratic_probe
    if applications:
      slim["applications"] = applications
    if applies_versions:
      slim["applies_versions"] = applies_versions
    if superseded_in:
      slim["superseded_in"] = superseded_in
    return slim

  def _first_val(snake_key: str, camel_key: str, default: Any = None) -> Any:
    if snake_key in scar:
      return scar[snake_key]
    if camel_key in scar:
      return scar[camel_key]
    return default

  def _copy_list(snake_key: str, camel_key: str) -> List[Any]:
    raw = _first_val(snake_key, camel_key, [])
    return list(raw) if isinstance(raw, (list, tuple)) else []

  return {
      "id": scar.get("id", ""),
      "title": scar.get("title", ""),
      "category": scar.get("category", ""),
      "category_slug": _first_val("category_slug", "categorySlug", ""),
      "visibility": scar.get("visibility", ""),
      "workflow_phases": _copy_list("workflow_phases", "workflowPhases"),
      "ss_targets": _copy_list("ss_targets", "ssTargets"),
      "mf_targets": _copy_list("mf_targets", "mfTargets"),
      "applies_when": _first_val("applies_when", "appliesWhen", ""),
      "graduation_status": _first_val(
          "graduation_status", "graduationStatus", ""
      ),
      "lifecycle": scar.get("lifecycle", LIFECYCLE_ACTIVE),
      "enforced_by": _first_val("enforced_by", "enforcedBy", None),
      "license": scar.get("license", None),
      "reference_source": _first_val(
          "reference_source", "referenceSource", None
      ),
      "reference_url": _first_val("reference_url", "referenceUrl", None),
      "applies_versions": applies_versions,
      "superseded_in": superseded_in,
      "wound": scar.get("wound", ""),
      "trap": scar.get("trap", ""),
      "circuit_breaker": circuit_breaker,
      "reflex": scar.get("reflex", ""),
      "socratic_probe": socratic_probe,
      "source": scar.get("source", "upstream"),
      "original_id": _first_val("original_id", "originalId", None),
      "raw_hash": _first_val("raw_hash", "rawHash", None),
      "keywords": _copy_list("keywords", "keywords"),
      "languages": _copy_list("languages", "languages"),
      "frameworks": _copy_list("frameworks", "frameworks"),
      "applications": _copy_list("applications", "applications"),
      "diagnostic_codes": _copy_list("diagnostic_codes", "diagnosticCodes"),
  }


def _is_row_shadowed(
    row: Dict[str, Any],
    shadowed_primary_ids: Set[str],
    shadowed_original_ids: Set[str],
) -> bool:
  """Returns True when a lower-precedence row is shadowed by higher-precedence tier IDs."""
  row_id = str(row.get("id") or "").strip().upper()
  raw_orig = (
      row.get("originalId") if "originalId" in row else row.get("original_id")
  )
  row_orig_id = str(raw_orig or "").strip().upper()

  if row_id and (
      row_id in shadowed_primary_ids
      or row_id in shadowed_original_ids
  ):
    return True
  if row_orig_id and (
      row_orig_id in shadowed_primary_ids
      or row_orig_id in shadowed_original_ids
  ):
    return True
  return False


def _inspect_scars_table_capabilities(
    cur: sqlite3.Cursor,
) -> Optional[Dict[str, Any]]:
  """Inspects available columns and builds the canonical SELECT projection."""
  cur.execute(
      "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
  )
  if not cur.fetchone():
    return None

  cur.execute("PRAGMA table_info(scars)")
  cols = {r[1] for r in cur.fetchall()}
  for req_col in ("wound", "trap", "reflex", "socratic_probe"):
    if req_col not in cols:
      return None

  caps: Dict[str, Any] = {
      "has_source": "source" in cols,
      "has_orig_id": "original_id" in cols,
      "has_raw_hash": "raw_hash" in cols,
      "has_keywords": "keywords" in cols,
      "has_languages": "languages" in cols,
      "has_frameworks": "frameworks" in cols,
      "has_diag_codes": "diagnostic_codes" in cols,
      "has_ss_targets": "ss_targets" in cols,
      "has_mf_targets": "mf_targets" in cols,
      "has_raw_cb": "raw_circuit_breaker" in cols,
      "has_cb": "circuit_breaker" in cols,
      "has_override": "override" in cols,
      "has_lifecycle": "lifecycle" in cols,
      "has_enforced_by": "enforced_by" in cols,
      "has_license": "license" in cols,
      "has_reference_source": "reference_source" in cols,
      "has_reference_url": "reference_url" in cols,
      "has_applies_versions": "applies_versions" in cols,
      "has_superseded_in": "superseded_in" in cols,
      "has_applications": "applications" in cols,
  }
  cb_expr = "COALESCE(s.circuit_breaker, '')" if caps["has_cb"] else "''"
  source_col = "s.source" if caps["has_source"] else "'upstream' AS source"
  orig_id_col = (
      "s.original_id" if caps["has_orig_id"] else "NULL AS original_id"
  )
  raw_hash_col = "s.raw_hash" if caps["has_raw_hash"] else "NULL AS raw_hash"
  keywords_col = (
      "s.keywords" if caps["has_keywords"] else "'[]' AS keywords"
  )
  languages_col = (
      "s.languages" if caps["has_languages"] else "'[]' AS languages"
  )
  frameworks_col = (
      "s.frameworks" if caps["has_frameworks"] else "'[]' AS frameworks"
  )
  diag_codes_col = (
      "s.diagnostic_codes"
      if caps["has_diag_codes"]
      else "'[]' AS diagnostic_codes"
  )
  ss_targets_col = (
      "s.ss_targets" if caps["has_ss_targets"] else "'[]' AS ss_targets"
  )
  mf_targets_col = (
      "s.mf_targets" if caps["has_mf_targets"] else "'[]' AS mf_targets"
  )
  lifecycle_col = (
      f"{_normalized_lifecycle_sql('s.lifecycle')} AS lifecycle"
      if caps["has_lifecycle"]
      else (
          "CASE WHEN LOWER(TRIM(COALESCE(s.graduation_status, ''))) LIKE 'dormant%' "
          "THEN 'dormant' ELSE 'active' END AS lifecycle"
      )
  )
  enforced_by_col = (
      "s.enforced_by" if caps["has_enforced_by"] else "NULL AS enforced_by"
  )
  license_col = "s.license" if caps["has_license"] else "NULL AS license"
  reference_source_col = (
      "s.reference_source"
      if caps["has_reference_source"]
      else "NULL AS reference_source"
  )
  reference_url_col = (
      "s.reference_url"
      if caps["has_reference_url"]
      else "NULL AS reference_url"
  )
  applies_versions_col = (
      "s.applies_versions"
      if caps["has_applies_versions"]
      else "NULL AS applies_versions"
  )
  superseded_in_col = (
      "s.superseded_in"
      if caps["has_superseded_in"]
      else "NULL AS superseded_in"
  )
  applications_col = (
      "s.applications"
      if caps["has_applications"]
      else "'[]' AS applications"
  )

  caps["select_fields"] = (
      "s.id, s.title, s.category, s.category_slug, s.visibility,"
      " s.workflow_phases, s.applies_when, s.graduation_status, s.wound,"
      f" s.trap, {cb_expr}, s.reflex, s.socratic_probe,"
      f" {source_col}, {orig_id_col}, {raw_hash_col},"
      f" {keywords_col}, {languages_col}, {frameworks_col}, {diag_codes_col},"
      f" {ss_targets_col}, {mf_targets_col},"
      f" {lifecycle_col}, {enforced_by_col},"
      f" {license_col}, {reference_source_col}, {reference_url_col},"
      f" {applies_versions_col}, {superseded_in_col}, {applications_col} "
  )
  return caps


_LEGACY_PROSE_DELIM_SQL: Tuple[str, ...] = (
    "','",
    "'.'",
    "':'",
    "';'",
    "'('",
    "')'",
    "'/'",
    "'-'",
    "CHAR(10)",
    "CHAR(9)",
)


def _legacy_boundary_norm_sql(col: str) -> str:
  """Builds a static SQLite expression normalizing delimiters around prose text."""
  expr = f"LOWER(COALESCE({col}, ''))"
  for delim_sql in _LEGACY_PROSE_DELIM_SQL:
    expr = f"REPLACE({expr}, {delim_sql}, ' ')"
  return f"(' ' || {expr} || ' ')"


def _build_legacy_prose_lang_clause(lang_tok: str) -> Tuple[str, List[str]]:
  """Builds a parameterized legacy prose predicate safe for single-char tokens."""
  if len(lang_tok) == 1:
    pattern = f"% {lang_tok} %"
    clause = (
        f"({_legacy_boundary_norm_sql('s.applies_when')} LIKE ? "
        f"OR {_legacy_boundary_norm_sql('s.title')} LIKE ? "
        f"OR {_legacy_boundary_norm_sql('s.reflex')} LIKE ?)"
    )
    return clause, [pattern, pattern, pattern]
  pattern = f"%{lang_tok}%"
  clause = (
      "(LOWER(s.applies_when) LIKE ? OR LOWER(s.title) LIKE ? "
      "OR LOWER(s.reflex) LIKE ?)"
  )
  return clause, [pattern, pattern, pattern]


def _append_filter_clauses(
    base_sql: str,
    params_list: List[Any],
    caps: Dict[str, Any],
    qfilter: ScarQueryFilter,
    excluded_tokens: Sequence[str],
) -> Optional[str]:
  """Appends completeness, source, category, language, framework, diagnostic, and phase filters."""
  sql_out = (
      base_sql
      + "AND COALESCE(s.active, 1) = 1 "
      + "AND s.wound IS NOT NULL AND TRIM(s.wound) != '' "
      + "AND s.trap IS NOT NULL AND TRIM(s.trap) != '' "
      + "AND s.reflex IS NOT NULL AND TRIM(s.reflex) != '' "
      + "AND s.socratic_probe IS NOT NULL AND TRIM(s.socratic_probe) != '' "
  )
  if caps["has_lifecycle"]:
    lifecycle_expr = _normalized_lifecycle_sql("s.lifecycle")
    enforcer_fallback_sql = ""
    enforcer_fallback_params: List[str] = []
    if qfilter.missing_enforcers and caps["has_enforced_by"]:
      enforcer_clauses = " OR ".join(
          "LOWER(TRIM(COALESCE(s.enforced_by, ''))) LIKE ?"
          for _ in qfilter.missing_enforcers
      )
      enforcer_fallback_sql = (
          f" OR ({lifecycle_expr} = '{LIFECYCLE_AUTOMATED}' AND ({enforcer_clauses}))"
      )
      enforcer_fallback_params = [
          f"{enf}:%" for enf in qfilter.missing_enforcers
      ]
    if qfilter.lifecycle is None:
      if qfilter.include_dormant:
        base_lc = (
            f"{lifecycle_expr} IN "
            f"('{LIFECYCLE_ACTIVE}', '{LIFECYCLE_HYBRID}', '{LIFECYCLE_DORMANT}')"
        )
      else:
        base_lc = (
            f"{lifecycle_expr} IN ('{LIFECYCLE_ACTIVE}', '{LIFECYCLE_HYBRID}')"
        )
      if enforcer_fallback_sql:
        sql_out += f"AND ({base_lc}{enforcer_fallback_sql}) "
        params_list.extend(enforcer_fallback_params)
      else:
        sql_out += f"AND {base_lc} "
    elif qfilter.lifecycle == LIFECYCLE_ACTIVE:
      base_lc = f"{lifecycle_expr} = '{LIFECYCLE_ACTIVE}'"
      if enforcer_fallback_sql:
        sql_out += f"AND ({base_lc}{enforcer_fallback_sql}) "
        params_list.extend(enforcer_fallback_params)
      else:
        sql_out += f"AND {base_lc} "
    elif qfilter.lifecycle == LIFECYCLE_HYBRID:
      sql_out += f"AND {lifecycle_expr} = '{LIFECYCLE_HYBRID}' "
    elif qfilter.lifecycle == LIFECYCLE_AUTOMATED:
      sql_out += f"AND {lifecycle_expr} = '{LIFECYCLE_AUTOMATED}' "
    elif qfilter.lifecycle == LIFECYCLE_DORMANT:
      sql_out += f"AND {lifecycle_expr} = '{LIFECYCLE_DORMANT}' "
  else:
    if qfilter.lifecycle is None:
      if not qfilter.include_dormant:
        sql_out += (
            "AND LOWER(TRIM(COALESCE(s.graduation_status, ''))) NOT LIKE 'dormant%' "
        )
    elif qfilter.lifecycle == LIFECYCLE_ACTIVE:
      sql_out += (
          "AND LOWER(TRIM(COALESCE(s.graduation_status, ''))) NOT LIKE 'dormant%' "
      )
    elif qfilter.lifecycle == LIFECYCLE_DORMANT:
      sql_out += (
          "AND LOWER(TRIM(COALESCE(s.graduation_status, ''))) LIKE 'dormant%' "
      )
    elif qfilter.lifecycle in (LIFECYCLE_HYBRID, LIFECYCLE_AUTOMATED):
      return None
  if caps["has_raw_cb"] and caps["has_cb"]:
    if caps["has_override"]:
      sql_out += (
          "AND (COALESCE(s.override, 0) = 1 "
          "OR s.raw_circuit_breaker IS NULL "
          "OR TRIM(s.raw_circuit_breaker) = '' "
          "OR (s.circuit_breaker IS NOT NULL AND TRIM(s.circuit_breaker) != '')) "
      )
    else:
      sql_out += (
          "AND (s.raw_circuit_breaker IS NULL "
          "OR TRIM(s.raw_circuit_breaker) = '' "
          "OR (s.circuit_breaker IS NOT NULL AND TRIM(s.circuit_breaker) != '')) "
      )

  if qfilter.source and qfilter.source.strip():
    if caps["has_source"]:
      sql_out += "AND LOWER(s.source) = LOWER(?) "
      params_list.append(qfilter.source.strip())
    elif qfilter.source.strip().lower() != "upstream":
      return None

  if qfilter.category and qfilter.category.strip():
    cat_tokens = resolve_category_filter_tokens(qfilter.category.strip())
    if cat_tokens:
      placeholders = ", ".join(["?"] * len(cat_tokens))
      lowered_tokens = [tok.lower() for tok in cat_tokens]
      sql_out += (
          f"AND (LOWER(s.category) IN ({placeholders}) "
          f"OR LOWER(s.category_slug) IN ({placeholders})) "
      )
      params_list.extend(lowered_tokens)
      params_list.extend(lowered_tokens)
    else:
      sql_out += (
          "AND (LOWER(s.category) = LOWER(?) "
          "OR LOWER(s.category_slug) = LOWER(?)) "
      )
      params_list.extend([qfilter.category.strip(), qfilter.category.strip()])

  if excluded_tokens:
    ex_placeholders = ", ".join(["?"] * len(excluded_tokens))
    lowered_excluded = [tok.lower() for tok in excluded_tokens]
    sql_out += (
        f"AND LOWER(COALESCE(s.category, '')) NOT IN ({ex_placeholders}) "
        f"AND LOWER(COALESCE(s.category_slug, '')) NOT IN ({ex_placeholders}) "
    )
    params_list.extend(lowered_excluded)
    params_list.extend(lowered_excluded)

  if qfilter.language and qfilter.language.strip():
    expanded_langs = expand_query_languages(qfilter.language)
    if expanded_langs:
      fallback_parts: List[str] = []
      fallback_params: List[str] = []
      for lang_tok in expanded_langs:
        part_sql, part_params = _build_legacy_prose_lang_clause(lang_tok)
        fallback_parts.append(part_sql)
        fallback_params.extend(part_params)
      fallback_clauses = " OR ".join(fallback_parts)
      if caps["has_languages"]:
        json_clauses = " OR ".join(
            "LOWER(COALESCE(s.languages, '')) LIKE ?"
            for _ in expanded_langs
        )
        sql_out += (
            f"AND (({json_clauses}) "
            "OR ((s.languages IS NULL OR s.languages = '' OR s.languages = '[]') "
            f"AND ({fallback_clauses}))) "
        )
        for lang_tok in expanded_langs:
          params_list.append(f'%"{lang_tok}"%')
        params_list.extend(fallback_params)
      else:
        sql_out += f"AND ({fallback_clauses}) "
        params_list.extend(fallback_params)

  if qfilter.framework and qfilter.framework.strip():
    fw_clean = qfilter.framework.strip().lower()
    if caps["has_frameworks"]:
      fw_candidates = [fw_clean]
      canonical_fw = normalize_framework_key(fw_clean)
      if canonical_fw and canonical_fw not in fw_candidates:
        fw_candidates.append(canonical_fw)
      fw_clauses: List[str] = []
      for cand in fw_candidates:
        escaped_fw = (
            cand.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        fw_clauses.append("LOWER(COALESCE(s.frameworks, '')) LIKE ? ESCAPE '\\'")
        params_list.append(f'%"{escaped_fw}"%')
      sql_out += f"AND ({' OR '.join(fw_clauses)}) "
    else:
      return None
  else:
    sql_out += "AND UPPER(s.id) NOT LIKE 'SCAR-FW-%' "

  if qfilter.application and qfilter.application.strip():
    app_clean = qfilter.application.strip().lower()
    if caps["has_applications"]:
      app_json_tok = f'%"{app_clean}"%'
      sql_out += "AND LOWER(COALESCE(s.applications, '')) LIKE ? "
      params_list.append(app_json_tok)
    else:
      return None

  if qfilter.diagnostic_code and qfilter.diagnostic_code.strip():
    diag_clean = qfilter.diagnostic_code.strip().lower()
    diag_substr = f"%{diag_clean}%"
    if caps["has_diag_codes"]:
      diag_json_tok = f'%"{diag_clean}"%'
      sql_out += (
          "AND (LOWER(COALESCE(s.diagnostic_codes, '')) LIKE ? "
          "OR ((s.diagnostic_codes IS NULL OR s.diagnostic_codes = '' OR s.diagnostic_codes = '[]') "
          "AND (LOWER(s.title) LIKE ? OR LOWER(s.wound) LIKE ? "
          "OR LOWER(s.trap) LIKE ? OR LOWER(s.reflex) LIKE ?))) "
      )
      params_list.extend(
          [diag_json_tok, diag_substr, diag_substr, diag_substr, diag_substr]
      )
    else:
      sql_out += (
          "AND (LOWER(s.title) LIKE ? OR LOWER(s.wound) LIKE ? "
          "OR LOWER(s.trap) LIKE ? OR LOWER(s.reflex) LIKE ?) "
      )
      params_list.extend([diag_substr, diag_substr, diag_substr, diag_substr])

  if qfilter.workflow_phase and qfilter.workflow_phase.strip():
    wp_clean = qfilter.workflow_phase.strip().lower()
    wp_substr = f"%{wp_clean}%"
    norm_wp = _normalize_workflow_phases(
        [qfilter.workflow_phase.strip()],
        default_fallback=False,
    )
    if norm_wp:
      norm_substr = f"%{norm_wp[0].lower()}%"
      sql_out += (
          "AND (LOWER(COALESCE(s.workflow_phases, '')) LIKE ? "
          "OR LOWER(COALESCE(s.workflow_phases, '')) LIKE ?) "
      )
      params_list.extend([wp_substr, norm_substr])
    else:
      sql_out += "AND LOWER(COALESCE(s.workflow_phases, '')) LIKE ? "
      params_list.append(wp_substr)

  if qfilter.mf_target is not None:
    target_int = int(qfilter.mf_target)
    if caps["has_mf_targets"]:
      sql_out += (
          "AND (',' || REPLACE(REPLACE(REPLACE(COALESCE(s.mf_targets, ''),"
          " ' ', ''), '[', ''), ']', '') || ',') LIKE ? "
      )
      params_list.append(f"%,{target_int},%")
    else:
      phase_label = TARGET_INT_TO_PHASE_LABEL.get(target_int)
      if phase_label:
        sql_out += (
            "AND (LOWER(COALESCE(s.workflow_phases, '')) LIKE ? "
            "OR LOWER(COALESCE(s.workflow_phases, '')) LIKE ?) "
        )
        params_list.extend(
            [f"%{phase_label.lower()}%", f"%t{target_int}%"]
        )
      else:
        sql_out += "AND LOWER(COALESCE(s.workflow_phases, '')) LIKE ? "
        params_list.append(f"%{target_int}%")

  return sql_out


def _execute_with_curation_migration(
    conn: sqlite3.Connection,
    cur: sqlite3.Cursor,
    sql_stmt: str,
    sql_params: List[Any],
) -> None:
  """Executes a scar query with one-shot legacy curation column migration."""
  try:
    cur.execute(sql_stmt, sql_params)
  except sqlite3.OperationalError as exc:
    if "no such column" not in str(exc).lower():
      raise
    if _migrate_missing_curation_columns(conn):
      cur.execute(sql_stmt, sql_params)
      return
    fallback_sql = sql_stmt.replace("AND COALESCE(s.active, 1) = 1 ", "")
    if fallback_sql != sql_stmt:
      cur.execute(fallback_sql, sql_params)
      return
    raise


def _normalize_missing_enforcers(
    raw: Optional[Union[str, Iterable[str]]],
) -> Tuple[str, ...]:
  """Normalizes optional missing enforcer tool prefixes into a deduplicated tuple."""
  if raw is None:
    return ()
  items: Iterable[str] = (raw,) if isinstance(raw, str) else raw
  seen: Set[str] = set()
  ordered: List[str] = []
  for item in items:
    tok = str(item or "").strip().lower().rstrip(":")
    if tok and tok not in seen:
      seen.add(tok)
      ordered.append(tok)
  return tuple(ordered)


def _resolve_query_filter(
    *,
    query: str = "",
    category: Optional[str] = None,
    language: Optional[str] = None,
    limit: Optional[int] = None,
    source: Optional[str] = None,
    framework: Optional[str] = None,
    application: Optional[str] = None,
    diagnostic_code: Optional[str] = None,
    workflow_phase: Optional[str] = None,
    mf_target: Optional[int] = None,
    exclude_categories: Optional[Iterable[str]] = None,
    include_dormant: Optional[bool] = None,
    lifecycle: Optional[str] = None,
    missing_enforcers: Optional[Iterable[str]] = None,
    config: Optional[Mapping[str, Any]] = None,
    query_filter: Optional[ScarQueryFilter] = None,
) -> ScarQueryFilter:
  """Resolves either a ScarQueryFilter object or legacy keyword filters."""
  if query_filter is not None:
    if not isinstance(query_filter, ScarQueryFilter):
      raise TypeError("query_filter must be a ScarQueryFilter instance.")
    has_legacy = any((
        query != "",
        category is not None,
        language is not None,
        limit is not None,
        source is not None,
        framework is not None,
        application is not None,
        diagnostic_code is not None,
        workflow_phase is not None,
        mf_target is not None,
        exclude_categories is not None,
        include_dormant is not None,
        lifecycle is not None,
        missing_enforcers is not None,
        config is not None,
    ))
    if has_legacy:
      raise ValueError(
          "Pass either query_filter or individual filter arguments, not both."
      )
    excluded_tokens = resolve_excluded_category_tokens(
        query_filter.exclude_categories
    )
    norm_lifecycle = (
        normalize_lifecycle(query_filter.lifecycle, allow_all=True)
        if query_filter.lifecycle is not None
        and str(query_filter.lifecycle).strip()
        else None
    )
    filter_limit = (
        None
        if query_filter.limit is None
        or isinstance(query_filter.limit, bool)
        or query_filter.limit == 0
        else max(1, query_filter.limit)
    )
    return ScarQueryFilter(
        query=query_filter.query or "",
        category=query_filter.category,
        language=query_filter.language,
        limit=filter_limit,
        source=query_filter.source,
        framework=query_filter.framework,
        application=query_filter.application,
        diagnostic_code=query_filter.diagnostic_code,
        workflow_phase=query_filter.workflow_phase,
        mf_target=query_filter.mf_target,
        exclude_categories=tuple(excluded_tokens),
        include_dormant=bool(query_filter.include_dormant),
        lifecycle=norm_lifecycle,
        missing_enforcers=_normalize_missing_enforcers(
            query_filter.missing_enforcers
        ),
    )

  excluded_tokens = resolve_excluded_category_tokens(exclude_categories)
  norm_lifecycle = (
      normalize_lifecycle(lifecycle, allow_all=True)
      if lifecycle is not None and str(lifecycle).strip()
      else None
  )
  if limit is None or isinstance(limit, bool):
    resolved_limit = resolve_scar_query_limit(config)
  elif limit == 0:
    resolved_limit = None
  else:
    resolved_limit = max(1, limit)
  resolved_include_dormant = (
      bool(include_dormant)
      if include_dormant is not None
      else resolve_scar_include_dormant(config)
  )
  return ScarQueryFilter(
      query=query or "",
      category=category,
      language=language,
      limit=resolved_limit,
      source=source,
      framework=framework,
      application=application,
      diagnostic_code=diagnostic_code,
      workflow_phase=workflow_phase,
      mf_target=mf_target,
      exclude_categories=tuple(excluded_tokens),
      include_dormant=resolved_include_dormant,
      lifecycle=norm_lifecycle,
      missing_enforcers=_normalize_missing_enforcers(missing_enforcers),
  )


def _query_scars_connection(
    conn: sqlite3.Connection,
    query: str = "",
    category: Optional[str] = None,
    language: Optional[str] = None,
    limit: Optional[int] = None,
    source: Optional[str] = None,
    framework: Optional[str] = None,
    diagnostic_code: Optional[str] = None,
    workflow_phase: Optional[str] = None,
    mf_target: Optional[int] = None,
    exclude_categories: Optional[Iterable[str]] = None,
    shadowed_sets: Optional[Tuple[Set[str], Set[str]]] = None,
    include_dormant: Optional[bool] = None,
    lifecycle: Optional[str] = None,
    *,
    application: Optional[str] = None,
    missing_enforcers: Optional[Iterable[str]] = None,
    config: Optional[Mapping[str, Any]] = None,
    query_filter: Optional[ScarQueryFilter] = None,
    bm25_weights: Optional[Mapping[str, float]] = None,
) -> List[Dict[str, Any]]:
  """Executes multi-dimensional FTS5/LIKE scar query on an open SQLite connection."""
  resolved_bm25_weights = _validate_bm25_weights(bm25_weights)
  qfilter = _resolve_query_filter(
      query=query,
      category=category,
      language=language,
      limit=limit,
      source=source,
      framework=framework,
      application=application,
      diagnostic_code=diagnostic_code,
      workflow_phase=workflow_phase,
      mf_target=mf_target,
      exclude_categories=exclude_categories,
      include_dormant=include_dormant,
      lifecycle=lifecycle,
      missing_enforcers=missing_enforcers,
      config=config,
      query_filter=query_filter,
  )
  excluded_tokens = set(qfilter.exclude_categories)
  eff_limit = qfilter.limit
  if shadowed_sets is not None:
    shadowed_primary, shadowed_orig = shadowed_sets
  else:
    shadowed_primary, shadowed_orig = set(), set()
  has_shadow = bool(shadowed_primary or shadowed_orig)

  try:
    cur = conn.cursor()
    caps = _inspect_scars_table_capabilities(cur)
    if caps is None:
      return []
    select_fields = caps["select_fields"]

    cur.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='scars_fts'"
    )
    fts_meta_row = cur.fetchone()
    has_fts = fts_meta_row is not None
    fts_populated = False
    fts_id_unindexed = False
    fts_columns: Tuple[str, ...] = ()
    if has_fts:
      fts_sql_norm = re.sub(r"\s+", " ", str(fts_meta_row[0] or "").lower())
      fts_id_unindexed = (
          "id unindexed" in fts_sql_norm
          or "original_id unindexed" in fts_sql_norm
      )
      fts_columns = _inspect_fts_columns(cur)
      try:
        cur.execute("SELECT 1 FROM scars_fts LIMIT 1")
        fts_populated = cur.fetchone() is not None
      except sqlite3.OperationalError:
        fts_populated = False

    bm25_expr, bm25_params = build_fts_bm25_sql(
        fts_columns, column_weights=resolved_bm25_weights
    )
    fts_join = (
        "JOIN scars_fts ON s.id = scars_fts.id "
        if bm25_params
        else "JOIN scars_fts fts ON s.id = fts.id "
    )

    def _collect_rows() -> List[Dict[str, Any]]:
      matched: List[Dict[str, Any]] = []
      for r in cur:
        formatted = _format_scar_row(r)
        if has_shadow and _is_row_shadowed(
            formatted, shadowed_primary, shadowed_orig
        ):
          continue
        matched.append(formatted)
        if eff_limit is not None and len(matched) >= eff_limit:
          break
      return matched

    def _run_fts_query(fts_match: str) -> List[Dict[str, Any]]:
      sql = (
          f"SELECT {select_fields}"
          "FROM scars s "
          f"{fts_join}"
          "WHERE scars_fts MATCH ? "
      )
      fts_params: List[Any] = [fts_match]
      filtered_sql = _append_filter_clauses(
          sql, fts_params, caps, qfilter, excluded_tokens
      )
      if filtered_sql is None:
        return []
      if has_shadow or eff_limit is None:
        filtered_sql += f"ORDER BY {bm25_expr}"
        fts_params.extend(bm25_params)
      else:
        filtered_sql += f"ORDER BY {bm25_expr} LIMIT ?"
        fts_params.extend(bm25_params)
        fts_params.append(eff_limit)
      try:
        _execute_with_curation_migration(conn, cur, filtered_sql, fts_params)
        return _collect_rows()
      except sqlite3.OperationalError:
        return []

    def _run_fts_quorum_query(
        content_tokens: Sequence[str],
    ) -> List[Dict[str, Any]]:
      token_clauses: List[str] = []
      for tok in content_tokens:
        clause = _build_fts_token_clause(
            tok,
            allow_prefix=(len(tok) >= _MIN_FALLBACK_PREFIX_LEN),
        )
        if clause:
          token_clauses.append(clause)
      if not token_clauses:
        return []

      combined_or = " OR ".join(token_clauses)
      sql = (
          f"SELECT {bm25_expr} AS bm25_score, {select_fields}"
          "FROM scars s "
          f"{fts_join}"
          "WHERE scars_fts MATCH ? "
      )
      fts_params: List[Any] = list(bm25_params)
      fts_params.append(combined_or)
      filtered_sql = _append_filter_clauses(
          sql, fts_params, caps, qfilter, excluded_tokens
      )
      if filtered_sql is None:
        return []
      filtered_sql += "ORDER BY bm25_score"

      try:
        _execute_with_curation_migration(conn, cur, filtered_sql, fts_params)
        raw_candidates = cur.fetchall()
      except sqlite3.OperationalError:
        return []

      candidates: List[Tuple[float, Dict[str, Any]]] = []
      seen_ids: Set[str] = set()
      for r in raw_candidates:
        formatted = _format_scar_row(r[1:])
        scar_id = str(formatted.get("id") or "")
        if not scar_id or scar_id in seen_ids:
          continue
        if has_shadow and _is_row_shadowed(
            formatted, shadowed_primary, shadowed_orig
        ):
          continue
        seen_ids.add(scar_id)
        try:
          raw_rank = float(r[0]) if r[0] is not None else 0.0
        except (TypeError, ValueError):
          raw_rank = 0.0
        rank_val = raw_rank if math.isfinite(raw_rank) else 0.0
        candidates.append((rank_val, formatted))

      if not candidates:
        return []

      match_counts: Dict[str, int] = {
          str(row["id"]): 0 for _, row in candidates
      }
      for tok_clause in token_clauses:
        try:
          cur.execute(
              "SELECT id FROM scars_fts WHERE scars_fts MATCH ?",
              (tok_clause,),
          )
          matched_ids = {
              str(r[0]) for r in cur.fetchall() if r and r[0] is not None
          }
        except sqlite3.OperationalError:
          continue
        for scar_id in matched_ids:
          if scar_id in match_counts:
            match_counts[scar_id] += 1

      scored = [
          (match_counts.get(str(row["id"]), 0), rank_val, row)
          for rank_val, row in candidates
      ]
      best_count = max((item[0] for item in scored), default=0)
      if best_count == 1 and fts_columns:
        high_signal_cols = [
            col for col in fts_columns if col in FTS_HIGH_SIGNAL_COLUMNS
        ]
        if high_signal_cols:
          col_filter = " ".join(high_signal_cols)
          high_signal_match = f"{{{col_filter}}} : ({combined_or})"
          try:
            cur.execute(
                "SELECT id FROM scars_fts WHERE scars_fts MATCH ?",
                (high_signal_match,),
            )
            high_signal_ids = {
                str(r[0]) for r in cur.fetchall() if r and r[0] is not None
            }
          except sqlite3.OperationalError:
            high_signal_ids = set()
          if high_signal_ids:
            high_signal_scored = [
                item
                for item in scored
                if str(item[2].get("id") or "") in high_signal_ids
            ]
            if high_signal_scored:
              scored = high_signal_scored
      return _select_quorum_candidates(
          scored,
          len(token_clauses),
          limit=eff_limit,
      )

    def _run_exact_id_lookup(
        tokens: Sequence[str],
    ) -> List[Dict[str, Any]]:
      lowered = [tok.lower() for tok in tokens if tok]
      if not lowered:
        return []
      placeholders = ", ".join(["?"] * len(lowered))
      id_params: List[Any] = list(lowered)
      if caps["has_orig_id"]:
        sql = (
            f"SELECT {select_fields}FROM scars s "
            f"WHERE (LOWER(s.id) IN ({placeholders}) "
            f"OR LOWER(COALESCE(s.original_id, '')) IN ({placeholders})) "
        )
        id_params.extend(lowered)
      else:
        sql = (
            f"SELECT {select_fields}FROM scars s "
            f"WHERE LOWER(s.id) IN ({placeholders}) "
        )
      filtered_sql = _append_filter_clauses(
          sql, id_params, caps, qfilter, excluded_tokens
      )
      if filtered_sql is None:
        return []
      if has_shadow or eff_limit is None:
        filtered_sql += "ORDER BY s.id ASC"
      else:
        filtered_sql += "ORDER BY s.id ASC LIMIT ?"
        id_params.append(eff_limit)
      _execute_with_curation_migration(conn, cur, filtered_sql, id_params)
      return _collect_rows()

    if has_fts and fts_populated and qfilter.query.strip():
      content_tokens = _extract_fts_query_tokens(qfilter.query)
      if content_tokens:
        sanitized_and = _sanitize_fts_query(qfilter.query, operator="AND")
        if sanitized_and:
          results = _run_fts_query(sanitized_and)
          if results:
            return results
        if len(content_tokens) >= 3:
          results = _run_fts_quorum_query(content_tokens)
          if results:
            return results
        elif len(content_tokens) == 2:
          sanitized_or = _sanitize_fts_query(qfilter.query, operator="OR")
          if sanitized_or and sanitized_or != sanitized_and:
            results = _run_fts_query(sanitized_or)
            if results:
              return results
        if fts_id_unindexed:
          return _run_exact_id_lookup(content_tokens)
        return []

    raw_like_tokens = [
        tok.strip().lower() for tok in qfilter.query.split() if tok.strip()
    ]
    query_tokens = [
        tok.lower() for tok in _filter_query_stopwords(raw_like_tokens)
    ]
    has_any_filter = (
        qfilter.mf_target is not None
        or qfilter.lifecycle is not None
        or bool(excluded_tokens)
        or any(
            bool(f and str(f).strip())
            for f in (
                qfilter.category,
                qfilter.language,
                qfilter.source,
                qfilter.framework,
                qfilter.application,
                qfilter.diagnostic_code,
                qfilter.workflow_phase,
            )
        )
    )
    if not query_tokens and not has_any_filter:
      return []

    def _run_like_query(
        join_op: str,
        *,
        apply_limit: bool = True,
    ) -> List[Dict[str, Any]]:
      like_params: List[Any] = []
      if query_tokens:
        sql = f"SELECT {select_fields}FROM scars s WHERE ("
        where_clauses = []
        for tok in query_tokens:
          pattern = f"%{tok}%"
          clause = (
              "LOWER(s.title) LIKE ? OR LOWER(s.wound) LIKE ? OR LOWER(s.trap) LIKE ?"
              " OR LOWER(s.reflex) LIKE ? OR LOWER(s.socratic_probe) LIKE ?"
              " OR LOWER(s.applies_when) LIKE ? OR LOWER(s.id) LIKE ?"
          )
          tok_params = [pattern] * 7
          for cap_key, col_name in (
              ("has_orig_id", "original_id"),
              ("has_keywords", "keywords"),
              ("has_languages", "languages"),
              ("has_frameworks", "frameworks"),
              ("has_applications", "applications"),
              ("has_diag_codes", "diagnostic_codes"),
          ):
            if caps[cap_key]:
              clause += f" OR LOWER(COALESCE(s.{col_name}, '')) LIKE ?"
              tok_params.append(pattern)
          where_clauses.append(f"({clause})")
          like_params.extend(tok_params)
        sql += f" {join_op} ".join(where_clauses) + ") "
      else:
        sql = f"SELECT {select_fields}FROM scars s WHERE 1=1 "

      filtered_sql = _append_filter_clauses(
          sql, like_params, caps, qfilter, excluded_tokens
      )
      if filtered_sql is None:
        return []
      if not apply_limit or has_shadow or eff_limit is None:
        filtered_sql += "ORDER BY s.id ASC"
      else:
        filtered_sql += "ORDER BY s.id ASC LIMIT ?"
        like_params.append(eff_limit)

      _execute_with_curation_migration(conn, cur, filtered_sql, like_params)
      if apply_limit:
        return _collect_rows()
      matched: List[Dict[str, Any]] = []
      for r in cur:
        formatted = _format_scar_row(r)
        if has_shadow and _is_row_shadowed(
            formatted, shadowed_primary, shadowed_orig
        ):
          continue
        matched.append(formatted)
      return matched

    results = _run_like_query("AND")
    if not results and len(query_tokens) >= 3:
      like_candidates = _run_like_query("OR", apply_limit=False)
      if like_candidates:
        scored_like = [
            (_count_like_token_matches(row, query_tokens), 0.0, row)
            for row in like_candidates
        ]
        results = _select_quorum_candidates(
            scored_like,
            len(query_tokens),
            limit=eff_limit,
        )
    elif not results and len(query_tokens) == 2:
      results = _run_like_query("OR")
    return results
  except (sqlite3.Error, OSError, ValueError):
    return []


def _query_single_scars_db(
    db_path: str,
    query: str = "",
    category: Optional[str] = None,
    language: Optional[str] = None,
    limit: Optional[int] = None,
    source: Optional[str] = None,
    framework: Optional[str] = None,
    diagnostic_code: Optional[str] = None,
    workflow_phase: Optional[str] = None,
    mf_target: Optional[int] = None,
    exclude_categories: Optional[Iterable[str]] = None,
    shadowed_sets: Optional[Tuple[Set[str], Set[str]]] = None,
    include_dormant: Optional[bool] = None,
    lifecycle: Optional[str] = None,
    *,
    application: Optional[str] = None,
    missing_enforcers: Optional[Iterable[str]] = None,
    config: Optional[Mapping[str, Any]] = None,
    query_filter: Optional[ScarQueryFilter] = None,
    bm25_weights: Optional[Mapping[str, float]] = None,
) -> List[Dict[str, Any]]:
  """Queries a single file-backed SQLite scars database for complete processed scars only."""
  resolved_bm25_weights = _validate_bm25_weights(bm25_weights)
  if not db_path or not os.path.isfile(db_path):
    return []

  qfilter = _resolve_query_filter(
      query=query,
      category=category,
      language=language,
      limit=limit,
      source=source,
      framework=framework,
      application=application,
      diagnostic_code=diagnostic_code,
      workflow_phase=workflow_phase,
      mf_target=mf_target,
      exclude_categories=exclude_categories,
      include_dormant=include_dormant,
      lifecycle=lifecycle,
      missing_enforcers=missing_enforcers,
      config=config,
      query_filter=query_filter,
  )
  conn = None
  try:
    conn = sqlite3.connect(db_path)
    return _query_scars_connection(
        conn=conn,
        shadowed_sets=shadowed_sets,
        query_filter=qfilter,
        bm25_weights=resolved_bm25_weights,
    )
  except (sqlite3.Error, OSError, ValueError):
    return []
  finally:
    if conn:
      conn.close()


def _collect_db_scar_keys(
    db_path: str,
) -> Tuple[Set[str], Set[str]]:
  """Collects normalized uppercase ``(primary_ids, original_ids)`` from one DB."""
  if not db_path or not os.path.isfile(db_path):
    return set(), set()
  conn = None
  try:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if not cur.fetchone():
      return set(), set()
    cur.execute("PRAGMA table_info(scars)")
    cols = {r[1] for r in cur.fetchall()}
    if "id" not in cols:
      return set(), set()
    has_orig = "original_id" in cols
    select_cols = ["id"]
    if has_orig:
      select_cols.append("original_id")
    cur.execute(f"SELECT {', '.join(select_cols)} FROM scars")
    primary_ids: Set[str] = set()
    original_ids: Set[str] = set()
    for row in cur.fetchall():
      if row[0] is not None and str(row[0]).strip():
        primary_ids.add(str(row[0]).strip().upper())
      if has_orig and row[1] is not None and str(row[1]).strip():
        original_ids.add(str(row[1]).strip().upper())
    return primary_ids, original_ids
  except (sqlite3.Error, OSError, ValueError):
    return set(), set()
  finally:
    if conn:
      conn.close()


def query_scars(
    db_path: Union[str, Sequence[str]],
    query: str = "",
    category: Optional[str] = None,
    language: Optional[str] = None,
    limit: Optional[int] = None,
    source: Optional[str] = None,
    framework: Optional[str] = None,
    diagnostic_code: Optional[str] = None,
    workflow_phase: Optional[str] = None,
    mf_target: Optional[int] = None,
    exclude_categories: Optional[Iterable[str]] = None,
    include_dormant: Optional[bool] = None,
    lifecycle: Optional[str] = None,
    *,
    application: Optional[str] = None,
    missing_enforcers: Optional[Iterable[str]] = None,
    config: Optional[Mapping[str, Any]] = None,
    query_filter: Optional[ScarQueryFilter] = None,
    bm25_weights: Optional[Mapping[str, float]] = None,
) -> List[Dict[str, Any]]:
  """Queries ordered SQLite scars databases in precedence order with namespace-safe ID shadowing.

  Returns only complete processed scars (non-empty ``wound``, ``trap``,
  ``reflex``, ``socratic_probe``, plus non-empty ``circuit_breaker`` whenever
  ``raw_circuit_breaker`` is non-empty). Resolves omitted ``include_dormant``
  from ``config["scars"]["includeDormant"]`` (default ``True``) so active,
  hybrid, and dormant scars stay included while automated scars remain excluded
  unless selected via ``lifecycle`` or kept active via ``missing_enforcers``
  when their external CLI enforcer is absent. Sibling rows inside the same
  SQLite database never shadow one another. Between tiers, higher-precedence
  primary IDs and legacy ``original_id`` aliases shadow matching
  lower-precedence rows without reading upstream ``ss_id`` values.

  Args:
    db_path: Single SQLite database file path or ordered sequence of paths.
    query: Optional keyword or scar ID search string. Free-text queries strip
      common English stopwords. Fallback queries omit prefix wildcards on short
      tokens (``len <= 3``). Queries run strict ``AND`` first and rank FTS5
      hits with dynamic column-weighted ``bm25(scars_fts, ...)`` weighting
      high-signal columns (``keywords``, ``title``, ``diagnostic_codes``,
      ``applies_when``, ``languages``, ``frameworks``) above prose columns.
      For 3 or more content tokens, empty ``AND`` results use tiered quorum
      matching ordered by matched-token count descending and weighted BM25 rank
      ascending. Queries fall back to 1-of-``K`` ``OR`` only when zero scars
      match 2 or more tokens, preferring high-signal column matches over
      single-token prose-only hits when available.
    category: Optional category code or prose alias filter.
    language: Optional normalized language tag filter. Expands superset languages
      via ``expand_query_languages`` so ``typescript`` matches ``typescript``
      and ``javascript`` scars and ``cpp`` matches ``cpp`` and ``c`` scars
      without reverse leakage.
    limit: Optional maximum number of matching scars to return. Pass ``>= 1``
      to cap results or ``0`` to force unlimited results even when config sets
      a positive limit. When omitted, resolves from
      ``config["scars"]["queryLimit"]`` or falls back to
      ``DEFAULT_SCAR_QUERY_LIMIT`` (``None``, unlimited).
    source: Optional source filter (``makeflow``, ``upstream``, ``local``,
      ``user``, or ``custom``).
    framework: Optional framework or library filter.
    application: Optional desktop application or external tool slug filter
      (for example ``blender``, ``godot``, or ``kicad``).
    diagnostic_code: Optional compiler or runtime diagnostic code filter.
    workflow_phase: Optional workflow phase label filter.
    mf_target: Optional Makeflow integer target filter.
    exclude_categories: Optional iterable of category codes, prose aliases, or
      ``WORKFLOW`` to exclude from results.
    include_dormant: Optional boolean overriding ``config["scars"]["includeDormant"]``
      when ``lifecycle`` is None. Defaults to ``resolve_scar_include_dormant(config)``
      (True) while still excluding automated scars.
    lifecycle: Optional explicit lifecycle filter (``active``, ``hybrid``,
      ``automated``, ``dormant``, or ``all``; legacy ``graduated`` normalizes
      to ``automated``). Takes precedence over ``include_dormant``.
    missing_enforcers: Optional iterable of lowercase enforcer prefixes (for
      example ``("semgrep",)``) whose ``automated`` scars remain active as
      prose during default or ``active`` queries.
    config: Optional workflow configuration mapping supplying
      ``scars.queryLimit`` and ``scars.includeDormant`` when per-call overrides
      are omitted. Mutually exclusive with ``query_filter``.
    query_filter: Optional ``ScarQueryFilter`` value object carrying all query
      filter fields. Mutually exclusive with legacy filter keyword arguments.
    bm25_weights: Optional mapping overriding default per-column FTS5 BM25
      weights in ``DEFAULT_FTS_BM25_COLUMN_WEIGHTS``.

  Returns:
    List of structured scar dictionaries up to the resolved ``limit``.

  Raises:
    ValueError: If ``query_filter`` is combined with legacy filter arguments,
      ``lifecycle`` is invalid, or ``bm25_weights`` contains invalid weights.
  """
  resolved_bm25_weights = _validate_bm25_weights(bm25_weights)
  qfilter = _resolve_query_filter(
      query=query,
      category=category,
      language=language,
      limit=limit,
      source=source,
      framework=framework,
      application=application,
      diagnostic_code=diagnostic_code,
      workflow_phase=workflow_phase,
      mf_target=mf_target,
      exclude_categories=exclude_categories,
      include_dormant=include_dormant,
      lifecycle=lifecycle,
      missing_enforcers=missing_enforcers,
      config=config,
      query_filter=query_filter,
  )
  if not db_path:
    return []
  if isinstance(db_path, str):
    raw_paths = [db_path]
  else:
    raw_paths = [str(p) for p in db_path if p]

  existing_paths = [p for p in raw_paths if os.path.isfile(p)]
  if not existing_paths:
    return []

  eff_limit = qfilter.limit
  combined: List[Dict[str, Any]] = []
  shadowed_primary_ids: Set[str] = set()
  shadowed_original_ids: Set[str] = set()

  for idx, single_path in enumerate(existing_paths):
    remaining: Optional[int] = None
    if eff_limit is not None:
      remaining = eff_limit - len(combined)
      if remaining <= 0:
        break
    tier_filter = ScarQueryFilter(
        query=qfilter.query,
        category=qfilter.category,
        language=qfilter.language,
        limit=remaining,
        source=qfilter.source,
        framework=qfilter.framework,
        application=qfilter.application,
        diagnostic_code=qfilter.diagnostic_code,
        workflow_phase=qfilter.workflow_phase,
        mf_target=qfilter.mf_target,
        exclude_categories=qfilter.exclude_categories,
        include_dormant=qfilter.include_dormant,
        lifecycle=qfilter.lifecycle,
        missing_enforcers=qfilter.missing_enforcers,
    )
    db_matches = _query_single_scars_db(
        db_path=single_path,
        shadowed_sets=(
            shadowed_primary_ids,
            shadowed_original_ids,
        ),
        query_filter=tier_filter,
        bm25_weights=resolved_bm25_weights,
    )
    for row in db_matches:
      combined.append(row)
      if eff_limit is not None and len(combined) >= eff_limit:
        return combined

    if idx < len(existing_paths) - 1:
      tier_primary, tier_orig = _collect_db_scar_keys(single_path)
      shadowed_primary_ids.update(tier_primary)
      shadowed_original_ids.update(tier_orig)

  return combined

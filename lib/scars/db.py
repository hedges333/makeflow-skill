"""Facade for SQLite synthetic scars schema, FTS5 indexing, querying, session ledger, and spans (GH-317).

Re-exports all canonical scar database helpers from focused submodules under
``lib/scars/`` with exact object-identity parity.
"""

from lib.scars.indexing import (
    enrich_scars_cursor,
    enrich_scars_database,
    populate_scars_fts,
    upsert_scar,
)
from lib.scars.paths import (
    _REPO_ROOT,
    resolve_scars_db_path,
    resolve_scars_db_paths,
)
from lib.scars.query import (
    ScarQueryFilter,
    _collect_db_scar_keys,
    _format_scar_row,
    _is_row_shadowed,
    _query_scars_connection,
    _query_single_scars_db,
    _sanitize_fts_query,
    count_scar_pipeline_status,
    query_scars,
    select_scar_row_by_id,
    select_scars_needing_importer,
    select_scars_needing_probe_writer,
    select_scars_needing_processing,
    select_scars_needing_reconciliation,
    select_unvetted_complete_scars,
)
from lib.scars.schema import (
    DEFAULT_REGISTRY_URL,
    RAW_HASH_VERSION,
    _COMPLETE_SCAR_SQL,
    _CURATION_COLUMN_DEFS,
    _NEEDS_IMPORTER_SQL,
    _NEEDS_PROBE_WRITER_SQL,
    _NEEDS_PROCESSING_SQL,
    _NEEDS_RECONCILIATION_SQL,
    _SCARS_COLUMN_DEFS,
    _SIMPLE_ENGLISH_COMPLETE_SQL,
    _TIER_SCOPE_PREFIXES,
    _UNVETTED_COMPLETE_SQL,
    _migrate_missing_curation_columns,
    _rebuild_scars_not_null_table,
    _serialize_json_list_field,
    backfill_raw_hashes_if_needed,
    compute_raw_fields_hash,
    init_scars_db_schema,
    next_tier_scar_id,
    update_db_size_meta,
)
from lib.scars.session import (
    _IN_MEMORY_LOADED_SCARS,
    ScarSessionLedger,
    _normalize_session_key,
    detect_active_ticket_id,
    format_loaded_scar_reminder,
    load_session_scars,
    partition_session_scars,
    save_session_scars,
)
from lib.scars.spans import (
    _strip_protected_and_inline_code,
    extract_protected_spans,
    verify_scar_transformation,
)

__all__ = [
    "DEFAULT_REGISTRY_URL",
    "RAW_HASH_VERSION",
    "ScarQueryFilter",
    "ScarSessionLedger",
    "backfill_raw_hashes_if_needed",
    "compute_raw_fields_hash",
    "count_scar_pipeline_status",
    "detect_active_ticket_id",
    "enrich_scars_cursor",
    "enrich_scars_database",
    "extract_protected_spans",
    "format_loaded_scar_reminder",
    "init_scars_db_schema",
    "load_session_scars",
    "next_tier_scar_id",
    "partition_session_scars",
    "populate_scars_fts",
    "query_scars",
    "resolve_scars_db_path",
    "resolve_scars_db_paths",
    "save_session_scars",
    "select_scar_row_by_id",
    "select_scars_needing_importer",
    "select_scars_needing_probe_writer",
    "select_scars_needing_processing",
    "select_scars_needing_reconciliation",
    "select_unvetted_complete_scars",
    "update_db_size_meta",
    "upsert_scar",
    "verify_scar_transformation",
]

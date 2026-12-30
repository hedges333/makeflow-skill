"""Centralized zero-LLM documentation reference freshness tracker (GH-830).

Provides automatic lineage harvesting, deterministic Git-tracked JSON ledger
storage, two-table SQLite compilation and querying, zero-LLM HTTP/GitHub and
standards-lifecycle probing, prioritized reporting, and a ``BaseScript`` CLI.
"""

import logging

from lib.doc_refs.cli import (
    DocRefsScript,
    format_doc_refs_report,
    generate_doc_refs_report,
)
from lib.doc_refs.harvester import (
    harvest_doc_references,
    sync_doc_references,
)
from lib.doc_refs.models import (
    DEFAULT_DB_REL_PATH,
    DEFAULT_LEDGER_REL_PATH,
    SCHEMA_VERSION,
    VALID_FILE_KINDS,
    VALID_LIFECYCLE_TRANSITIONS,
    VALID_LINK_ROLES,
    VALID_LINK_STATUSES,
    VALID_SCOPE_TYPES,
    BuildDbResult,
    CheckSummary,
    DocLinkRecord,
    DocLinkSourceRecord,
    DocRefError,
    DocRefsReport,
    HarvestResult,
    LedgerState,
    MarkIncorporatedResult,
    ReportItem,
    SyncResult,
)
from lib.doc_refs.prober import (
    check_doc_references,
    extract_html_lifecycle_status,
    extract_html_modified_date,
)
from lib.doc_refs.store import (
    build_doc_refs_db,
    load_ledger,
    mark_doc_refs_incorporated,
    open_doc_refs_db,
    query_doc_refs,
    save_ledger,
)

__all__ = [
    "BuildDbResult",
    "CheckSummary",
    "DEFAULT_DB_REL_PATH",
    "DEFAULT_LEDGER_REL_PATH",
    "DocLinkRecord",
    "DocLinkSourceRecord",
    "DocRefError",
    "DocRefsReport",
    "DocRefsScript",
    "HarvestResult",
    "LedgerState",
    "MarkIncorporatedResult",
    "ReportItem",
    "SCHEMA_VERSION",
    "SyncResult",
    "VALID_FILE_KINDS",
    "VALID_LIFECYCLE_TRANSITIONS",
    "VALID_LINK_ROLES",
    "VALID_LINK_STATUSES",
    "VALID_SCOPE_TYPES",
    "build_doc_refs_db",
    "check_doc_references",
    "extract_html_lifecycle_status",
    "extract_html_modified_date",
    "format_doc_refs_report",
    "generate_doc_refs_report",
    "harvest_doc_references",
    "load_ledger",
    "mark_doc_refs_incorporated",
    "open_doc_refs_db",
    "query_doc_refs",
    "save_ledger",
    "sync_doc_references",
]

logging.getLogger(__name__).addHandler(logging.NullHandler())

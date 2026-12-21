#!/usr/bin/env python3
"""Target 90 Request History Ledger CLI entrypoint (GH-594)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.history_ledger import (  # noqa: E402
    DEFAULT_HISTORY_JSON,
    DEFAULT_HISTORY_MD,
    REQUIRED_RECORD_FIELDS,
    HistoryLedgerArgumentParser,
    HistoryLedgerCliError,
    HistoryLedgerScript,
    add_history_record,
    format_query_markdown,
    load_history_records,
    query_history,
    render_history_file,
    render_history_markdown,
    validate_history_ledger,
    validate_history_record,
)

__all__ = [
    "DEFAULT_HISTORY_JSON",
    "DEFAULT_HISTORY_MD",
    "REQUIRED_RECORD_FIELDS",
    "HistoryLedgerArgumentParser",
    "HistoryLedgerCliError",
    "HistoryLedgerScript",
    "add_history_record",
    "format_query_markdown",
    "load_history_records",
    "query_history",
    "render_history_file",
    "render_history_markdown",
    "validate_history_ledger",
    "validate_history_record",
]

if __name__ == "__main__":
  sys.exit(HistoryLedgerScript().execute())

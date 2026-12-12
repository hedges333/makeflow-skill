"""Shared hermetic helpers for bundled SQLite scar contract test suites.

Provides read-only SQLite URI scar lookups and a minimal HTTP JSON context
manager double for mocked upstream registry synchronization (SCAR-TEST-08,
SCAR-ARCH-0022).
"""

import json
import sqlite3
from typing import Any, Dict, Optional


def fetch_scar_row_readonly(
    db_path: str, scar_id: str
) -> Optional[Dict[str, Any]]:
  """Read one scar row from a SQLite registry using read-only URI mode.

  Args:
    db_path: Absolute path to the SQLite scars database file.
    scar_id: Canonical scar identifier to look up.

  Returns:
    Dictionary mapping column names to stored values, or None when absent.
  """
  conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
  try:
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM scars WHERE id = ?", (scar_id,))
    row = cur.fetchone()
    return dict(row) if row is not None else None
  finally:
    conn.close()


class FakeHttpJsonResponse:
  """Minimal context-manager HTTP response double for mocked registry sync."""

  def __init__(
      self,
      payload: Any,
      status: int = 200,
      etag: str = '"mock-scar-contract-etag"',
  ) -> None:
    """Initialize fake HTTP response with JSON payload, status, and ETag.

    Args:
      payload: JSON-serializable object returned by read().
      status: HTTP status code integer.
      etag: Optional ETag header value.
    """
    self._body = json.dumps(payload).encode("utf-8")
    self.status = status
    self.headers = {"ETag": etag} if etag else {}

  def read(self) -> bytes:
    """Return encoded JSON response bytes."""
    return self._body

  def __enter__(self) -> "FakeHttpJsonResponse":
    """Enter context manager returning this response double."""
    return self

  def __exit__(self, exc_type, exc, tb) -> bool:
    """Exit context manager without suppressing exceptions."""
    return False

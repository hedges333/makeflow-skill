"""Shared hermetic helpers for bundled SQLite scar contract test suites (GH-446).

Provides read-only SQLite URI scar lookups, a minimal HTTP JSON context manager
double for mocked upstream registry synchronization, an immutable
``ScarContractSpec`` value object, and composable assertion helpers covering
schema validation, happy-path keywords, SPDX license and provenance checks,
FTS5 recall, isolated ``sync-scars`` survival, and maintainer pending
cleanliness (SCAR-TEST-0008, SCAR-TEST-0045, SCAR-SYS-0005, SCAR-ARCH-0022).
"""

from dataclasses import dataclass
import io
import json
import os
import shutil
import sqlite3
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple
import unittest
from unittest import mock
import urllib.parse

from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import (
    compute_raw_fields_hash,
    query_scars,
    validate_provenance_fields,
)
from lib.scars.maintenance import MaintainScarsScript
from lib.scars.sync import SyncSyntheticScarsScript

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLED_SCARS_DB = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
)

FORBIDDEN_KEYWORD_FAILURE_WORDS: Tuple[str, ...] = (
    "error",
    "bug",
    "leak",
    "deadlock",
    "crash",
    "fail",
)


@dataclass(frozen=True)
class ScarContractSpec:
  """Immutable contract specification for verifying one bundled SQLite scar.

  Attributes:
    scar_id: Canonical Makeflow scar ID (for example ``SCAR-CRAFT-0005``).
    title: Optional exact expected scar title.
    category: Optional expected canonical uppercase category code.
    category_slug: Optional expected lowercase category slug.
    languages: Expected normalized language tags list as a tuple.
    mf_targets: Optional expected Makeflow integer target tuple.
    has_circuit_breaker: Optional boolean asserting non-empty vs empty breaker.
    trigger_queries: Happy-path FTS5 query strings that must recall ``scar_id``.
    source: Expected ``source`` column value (default ``"makeflow"``).
    expected_license: Optional exact SPDX license string expected on the row.
    require_reference: When True, require non-empty ``reference_source`` and
      ``reference_url`` attribution fields.
    exclude_categories: Categories excluded during FTS5 discovery queries.
    min_keywords: Minimum allowed happy-path keyword count (default 5).
    max_keywords: Optional maximum happy-path keyword count (default 10; None
      for uncapped precision/coverage contracts).
    forbidden_tokens: Optional case-insensitive tokens forbidden in scar prose,
      ``keywords``, ``reference_source``, and ``reference_url`` fields.
    expected_lifecycle: Expected ``lifecycle`` column value (default ``"active"``).
    expected_enforced_by: Expected ``enforced_by`` pointer (default ``None``).
  """

  scar_id: str
  title: Optional[str] = None
  category: Optional[str] = None
  category_slug: Optional[str] = None
  languages: Tuple[str, ...] = ("universal",)
  mf_targets: Optional[Tuple[int, ...]] = None
  has_circuit_breaker: Optional[bool] = None
  trigger_queries: Tuple[str, ...] = ()
  source: str = "makeflow"
  expected_license: Optional[str] = None
  require_reference: bool = False
  exclude_categories: Tuple[str, ...] = ("WORKFLOW",)
  min_keywords: int = 5
  max_keywords: Optional[int] = 10
  forbidden_tokens: Tuple[str, ...] = ()
  expected_lifecycle: str = "active"
  expected_enforced_by: Optional[str] = None


def _readonly_sqlite_uri(db_path: str) -> str:
  """Build a safe read-only SQLite URI for ``db_path``."""
  quoted = urllib.parse.quote(os.path.abspath(db_path), safe="/")
  return f"file:{quoted}?mode=ro"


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
  conn = sqlite3.connect(_readonly_sqlite_uri(db_path), uri=True)
  try:
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM scars WHERE id = ?", (scar_id,))
    row = cur.fetchone()
    return dict(row) if row is not None else None
  finally:
    conn.close()


def fetch_all_scar_rows_readonly(
    db_path: str, *, source: Optional[str] = None
) -> List[Dict[str, Any]]:
  """Read all scar rows (optionally filtered by ``source``) using read-only URI mode.

  Args:
    db_path: Absolute path to the SQLite scars database file.
    source: Optional case-insensitive ``source`` filter (for example ``"makeflow"``).

  Returns:
    List of row dictionaries ordered by ``id ASC``.
  """
  conn = sqlite3.connect(_readonly_sqlite_uri(db_path), uri=True)
  try:
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    if source is not None:
      cur.execute(
          "SELECT * FROM scars WHERE LOWER(COALESCE(source, '')) = LOWER(?) ORDER BY id ASC",
          (source,),
      )
    else:
      cur.execute("SELECT * FROM scars ORDER BY id ASC")
    return [dict(row) for row in cur.fetchall()]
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


def assert_scar_row_contract(
    test_case: unittest.TestCase,
    db_path: str,
    spec: ScarContractSpec,
    *,
    validator: Optional[ScarCandidateValidator] = None,
) -> Dict[str, Any]:
  """Verify schema, validators, happy-path keywords, hash parity, and license provenance.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    db_path: Path to the SQLite scars registry opened strictly read-only.
    spec: Immutable ``ScarContractSpec`` describing expected row invariants.
    validator: Optional shared ``ScarCandidateValidator`` instance.

  Returns:
    Fetched row dictionary for optional caller-specific assertions.
  """
  test_case.assertTrue(os.path.isfile(db_path), f"Missing scars DB: {db_path}")
  row = fetch_scar_row_readonly(db_path, spec.scar_id)
  test_case.assertIsNotNone(row, f"{spec.scar_id} must exist in {db_path}")
  assert row is not None

  if spec.title is not None:
    test_case.assertEqual(row["title"], spec.title)
  test_case.assertEqual(row["source"], spec.source)
  test_case.assertEqual(row["visibility"], "public")
  if spec.source == "makeflow":
    test_case.assertIsNone(row["ss_id"])
  if spec.category is not None:
    test_case.assertEqual(row["category"], spec.category)
  if spec.category_slug is not None:
    test_case.assertEqual(row["category_slug"], spec.category_slug)

  test_case.assertEqual(row["active"], 1)
  test_case.assertEqual(row["vetted"], 1)
  test_case.assertEqual(row["override"], 0)
  test_case.assertIsNone(row["override_notes"])
  test_case.assertEqual(row["lifecycle"], spec.expected_lifecycle)
  test_case.assertEqual(row["enforced_by"], spec.expected_enforced_by)
  test_case.assertEqual(json.loads(row["languages"]), list(spec.languages))

  if spec.mf_targets is not None:
    test_case.assertEqual(json.loads(row["mf_targets"]), list(spec.mf_targets))

  if spec.has_circuit_breaker is True:
    test_case.assertTrue(
        (row["circuit_breaker"] or "").strip(),
        f"{spec.scar_id} must have a non-empty circuit_breaker",
    )
  elif spec.has_circuit_breaker is False:
    test_case.assertIn(
        row["circuit_breaker"],
        (None, ""),
        f"{spec.scar_id} must have an empty or NULL circuit_breaker",
    )

  test_case.assertEqual(
      row["raw_hash"],
      compute_raw_fields_hash(
          row["raw_wound"],
          row["raw_trap"],
          row["raw_circuit_breaker"],
          row["raw_reflex"],
      ),
      f"{spec.scar_id} raw_hash must match 4fields-v1 digest",
  )

  validation_row = dict(row)
  has_raw_cb = bool(str(validation_row.get("raw_circuit_breaker") or "").strip())
  if not has_raw_cb and validation_row.get("circuit_breaker") is None:
    validation_row["circuit_breaker"] = ""

  active_validator = validator or ScarCandidateValidator()
  test_case.assertEqual(active_validator.validate(validation_row), [])
  test_case.assertEqual(
      validate_socratic_probe(row["socratic_probe"], spec.scar_id), []
  )

  keywords = json.loads(row["keywords"])
  test_case.assertEqual(validate_keywords(keywords, spec.scar_id), [])
  test_case.assertGreaterEqual(len(keywords), spec.min_keywords)
  if spec.max_keywords is not None:
    test_case.assertLessEqual(len(keywords), spec.max_keywords)
  for kw in keywords:
    kw_lower = kw.lower()
    for bad_word in FORBIDDEN_KEYWORD_FAILURE_WORDS:
      test_case.assertNotIn(
          bad_word,
          kw_lower,
          f"{spec.scar_id} keyword '{kw}' must stay happy-path without '{bad_word}'",
      )

  prov_errors = validate_provenance_fields(
      row.get("license"),
      row.get("reference_source"),
      row.get("reference_url"),
      scar_id=spec.scar_id,
      require_permissive_license=True,
  )
  test_case.assertEqual(prov_errors, [])
  if spec.expected_license is not None:
    test_case.assertEqual(row.get("license"), spec.expected_license)
  if spec.require_reference:
    test_case.assertTrue(
        (row.get("reference_source") or "").strip(),
        f"{spec.scar_id} requires non-empty reference_source",
    )
    test_case.assertTrue(
        (row.get("reference_url") or "").strip(),
        f"{spec.scar_id} requires non-empty reference_url",
    )

  if spec.forbidden_tokens:
    inspected = " ".join(
        str(row.get(col) or "")
        for col in (
            "title",
            "applies_when",
            "wound",
            "trap",
            "circuit_breaker",
            "reflex",
            "socratic_probe",
            "keywords",
            "reference_source",
            "reference_url",
        )
    ).lower()
    for forbidden in spec.forbidden_tokens:
      test_case.assertNotIn(
          forbidden.lower(),
          inspected,
          f"{spec.scar_id} must not contain forbidden token '{forbidden}'",
      )

  return row


def assert_scar_negative_falsification(
    test_case: unittest.TestCase,
    db_path: str,
    scar_id: str,
    *,
    validator: Optional[ScarCandidateValidator] = None,
) -> None:
  """Verify validators reject malformed prose, probes, keywords, and disallowed licenses.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    db_path: Path to the SQLite scars registry opened strictly read-only.
    scar_id: Canonical scar ID to read and mutate in memory.
    validator: Optional shared ``ScarCandidateValidator`` instance.
  """
  row = fetch_scar_row_readonly(db_path, scar_id)
  test_case.assertIsNotNone(row, f"{scar_id} missing for falsification check")
  assert row is not None
  active_validator = validator or ScarCandidateValidator()

  mutated_semicolon = dict(row)
  mutated_semicolon["wound"] = f"{row['wound']}; forbidden semicolon."
  test_case.assertNotEqual(active_validator.validate(mutated_semicolon), [])

  mutated_emdash = dict(row)
  mutated_emdash["reflex"] = f"{row['reflex']} \u2014 forbidden em-dash."
  test_case.assertNotEqual(active_validator.validate(mutated_emdash), [])

  test_case.assertNotEqual(
      validate_socratic_probe("Not a question.", scar_id), []
  )
  test_case.assertNotEqual(validate_keywords([], scar_id), [])
  test_case.assertNotEqual(
      validate_provenance_fields(
          "GPL-3.0-only",
          None,
          None,
          scar_id=scar_id,
          require_permissive_license=True,
      ),
      [],
  )
  test_case.assertNotEqual(
      validate_provenance_fields(
          "CC-BY-NC-4.0",
          None,
          None,
          scar_id=scar_id,
          require_permissive_license=True,
      ),
      [],
  )


def assert_scar_fts_discovery(
    test_case: unittest.TestCase,
    db_path: str,
    spec: ScarContractSpec,
    *,
    limit: int = 10,
) -> None:
  """Verify ``query_scars`` FTS5 recall by ID, language, trigger queries, and targets.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    db_path: Path to the SQLite scars registry.
    spec: Immutable ``ScarContractSpec`` specifying languages, triggers, and targets.
    limit: Maximum hits requested per trigger query (default 10).
  """
  query_kwargs: Dict[str, Any] = {}
  if spec.expected_lifecycle == "automated":
    enforced_ref = str(spec.expected_enforced_by or "").strip().lower()
    if enforced_ref.startswith("semgrep:"):
      test_case.assertEqual(
          query_scars(db_path, query=spec.scar_id, limit=5),
          [],
          f"Automated scar {spec.scar_id} must stay excluded when semgrep is available",
      )
      query_kwargs["missing_enforcers"] = ("semgrep",)
    else:
      query_kwargs["lifecycle"] = spec.expected_lifecycle

  by_id = query_scars(db_path, query=spec.scar_id, limit=5, **query_kwargs)
  test_case.assertEqual([r["id"] for r in by_id], [spec.scar_id])
  test_case.assertEqual(by_id[0]["source"], spec.source)
  test_case.assertEqual(by_id[0]["languages"], list(spec.languages))
  if spec.expected_license is not None:
    test_case.assertEqual(by_id[0]["license"], spec.expected_license)
  if spec.mf_targets is not None:
    test_case.assertEqual(by_id[0]["mf_targets"], list(spec.mf_targets))

  exclude_cats = list(spec.exclude_categories) if spec.exclude_categories else None
  for lang in spec.languages:
    for trigger in spec.trigger_queries:
      hits = query_scars(
          db_path,
          query=trigger,
          language=lang,
          exclude_categories=exclude_cats,
          limit=limit,
          **query_kwargs,
      )
      test_case.assertIn(
          spec.scar_id,
          [r["id"] for r in hits],
          f"{spec.scar_id} must match language='{lang}' FTS5 query '{trigger}'",
      )

    if spec.mf_targets and spec.category:
      for target in spec.mf_targets:
        by_target = query_scars(
            db_path,
            category=spec.category,
            language=lang,
            exclude_categories=exclude_cats,
            mf_target=target,
            limit=max(25, limit),
            **query_kwargs,
        )
        test_case.assertIn(
            spec.scar_id,
            [r["id"] for r in by_target],
            f"{spec.scar_id} must match category='{spec.category}', "
            f"language='{lang}', mf_target={target}",
        )


def assert_scars_survive_upstream_sync(
    test_case: unittest.TestCase,
    db_path: str,
    scar_ids: Sequence[str],
    *,
    upstream_payload: Optional[Dict[str, Any]] = None,
    etag: str = '"mock-scar-contract-etag"',
) -> None:
  """Verify ``SyncSyntheticScarsScript`` preserves Makeflow scars on an isolated copy.

  Copies ``db_path`` into a ``tempfile.TemporaryDirectory`` using
  ``shutil.copyfile`` (SCAR-SYS-0005, SCAR-TEST-0045) and runs a mocked sync with
  zero network traffic (SCAR-TEST-0008).

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    db_path: Path to the source SQLite scars registry.
    scar_ids: Sequence of Makeflow scar IDs expected to survive sync verbatim.
    upstream_payload: Optional mocked upstream JSON registry payload.
    etag: Optional mocked ETag response header value.
  """
  test_case.assertTrue(scar_ids, "scar_ids must be non-empty")
  payload = upstream_payload if upstream_payload is not None else {"scars": []}
  with tempfile.TemporaryDirectory() as tmp_dir:
    db_copy = os.path.join(tmp_dir, "scars_registry_copy.db")
    shutil.copyfile(db_path, db_copy)

    before_rows: Dict[str, Dict[str, Any]] = {}
    for scar_id in scar_ids:
      row = fetch_scar_row_readonly(db_copy, scar_id)
      test_case.assertIsNotNone(row, f"{scar_id} missing before sync check")
      assert row is not None
      before_rows[scar_id] = row

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with mock.patch(
        "urllib.request.urlopen",
        return_value=FakeHttpJsonResponse(payload, etag=etag),
    ):
      exit_code = SyncSyntheticScarsScript().execute(
          args=["--db-path", db_copy],
          stdout=stdout_buf,
          stderr=stderr_buf,
      )

    test_case.assertEqual(exit_code, 0, stderr_buf.getvalue())
    for scar_id, before in before_rows.items():
      after = fetch_scar_row_readonly(db_copy, scar_id)
      test_case.assertIsNotNone(after, f"{scar_id} vanished after upstream sync")
      assert after is not None
      test_case.assertEqual(after["source"], before["source"])
      test_case.assertEqual(after["title"], before["title"])
      test_case.assertEqual(after["raw_hash"], before["raw_hash"])
      test_case.assertEqual(after["socratic_probe"], before["socratic_probe"])
      test_case.assertEqual(after["vetted"], before["vetted"])
      test_case.assertEqual(after.get("license"), before.get("license"))
      test_case.assertEqual(
          after.get("reference_source"), before.get("reference_source")
      )
      test_case.assertEqual(
          after.get("reference_url"), before.get("reference_url")
      )
      test_case.assertEqual(after.get("lifecycle"), before.get("lifecycle"))
      test_case.assertEqual(after.get("enforced_by"), before.get("enforced_by"))

      synced_query = query_scars(
          db_copy,
          query=scar_id,
          lifecycle="all",
          limit=5,
      )
      test_case.assertEqual([r["id"] for r in synced_query], [scar_id])


def assert_maintain_scars_pending_clean(
    test_case: unittest.TestCase, db_path: str
) -> None:
  """Verify ``MaintainScarsScript pending`` reports zero unprocessed or unvetted rows.

  ``tests/test_build_scars_db.py`` enforces bundled
  ``skills/makeflow/data/scars_registry.db`` cleanliness globally once.
  Domain-scar suites must not call this helper against the bundled database.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    db_path: Path to the SQLite scars registry opened read-only by ``pending``.
  """
  stdout_buf = io.StringIO()
  stderr_buf = io.StringIO()
  exit_code = MaintainScarsScript().execute(
      args=["pending", "--db-path", db_path],
      stdout=stdout_buf,
      stderr=stderr_buf,
  )
  test_case.assertEqual(exit_code, 0, stderr_buf.getvalue())
  payload = json.loads(stdout_buf.getvalue())
  test_case.assertEqual(payload["needs_processing"], [])
  test_case.assertEqual(payload["needs_reconciliation"], [])
  test_case.assertEqual(payload["unvetted_complete"], [])
  test_case.assertEqual(payload["counts"]["unvetted"], 0)

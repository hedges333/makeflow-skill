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
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple
import unittest
from unittest import mock
import urllib.parse

from lib.reference_manuals import (
    FRAMEWORK_GUIDE_BY_KEY,
    FRAMEWORK_PARENT_LANGUAGES,
    resolve_framework_manuals,
    resolve_manual_path,
)
from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    OPTIONAL_SCAR_JSON_FIELDS,
    check_scars_db_parity,
    compile_scar_record,
    validate_scar_json_record,
)
from lib.scars.candidate import (
    _CONTRACTION_RE,
    ScarCandidateValidator,
    count_words_in_sentence,
    split_into_sentences,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import (
    PERMISSIVE_SCAR_LICENSES,
    compute_raw_fields_hash,
    query_scars,
    validate_provenance_fields,
)
from lib.scars.maintenance import MaintainScarsScript
from lib.scars.ontology import (
    VALID_SCAR_FRAMEWORKS,
    VALID_SCAR_LANGUAGES,
    extract_id_namespace_prefix,
    is_framework_scar_id,
    parse_canonical_framework_namespace,
)
from lib.scars.spans import _strip_protected_and_inline_code
from lib.scars.sync import SyncSyntheticScarsScript
import mcp.server as mcp_server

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
    min_keywords: Minimum allowed happy-path keyword count (default 1,
      non-empty only).
    max_keywords: Optional maximum happy-path keyword count (default None,
      no upper cap).
    forbidden_tokens: Optional case-insensitive tokens forbidden in scar prose,
      ``keywords``, ``reference_source``, and ``reference_url`` fields.
    expected_lifecycle: Expected ``lifecycle`` column value (default ``"active"``).
    expected_enforced_by: Expected ``enforced_by`` pointer (default ``None``).
    frameworks: Optional expected normalized framework tags tuple (for example
      ``("nextjs",)`` for ``SCAR-FW-*`` records).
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
  min_keywords: int = 1
  max_keywords: Optional[int] = None
  forbidden_tokens: Tuple[str, ...] = ()
  expected_lifecycle: str = "active"
  expected_enforced_by: Optional[str] = None
  frameworks: Optional[Tuple[str, ...]] = None


@dataclass(frozen=True)
class FrameworkContractSpec:
  """Immutable contract specification for one Layer 2 framework guide and scar suite.

  Attributes:
    framework_key: Canonical lowercase alphanumeric framework key.
    guide_relpath: Plugin-relative path to ``skills/makeflow/references/frameworks/<guide>.md``.
    parent_languages: Declared parent language keys matching
      ``FRAMEWORK_PARENT_LANGUAGES[framework_key]``.
    required_sections: Mandatory headings expected inside the framework guide.
    expected_idiomatic_subheadings: Topical ``### `` subheadings expected under
      ``## Idiomatic Design Defaults``.
    expected_lookup_urls: Curated reference URLs expected under
      ``### Authoritative Lookup Resources``.
    forbidden_tokens: Case-insensitive tokens forbidden inside guide prose.
    max_idiomatic_bullets: Maximum allowed bullets under
      ``## Idiomatic Design Defaults`` (default 80).
    aliases: Optional stack-detector or user aliases resolving to ``framework_key``.
    sibling_frameworks: Optional sibling framework keys checked for zero bleed.
  """

  framework_key: str
  guide_relpath: str
  parent_languages: Tuple[str, ...]
  required_sections: Tuple[str, ...] = (
      "## 1. Detection Markers",
      "## Idiomatic Design Defaults",
      "### Authoritative Lookup Resources",
  )
  expected_idiomatic_subheadings: Tuple[str, ...] = ()
  expected_lookup_urls: Tuple[str, ...] = ()
  forbidden_tokens: Tuple[str, ...] = ()
  max_idiomatic_bullets: int = 80
  aliases: Tuple[str, ...] = ()
  sibling_frameworks: Tuple[str, ...] = ()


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
  if spec.frameworks is not None:
    test_case.assertEqual(json.loads(row["frameworks"]), list(spec.frameworks))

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
  if spec.frameworks and len(spec.frameworks) == 1:
    query_kwargs["framework"] = spec.frameworks[0]
  if spec.expected_lifecycle == "automated":
    enforced_ref = str(spec.expected_enforced_by or "").strip().lower()
    if enforced_ref.startswith("semgrep:"):
      test_case.assertEqual(
          query_scars(
              db_path,
              query=spec.scar_id,
              limit=5,
              **({k: v for k, v in query_kwargs.items() if k == "framework"}),
          ),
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

      sync_query_kwargs: Dict[str, Any] = {}
      if is_framework_scar_id(scar_id):
        fw_key, _ = parse_canonical_framework_namespace(
            extract_id_namespace_prefix(scar_id)
        )
        sync_query_kwargs["framework"] = fw_key
      synced_query = query_scars(
          db_copy,
          query=scar_id,
          lifecycle="all",
          limit=5,
          **sync_query_kwargs,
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


def _extract_h2_section(markdown_text: str, heading: str) -> str:
  """Extracts the body of a top-level ``## `` Markdown section."""
  lines = markdown_text.splitlines()
  capturing = False
  collected: List[str] = []
  for line in lines:
    stripped = line.strip()
    if stripped == heading:
      capturing = True
      continue
    if capturing and stripped.startswith("## "):
      break
    if capturing:
      collected.append(line)
  return "\n".join(collected)


def assert_framework_guide_contract(
    test_case: unittest.TestCase,
    guide_path: str,
    spec: FrameworkContractSpec,
) -> str:
  """Verifies framework guide sections, 80-bullet defaults cap, links, and Simple English.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    guide_path: Absolute filesystem path to the framework Markdown guide.
    spec: Immutable ``FrameworkContractSpec`` declaring expected sections and caps.

  Returns:
    Raw UTF-8 text of the verified framework guide.
  """
  test_case.assertTrue(
      os.path.isfile(guide_path), f"Missing framework guide: {guide_path}"
  )
  with open(guide_path, "r", encoding="utf-8") as handle:
    guide = handle.read()

  for heading in spec.required_sections:
    test_case.assertIn(
        heading, guide, f"{guide_path} missing required heading '{heading}'"
    )
  for subheading in spec.expected_idiomatic_subheadings:
    test_case.assertIn(
        subheading,
        guide,
        f"{guide_path} missing idiomatic subheading '{subheading}'",
    )

  lowered_guide = guide.lower()
  for forbidden in spec.forbidden_tokens:
    test_case.assertNotIn(
        forbidden.lower(),
        lowered_guide,
        f"{guide_path} must not reference forbidden token '{forbidden}'",
    )

  section = _extract_h2_section(guide, "## Idiomatic Design Defaults")
  test_case.assertTrue(
      section.strip(), f"{guide_path} missing '## Idiomatic Design Defaults' body"
  )
  test_case.assertIn(
      "### Authoritative Lookup Resources",
      section,
      f"{guide_path} missing '### Authoritative Lookup Resources' inside Idiomatic Design Defaults",
  )
  defaults_body, resources_body = section.split(
      "### Authoritative Lookup Resources", 1
  )

  for url in spec.expected_lookup_urls:
    test_case.assertIn(
        url,
        resources_body,
        f"{guide_path} missing expected lookup URL '{url}'",
    )

  bullet_count = 0
  for raw_line in defaults_body.splitlines():
    stripped = raw_line.strip()
    if not stripped.startswith("- "):
      continue
    bullet_count += 1
    bullet_text = stripped[2:].strip()
    prose_only = _strip_protected_and_inline_code(bullet_text)
    test_case.assertNotIn(
        ";", prose_only, f"Forbidden semicolon in bullet: {bullet_text}"
    )
    test_case.assertNotIn(
        "\u2014", prose_only, f"Forbidden em-dash in bullet: {bullet_text}"
    )
    test_case.assertIsNone(
        _CONTRACTION_RE.search(prose_only),
        f"Forbidden contraction in bullet: {bullet_text}",
    )
    for sent in split_into_sentences(bullet_text):
      wc = count_words_in_sentence(sent)
      test_case.assertLessEqual(
          wc,
          20,
          f"Imperative bullet sentence exceeds 20-word limit ({wc} words): {sent}",
      )

  test_case.assertGreaterEqual(
      bullet_count,
      1,
      f"{guide_path} must define at least 1 Idiomatic Design Defaults bullet",
  )
  test_case.assertLessEqual(
      bullet_count,
      spec.max_idiomatic_bullets,
      f"{guide_path} exceeds {spec.max_idiomatic_bullets}-bullet Idiomatic Design Defaults cap ({bullet_count})",
  )

  for raw_line in resources_body.splitlines():
    stripped = raw_line.strip()
    if not stripped or stripped.startswith("#"):
      continue
    line_text = stripped[2:].strip() if stripped.startswith("- ") else stripped
    prose_only = _strip_protected_and_inline_code(line_text)
    test_case.assertNotIn(
        ";", prose_only, f"Forbidden semicolon in resources: {line_text}"
    )
    test_case.assertNotIn(
        "\u2014", prose_only, f"Forbidden em-dash in resources: {line_text}"
    )
    test_case.assertIsNone(
        _CONTRACTION_RE.search(prose_only),
        f"Forbidden contraction in resources: {line_text}",
    )
    for sent in split_into_sentences(line_text):
      wc = count_words_in_sentence(sent)
      test_case.assertLessEqual(
          wc,
          25,
          f"Lookup resource sentence exceeds 25-word limit ({wc} words): {sent}",
      )

  return guide


def assert_framework_registry_contract(
    test_case: unittest.TestCase,
    spec: FrameworkContractSpec,
    *,
    plugin_root: Optional[str] = None,
    guide_map: Optional[Mapping[str, str]] = None,
    parent_languages_map: Optional[Mapping[str, Tuple[str, ...]]] = None,
    valid_frameworks: Optional[FrozenSet[str]] = None,
) -> None:
  """Verifies ontology, parent languages, ``FRAMEWORK_GUIDE_BY_KEY``, and manual resolution.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    spec: Immutable ``FrameworkContractSpec`` describing expected registry entries.
    plugin_root: Optional plugin installation root override.
    guide_map: Optional override for ``FRAMEWORK_GUIDE_BY_KEY``.
    parent_languages_map: Optional override for ``FRAMEWORK_PARENT_LANGUAGES``.
    valid_frameworks: Optional override for ``VALID_SCAR_FRAMEWORKS``.
  """
  active_valid = (
      VALID_SCAR_FRAMEWORKS if valid_frameworks is None else valid_frameworks
  )
  active_parents = (
      FRAMEWORK_PARENT_LANGUAGES
      if parent_languages_map is None
      else parent_languages_map
  )
  active_guides = (
      FRAMEWORK_GUIDE_BY_KEY if guide_map is None else guide_map
  )

  test_case.assertIn(
      spec.framework_key,
      active_valid,
      f"'{spec.framework_key}' missing from VALID_SCAR_FRAMEWORKS",
  )
  test_case.assertEqual(
      active_parents.get(spec.framework_key),
      spec.parent_languages,
      f"FRAMEWORK_PARENT_LANGUAGES['{spec.framework_key}'] mismatch",
  )
  test_case.assertEqual(
      active_guides.get(spec.framework_key),
      spec.guide_relpath,
      f"FRAMEWORK_GUIDE_BY_KEY['{spec.framework_key}'] mismatch",
  )

  expected_abs = resolve_manual_path(spec.guide_relpath, plugin_root=plugin_root)
  test_case.assertEqual(
      resolve_framework_manuals(
          [spec.framework_key], plugin_root=plugin_root, guide_map=active_guides
      ),
      (expected_abs,),
  )
  for alias in spec.aliases:
    test_case.assertEqual(
        resolve_framework_manuals(
            [alias], plugin_root=plugin_root, guide_map=active_guides
        ),
        (expected_abs,),
        f"Framework alias '{alias}' must resolve to {expected_abs}",
    )


def assert_framework_json_scars_contract(
    test_case: unittest.TestCase,
    scars_dir: str,
    spec: FrameworkContractSpec,
    scar_specs: Sequence[ScarContractSpec],
    *,
    db_path: Optional[str] = None,
    upstream_dir: Optional[str] = None,
    validator: Optional[ScarCandidateValidator] = None,
) -> None:
  """Verifies 24-key JSON schema, ``SCAR-FW-*`` ontology, parent languages, and zero prose bleed.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    scars_dir: Root directory containing ``frameworks/<fw>/<SCAR-ID>.json``.
    spec: Immutable ``FrameworkContractSpec`` for the target framework.
    scar_specs: Sequence of ``ScarContractSpec`` entries for the framework's scars.
    db_path: Optional compiled SQLite DB path for parity and row checks.
    upstream_dir: Optional upstream JSON directory passed to parity checks.
    validator: Optional shared ``ScarCandidateValidator`` instance.
  """
  test_case.assertTrue(scar_specs, "scar_specs must be non-empty")
  fw_dir = os.path.join(scars_dir, "frameworks", spec.framework_key)
  test_case.assertTrue(
      os.path.isdir(fw_dir), f"Missing framework scars directory: {fw_dir}"
  )

  disk_files = sorted(
      name for name in os.listdir(fw_dir) if name.endswith(".json")
  )
  expected_files = sorted(f"{s.scar_id}.json" for s in scar_specs)
  test_case.assertEqual(disk_files, expected_files)

  active_validator = validator or ScarCandidateValidator()
  allowed_optional = frozenset(OPTIONAL_SCAR_JSON_FIELDS)
  first_record: Optional[Dict[str, Any]] = None
  first_path: Optional[str] = None

  for scar_spec in scar_specs:
    json_path = os.path.join(fw_dir, f"{scar_spec.scar_id}.json")
    with open(json_path, "r", encoding="utf-8") as handle:
      raw_text = handle.read()
    test_case.assertTrue(
        raw_text.endswith("\n"), f"{json_path} must end with trailing newline"
    )
    record = json.loads(raw_text)
    if first_record is None:
      first_record = record
      first_path = json_path

    keys = tuple(record.keys())
    test_case.assertEqual(
        keys[: len(CANONICAL_SCAR_JSON_FIELDS)],
        CANONICAL_SCAR_JSON_FIELDS,
        f"{scar_spec.scar_id} must start with canonical 24-key order",
    )
    for extra_key in keys[len(CANONICAL_SCAR_JSON_FIELDS) :]:
      test_case.assertIn(extra_key, allowed_optional)

    test_case.assertTrue(
        is_framework_scar_id(scar_spec.scar_id),
        f"{scar_spec.scar_id} must use SCAR-FW-* prefix",
    )
    ns_fw, ns_domain = parse_canonical_framework_namespace(
        extract_id_namespace_prefix(scar_spec.scar_id)
    )
    test_case.assertEqual(ns_fw, spec.framework_key)
    test_case.assertEqual(record["category"], ns_domain)
    test_case.assertEqual(record["frameworks"], [spec.framework_key])
    for lang in record["languages"]:
      test_case.assertIn(
          lang,
          spec.parent_languages,
          f"{scar_spec.scar_id} language '{lang}' not in parent languages {spec.parent_languages}",
      )
    test_case.assertIn(
        record.get("license"),
        PERMISSIVE_SCAR_LICENSES,
        f"{scar_spec.scar_id} license must be in PERMISSIVE_SCAR_LICENSES",
    )
    test_case.assertEqual(
        validate_scar_json_record(
            record,
            file_path=json_path,
            scars_dir=scars_dir,
            validator=active_validator,
        ),
        [],
    )

    # Compilation must keep exact frameworks without prose-extracted sibling bleed.
    bleed_probe = dict(record)
    bleed_probe["wound"] = (
        f"{record['wound']} Mentioning React useEffect FastAPI SQLAlchemy does not bleed."
    )
    compiled = compile_scar_record(bleed_probe)
    test_case.assertEqual(
        compiled["frameworks"],
        [spec.framework_key],
        f"{scar_spec.scar_id} leaked prose-extracted frameworks during compile",
    )

  # Negative multi-language parent validation falsification.
  assert first_record is not None and first_path is not None
  non_parents = sorted(
      VALID_SCAR_LANGUAGES - set(spec.parent_languages) - {"universal"}
  )
  test_case.assertTrue(non_parents, "Expected at least one non-parent language")
  bad_parent = dict(first_record, languages=[non_parents[0]])
  bad_parent_errs = validate_scar_json_record(
      bad_parent,
      file_path=first_path,
      scars_dir=scars_dir,
      validator=active_validator,
  )
  test_case.assertTrue(
      any("parent language" in err.lower() for err in bad_parent_errs),
      bad_parent_errs,
  )
  bad_univ = dict(first_record, languages=["universal"])
  bad_univ_errs = validate_scar_json_record(
      bad_univ,
      file_path=first_path,
      scars_dir=scars_dir,
      validator=active_validator,
  )
  test_case.assertTrue(
      any("parent language" in err.lower() for err in bad_univ_errs),
      bad_univ_errs,
  )

  if db_path is not None:
    parity = check_scars_db_parity(
        db_path, scars_dir, upstream_dir=upstream_dir
    )
    test_case.assertTrue(parity.in_sync, parity.to_dict())
    for scar_spec in scar_specs:
      assert_scar_row_contract(
          test_case, db_path, scar_spec, validator=active_validator
      )
      assert_scar_negative_falsification(
          test_case, db_path, scar_spec.scar_id, validator=active_validator
      )


def assert_framework_scar_query_isolation(
    test_case: unittest.TestCase,
    db_path: str,
    spec: FrameworkContractSpec,
    scar_specs: Sequence[ScarContractSpec],
    *,
    mcp_query_fn: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    limit: int = 10,
) -> None:
  """Verifies bare-language zero leakage, sibling zero bleed, and FTS5/MCP recall.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    db_path: Path to the SQLite scars registry database.
    spec: Immutable ``FrameworkContractSpec`` for the target framework.
    scar_specs: Sequence of ``ScarContractSpec`` entries for the framework's scars.
    mcp_query_fn: Optional callable accepting MCP ``workflow_query_scars``
      arguments and returning the decoded JSON payload dictionary.
    limit: Maximum hits requested per happy-path query (default 10).
  """
  test_case.assertTrue(scar_specs, "scar_specs must be non-empty")
  expected_ids = {s.scar_id for s in scar_specs}

  def _call_mcp(arguments: Dict[str, Any]) -> Dict[str, Any]:
    if mcp_query_fn is not None:
      return mcp_query_fn(arguments)
    resp = mcp_server.handle_tools_call(1, "workflow_query_scars", arguments)
    result = resp["result"]
    test_case.assertFalse(result.get("isError"), result)
    return json.loads(result["content"][0]["text"])

  # 1. Zero leakage on bare language queries without framework filter.
  for lang in spec.parent_languages:
    bare_rows = query_scars(db_path, language=lang, limit=50)
    leaked = [r["id"] for r in bare_rows if is_framework_scar_id(r["id"])]
    test_case.assertEqual(
        leaked,
        [],
        f"Bare language='{lang}' query leaked SCAR-FW-* rows: {leaked}",
    )

  # 2. Zero cross-framework bleed on sibling framework queries.
  for sibling in spec.sibling_frameworks:
    if sibling == spec.framework_key:
      continue
    sibling_rows = query_scars(db_path, framework=sibling, limit=50)
    bled = [r["id"] for r in sibling_rows if r["id"] in expected_ids]
    test_case.assertEqual(
        bled,
        [],
        f"Sibling framework='{sibling}' query bled {spec.framework_key} scars: {bled}",
    )

  # 3. Happy-path FTS5 and MCP recall with framework filter plus MCP bare-language isolation.
  for scar_spec in scar_specs:
    assert_scar_fts_discovery(test_case, db_path, scar_spec, limit=limit)
    if not scar_spec.trigger_queries:
      continue
    trigger = scar_spec.trigger_queries[0]
    first_lang = scar_spec.languages[0]

    bare_trigger_hits = query_scars(
        db_path, query=trigger, language=first_lang, limit=limit
    )
    test_case.assertFalse(
        any(is_framework_scar_id(r["id"]) for r in bare_trigger_hits),
        f"Bare query '{trigger}' with language='{first_lang}' leaked SCAR-FW-* rows",
    )

    if scar_spec.expected_lifecycle == "automated" and str(
        scar_spec.expected_enforced_by or ""
    ).strip().lower().startswith("semgrep:"):
      # When semgrep is present, MCP workflow_query_scars excludes automated semgrep: scars (NBO-4).
      with tempfile.TemporaryDirectory() as ws_with_semgrep:
        semgrep_stub = os.path.join(ws_with_semgrep, ".venv", "bin", "semgrep")
        os.makedirs(os.path.dirname(semgrep_stub), exist_ok=True)
        with open(semgrep_stub, "w", encoding="utf-8") as fh:
          fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(semgrep_stub, 0o755)
        present_env = dict(os.environ)
        present_env.pop("MAKEFLOW_FORCE_NO_SEMGREP", None)
        with mock.patch.dict(os.environ, present_env, clear=True):
          present_payload = _call_mcp({
              "dbPath": db_path,
              "workspaceDir": ws_with_semgrep,
              "query": scar_spec.scar_id,
              "language": first_lang,
              "framework": spec.framework_key,
              "limit": limit,
              "refreshLoaded": True,
          })
          test_case.assertEqual(
              [row["id"] for row in present_payload["scars"]],
              [],
              f"MCP workflow_query_scars must exclude automated {scar_spec.scar_id} when semgrep is available",
          )

      with mock.patch.dict(
          os.environ, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"}, clear=False
      ):
        mcp_payload = _call_mcp({
            "dbPath": db_path,
            "query": trigger,
            "language": first_lang,
            "framework": spec.framework_key,
            "limit": limit,
            "refreshLoaded": True,
        })
        test_case.assertIn(
            scar_spec.scar_id,
            [row["id"] for row in mcp_payload["scars"]],
            f"MCP workflow_query_scars(framework='{spec.framework_key}') missed automated fallback {scar_spec.scar_id}",
        )
        test_case.assertTrue(
            mcp_payload.get("warnings"),
            f"Expected missing-semgrep warning for automated {scar_spec.scar_id}",
        )
        mcp_bare_payload = _call_mcp({
            "dbPath": db_path,
            "query": trigger,
            "language": first_lang,
            "limit": limit,
            "refreshLoaded": True,
        })
        test_case.assertFalse(
            any(is_framework_scar_id(row["id"]) for row in mcp_bare_payload["scars"]),
            f"MCP bare language='{first_lang}' query leaked SCAR-FW-* rows under prose fallback",
        )
      continue

    mcp_payload = _call_mcp({
        "dbPath": db_path,
        "query": trigger,
        "language": first_lang,
        "framework": spec.framework_key,
        "limit": limit,
        "refreshLoaded": True,
    })
    test_case.assertIn(
        scar_spec.scar_id,
        [row["id"] for row in mcp_payload["scars"]],
        f"MCP workflow_query_scars(framework='{spec.framework_key}') missed {scar_spec.scar_id}",
    )

    mcp_bare_payload = _call_mcp({
        "dbPath": db_path,
        "query": trigger,
        "language": first_lang,
        "limit": limit,
        "refreshLoaded": True,
    })
    test_case.assertFalse(
        any(is_framework_scar_id(row["id"]) for row in mcp_bare_payload["scars"]),
        f"MCP bare language='{first_lang}' query leaked SCAR-FW-* rows",
    )


def assert_framework_scars_survive_sync(
    test_case: unittest.TestCase,
    db_path: str,
    scar_ids: Sequence[str],
    *,
    upstream_payload: Optional[Dict[str, Any]] = None,
    etag: str = '"mock-scar-contract-etag"',
) -> None:
  """Verifies ``SyncSyntheticScarsScript`` preserves ``SCAR-FW-*`` rows on an isolated copy.

  Args:
    test_case: Active ``unittest.TestCase`` providing assertion methods.
    db_path: Path to the source SQLite scars registry.
    scar_ids: Sequence of ``SCAR-FW-*`` IDs expected to survive sync verbatim.
    upstream_payload: Optional mocked upstream JSON registry payload.
    etag: Optional mocked ETag response header value.
  """
  test_case.assertTrue(scar_ids, "scar_ids must be non-empty")
  for scar_id in scar_ids:
    test_case.assertTrue(
        is_framework_scar_id(scar_id),
        f"Expected SCAR-FW-* ID, got '{scar_id}'",
    )
  assert_scars_survive_upstream_sync(
      test_case,
      db_path,
      scar_ids,
      upstream_payload=upstream_payload,
      etag=etag,
  )

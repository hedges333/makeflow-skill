#!/usr/bin/env python3
"""Hermetic unit and contract tests for scar provenance, language rules, and harness (GH-446).

Verifies SQLite provenance schema migration (license, reference_source,
reference_url), upsert/query/maintenance threading, unchanged upstream sync
behavior, five polyglot language auto-detection rules, reusable hermetic
contract-test helpers, and licensing/source policy documentation.
All tests use in-memory SQLite, read-only URI opens, or TemporaryDirectory
copies with mocked HTTP responses (SCAR-TEST-0008, SCAR-TEST-0045, SCAR-SYS-0005).
"""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.db import (
    PERMISSIVE_SCAR_LICENSES,
    compute_raw_fields_hash,
    init_scars_db_schema,
    normalize_provenance_field,
    populate_scars_fts,
    query_scars,
    select_scar_row_by_id,
    upsert_scar,
    validate_provenance_fields,
)
from lib.scars.maintenance import MaintainScarsScript
from lib.scars.metadata import extract_scar_metadata
from lib.scars.query import _query_scars_connection
from lib.scars.sync import SyncSyntheticScarsScript
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    FakeHttpJsonResponse,
    ScarContractSpec,
    assert_maintain_scars_pending_clean,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_all_scar_rows_readonly,
)


def _create_legacy_scars_db(db_path: str) -> None:
  """Create an older SQLite scars database lacking provenance columns."""
  conn = sqlite3.connect(db_path)
  try:
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE scars (
            id TEXT NOT NULL PRIMARY KEY,
            ss_id TEXT,
            title TEXT,
            category TEXT,
            category_slug TEXT,
            visibility TEXT,
            workflow_phases TEXT,
            ss_targets TEXT,
            mf_targets TEXT,
            applies_when TEXT,
            graduation_status TEXT,
            raw_wound TEXT,
            raw_trap TEXT,
            raw_circuit_breaker TEXT,
            raw_reflex TEXT,
            raw_hash TEXT,
            wound TEXT,
            trap TEXT,
            circuit_breaker TEXT,
            reflex TEXT,
            socratic_probe TEXT,
            source TEXT DEFAULT 'upstream',
            original_id TEXT,
            keywords TEXT,
            languages TEXT,
            frameworks TEXT,
            diagnostic_codes TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            vetted INTEGER NOT NULL DEFAULT 0,
            override INTEGER NOT NULL DEFAULT 0,
            override_notes TEXT,
            lifecycle TEXT NOT NULL DEFAULT 'active',
            enforced_by TEXT
        )
        """
    )
    raw_hash = compute_raw_fields_hash(
        "Legacy wound.", "Legacy trap.", "", "Legacy reflex."
    )
    cur.execute(
        """
        INSERT INTO scars (
            id, ss_id, title, category, category_slug, visibility,
            workflow_phases, ss_targets, mf_targets, applies_when,
            graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
            raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
            socratic_probe, source, original_id, keywords, languages,
            frameworks, diagnostic_codes, active, vetted, override,
            override_notes, lifecycle, enforced_by
        ) VALUES (
            'SCAR-ARCH-0999', NULL, 'Legacy Makeflow Scar', 'ARCH', 'arch',
            'public', '["Target 20: plan"]', '["Target 20: plan"]', '[20]',
            'Legacy architecture', 'graduated', 'Legacy wound.', 'Legacy trap.',
            '', 'Legacy reflex.', ?, 'Legacy wound.', 'Legacy trap.', '',
            'Legacy reflex.', 'Did you verify legacy architecture?', 'makeflow',
            NULL, '["legacy architecture", "schema migration"]',
            '["universal"]', '[]', '[]', 1, 1, 0, NULL, 'active', NULL
        )
        """,
        (raw_hash,),
    )
    conn.commit()
  finally:
    conn.close()


class TestProvenanceSchemaAndThreading(unittest.TestCase):
  """Verify provenance columns, auto-migration, validation, CRUD, and sync (GH-446)."""

  def test_permissive_license_allowlist_and_provenance_validation(self) -> None:
    """validate_provenance_fields accepts permissive SPDX and rejects copyleft, NC, ND, and bad URLs."""
    for expected in (
        "MIT",
        "Apache-2.0",
        "BSD-3-Clause",
        "BSD-2-Clause",
        "0BSD",
        "Zlib",
        "BSL-1.0",
        "PSF-2.0",
        "PostgreSQL",
        "CC0-1.0",
        "CC-BY-3.0",
        "CC-BY-4.0",
        "Public-Domain",
    ):
      with self.subTest(allowed_license=expected):
        self.assertIn(expected, PERMISSIVE_SCAR_LICENSES)
        self.assertEqual(
            validate_provenance_fields(
                expected,
                "Example Reference Guide by Author",
                "https://example.org/docs/guide",
                scar_id="SCAR-TEST-0001",
                require_permissive_license=True,
            ),
            [],
        )

    self.assertIsNone(normalize_provenance_field(None, "license"))
    self.assertIsNone(normalize_provenance_field("   ", "license"))
    self.assertEqual(normalize_provenance_field(" MIT ", "license"), "MIT")

    for forbidden in ("GPL-3.0-only", "AGPL-3.0-only", "CC-BY-NC-4.0", "CC-BY-ND-4.0", "All-Rights-Reserved", ""):
      with self.subTest(disallowed_license=forbidden):
        errs = validate_provenance_fields(
            forbidden,
            None,
            None,
            scar_id="SCAR-TEST-0001",
            require_permissive_license=True,
        )
        self.assertNotEqual(errs, [])

    # Local/user tiers may leave license empty or custom while still rejecting control chars and bad URLs.
    self.assertEqual(
        validate_provenance_fields(None, None, None, scar_id="SCAR-LOCAL-TEST-0001"),
        [],
    )
    self.assertNotEqual(
        validate_provenance_fields(
            "MIT\nInjected", None, None, scar_id="SCAR-TEST-0001"
        ),
        [],
    )
    self.assertNotEqual(
        validate_provenance_fields(
            "MIT", "Ref", "ftp://example.org/bad", scar_id="SCAR-TEST-0001"
        ),
        [],
    )
    self.assertNotEqual(
        validate_provenance_fields(
            "MIT", "Ref", "not-a-url", scar_id="SCAR-TEST-0001"
        ),
        [],
    )

  def test_legacy_db_readonly_fallback_and_automatic_schema_migration(self) -> None:
    """Unmigrated legacy DB reads return None safely; init_scars_db_schema adds all three columns."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy.db")
      _create_legacy_scars_db(db_path)

      # Read-only query on unmigrated DB must not fail and must emit None provenance.
      ro_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
      try:
        rows = _query_scars_connection(ro_conn, query="SCAR-ARCH-0999", limit=5)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["license"])
        self.assertIsNone(rows[0]["reference_source"])
        self.assertIsNone(rows[0]["referenceSource"])
        self.assertIsNone(rows[0]["reference_url"])
        self.assertIsNone(rows[0]["referenceUrl"])

        by_id = select_scar_row_by_id(ro_conn.cursor(), "SCAR-ARCH-0999")
        self.assertIsNotNone(by_id)
        self.assertIsNone(by_id["license"])
        self.assertIsNone(by_id["reference_source"])
        self.assertIsNone(by_id["reference_url"])
      finally:
        ro_conn.close()

      # Automatic migration adds columns in place without losing existing rows.
      rw_conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(rw_conn)
        cur = rw_conn.cursor()
        cur.execute("PRAGMA table_info(scars)")
        cols = {row[1] for row in cur.fetchall()}
        self.assertIn("license", cols)
        self.assertIn("reference_source", cols)
        self.assertIn("reference_url", cols)

        migrated = select_scar_row_by_id(cur, "SCAR-ARCH-0999")
        self.assertIsNotNone(migrated)
        self.assertEqual(migrated["title"], "Legacy Makeflow Scar")
        self.assertIsNone(migrated["license"])
      finally:
        rw_conn.close()

  def test_upsert_query_and_maintenance_thread_provenance_and_sync_preserves_makeflow(
      self,
  ) -> None:
    """upsert_scar, query_scars, MaintainScarsScript, and SyncSyntheticScarsScript handle provenance."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "provenance.db")
      receipt = upsert_scar(
          db_path,
          {
              "id": "SCAR-LANG-PYTHON-DATA-0001",
              "title": "Validate Decimal Precision in Python",
              "category": "DATA",
              "wound": "Binary floats drop decimal precision in financial totals.",
              "trap": "Developers store currency totals in float values.",
              "circuit_breaker": "",
              "reflex": "Use decimal.Decimal with explicit quantization for currency math.",
              "socratic_probe": "Does this financial calculation use Decimal with explicit rounding?",
              "source": "makeflow",
              "visibility": "public",
              "graduation_status": "graduated",
              "keywords": [
                  "python currency decimal math",
                  "fixed point financial total",
                  "decimal quantize rounding",
                  "exact monetary arithmetic",
                  "python decimal module",
              ],
              "languages": ["python"],
              "license": "PSF-2.0",
              "referenceSource": "Python Standard Library Documentation (PSF)",
              "referenceUrl": "https://docs.python.org/3/library/decimal.html",
          },
      )
      self.assertEqual(receipt["license"], "PSF-2.0")
      self.assertEqual(
          receipt["reference_source"],
          "Python Standard Library Documentation (PSF)",
      )
      self.assertEqual(
          receipt["reference_url"],
          "https://docs.python.org/3/library/decimal.html",
      )

      hits = query_scars(db_path, query="SCAR-LANG-PYTHON-DATA-0001", limit=5)
      self.assertEqual(len(hits), 1)
      self.assertEqual(hits[0]["license"], "PSF-2.0")
      self.assertEqual(
          hits[0]["reference_source"],
          "Python Standard Library Documentation (PSF)",
      )
      self.assertEqual(
          hits[0]["referenceSource"],
          "Python Standard Library Documentation (PSF)",
      )
      self.assertEqual(
          hits[0]["reference_url"],
          "https://docs.python.org/3/library/decimal.html",
      )
      self.assertEqual(
          hits[0]["referenceUrl"],
          "https://docs.python.org/3/library/decimal.html",
      )

      # MaintainScarsScript pending emits provenance columns on unvetted rows.
      pending_out = io.StringIO()
      pending_err = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              args=["pending", "--db-path", db_path],
              stdout=pending_out,
              stderr=pending_err,
          ),
          0,
          pending_err.getvalue(),
      )
      pending_payload = json.loads(pending_out.getvalue())
      self.assertEqual(len(pending_payload["unvetted_complete"]), 1)
      self.assertEqual(pending_payload["unvetted_complete"][0]["license"], "PSF-2.0")

      # Invalid provenance URL fails maintain_scars validate with exit code 1.
      bad_json = os.path.join(tmpdir, "bad_candidate.json")
      with open(bad_json, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "id": "SCAR-LANG-PYTHON-DATA-0001",
                "wound": "Binary floats drop decimal precision in financial totals.",
                "trap": "Developers store currency totals in float values.",
                "circuit_breaker": "",
                "reflex": "Use decimal.Decimal with explicit quantization for currency math.",
                "socratic_probe": "Does this financial calculation use Decimal with explicit rounding?",
                "keywords": ["python currency decimal math"],
                "license": "MIT",
                "reference_url": "javascript:alert(1)",
                "active": 1,
                "vetted": 1,
                "override": 0,
                "override_notes": None,
            },
            handle,
        )
      bad_out = io.StringIO()
      bad_err = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              args=["validate", "--db-path", db_path, "--input", bad_json],
              stdout=bad_out,
              stderr=bad_err,
          ),
          1,
      )
      self.assertFalse(json.loads(bad_out.getvalue())["valid"])

      # MaintainScarsScript save must also reject bad_json with exit code 1 and zero DB writes.
      bad_save_out = io.StringIO()
      bad_save_err = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              args=["save", "--db-path", db_path, "--input", bad_json],
              stdout=bad_save_out,
              stderr=bad_save_err,
          ),
          1,
      )
      self.assertFalse(json.loads(bad_save_out.getvalue())["valid"])
      unchanged = query_scars(db_path, query="SCAR-LANG-PYTHON-DATA-0001", limit=5)[0]
      self.assertEqual(unchanged["license"], "PSF-2.0")
      self.assertEqual(
          unchanged["reference_url"],
          "https://docs.python.org/3/library/decimal.html",
      )

      # Valid provenance update persists atomically via maintain_scars save.
      good_json = os.path.join(tmpdir, "good_candidate.json")
      with open(good_json, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "id": "SCAR-LANG-PYTHON-DATA-0001",
                "wound": "Binary floats drop decimal precision in financial totals.",
                "trap": "Developers store currency totals in float values.",
                "circuit_breaker": "",
                "reflex": "Use decimal.Decimal with explicit quantization for currency math.",
                "socratic_probe": "Does this financial calculation use Decimal with explicit rounding?",
                "keywords": [
                    "python currency decimal math",
                    "fixed point financial total",
                    "decimal quantize rounding",
                    "exact monetary arithmetic",
                    "python decimal module",
                ],
                "license": "MIT",
                "reference_source": "Updated Python Reference",
                "reference_url": "https://docs.python.org/3/library/decimal.html#decimal.Decimal",
                "active": 1,
                "vetted": 1,
                "override": 0,
                "override_notes": None,
            },
            handle,
        )
      save_out = io.StringIO()
      save_err = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              args=["save", "--db-path", db_path, "--input", good_json],
              stdout=save_out,
              stderr=save_err,
          ),
          0,
          save_err.getvalue(),
      )

      updated = query_scars(db_path, query="SCAR-LANG-PYTHON-DATA-0001", limit=5)[0]
      self.assertEqual(updated["license"], "MIT")
      self.assertEqual(updated["reference_source"], "Updated Python Reference")
      self.assertEqual(
          updated["reference_url"],
          "https://docs.python.org/3/library/decimal.html#decimal.Decimal",
      )

      # Saving a candidate omitting provenance keys preserves existing provenance values.
      omit_prov_json = os.path.join(tmpdir, "omit_prov_candidate.json")
      with open(omit_prov_json, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "id": "SCAR-LANG-PYTHON-DATA-0001",
                "wound": "Binary floats drop decimal precision in financial totals.",
                "trap": "Developers store currency totals in float values.",
                "circuit_breaker": "",
                "reflex": "Use decimal.Decimal with explicit quantization for currency math.",
                "socratic_probe": "Does this financial calculation use Decimal with explicit rounding?",
                "keywords": [
                    "python currency decimal math",
                    "fixed point financial total",
                    "decimal quantize rounding",
                    "exact monetary arithmetic",
                    "python decimal module",
                ],
                "active": 1,
                "vetted": 1,
                "override": 0,
                "override_notes": None,
            },
            handle,
        )
      omit_out = io.StringIO()
      omit_err = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              args=["save", "--db-path", db_path, "--input", omit_prov_json],
              stdout=omit_out,
              stderr=omit_err,
          ),
          0,
          omit_err.getvalue(),
      )
      preserved = query_scars(db_path, query="SCAR-LANG-PYTHON-DATA-0001", limit=5)[0]
      self.assertEqual(preserved["license"], "MIT")
      self.assertEqual(preserved["reference_source"], "Updated Python Reference")
      self.assertEqual(
          preserved["reference_url"],
          "https://docs.python.org/3/library/decimal.html#decimal.Decimal",
      )

      # Verify contract harness accepts MaintainScarsScript save-persisted NULL circuit_breaker row.
      saved_spec = ScarContractSpec(
          scar_id="SCAR-LANG-PYTHON-DATA-0001",
          category="DATA",
          category_slug="data",
          languages=("python",),
          has_circuit_breaker=False,
          expected_license="MIT",
          require_reference=True,
      )
      assert_scar_row_contract(self, db_path, saved_spec)

      # Upstream sync preserves makeflow row and provenance while inserting upstream row cleanly.
      sync_payload = {
          "scars": [
              {
                  "id": "SCAR-ARCH-77",
                  "title": "Upstream Sync Check",
                  "category": "ARCH",
                  "categorySlug": "arch",
                  "visibility": "public",
                  "workflowPhases": ["Target 20: plan"],
                  "appliesWhen": "Always",
                  "graduationStatus": "graduated",
                  "wound": "Upstream wound.",
                  "trap": "Upstream trap.",
                  "circuitBreaker": "",
                  "reflex": "Upstream reflex.",
              }
          ]
      }
      sync_out = io.StringIO()
      sync_err = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse(sync_payload, etag='"prov-sync-etag"'),
      ):
        sync_code = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_path],
            stdout=sync_out,
            stderr=sync_err,
        )
      self.assertEqual(sync_code, 0, sync_err.getvalue())

      after_mf = query_scars(db_path, query="SCAR-LANG-PYTHON-DATA-0001", limit=5)[0]
      self.assertEqual(after_mf["source"], "makeflow")
      self.assertEqual(after_mf["license"], "MIT")
      self.assertEqual(after_mf["reference_source"], "Updated Python Reference")
      self.assertEqual(
          after_mf["reference_url"],
          "https://docs.python.org/3/library/decimal.html#decimal.Decimal",
      )

      conn = sqlite3.connect(db_path)
      try:
        upstream_row = select_scar_row_by_id(conn.cursor(), "SCAR-ARCH-0077")
        self.assertIsNotNone(upstream_row)
        self.assertEqual(upstream_row["source"], "upstream")
        self.assertIsNone(upstream_row["license"])
        self.assertIsNone(upstream_row["reference_source"])
        self.assertIsNone(upstream_row["reference_url"])
      finally:
        conn.close()


class TestMissingPolyglotLanguageDetection(unittest.TestCase):
  """Verify powershell, scala, r, julia, and lua auto-detection without false positives (GH-446)."""

  def test_detects_five_added_languages_across_idiomatic_markers(self) -> None:
    """extract_scar_metadata detects powershell, scala, r, julia, and lua accurately."""
    cases = (
        ("powershell", {"id": "SCAR-LANG-POWERSHELL-SH-0001", "title": "Quote PowerShell variables", "wound": "Unquoted arguments split in pwsh."}),
        ("powershell", {"id": "SCAR-TEST-0101", "title": "Use Invoke-Pester mocks", "applies_when": "Testing module scripts/deploy.ps1 and Public/Get-Item.psm1"}),
        ("powershell", {"id": "SCAR-API-0101", "title": "Export manifest functions", "wound": "Wildcard export in Module.psd1 leaks helpers using CmdletBinding."}),
        ("scala", {"id": "SCAR-LANG-SCALA-TYPE-0001", "title": "Avoid null Option wrapping", "wound": "Using scala Option.apply avoids NullPointerException in build.sbt projects."}),
        ("scala", {"id": "SCAR-TEST-0102", "title": "Run ScalaTest suites", "applies_when": "Running sbt testOnly on src/test/scala/ServiceSpec.scala"}),
        ("scala", {"id": "SCAR-DOC-0102", "title": "Format with scalafmt", "wound": "Verify ```scala\nval x = 1\n``` blocks with scaladoc."}),
        ("r", {"id": "SCAR-LANG-R-DATA-0001", "title": "Prevent factor coercion in R", "wound": "Implicit conversion in data.frame drops string levels when running Rscript."}),
        ("r", {"id": "SCAR-TEST-0103", "title": "Isolate testthat fixtures", "applies_when": "Running tests/testthat/test-smoke.R with roxygen2 and renv.lock"}),
        ("r", {"id": "SCAR-ARCH-0103", "title": "Vectorize loops in R", "wound": "Nested loops in R scripts slow down tidyverse pipelines."}),
        ("r", {"id": "SCAR-DATA-0106", "title": "Run Analysis.R cleanly", "wound": "Source Analysis.R with explicit working directory."}),
        ("r", {"id": "SCAR-DATA-0107", "title": "Isolate R/Model.R helpers", "wound": "Keep R/Model.R free of global side effects."}),
        ("julia", {"id": "SCAR-LANG-JULIA-PERF-0001", "title": "Avoid untyped globals in Julia", "wound": "Non-const globals cause boxing in src/Solver.jl."}),
        ("julia", {"id": "SCAR-TEST-0104", "title": "Use Pkg.test() runner", "applies_when": "Testing with Pkg.test() and JuliaFormatter in test/runtests.jl"}),
        ("julia", {"id": "SCAR-TEST-0108", "title": "Isolated start @testset", "wound": '@testset "math" begin end'}),
        ("julia", {"id": "SCAR-TEST-0109", "title": "Group assertions with @testset", "wound": "Wrap assertions inside `@testset` blocks."}),
        ("lua", {"id": "SCAR-LANG-LUA-STATE-0001", "title": "Declare local variables in Lua", "wound": "Missing local leaks globals across LuaJIT modules."}),
        ("lua", {"id": "SCAR-TEST-0105", "title": "Lint with luacheck", "applies_when": "Checking module.lua and pkg-1.0.rockspec with stylua"}),
    )
    for expected_lang, row in cases:
      with self.subTest(expected_lang=expected_lang, title=row["title"]):
        meta = extract_scar_metadata(row)
        self.assertIn(expected_lang, meta["languages"])

  def test_no_false_positives_on_similar_english_or_other_language_tokens(self) -> None:
    """Common words and identifiers do not trigger powershell, scala, r, julia, or lua."""
    negative_rows = (
        {
            "id": "SCAR-ARCH-0201",
            "title": "Design scalable scalar pipelines",
            "category": "ARCH",
            "applies_when": "Evaluating dual manual scaling rules without pestering callers",
            "wound": "Return values in color.r or self.r or com.example.R.id break when scale drifts.",
            "trap": "Teams assume scalable layouts never need evaluation.",
            "reflex": "Check regular expression bounds before release.",
        },
        {
            "id": "SCAR-DATA-0202",
            "title": "Keep valuable audit trails immutable",
            "category": "DATA",
            "applies_when": "Evaluating relational records and return codes",
            "wound": "Mutating ledger rows breaks reproducibility and audit review.",
            "trap": "Developers pester downstream services instead of fixing schema.",
            "reflex": "Preserve immutable rows in archive tables.",
        },
        {
            "id": "SCAR-STORAGE-0203",
            "title": "LaTeX set membership notation does not trigger R",
            "category": "STORAGE",
            "applies_when": "Filtering queued records",
            "wound": r"Set notation $\{r \in R \mid r.\texttt{status} == \texttt{REJECTED}\}$ describes rejected rows.",
            "trap": "Assuming color.R or pixel.R or foo@testset indicates a scientific stack.",
            "reflex": "Keep universal storage filters language-neutral.",
        },
    )
    for row in negative_rows:
      with self.subTest(scar_id=row["id"]):
        meta = extract_scar_metadata(row)
        self.assertEqual(meta["languages"], ["universal"])

  def test_zero_false_positives_for_five_new_languages_across_bundled_universal_scars(
      self,
  ) -> None:
    """Re-running extract_scar_metadata on bundled universal scars never triggers the five new rules."""
    added_langs = {"powershell", "scala", "r", "julia", "lua"}
    all_rows = fetch_all_scar_rows_readonly(BUNDLED_SCARS_DB)
    universal_checked = 0
    for row in all_rows:
      stored_langs = json.loads(row.get("languages") or "[]")
      if stored_langs != ["universal"]:
        continue
      universal_checked += 1
      probe_row = dict(row)
      probe_row["languages"] = None
      detected = set(extract_scar_metadata(probe_row)["languages"])
      self.assertEqual(
          detected & added_langs,
          set(),
          f"Bundled universal scar {row['id']} false-positively matched {detected & added_langs}",
      )
    self.assertGreater(universal_checked, 100)


class TestSharedContractHarnessAndBundledBackfill(unittest.TestCase):
  """Verify shared scar contract helpers and bundled DB MIT backfill (GH-446)."""

  def test_bundled_makeflow_rows_carry_permissive_license_and_pass_contract_harness(
      self,
  ) -> None:
    """Every bundled source='makeflow' row has a permissive SPDX license and passes contract checks."""
    makeflow_rows = fetch_all_scar_rows_readonly(
        BUNDLED_SCARS_DB, source="makeflow"
    )
    self.assertGreaterEqual(len(makeflow_rows), 26)
    for row in makeflow_rows:
      with self.subTest(scar_id=row["id"]):
        self.assertIn(row["license"], PERMISSIVE_SCAR_LICENSES)
        self.assertEqual(
            validate_provenance_fields(
                row.get("license"),
                row.get("reference_source"),
                row.get("reference_url"),
                scar_id=row["id"],
                require_permissive_license=True,
            ),
            [],
        )

    craft_spec = ScarContractSpec(
        scar_id="SCAR-CRAFT-0005",
        title="Question XY-Problem Premises Before Implementation",
        category="CRAFT",
        category_slug="craft",
        languages=("universal",),
        mf_targets=(15, 20),
        has_circuit_breaker=True,
        trigger_queries=("evaluate proposed mechanism",),
        expected_license="MIT",
    )
    assert_scar_row_contract(self, BUNDLED_SCARS_DB, craft_spec)
    assert_scar_negative_falsification(self, BUNDLED_SCARS_DB, "SCAR-CRAFT-0005")
    assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, craft_spec)

    # Bundled Makeflow scar stored with SQL NULL circuit_breaker (MaintainScarsScript save).
    null_cb_spec = ScarContractSpec(
        scar_id="SCAR-LANG-PYTHON-SYS-0005",
        category="SYS",
        category_slug="sys",
        languages=("python",),
        has_circuit_breaker=False,
        trigger_queries=("shutil.copyfile",),
        expected_license="MIT",
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0005.yaml",
    )
    assert_scar_row_contract(self, BUNDLED_SCARS_DB, null_cb_spec)
    assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, null_cb_spec)

    assert_scars_survive_upstream_sync(
        self, BUNDLED_SCARS_DB, ("SCAR-CRAFT-0005", "SCAR-ARCH-0024")
    )
    with self.assertRaises(AssertionError):
      assert_scars_survive_upstream_sync(self, BUNDLED_SCARS_DB, ())

  def test_contract_harness_rejects_disallowed_license_and_failure_word_keywords(
      self,
  ) -> None:
    """assert_scar_row_contract fails on non-permissive licenses and failure-word keywords."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "harness_negative.db")
      upsert_scar(
          db_path,
          {
              "id": "SCAR-LANG-LUA-STATE-0001",
              "title": "Declare Local Variables in Lua Modules",
              "category": "STATE",
              "wound": "Undeclared assignments create global variables in Lua.",
              "trap": "Authors omit local inside helper functions.",
              "circuit_breaker": "",
              "reflex": "Prefix every Lua variable declaration with local.",
              "socratic_probe": "Does every variable assignment inside the Lua module declare local scope?",
              "source": "makeflow",
              "visibility": "public",
              "graduation_status": "graduated",
              "keywords": [
                  "lua module variable declaration",
                  "local scope lua table",
                  "luacheck global audit",
                  "lua module encapsulation",
                  "lua script helper scope",
              ],
              "languages": ["lua"],
              "license": "GPL-3.0-only",
              "reference_source": "Copyleft Example",
              "reference_url": "https://example.org/gpl",
          },
      )
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET active = 1, vetted = 1 WHERE id = 'SCAR-LANG-LUA-STATE-0001'"
        )
        conn.commit()
      finally:
        conn.close()

      bad_license_spec = ScarContractSpec(
          scar_id="SCAR-LANG-LUA-STATE-0001",
          category="STATE",
          languages=("lua",),
          trigger_queries=("lua module variable declaration",),
          require_reference=True,
      )
      with self.assertRaises(AssertionError):
        assert_scar_row_contract(self, db_path, bad_license_spec)

      # Fix license to MIT and verify full contract + language FTS5 discovery passes.
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET license = 'MIT' WHERE id = 'SCAR-LANG-LUA-STATE-0001'"
        )
        populate_scars_fts(conn.cursor())
        conn.commit()
      finally:
        conn.close()

      good_spec = ScarContractSpec(
          scar_id="SCAR-LANG-LUA-STATE-0001",
          category="STATE",
          languages=("lua",),
          trigger_queries=("lua module variable declaration",),
          expected_license="MIT",
          require_reference=True,
      )
      assert_scar_row_contract(self, db_path, good_spec)
      assert_scar_fts_discovery(self, db_path, good_spec)

      # Mutate keyword to include forbidden failure word and confirm contract fails.
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET keywords = ? WHERE id = 'SCAR-LANG-LUA-STATE-0001'",
            (
                json.dumps([
                    "lua global leak",
                    "local scope lua table",
                    "luacheck global audit",
                    "lua module encapsulation",
                    "lua script helper scope",
                ]),
            ),
        )
        conn.commit()
      finally:
        conn.close()

      with self.assertRaises(AssertionError):
        assert_scar_row_contract(self, db_path, good_spec)

      # Verify default max_keywords=None allows >10 happy-path keywords while explicit max_keywords=10 rejects them (GH-585).
      twelve_keywords = [
          "lua module variable declaration",
          "local scope lua table",
          "luacheck global audit",
          "lua module encapsulation",
          "lua script helper scope",
          "lua function local binding",
          "lua chunk namespace pattern",
          "lua require module export",
          "lua table local return",
          "lua strict global env",
          "lua luajit module scope",
          "lua local variable idiom",
      ]
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET keywords = ? WHERE id = 'SCAR-LANG-LUA-STATE-0001'",
            (json.dumps(twelve_keywords),),
        )
        conn.commit()
      finally:
        conn.close()

      assert_scar_row_contract(self, db_path, good_spec)
      capped_spec = ScarContractSpec(
          scar_id="SCAR-LANG-LUA-STATE-0001",
          category="STATE",
          languages=("lua",),
          trigger_queries=("lua module variable declaration",),
          expected_license="MIT",
          require_reference=True,
          max_keywords=10,
      )
      with self.assertRaisesRegex(AssertionError, r"12 not less than or equal to 10"):
        assert_scar_row_contract(self, db_path, capped_spec)

  def test_scar_contract_spec_keyword_defaults_and_explicit_bounds(
      self,
  ) -> None:
    """ScarContractSpec defaults to min_keywords=1 and max_keywords=None while honoring explicit bounds (GH-585)."""
    bare_spec = ScarContractSpec(scar_id="SCAR-LANG-LUA-STATE-0003")
    self.assertEqual(bare_spec.min_keywords, 1)
    self.assertIsNone(bare_spec.max_keywords)

    doc = ScarContractSpec.__doc__ or ""
    self.assertNotIn("default 5", doc)
    self.assertNotIn("default 10", doc)

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "keyword_defaults.db")
      upsert_scar(
          db_path,
          {
              "id": "SCAR-LANG-LUA-STATE-0003",
              "title": "Declare Local Variables in Lua Chunks",
              "category": "STATE",
              "wound": "Undeclared assignments create global variables in Lua.",
              "trap": "Authors omit local inside chunk helpers.",
              "circuit_breaker": "",
              "reflex": "Prefix every Lua variable declaration with local.",
              "socratic_probe": (
                  "Does every variable assignment inside the Lua chunk declare local scope?"
              ),
              "source": "makeflow",
              "visibility": "public",
              "graduation_status": "graduated",
              "keywords": ["lua local scope binding"],
              "languages": ["lua"],
              "license": "MIT",
              "reference_source": "Lua Reference Manual",
              "reference_url": "https://www.lua.org/manual/5.4/",
          },
      )
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET active = 1, vetted = 1 WHERE id = 'SCAR-LANG-LUA-STATE-0003'"
        )
        conn.commit()
      finally:
        conn.close()

      default_spec = ScarContractSpec(
          scar_id="SCAR-LANG-LUA-STATE-0003",
          category="STATE",
          languages=("lua",),
          expected_license="MIT",
          require_reference=True,
      )
      assert_scar_row_contract(self, db_path, default_spec)

      floored_spec = ScarContractSpec(
          scar_id="SCAR-LANG-LUA-STATE-0003",
          category="STATE",
          languages=("lua",),
          expected_license="MIT",
          require_reference=True,
          min_keywords=5,
      )
      with self.assertRaisesRegex(AssertionError, r"1 not greater than or equal to 5"):
        assert_scar_row_contract(self, db_path, floored_spec)

      twelve_keywords = [
          "lua local scope binding",
          "lua chunk namespace pattern",
          "lua module variable declaration",
          "local scope lua table",
          "luacheck global audit",
          "lua module encapsulation",
          "lua script helper scope",
          "lua function local binding",
          "lua require module export",
          "lua table local return",
          "lua strict global env",
          "lua luajit module scope",
      ]
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET keywords = ? WHERE id = 'SCAR-LANG-LUA-STATE-0003'",
            (json.dumps(twelve_keywords),),
        )
        conn.commit()
      finally:
        conn.close()

      assert_scar_row_contract(self, db_path, default_spec)
      capped_spec = ScarContractSpec(
          scar_id="SCAR-LANG-LUA-STATE-0003",
          category="STATE",
          languages=("lua",),
          expected_license="MIT",
          require_reference=True,
          max_keywords=10,
      )
      with self.assertRaisesRegex(AssertionError, r"12 not less than or equal to 10"):
        assert_scar_row_contract(self, db_path, capped_spec)

      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET keywords = ? WHERE id = 'SCAR-LANG-LUA-STATE-0003'",
            (json.dumps([]),),
        )
        conn.commit()
      finally:
        conn.close()

      with self.assertRaisesRegex(AssertionError, r"must be a non-empty list"):
        assert_scar_row_contract(self, db_path, default_spec)

  def test_assert_maintain_scars_pending_clean_passes_clean_and_rejects_unvetted_temp_db(
      self,
  ) -> None:
    """assert_maintain_scars_pending_clean passes clean temp DBs and rejects unvetted rows."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "pending_helper.db")
      upsert_scar(
          db_path,
          {
              "id": "SCAR-LANG-LUA-STATE-0002",
              "title": "Declare Local Variables in Lua Helper Modules",
              "category": "STATE",
              "wound": "Undeclared assignments create global variables in Lua.",
              "trap": "Authors omit local inside helper functions.",
              "circuit_breaker": "",
              "reflex": "Prefix every Lua variable declaration with local.",
              "socratic_probe": (
                  "Does every variable assignment inside the Lua module declare local scope?"
              ),
              "source": "makeflow",
              "visibility": "public",
              "graduation_status": "graduated",
              "keywords": [
                  "lua module variable declaration",
                  "local scope lua table",
                  "luacheck global audit",
                  "lua module encapsulation",
                  "lua script helper scope",
              ],
              "languages": ["lua"],
              "license": "MIT",
              "reference_source": "Lua Reference Manual",
              "reference_url": "https://www.lua.org/manual/5.4/",
          },
      )
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET active = 1, vetted = 1 WHERE id = 'SCAR-LANG-LUA-STATE-0002'"
        )
        conn.commit()
      finally:
        conn.close()

      assert_maintain_scars_pending_clean(self, db_path)

      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET vetted = 0 WHERE id = 'SCAR-LANG-LUA-STATE-0002'"
        )
        conn.commit()
      finally:
        conn.close()

      with self.assertRaisesRegex(AssertionError, r"SCAR-LANG-LUA-STATE-0002"):
        assert_maintain_scars_pending_clean(self, db_path)


class TestLicensingAndPermissiveSourcePolicyDocs(unittest.TestCase):
  """Verify per-row licensing and bundled Tier 1 source policy documentation (GH-446)."""

  def _read(self, rel_path: str) -> str:
    """Read repository file as UTF-8 text."""
    with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as handle:
      return handle.read()

  def test_license_and_readme_document_per_row_compilation_licensing(self) -> None:
    """LICENSE and README.md clarify compilation licensing for scars_registry.db."""
    for rel_path in ("LICENSE", "README.md"):
      with self.subTest(path=rel_path):
        text = self._read(rel_path)
        self.assertIn("MIT", text)
        self.assertIn("skills/makeflow/data/scars_registry.db", text)
        self.assertIn("compilation", text.lower())
        self.assertIn("SPDX", text)
        self.assertIn("license", text)
        self.assertIn("reference_source", text)
        self.assertIn("reference_url", text)

  def test_maintenance_and_catalog_docs_codify_permissive_source_policy(self) -> None:
    """docs/scar-maintenance.md and 09_synthetic_scars_catalog.md codify Tier 1 source policy."""
    required_tokens = (
        "MIT",
        "Apache-2.0",
        "BSD-",
        "0BSD",
        "Zlib",
        "BSL-1.0",
        "PSF-2.0",
        "PostgreSQL",
        "CC0-1.0",
        "CC-BY-3.0",
        "CC-BY-4.0",
        "GPL",
        "All-Rights-Reserved",
        ".workflow/scars/scars_registry.db",
        "Simple English",
        "reference_source",
        "reference_url",
    )
    for rel_path in (
        "docs/scar-maintenance.md",
        "skills/makeflow/references/09_synthetic_scars_catalog.md",
    ):
      with self.subTest(path=rel_path):
        text = self._read(rel_path)
        for token in required_tokens:
          self.assertIn(token, text, f"{rel_path} must document '{token}'")
        lower = text.lower()
        self.assertIn("nc", lower)
        self.assertIn("nd", lower)


if __name__ == "__main__":
  unittest.main()

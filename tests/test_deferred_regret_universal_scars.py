#!/usr/bin/env python3
"""Hermetic contract tests for universal scars harvested from deferred regrets (GH-690).

Verifies SCAR-API-0011, SCAR-DATA-0015, and SCAR-DATA-0016 across canonical
per-scar JSON files under skills/makeflow/data/scars/universal/, compiled
SQLite parity in skills/makeflow/data/scars_registry.db, ScarCandidateValidator,
validate_keywords, focused happy-path FTS5 and MCP workflow_query_scars recall
without noisy unrelated matches, and mocked upstream sync survival
(SCAR-TEST-0008, SCAR-TEST-0045, SCAR-TEST-0050, SCAR-SYS-0005).
"""

import json
import os
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    check_scars_db_parity,
    validate_scar_json_record,
)
from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import query_scars, validate_provenance_fields
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_scar_row_readonly,
)

SCARS_JSON_DIR = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars")
UNIVERSAL_SCARS_DIR = os.path.join(SCARS_JSON_DIR, "universal")
EXPECTED_MF_TARGETS = (15, 20, 30, 40)
EXPECTED_WORKFLOW_PHASES = (
    "Target 15: archaeology",
    "Target 20: plan",
    "Target 30: tdd",
    "Target 40: review",
)

DEFERRED_REGRET_SCAR_SPECS = (
    ScarContractSpec(
        scar_id="SCAR-API-0011",
        title="Explicit Empty-String CLI and Makefile Path Flags Must Fail Fast",
        category="API",
        category_slug="api",
        languages=("universal",),
        mf_targets=EXPECTED_MF_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "optional cli output path flag",
            "makefile variable file path override",
            "argparse output file argument",
            "cli write file flag parsing",
        ),
        source="makeflow",
        expected_license="MIT",
        require_reference=False,
        min_keywords=5,
        max_keywords=10,
    ),
    ScarContractSpec(
        scar_id="SCAR-DATA-0015",
        title="In-Memory ID Reservation During Batch Sequential Allocation",
        category="DATA",
        category_slug="data",
        languages=("universal",),
        mf_targets=EXPECTED_MF_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "batch import sequential id allocation",
            "auto generated id batch insert",
            "mixed explicit and auto id import",
            "in memory id reservation set",
        ),
        source="makeflow",
        expected_license="MIT",
        require_reference=False,
        min_keywords=5,
        max_keywords=10,
    ),
    ScarContractSpec(
        scar_id="SCAR-DATA-0016",
        title=(
            "Aliased Dual-Field Normalization Must Not Silently Clobber "
            "Canonical Edits"
        ),
        category="DATA",
        category_slug="data",
        languages=("universal",),
        mf_targets=EXPECTED_MF_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "canonical field legacy alias normalization",
            "dual field schema synchronization",
            "deprecated mirror field precedence",
            "aliased config field round trip",
        ),
        source="makeflow",
        expected_license="MIT",
        require_reference=False,
        min_keywords=5,
        max_keywords=10,
    ),
)

DEFERRED_REGRET_SCAR_IDS = tuple(
    spec.scar_id for spec in DEFERRED_REGRET_SCAR_SPECS
)


class TestDeferredRegretUniversalScars(unittest.TestCase):
  """Verify JSON sources, compiled SQLite parity, FTS5/MCP recall, and sync survival (GH-690)."""

  def test_json_sources_exist_in_canonical_schema_and_match_sqlite_parity(
      self,
  ) -> None:
    """All three MIT universal scar JSON files exist with canonical keys and zero SQLite drift."""
    for spec in DEFERRED_REGRET_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        json_path = os.path.join(UNIVERSAL_SCARS_DIR, f"{spec.scar_id}.json")
        self.assertTrue(
            os.path.isfile(json_path),
            f"Missing per-scar JSON source: {json_path}",
        )
        with open(json_path, "r", encoding="utf-8") as handle:
          raw_text = handle.read()
        self.assertTrue(raw_text.endswith("\n"))

        record = json.loads(raw_text)
        self.assertEqual(tuple(record.keys()), CANONICAL_SCAR_JSON_FIELDS)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["title"], spec.title)
        self.assertEqual(record["category"], spec.category)
        self.assertEqual(record["languages"], ["universal"])
        self.assertEqual(record["mf_targets"], list(EXPECTED_MF_TARGETS))
        self.assertEqual(
            record["workflow_phases"], list(EXPECTED_WORKFLOW_PHASES)
        )
        self.assertEqual(record["license"], "MIT")
        self.assertEqual(record["lifecycle"], "active")
        self.assertIsNone(record["enforced_by"])
        self.assertEqual(record["active"], 1)
        self.assertEqual(record["vetted"], 1)
        self.assertEqual(
            validate_scar_json_record(
                record, file_path=json_path, scars_dir=SCARS_JSON_DIR
            ),
            [],
        )

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_JSON_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_compiled_sqlite_rows_satisfy_contracts_and_specific_falsification(
      self,
  ) -> None:
    """All three compiled SQLite rows pass validators and fail with specific diagnostics on mutations."""
    validator = ScarCandidateValidator()
    for spec in DEFERRED_REGRET_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertIsNone(row["original_id"])
        self.assertEqual(row["graduation_status"], "graduated")
        self.assertEqual(json.loads(row["frameworks"]), [])
        self.assertEqual(json.loads(row["diagnostic_codes"]), [])
        self.assertTrue((row["applies_when"] or "").strip())

        assert_scar_negative_falsification(
            self, BUNDLED_SCARS_DB, spec.scar_id, validator=validator
        )

        base_row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, spec.scar_id)
        self.assertIsNotNone(base_row)
        assert base_row is not None

        semicolon_errs = validator.validate(
            dict(base_row, wound=f"{base_row['wound']}; forbidden pause.")
        )
        self.assertTrue(
            any("semicolon" in err.lower() for err in semicolon_errs),
            f"Expected semicolon diagnostic for {spec.scar_id}, got: {semicolon_errs}",
        )

        emdash_errs = validator.validate(
            dict(base_row, reflex=f"{base_row['reflex']} \u2014 bad dash.")
        )
        self.assertTrue(
            any("em-dash" in err.lower() for err in emdash_errs),
            f"Expected em-dash diagnostic for {spec.scar_id}, got: {emdash_errs}",
        )

        overlong_cb = (
            "If an input handler or normalization routine skips explicit "
            "validation and drops user intent silently without raising a "
            "clear failure, stop immediately and fix the contract right now."
        )
        length_errs = validator.validate(
            dict(base_row, circuit_breaker=overlong_cb)
        )
        self.assertTrue(
            any("exceeds word limit" in err.lower() for err in length_errs),
            f"Expected word-limit diagnostic for {spec.scar_id}, got: {length_errs}",
        )

        probe_errs = validate_socratic_probe("Check the rule.", spec.scar_id)
        self.assertTrue(
            any("?" in err for err in probe_errs),
            f"Expected question-mark diagnostic for {spec.scar_id}, got: {probe_errs}",
        )

        kw_errs = validate_keywords([], spec.scar_id)
        self.assertTrue(
            any("keywords" in err.lower() for err in kw_errs),
            f"Expected keywords diagnostic for {spec.scar_id}, got: {kw_errs}",
        )

        lic_errs = validate_provenance_fields(
            "GPL-3.0-only",
            None,
            None,
            scar_id=spec.scar_id,
            require_permissive_license=True,
        )
        self.assertTrue(
            any("license" in err.lower() for err in lic_errs),
            f"Expected license diagnostic for {spec.scar_id}, got: {lic_errs}",
        )

  def test_query_scars_and_mcp_recall_without_noisy_unrelated_matches(
      self,
  ) -> None:
    """FTS5 and MCP workflow_query_scars recall each scar cleanly and avoid unrelated noise."""
    for spec in DEFERRED_REGRET_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec)

        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "universal",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(
            spec.scar_id,
            [scar["id"] for scar in payload["scars"]],
            f"MCP workflow_query_scars did not recall {spec.scar_id} for '{spec.trigger_queries[0]}'",
        )

    for unrelated_query in (
        "flutter widget animation controller",
        "postgresql autovacuum bloat tuning",
        "tls certificate hostname verification",
    ):
      with self.subTest(unrelated_query=unrelated_query):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=unrelated_query,
            language="universal",
            exclude_categories=["WORKFLOW"],
            limit=25,
        )
        hit_ids = {row["id"] for row in hits}
        for scar_id in DEFERRED_REGRET_SCAR_IDS:
          self.assertNotIn(
              scar_id,
              hit_ids,
              f"{scar_id} matched unrelated query '{unrelated_query}'",
          )

  def test_upstream_sync_preserves_all_three_scars_on_isolated_copy(
      self,
  ) -> None:
    """SyncSyntheticScarsScript preserves all three universal Makeflow scars on an isolated DB copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        DEFERRED_REGRET_SCAR_IDS,
        etag='"mock-gh690-etag"',
    )


if __name__ == "__main__":
  unittest.main()

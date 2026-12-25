#!/usr/bin/env python3
"""Hermetic contract tests for SCAR-TEST-0050 / SCAR-TEST-0050 vacuous negative tests (GH-432).

Verifies the per-scar JSON source under skills/makeflow/data/scars/universal/,
compiled SQLite parity in skills/makeflow/data/scars_registry.db, FTS5 and MCP
workflow_query_scars recall, and mocked upstream sync survival using read-only
SQLite URIs and TemporaryDirectory copies (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-TEST-0047, SCAR-TEST-0050, SCAR-SYS-0005).
"""

import json
import os
import re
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
from tests.test_cross_agent_compatibility import check_scar_catalog_routing
from tests.test_tdd_resources import (
    parse_spoke_scar_sections,
    validate_markdown_simple_english,
    validate_prose_line_simple_english,
)

SCARS_JSON_DIR = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars")
SCAR_JSON_PATH = os.path.join(
    SCARS_JSON_DIR, "universal", "SCAR-TEST-0050.json"
)
TESTING_SPOKE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "scars", "testing.md"
)
SCARS_CATALOG_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "09_synthetic_scars_catalog.md"
)
TDD_SEAMS_MANUAL_PATH = os.path.join(
    _REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "resources",
    "tdd",
    "02_seams_behavior_and_mocking_boundaries.md",
)
SIX_PILLARS_MANUAL_PATH = os.path.join(
    _REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "04_six_pillars_adversarial_review.md",
)
ADVERSARIAL_CRITIC_PATH = os.path.join(
    _REPO_ROOT, "agents", "adversarial-critic.md"
)
CANONICAL_SCAR_ID = "SCAR-TEST-0050"
SHORT_SCAR_ID = "SCAR-TEST-0050"
LEGACY_ORIGINAL_ID = "SCAR-TEST-50"
EXPECTED_TITLE = (
    "Vacuous False-Green Negative Tests and Unspecific Denial Assertions"
)
EXPECTED_MF_TARGETS = (20, 30, 40)
EXPECTED_WORKFLOW_PHASES = (
    "Target 20: plan",
    "Target 30: tdd",
    "Target 40: review",
)
EXPECTED_TRIGGER_QUERIES = (
    "negative unit tests",
    "security guard rejection",
    "denial reason code",
    "guard fixture preconditions",
    "hook policy deny decision",
    "negative test falsification",
)

SCAR_TEST_0050_SPEC = ScarContractSpec(
    scar_id=CANONICAL_SCAR_ID,
    title=EXPECTED_TITLE,
    category="TEST",
    category_slug="test",
    languages=("universal",),
    mf_targets=EXPECTED_MF_TARGETS,
    has_circuit_breaker=True,
    trigger_queries=EXPECTED_TRIGGER_QUERIES,
    source="makeflow",
    expected_license="MIT",
    require_reference=False,
    expected_lifecycle="hybrid",
    expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-TEST-0050.yaml",
)


class TestVacuousNegativeTestScarRegistry(unittest.TestCase):
  """Slice 1: JSON source, compiled SQLite schema, FTS5/MCP recall, and sync survival (GH-432)."""

  def test_json_source_exists_with_canonical_keys_and_zero_db_drift(
      self,
  ) -> None:
    """SCAR-TEST-0050.json exists in canonical key order, validates cleanly, and matches SQLite."""
    self.assertTrue(
        os.path.isfile(SCAR_JSON_PATH),
        f"Missing per-scar JSON source: {SCAR_JSON_PATH}",
    )
    with open(SCAR_JSON_PATH, "r", encoding="utf-8") as handle:
      raw_text = handle.read()
    self.assertTrue(raw_text.endswith("\n"))

    record = json.loads(raw_text)
    self.assertEqual(tuple(record.keys()), CANONICAL_SCAR_JSON_FIELDS)
    self.assertEqual(record["id"], CANONICAL_SCAR_ID)
    self.assertEqual(record["original_id"], LEGACY_ORIGINAL_ID)
    self.assertEqual(record["title"], EXPECTED_TITLE)
    self.assertEqual(record["category"], "TEST")
    self.assertEqual(record["languages"], ["universal"])
    self.assertEqual(record["mf_targets"], list(EXPECTED_MF_TARGETS))
    self.assertEqual(record["workflow_phases"], list(EXPECTED_WORKFLOW_PHASES))
    self.assertEqual(record["license"], "MIT")
    self.assertEqual(
        validate_scar_json_record(
            record, file_path=SCAR_JSON_PATH, scars_dir=SCARS_JSON_DIR
        ),
        [],
    )

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_JSON_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_compiled_sqlite_row_satisfies_contract_and_specific_falsification(
      self,
  ) -> None:
    """SCAR-TEST-0050 compiled SQLite row passes all validators and rejects mutated variants specifically."""
    row = assert_scar_row_contract(self, BUNDLED_SCARS_DB, SCAR_TEST_0050_SPEC)
    self.assertEqual(row["original_id"], LEGACY_ORIGINAL_ID)
    self.assertEqual(row["graduation_status"], "graduated")
    self.assertEqual(json.loads(row["frameworks"]), [])
    self.assertEqual(json.loads(row["diagnostic_codes"]), [])
    self.assertTrue((row["applies_when"] or "").strip())

    # Shared helper falsification plus exact diagnostic token assertions (SCAR-TEST-0050).
    assert_scar_negative_falsification(self, BUNDLED_SCARS_DB, CANONICAL_SCAR_ID)

    validator = ScarCandidateValidator()
    base_row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, CANONICAL_SCAR_ID)
    self.assertIsNotNone(base_row)
    assert base_row is not None
    self.assertEqual(validator.validate(base_row), [])

    semicolon_row = dict(base_row, wound=f"{base_row['wound']}; bad pause.")
    semicolon_errs = validator.validate(semicolon_row)
    self.assertTrue(
        any("semicolon" in err.lower() for err in semicolon_errs),
        f"Expected semicolon diagnostic, got: {semicolon_errs}",
    )

    emdash_row = dict(base_row, reflex=f"{base_row['reflex']} \u2014 bad dash.")
    emdash_errs = validator.validate(emdash_row)
    self.assertTrue(
        any("em-dash" in err.lower() for err in emdash_errs),
        f"Expected em-dash diagnostic, got: {emdash_errs}",
    )

    overlong_cb_row = dict(
        base_row,
        circuit_breaker=(
            "If a negative security guard test checks only a broad rejection status "
            "without asserting the specific denial reason code on an otherwise passing "
            "fixture, stop immediately and strengthen the assertion."
        ),
    )
    overlong_errs = validator.validate(overlong_cb_row)
    self.assertTrue(
        any("exceeds word limit" in err.lower() for err in overlong_errs),
        f"Expected word-limit diagnostic, got: {overlong_errs}",
    )

    probe_errs = validate_socratic_probe(
        "Assert the exact denial code.", CANONICAL_SCAR_ID
    )
    self.assertTrue(
        any("?" in err for err in probe_errs),
        f"Expected question-mark diagnostic, got: {probe_errs}",
    )

    kw_errs = validate_keywords([], CANONICAL_SCAR_ID)
    self.assertTrue(
        any("keywords" in err.lower() for err in kw_errs),
        f"Expected keywords diagnostic, got: {kw_errs}",
    )

    lic_errs = validate_provenance_fields(
        "GPL-3.0-only",
        None,
        None,
        scar_id=CANONICAL_SCAR_ID,
        require_permissive_license=True,
    )
    self.assertTrue(
        any("license" in err.lower() for err in lic_errs),
        f"Expected license diagnostic, got: {lic_errs}",
    )

  def test_query_scars_and_mcp_discover_scar_test_0050_across_targets(
      self,
  ) -> None:
    """query_scars and MCP workflow_query_scars return SCAR-TEST-0050 for testing and guard queries."""
    assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, SCAR_TEST_0050_SPEC)

    # Also recall by short original_id SCAR-TEST-50 across Targets 20, 30, and 40.
    for phase_label, target_int in zip(
        EXPECTED_WORKFLOW_PHASES, EXPECTED_MF_TARGETS
    ):
      with self.subTest(phase=phase_label, target=target_int):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=LEGACY_ORIGINAL_ID,
            workflow_phase=phase_label,
            mf_target=target_int,
            limit=5,
        )
        self.assertIn(CANONICAL_SCAR_ID, [row["id"] for row in hits])

    for mcp_query in (
        "negative test security guard denial reason code",
        "write negative unit tests guard fixture",
        LEGACY_ORIGINAL_ID,
    ):
      with self.subTest(mcp_query=mcp_query):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": mcp_query,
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
            CANONICAL_SCAR_ID,
            [scar["id"] for scar in payload["scars"]],
            f"MCP workflow_query_scars did not recall {CANONICAL_SCAR_ID} for '{mcp_query}'",
        )

  def test_upstream_sync_preserves_scar(
      self,
  ) -> None:
    """SCAR-TEST-0050 survives isolated upstream sync."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [CANONICAL_SCAR_ID],
        etag='"mock-test50-etag"',
    )


class TestVacuousNegativeTestScarDocsAndRouting(unittest.TestCase):
  """Slice 2: Tier 1 spoke, Master Routing Table, and TDD/Pillar 2 cross-references (GH-432)."""

  def _read_text(self, path: str) -> str:
    """Read a UTF-8 repository document after asserting it exists."""
    self.assertTrue(os.path.isfile(path), f"Missing expected file: {path}")
    with open(path, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_scar_test_50_in_testing_spoke_matches_json_and_passes_validators(
      self,
  ) -> None:
    """SCAR-TEST-0050 exists in scars/testing.md with table row, valid anatomy, and JSON parity."""
    testing_text = self._read_text(TESTING_SPOKE_PATH)
    self.assertRegex(
        testing_text,
        rf"(?m)^\|\s*`{re.escape(SHORT_SCAR_ID)}`\s*\|",
        f"{SHORT_SCAR_ID} missing summary table row in scars/testing.md",
    )

    parsed = parse_spoke_scar_sections(testing_text)
    self.assertIn(
        SHORT_SCAR_ID,
        parsed,
        f"{SHORT_SCAR_ID} missing ### section in scars/testing.md",
    )
    entry = parsed[SHORT_SCAR_ID]
    self.assertEqual(entry["title"], EXPECTED_TITLE)
    for key in ("wound", "trap", "circuit_breaker", "reflex", "socratic_probe"):
      self.assertTrue(
          entry[key], f"{SHORT_SCAR_ID} missing non-empty '{key}' in testing.md"
      )

    with open(SCAR_JSON_PATH, "r", encoding="utf-8") as handle:
      json_record = json.load(handle)
    for field in ("title", "wound", "trap", "circuit_breaker", "reflex", "socratic_probe"):
      self.assertEqual(
          entry[field],
          json_record[field],
          f"{SHORT_SCAR_ID} field '{field}' drifted between testing.md and SCAR-TEST-0050.json",
      )

    validator = ScarCandidateValidator()
    candidate = {
        "id": SHORT_SCAR_ID,
        "wound": entry["wound"],
        "trap": entry["trap"],
        "circuit_breaker": entry["circuit_breaker"],
        "reflex": entry["reflex"],
        "socratic_probe": entry["socratic_probe"],
        "raw_wound": entry["wound"],
        "raw_trap": entry["trap"],
        "raw_circuit_breaker": entry["circuit_breaker"],
        "raw_reflex": entry["reflex"],
    }
    self.assertEqual(validator.validate(candidate), [])
    self.assertEqual(
        validate_socratic_probe(entry["socratic_probe"], scar_id=SHORT_SCAR_ID),
        [],
    )

  def test_scar_test_50_routed_in_master_catalog_with_negative_falsification(
      self,
  ) -> None:
    """09_synthetic_scars_catalog.md routes SCAR-TEST-0050 strictly to scars/testing.md."""
    catalog_text = self._read_text(SCARS_CATALOG_PATH)
    self.assertTrue(
        check_scar_catalog_routing(catalog_text, SHORT_SCAR_ID, "testing.md"),
        f"{SHORT_SCAR_ID} missing Master Routing Table row in 09_synthetic_scars_catalog.md",
    )
    self.assertFalse(
        check_scar_catalog_routing(catalog_text, SHORT_SCAR_ID, "process.md"),
        "Wrong spoke destination must fail Master Routing Table validation",
    )
    self.assertFalse(
        check_scar_catalog_routing(
            f"See {SHORT_SCAR_ID} in scars/testing.md.",
            SHORT_SCAR_ID,
            "testing.md",
        ),
        "Unanchored prose must fail Master Routing Table validation",
    )

  def test_tdd_and_six_pillars_manuals_cross_reference_scar_test_50_in_simple_english(
      self,
  ) -> None:
    """TDD seams, Six Pillars Pillar 2, and adversarial-critic.md cite SCAR-TEST-0050 in Simple English."""
    seams_text = self._read_text(TDD_SEAMS_MANUAL_PATH)
    self.assertIn(SHORT_SCAR_ID, seams_text)
    self.assertIn("vacuously", seams_text.lower())
    self.assertIn("exact denial code", seams_text.lower())
    self.assertIn("guard under test is disabled", seams_text.lower())
    self.assertEqual(
        validate_markdown_simple_english(
            seams_text, doc_id="02_seams_behavior_and_mocking_boundaries.md"
        ),
        [],
    )

    six_pillars_text = self._read_text(SIX_PILLARS_MANUAL_PATH)
    self.assertIn("\n### 2. Verification\n", six_pillars_text)
    pillar2_manual = six_pillars_text.split("\n### 2. Verification\n", 1)[1].split(
        "\n### 3. Architecture\n", 1
    )[0]
    self.assertIn(SHORT_SCAR_ID, pillar2_manual)
    self.assertIn("SCAR-TEST-0047", pillar2_manual)
    self.assertIn("denial code", pillar2_manual.lower())
    for line in pillar2_manual.splitlines():
      if SHORT_SCAR_ID in line:
        self.assertEqual(
            validate_prose_line_simple_english(
                line, doc_id="04_six_pillars_p2", procedural=False
            ),
            [],
            f"Simple English violation in 04_six_pillars Pillar 2 line: {line}",
        )

    critic_text = self._read_text(ADVERSARIAL_CRITIC_PATH)
    self.assertIn("\n### 2. Verification\n", critic_text)
    pillar2_critic = critic_text.split("\n### 2. Verification\n", 1)[1].split(
        "\n### 3. Architecture\n", 1
    )[0]
    self.assertIn(SHORT_SCAR_ID, pillar2_critic)
    self.assertIn("SCAR-TEST-0047", pillar2_critic)
    self.assertIn("vacuous", pillar2_critic.lower())
    for line in pillar2_critic.splitlines():
      if SHORT_SCAR_ID in line:
        self.assertEqual(
            validate_prose_line_simple_english(
                line, doc_id="adversarial_critic_p2", procedural=False
            ),
            [],
            f"Simple English violation in adversarial-critic Pillar 2 line: {line}",
        )


if __name__ == "__main__":
  unittest.main()

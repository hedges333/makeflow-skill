#!/usr/bin/env python3
"""Hermetic contract tests for SCAR-SH-0004 / SCAR-SH-0004 Makefile double-dollar escaping (GH-546).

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
from lib.scars.spans import extract_protected_spans
from lib.scars.spoke_parity import (
    TIER1_SCAR_SPOKE_FILES,
    validate_tier1_spoke_catalog_parity,
)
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
from tests.test_tdd_resources import parse_spoke_scar_sections

SCARS_JSON_DIR = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars")
SCAR_JSON_PATH = os.path.join(
    SCARS_JSON_DIR, "universal", "SCAR-SH-0004.json"
)
SCARS_SPOKE_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "scars"
)
GIT_AND_SHELL_SPOKE_PATH = os.path.join(SCARS_SPOKE_DIR, "git_and_shell.md")
SCARS_CATALOG_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "09_synthetic_scars_catalog.md"
)
CANONICAL_SCAR_ID = "SCAR-SH-0004"
SHORT_SCAR_ID = "SCAR-SH-0004"
LEGACY_ORIGINAL_ID = "SCAR-SH-04"
EXPECTED_TITLE = (
    "Makefile Double-Dollar Escaping Leaked Into Plain Shell and CI Commands"
)
EXPECTED_MF_TARGETS = (20, 30, 40, 70)
EXPECTED_WORKFLOW_PHASES = (
    "Target 20: plan",
    "Target 30: tdd",
    "Target 40: review",
    "Target 70: ci-triage",
)
EXPECTED_TRIGGER_QUERIES = (
    "makefile recipe shell variable",
    "github actions run block environment variable",
    "ci workflow yaml shell command",
    "bash script working directory pwd",
    "copy makefile command to ci",
    "makefile double dollar escaping",
)

SCAR_SH_0004_SPEC = ScarContractSpec(
    scar_id=CANONICAL_SCAR_ID,
    title=EXPECTED_TITLE,
    category="SH",
    category_slug="sh",
    languages=("universal",),
    mf_targets=EXPECTED_MF_TARGETS,
    has_circuit_breaker=True,
    trigger_queries=EXPECTED_TRIGGER_QUERIES,
    source="makeflow",
    expected_license="MIT",
    require_reference=False,
    expected_lifecycle="automated",
    expected_enforced_by="semgrep:skills/makeflow/data/rules/universal/SCAR-SH-0004.yaml",
)


class TestMakefileDoubleDollarScarRegistry(unittest.TestCase):
  """Slice 1: JSON source, compiled SQLite schema, FTS5/MCP recall, and sync survival (GH-546)."""

  def test_json_source_exists_with_canonical_keys_and_zero_db_drift(
      self,
  ) -> None:
    """SCAR-SH-0004.json exists in canonical key order, validates cleanly, and matches SQLite."""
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
    self.assertEqual(record["category"], "SH")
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
    """SCAR-SH-0004 compiled SQLite row passes all validators and rejects mutated variants specifically."""
    row = assert_scar_row_contract(self, BUNDLED_SCARS_DB, SCAR_SH_0004_SPEC)
    self.assertEqual(row["original_id"], LEGACY_ORIGINAL_ID)
    self.assertEqual(row["graduation_status"], "graduated")
    self.assertEqual(json.loads(row["frameworks"]), [])
    self.assertEqual(json.loads(row["diagnostic_codes"]), [])
    self.assertTrue((row["applies_when"] or "").strip())

    # Backtick-wrapped $$ and $ tokens must never trigger false display_math or inline_math spans.
    for field in ("wound", "trap", "circuit_breaker", "reflex", "socratic_probe"):
      spans = extract_protected_spans(row[field])
      self.assertEqual(
          spans["display_math"],
          [],
          f"{CANONICAL_SCAR_ID}.{field} falsely parsed $$ as display math: {spans}",
      )
      self.assertEqual(
          spans["inline_math"],
          [],
          f"{CANONICAL_SCAR_ID}.{field} falsely parsed $ as inline math: {spans}",
      )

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
            "If a standalone bash script or CI workflow run block contains "
            "double-dollar Makefile escaping before any shell variable name "
            "outside a Makefile recipe, stop immediately and fix it."
        ),
    )
    overlong_errs = validator.validate(overlong_cb_row)
    self.assertTrue(
        any("exceeds word limit" in err.lower() for err in overlong_errs),
        f"Expected word-limit diagnostic, got: {overlong_errs}",
    )

    probe_errs = validate_socratic_probe(
        "Use single dollar variables in bash.", CANONICAL_SCAR_ID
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

  def test_query_scars_and_mcp_discover_scar_sh_0004_across_targets(
      self,
  ) -> None:
    """query_scars and MCP workflow_query_scars return SCAR-SH-0004 for Makefile and CI queries."""
    assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, SCAR_SH_0004_SPEC)

    # Also recall by short original_id SCAR-SH-04 across Targets 20, 30, 40, and 70.
    for phase_label, target_int in zip(
        EXPECTED_WORKFLOW_PHASES, EXPECTED_MF_TARGETS
    ):
      with self.subTest(phase=phase_label, target=target_int):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=LEGACY_ORIGINAL_ID,
            workflow_phase=phase_label,
            mf_target=target_int,
            missing_enforcers=("semgrep",),
            limit=5,
        )
        self.assertIn(CANONICAL_SCAR_ID, [row["id"] for row in hits])

    from unittest import mock

    for mcp_query in (
        "makefile recipe shell variable",
        "github actions run block environment variable",
        LEGACY_ORIGINAL_ID,
    ):
      with self.subTest(mcp_query=mcp_query):
        with mock.patch.dict(os.environ, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"}):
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
        matching = [
            scar for scar in payload["scars"] if scar["id"] == CANONICAL_SCAR_ID
        ]
        self.assertTrue(
            matching,
            f"MCP workflow_query_scars did not recall {CANONICAL_SCAR_ID} for '{mcp_query}'",
        )
        self.assertTrue(matching[0].get("circuit_breaker"))
        self.assertTrue(matching[0].get("socratic_probe"))

  def test_upstream_sync_preserves_scar(self) -> None:
    """SCAR-SH-0004 survives isolated upstream sync."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [CANONICAL_SCAR_ID],
        etag='"mock-sh04-etag"',
    )


class TestMakefileDoubleDollarScarDocsAndRouting(unittest.TestCase):
  """Slice 2: Tier 1 git_and_shell.md spoke and Master Routing Table parity (GH-546)."""

  def _read_text(self, path: str) -> str:
    """Read a UTF-8 repository document after asserting it exists."""
    self.assertTrue(os.path.isfile(path), f"Missing expected file: {path}")
    with open(path, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_scar_sh_04_in_git_and_shell_spoke_matches_json_and_passes_validators(
      self,
  ) -> None:
    """SCAR-SH-0004 exists in scars/git_and_shell.md with table row, anatomy, and JSON parity."""
    spoke_text = self._read_text(GIT_AND_SHELL_SPOKE_PATH)
    self.assertRegex(
        spoke_text,
        rf"(?m)^\|\s*`{re.escape(SHORT_SCAR_ID)}`\s*\|",
        f"{SHORT_SCAR_ID} missing summary table row in scars/git_and_shell.md",
    )

    parsed = parse_spoke_scar_sections(spoke_text)
    self.assertIn(
        SHORT_SCAR_ID,
        parsed,
        f"{SHORT_SCAR_ID} missing ### section in scars/git_and_shell.md",
    )
    entry = parsed[SHORT_SCAR_ID]
    self.assertEqual(entry["title"], EXPECTED_TITLE)
    for key in ("wound", "trap", "circuit_breaker", "reflex", "socratic_probe"):
      self.assertTrue(
          entry[key],
          f"{SHORT_SCAR_ID} missing non-empty '{key}' in git_and_shell.md",
      )

    with open(SCAR_JSON_PATH, "r", encoding="utf-8") as handle:
      json_record = json.load(handle)
    for field in (
        "title",
        "wound",
        "trap",
        "circuit_breaker",
        "reflex",
        "socratic_probe",
    ):
      self.assertEqual(
          entry[field],
          json_record[field],
          f"{SHORT_SCAR_ID} field '{field}' drifted between git_and_shell.md and SCAR-SH-0004.json",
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

  def test_scar_sh_04_routed_in_master_catalog_with_bidirectional_parity(
      self,
  ) -> None:
    """09_synthetic_scars_catalog.md routes SCAR-SH-0004 to scars/git_and_shell.md in 1-to-1 parity."""
    catalog_text = self._read_text(SCARS_CATALOG_PATH)
    self.assertTrue(
        check_scar_catalog_routing(
            catalog_text, SHORT_SCAR_ID, "git_and_shell.md"
        ),
        f"{SHORT_SCAR_ID} missing Master Routing Table row in 09_synthetic_scars_catalog.md",
    )
    self.assertFalse(
        check_scar_catalog_routing(catalog_text, SHORT_SCAR_ID, "testing.md"),
        "Wrong spoke destination must fail Master Routing Table validation",
    )
    self.assertFalse(
        check_scar_catalog_routing(
            f"See {SHORT_SCAR_ID} in scars/git_and_shell.md.",
            SHORT_SCAR_ID,
            "git_and_shell.md",
        ),
        "Unanchored prose must fail Master Routing Table validation",
    )

    spoke_texts = {
        spoke_file: self._read_text(os.path.join(SCARS_SPOKE_DIR, spoke_file))
        for spoke_file in TIER1_SCAR_SPOKE_FILES
    }
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts),
        [],
    )


if __name__ == "__main__":
  unittest.main()

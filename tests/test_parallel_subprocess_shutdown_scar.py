#!/usr/bin/env python3
"""Hermetic contract tests for SCAR-SYS-0009 / SCAR-LANG-PYTHON-SYS-0006 (GH-327).

Verifies the per-scar JSON source under skills/makeflow/data/scars/python/,
compiled SQLite parity in skills/makeflow/data/scars_registry.db, FTS5 and MCP
workflow_query_scars recall, and mocked upstream sync survival using read-only
SQLite URIs and TemporaryDirectory copies (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-TEST-0047, SCAR-TEST-0050, SCAR-LANG-PYTHON-SYS-0005).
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
    SCARS_JSON_DIR, "python", "SCAR-LANG-PYTHON-SYS-0006.json"
)
SCARS_SPOKE_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "scars"
)
SYSTEM_AND_OS_SPOKE_PATH = os.path.join(SCARS_SPOKE_DIR, "system_and_os.md")
SCARS_CATALOG_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "09_synthetic_scars_catalog.md"
)
SECURITY_MANUAL_PATH = os.path.join(
    _REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "10_security_and_data_isolation.md",
)
PYTHON_POLYGLOT_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "python.md"
)
CANONICAL_SCAR_ID = "SCAR-LANG-PYTHON-SYS-0006"
SHORT_SCAR_ID = "SCAR-SYS-0009"
LEGACY_ORIGINAL_ID = "SCAR-SYS-09"
EXPECTED_TITLE = (
    "Parallel Subprocess SIGTERM Broadcast and Multithreaded Worker Shutdown"
)
EXPECTED_MF_TARGETS = (15, 20, 30, 40)
EXPECTED_WORKFLOW_PHASES = (
    "Target 15: archaeology",
    "Target 20: plan",
    "Target 30: tdd",
    "Target 40: review",
)
EXPECTED_DIAGNOSTIC_CODES = ("SIGTERM", "SIGKILL")
EXPECTED_TRIGGER_QUERIES = (
    "python ThreadPoolExecutor subprocess Popen",
    "parallel worker SIGTERM broadcast shutdown",
    "threading RLock signal handler registry",
    "subprocess Popen preexec_fn PR_SET_PDEATHSIG",
    "SignalTrap register_subprocess restore main thread",
    "multithreaded python child process cleanup",
)

SCAR_SYS_09_SPEC = ScarContractSpec(
    scar_id=CANONICAL_SCAR_ID,
    title=EXPECTED_TITLE,
    category="SYS",
    category_slug="sys",
    languages=("python",),
    mf_targets=EXPECTED_MF_TARGETS,
    has_circuit_breaker=True,
    trigger_queries=EXPECTED_TRIGGER_QUERIES,
    source="makeflow",
    expected_license="MIT",
    require_reference=True,
    exclude_categories=(),
    expected_lifecycle="hybrid",
    expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0006.yaml",
)


class TestParallelSubprocessShutdownScarRegistry(unittest.TestCase):
  """Slice 1: JSON source, compiled SQLite schema, FTS5/MCP recall, and sync survival (GH-327)."""

  def test_json_source_exists_with_canonical_keys_and_zero_db_drift(
      self,
  ) -> None:
    """SCAR-LANG-PYTHON-SYS-0006.json exists in canonical 24-key order and matches SQLite 1-to-1."""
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
    self.assertEqual(record["category"], "SYS")
    self.assertEqual(record["languages"], ["python"])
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

  def test_compiled_sqlite_row_covers_all_five_lessons_and_falsifies_specifically(
      self,
  ) -> None:
    """Compiled SQLite row encodes all five GH-327 lessons and rejects invalid mutations specifically."""
    row = assert_scar_row_contract(self, BUNDLED_SCARS_DB, SCAR_SYS_09_SPEC)
    self.assertEqual(row["original_id"], LEGACY_ORIGINAL_ID)
    self.assertEqual(row["graduation_status"], "graduated")
    self.assertEqual(json.loads(row["frameworks"]), [])
    diag_codes = json.loads(row["diagnostic_codes"])
    for code in EXPECTED_DIAGNOSTIC_CODES:
      self.assertIn(code, diag_codes)
    self.assertTrue((row["applies_when"] or "").strip())

    # Verify all five GH-327 multithreaded subprocess shutdown lessons are codified.
    combined_prose = "\n".join(
        row[field]
        for field in (
            "wound",
            "trap",
            "circuit_breaker",
            "reflex",
            "socratic_probe",
        )
    )
    for token in (
        "threading.RLock",
        "proc.terminate()",
        "SIGTERM",
        "time.monotonic()",
        "proc.kill()",
        "SIGKILL",
        "register_subprocess",
        "preexec_fn",
        "PR_SET_PDEATHSIG",
        "SignalTrap.restore()",
    ):
      with self.subTest(lesson_token=token):
        self.assertIn(token, combined_prose)

    # Shared helper falsification plus exact diagnostic token assertions (SCAR-TEST-0050).
    assert_scar_negative_falsification(self, BUNDLED_SCARS_DB, CANONICAL_SCAR_ID)

    validator = ScarCandidateValidator()
    base_row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, CANONICAL_SCAR_ID)
    self.assertIsNotNone(base_row)
    assert base_row is not None
    self.assertEqual(validator.validate(base_row), [])

    semicolon_errs = validator.validate(
        dict(base_row, wound=f"{base_row['wound']}; bad pause.")
    )
    self.assertTrue(
        any("semicolon" in err.lower() for err in semicolon_errs),
        f"Expected semicolon diagnostic, got: {semicolon_errs}",
    )

    emdash_errs = validator.validate(
        dict(base_row, reflex=f"{base_row['reflex']} \u2014 bad dash.")
    )
    self.assertTrue(
        any("em-dash" in err.lower() for err in emdash_errs),
        f"Expected em-dash diagnostic, got: {emdash_errs}",
    )

    overlong_cb_errs = validator.validate(
        dict(
            base_row,
            circuit_breaker=(
                "If multithreaded Python worker pool code passes any preexec_fn "
                "callback to subprocess Popen or guards shared signal tables "
                "with a non-reentrant lock, halt immediately and refactor."
            ),
        )
    )
    self.assertTrue(
        any("exceeds word limit" in err.lower() for err in overlong_cb_errs),
        f"Expected word-limit diagnostic, got: {overlong_cb_errs}",
    )

    probe_errs = validate_socratic_probe(
        "Use threading.RLock for signal registries.", CANONICAL_SCAR_ID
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
        any("allowlist" in err.lower() for err in lic_errs),
        f"Expected allowlist diagnostic, got: {lic_errs}",
    )

  def test_query_scars_and_mcp_discover_scar_across_targets_and_original_id(
      self,
  ) -> None:
    """query_scars and MCP workflow_query_scars recall SCAR-LANG-PYTHON-SYS-0006 across targets."""
    assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, SCAR_SYS_09_SPEC)

    for phase_label, target_int in zip(
        EXPECTED_WORKFLOW_PHASES, EXPECTED_MF_TARGETS
    ):
      with self.subTest(phase=phase_label, target=target_int):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=LEGACY_ORIGINAL_ID,
            language="python",
            workflow_phase=phase_label,
            mf_target=target_int,
            limit=5,
        )
        self.assertIn(CANONICAL_SCAR_ID, [row["id"] for row in hits])

    for mcp_query in (
        "python ThreadPoolExecutor subprocess Popen",
        "subprocess Popen preexec_fn PR_SET_PDEATHSIG",
        LEGACY_ORIGINAL_ID,
    ):
      with self.subTest(mcp_query=mcp_query):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": mcp_query,
                "language": "python",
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
            f"MCP workflow_query_scars missed {CANONICAL_SCAR_ID} for '{mcp_query}'",
        )
        self.assertTrue(matching[0].get("circuit_breaker"))
        self.assertTrue(matching[0].get("socratic_probe"))

  def test_upstream_sync_preserves_scar(self) -> None:
    """SCAR-LANG-PYTHON-SYS-0006 survives isolated upstream sync."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [CANONICAL_SCAR_ID],
        etag='"mock-sys09-etag"',
    )


class TestParallelSubprocessShutdownScarDocsAndRouting(unittest.TestCase):
  """Slice 2: Tier 1 system_and_os.md spoke, Master Routing Table, and companion docs (GH-327)."""

  def _read_text(self, path: str) -> str:
    """Read a UTF-8 repository document after asserting it exists."""
    self.assertTrue(os.path.isfile(path), f"Missing expected file: {path}")
    with open(path, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_scar_sys_09_in_system_and_os_spoke_matches_json_verbatim(
      self,
  ) -> None:
    """SCAR-SYS-0009 exists in scars/system_and_os.md with table row, anatomy, and JSON parity."""
    spoke_text = self._read_text(SYSTEM_AND_OS_SPOKE_PATH)
    self.assertRegex(
        spoke_text,
        rf"(?m)^\|\s*`{re.escape(SHORT_SCAR_ID)}`\s*\|",
        f"{SHORT_SCAR_ID} missing summary table row in scars/system_and_os.md",
    )

    parsed = parse_spoke_scar_sections(spoke_text)
    self.assertIn(
        SHORT_SCAR_ID,
        parsed,
        f"{SHORT_SCAR_ID} missing ### section in scars/system_and_os.md",
    )
    entry = parsed[SHORT_SCAR_ID]
    self.assertEqual(entry["title"], EXPECTED_TITLE)
    for key in ("wound", "trap", "circuit_breaker", "reflex", "socratic_probe"):
      self.assertTrue(
          entry[key],
          f"{SHORT_SCAR_ID} missing non-empty '{key}' in system_and_os.md",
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
          f"{SHORT_SCAR_ID} field '{field}' drifted between system_and_os.md and SCAR-LANG-PYTHON-SYS-0006.json",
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

  def test_scar_sys_09_routed_in_master_catalog_with_bidirectional_parity(
      self,
  ) -> None:
    """09_synthetic_scars_catalog.md routes SCAR-SYS-0009 to scars/system_and_os.md in 1-to-1 parity."""
    catalog_text = self._read_text(SCARS_CATALOG_PATH)
    self.assertTrue(
        check_scar_catalog_routing(
            catalog_text, SHORT_SCAR_ID, "system_and_os.md"
        ),
        f"{SHORT_SCAR_ID} missing Master Routing Table row in 09_synthetic_scars_catalog.md",
    )
    self.assertFalse(
        check_scar_catalog_routing(catalog_text, SHORT_SCAR_ID, "testing.md"),
        "Wrong spoke destination must fail Master Routing Table validation",
    )
    self.assertFalse(
        check_scar_catalog_routing(
            f"See {SHORT_SCAR_ID} in scars/system_and_os.md.",
            SHORT_SCAR_ID,
            "system_and_os.md",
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

  def test_security_manual_and_python_polyglot_guide_cross_reference_scar_sys_09(
      self,
  ) -> None:
    """10_security_and_data_isolation.md Section 7 and polyglot/python.md reference SCAR-SYS-0009."""
    sec_text = self._read_text(SECURITY_MANUAL_PATH)
    self.assertIn("## 7. POSIX Signal Trapping for Long-Running Workers (`SCAR-SYS-0007`)", sec_text)
    section_7 = sec_text.split(
        "## 7. POSIX Signal Trapping for Long-Running Workers (`SCAR-SYS-0007`)", 1
    )[1].split("## 8.", 1)[0]
    self.assertIn(SHORT_SCAR_ID, section_7)
    self.assertIn("threading.RLock", section_7)
    self.assertIn("preexec_fn", section_7)

    py_text = self._read_text(PYTHON_POLYGLOT_PATH)
    subproc_sec = py_text.split("### Subprocesses, OS Interaction, and Security", 1)[1].split("### ", 1)[0]
    self.assertIn(SHORT_SCAR_ID, subproc_sec)
    self.assertIn("threading.RLock", subproc_sec)
    self.assertIn("time.monotonic()", subproc_sec)
    self.assertIn("preexec_fn", subproc_sec)
    self.assertIn("PR_SET_PDEATHSIG", subproc_sec)


if __name__ == "__main__":
  unittest.main()

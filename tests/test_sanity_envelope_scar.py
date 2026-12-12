#!/usr/bin/env python3
"""Hermetic contract tests for SCAR-ARCH-0024 sanity envelopes (GH-32).

Verifies SCAR-ARCH-0024 in skills/makeflow/data/scars_registry.db using
read-only SQLite URI opens and isolated TemporaryDirectory copies
(SCAR-TEST-08, SCAR-TEST-45, SCAR-LANG-PYTHON-SYS-0005), plus MCP
workflow_query_scars recall, upstream sync preservation, and manual links.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import compute_raw_fields_hash, query_scars
from lib.scars.maintenance import MaintainScarsScript
from lib.scars.sync import SyncSyntheticScarsScript
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    FakeHttpJsonResponse,
    fetch_scar_row_readonly,
)

BUNDLED_DB = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
)
DESIGN_PATTERNS_MANUAL = os.path.join(
    REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "14_design_patterns_and_architecture.md",
)
SIX_PILLARS_MANUAL = os.path.join(
    REPO_ROOT,
    "skills",
    "makeflow",
    "references",
    "04_six_pillars_adversarial_review.md",
)
ADVERSARIAL_CRITIC_AGENT = os.path.join(
    REPO_ROOT, "agents", "adversarial-critic.md"
)

SCAR_ID = "SCAR-ARCH-0024"
EXPECTED_TITLE = (
    "Defensive Sanity Envelopes and Bounds Guards Before External Calls"
)
EXPECTED_MF_TARGETS = [15, 20, 30, 40]
FORBIDDEN_KEYWORD_FAILURE_WORDS = (
    "error",
    "bug",
    "leak",
    "deadlock",
    "crash",
    "fail",
)


class TestSanityEnvelopeScarSchema(unittest.TestCase):
  """Verify SCAR-ARCH-0024 schema, validators, and curation flags (GH-32)."""

  def test_scar_arch_0024_exists_with_valid_schema_and_curation_flags(
      self,
  ) -> None:
    """SCAR-ARCH-0024 exists as an active vetted universal Makeflow row."""
    self.assertTrue(os.path.isfile(BUNDLED_DB))
    row = fetch_scar_row_readonly(BUNDLED_DB, SCAR_ID)
    self.assertIsNotNone(
        row, f"{SCAR_ID} must exist in skills/makeflow/data/scars_registry.db"
    )
    self.assertEqual(row["title"], EXPECTED_TITLE)
    self.assertEqual(row["source"], "makeflow")
    self.assertEqual(row["visibility"], "public")
    self.assertEqual(row["graduation_status"], "graduated")
    self.assertEqual(row["category"], "ARCH")
    self.assertEqual(row["category_slug"], "arch")
    self.assertIsNone(row["ss_id"])
    self.assertIsNone(row["original_id"])
    self.assertEqual(row["active"], 1)
    self.assertEqual(row["vetted"], 1)
    self.assertEqual(row["override"], 0)
    self.assertIsNone(row["override_notes"])
    self.assertEqual(row["lifecycle"], "active")
    self.assertIsNone(row["enforced_by"])
    self.assertEqual(json.loads(row["languages"]), ["universal"])
    self.assertEqual(json.loads(row["frameworks"]), [])
    self.assertEqual(json.loads(row["diagnostic_codes"]), [])
    self.assertEqual(json.loads(row["mf_targets"]), EXPECTED_MF_TARGETS)
    self.assertTrue((row["applies_when"] or "").strip())
    self.assertTrue((row["circuit_breaker"] or "").strip())
    self.assertEqual(
        row["raw_hash"],
        compute_raw_fields_hash(
            row["raw_wound"],
            row["raw_trap"],
            row["raw_circuit_breaker"],
            row["raw_reflex"],
        ),
    )

    validator = ScarCandidateValidator()
    self.assertEqual(validator.validate(row), [])
    self.assertEqual(validate_socratic_probe(row["socratic_probe"], SCAR_ID), [])

    keywords = json.loads(row["keywords"])
    self.assertEqual(validate_keywords(keywords, SCAR_ID), [])
    self.assertGreaterEqual(len(keywords), 5)
    self.assertLessEqual(len(keywords), 10)
    for kw in keywords:
      kw_lower = kw.lower()
      for bad_word in FORBIDDEN_KEYWORD_FAILURE_WORDS:
        self.assertNotIn(
            bad_word,
            kw_lower,
            f"{SCAR_ID} keyword '{kw}' must stay happy-path without '{bad_word}'",
        )

  def test_validators_reject_malformed_scar_arch_0024_mutations(self) -> None:
    """Negative falsification confirms validators reject punctuation, length, and probe errors."""
    row = fetch_scar_row_readonly(BUNDLED_DB, SCAR_ID)
    self.assertIsNotNone(row)
    validator = ScarCandidateValidator()

    mutated_semicolon = dict(row)
    mutated_semicolon["wound"] = f"{row['wound']}; forbidden semicolon."
    self.assertNotEqual(validator.validate(mutated_semicolon), [])

    mutated_emdash = dict(row)
    mutated_emdash["reflex"] = f"{row['reflex']} \u2014 forbidden em-dash."
    self.assertNotEqual(validator.validate(mutated_emdash), [])

    mutated_long_cb = dict(row)
    mutated_long_cb["circuit_breaker"] = (
        "If a calculated quantity falls outside its plausible domain envelope "
        "before an external or irreversible call, halt dispatch and fail closed "
        "with an explicit error."
    )
    self.assertNotEqual(validator.validate(mutated_long_cb), [])

    self.assertNotEqual(
        validate_socratic_probe("Not a question.", SCAR_ID), []
    )
    self.assertNotEqual(validate_keywords([], SCAR_ID), [])

  def test_reference_manuals_cross_reference_scar_arch_0024(self) -> None:
    """Architecture and Six Pillars manuals cross-reference SCAR-ARCH-0024 fail-closed bounds."""
    for manual_path in (DESIGN_PATTERNS_MANUAL, SIX_PILLARS_MANUAL):
      with self.subTest(manual_path=manual_path):
        with open(manual_path, "r", encoding="utf-8") as handle:
          content = handle.read()
        lower = content.lower()
        self.assertIn(SCAR_ID, content)
        self.assertIn("sanity envelope", lower)
        self.assertIn("fail closed", lower)
        self.assertIn("clamping", lower)

    with open(SIX_PILLARS_MANUAL, "r", encoding="utf-8") as handle:
      six_pillars_content = handle.read()
    self.assertNotIn(
        "- Clamp numerical inputs to safe operational envelopes before external calls.",
        six_pillars_content,
    )

    with open(ADVERSARIAL_CRITIC_AGENT, "r", encoding="utf-8") as handle:
      critic_content = handle.read()
    critic_lower = critic_content.lower()
    self.assertIn(SCAR_ID, critic_content)
    self.assertIn("SCAR-DATA-0012", critic_content)
    self.assertIn("sanity envelope", critic_lower)
    self.assertIn("fail-closed", critic_lower)
    self.assertIn("clamping", critic_lower)
    self.assertNotIn("numerical ranges defensively clamped", critic_lower)


class TestSanityEnvelopeScarDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, and sync survival (GH-32)."""

  def test_query_scars_and_mcp_discover_scar_arch_0024(self) -> None:
    """query_scars and MCP workflow_query_scars return SCAR-ARCH-0024 for bounds queries."""
    by_id = query_scars(BUNDLED_DB, query=SCAR_ID, limit=5)
    self.assertEqual([r["id"] for r in by_id], [SCAR_ID])
    self.assertEqual(by_id[0]["source"], "makeflow")
    self.assertEqual(by_id[0]["languages"], ["universal"])
    self.assertEqual(by_id[0]["mf_targets"], EXPECTED_MF_TARGETS)

    for phrase in (
        "sanity envelope",
        "external API bounds",
        "irreversible operation dispatch",
        "billing budget quantity",
    ):
      with self.subTest(phrase=phrase):
        hits = query_scars(
            BUNDLED_DB,
            query=phrase,
            language="universal",
            exclude_categories=["WORKFLOW"],
            limit=10,
        )
        self.assertIn(
            SCAR_ID,
            [r["id"] for r in hits],
            f"{SCAR_ID} must match universal FTS5 query '{phrase}'",
        )

    for target in EXPECTED_MF_TARGETS:
      with self.subTest(mf_target=target):
        hits = query_scars(
            BUNDLED_DB,
            category="ARCH",
            language="universal",
            exclude_categories=["WORKFLOW"],
            mf_target=target,
            limit=25,
        )
        self.assertIn(
            SCAR_ID,
            [r["id"] for r in hits],
            f"{SCAR_ID} must match ARCH universal query for mf_target={target}",
        )

    mcp_resp = mcp_server.handle_tools_call(
        1,
        "workflow_query_scars",
        {
            "dbPath": BUNDLED_DB,
            "query": "sanity envelope external API bounds",
            "language": "universal",
            "excludeCategories": ["WORKFLOW"],
            "limit": 10,
            "refreshLoaded": True,
        },
    )
    result = mcp_resp["result"]
    self.assertFalse(result.get("isError"), result)
    payload = json.loads(result["content"][0]["text"])
    self.assertIn(SCAR_ID, [s["id"] for s in payload["scars"]])

  def test_upstream_sync_preserves_scar_arch_0024_on_isolated_copy(
      self,
  ) -> None:
    """SyncSyntheticScarsScript preserves SCAR-ARCH-0024 on an isolated DB copy."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      db_copy = os.path.join(tmp_dir, "scars_registry_copy.db")
      shutil.copyfile(BUNDLED_DB, db_copy)

      before = fetch_scar_row_readonly(db_copy, SCAR_ID)
      self.assertIsNotNone(before, f"{SCAR_ID} missing before sync check")

      stdout_buf = io.StringIO()
      stderr_buf = io.StringIO()
      with mock.patch(
          "urllib.request.urlopen",
          return_value=FakeHttpJsonResponse({"scars": []}, etag='"mock-arch24-etag"'),
      ):
        exit_code = SyncSyntheticScarsScript().execute(
            args=["--db-path", db_copy],
            stdout=stdout_buf,
            stderr=stderr_buf,
        )

      self.assertEqual(exit_code, 0, stderr_buf.getvalue())
      after = fetch_scar_row_readonly(db_copy, SCAR_ID)
      self.assertIsNotNone(after)
      self.assertEqual(after["source"], "makeflow")
      self.assertEqual(after["title"], before["title"])
      self.assertEqual(after["raw_hash"], before["raw_hash"])
      self.assertEqual(after["socratic_probe"], before["socratic_probe"])
      self.assertEqual(after["vetted"], 1)

      synced_query = query_scars(db_copy, query=SCAR_ID, limit=5)
      self.assertEqual([r["id"] for r in synced_query], [SCAR_ID])

  def test_maintain_scars_pending_reports_zero_unvetted_rows(self) -> None:
    """MaintainScarsScript pending reports zero unprocessed or unvetted rows."""
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    exit_code = MaintainScarsScript().execute(
        args=["pending", "--db-path", BUNDLED_DB],
        stdout=stdout_buf,
        stderr=stderr_buf,
    )
    self.assertEqual(exit_code, 0, stderr_buf.getvalue())
    payload = json.loads(stdout_buf.getvalue())
    self.assertEqual(payload["needs_processing"], [])
    self.assertEqual(payload["needs_reconciliation"], [])
    self.assertEqual(payload["unvetted_complete"], [])
    self.assertEqual(payload["counts"]["unvetted"], 0)


if __name__ == "__main__":
  unittest.main()

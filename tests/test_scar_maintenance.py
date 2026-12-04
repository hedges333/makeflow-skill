#!/usr/bin/env python3
"""Hermetic unit tests for interactive scar maintenance CLI and metadata (GH-357).

Covers lib/scar_metadata.py, lib/scar_maintenance.py, and thin wrapper
scripts/maintain_scars.py using ephemeral TemporaryDirectory SQLite databases
with zero external network or subprocess agent calls (SCAR-TEST-08,
SCAR-TEST-11, SCAR-TEST-45).
"""

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.base_script import BaseScript
from lib.scar_candidate import count_words_in_sentence, split_into_sentences
from lib.scar_maintenance import (
    MaintainScarsScript,
    validate_maintenance_records,
)
from lib.scar_metadata import (
    _default_targets_for_domain,
    _normalize_workflow_phases,
    extract_scar_metadata,
)
from lib.scars_db import (
    compute_raw_fields_hash,
    enrich_scars_cursor,
    enrich_scars_database,
    init_scars_db_schema,
    query_scars,
    upsert_scar,
)


def _seed_maintenance_db(db_path: str, rows) -> None:
  """Initialize a temporary SQLite DB and insert test scar rows."""
  conn = sqlite3.connect(db_path)
  init_scars_db_schema(conn)
  cur = conn.cursor()
  for row in rows:
    raw_wound = row.get("raw_wound", "Raw wound text.")
    raw_trap = row.get("raw_trap", "Raw trap text.")
    raw_cb = row.get("raw_circuit_breaker", "")
    raw_reflex = row.get("raw_reflex", "Raw reflex text.")
    raw_hash = row.get(
        "raw_hash",
        compute_raw_fields_hash(raw_wound, raw_trap, raw_cb, raw_reflex),
    )
    cur.execute(
        """
        INSERT INTO scars (
            id, ss_id, title, category, category_slug, visibility,
            workflow_phases, ss_targets, mf_targets, applies_when,
            graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
            raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
            socratic_probe, source, original_id, keywords,
            active, vetted, override, override_notes
        ) VALUES (
            :id, :ss_id, :title, :category, :category_slug, 'public',
            :workflow_phases, :ss_targets, :mf_targets, :applies_when,
            'graduated', :raw_wound, :raw_trap, :raw_circuit_breaker,
            :raw_reflex, :raw_hash, :wound, :trap, :circuit_breaker, :reflex,
            :socratic_probe, :source, :original_id, :keywords,
            :active, :vetted, :override, :override_notes
        )
        """,
        {
            "id": row["id"],
            "ss_id": row.get("ss_id", row["id"]),
            "title": row.get("title", "Sample Scar"),
            "category": row.get("category", "ARCH"),
            "category_slug": row.get("category", "ARCH").lower(),
            "workflow_phases": row.get(
                "workflow_phases", '["Target 20: plan", "Target 30: tdd"]'
            ),
            "ss_targets": row.get(
                "ss_targets", '["Target 20: plan", "Target 30: tdd"]'
            ),
            "mf_targets": row.get("mf_targets", "[20, 30]"),
            "applies_when": row.get("applies_when", "Python SQLite worker"),
            "raw_wound": raw_wound,
            "raw_trap": raw_trap,
            "raw_circuit_breaker": raw_cb,
            "raw_reflex": raw_reflex,
            "raw_hash": raw_hash,
            "wound": row.get("wound"),
            "trap": row.get("trap"),
            "circuit_breaker": row.get("circuit_breaker"),
            "reflex": row.get("reflex"),
            "socratic_probe": row.get("socratic_probe"),
            "source": row.get("source", "upstream"),
            "original_id": row.get("original_id"),
            "keywords": json.dumps(row.get("keywords", [])),
            "active": row.get("active", 1),
            "vetted": row.get("vetted", 0),
            "override": row.get("override", 0),
            "override_notes": row.get("override_notes"),
        },
    )
  conn.commit()
  conn.close()


class TestScarMetadata(unittest.TestCase):
  """Preserved unit tests for lib/scar_metadata.py and keyword enrichment (GH-209, GH-364)."""

  def test_extract_scar_metadata_dimensions_and_defaults(self) -> None:
    """Verify languages, frameworks, diagnostics, keywords, and shift-left targets."""
    meta = extract_scar_metadata({
        "id": "SCAR-LANG-PYTHON-SYS-0007",
        "ss_id": "SCAR-SYS-07",
        "title": "Pytest FastAPI Signal Trap Guard",
        "category": "SYS",
        "workflow_phases": '["Target 30: tdd"]',
        "applies_when": "Running Python pytest with SQLite",
        "raw_wound": "Uncaught `SIGTERM` triggers `FileExistsError` and `EADDRINUSE`.",
        "raw_trap": "Ignoring zombie process cleanup.",
        "raw_reflex": "Use `SignalTrap` in Python.",
    })
    self.assertIn("python", meta["languages"])
    self.assertIn("fastapi", meta["frameworks"])
    self.assertIn("pytest", meta["frameworks"])
    self.assertIn("sqlite", meta["frameworks"])
    self.assertIn("SIGTERM", meta["diagnostic_codes"])
    self.assertIn("FileExistsError", meta["diagnostic_codes"])
    self.assertIn("EADDRINUSE", meta["diagnostic_codes"])
    self.assertIn("zombie process", meta["keywords"])
    self.assertIn("SignalTrap", meta["keywords"])
    self.assertEqual(meta["domain_category"], "SYS")
    self.assertIn(30, meta["mf_targets"])

    self.assertEqual(_default_targets_for_domain("ARCH"), [15, 20, 30])
    self.assertEqual(_default_targets_for_domain("GIT"), [50, 60])
    self.assertEqual(_default_targets_for_domain("CI"), [70])
    self.assertIn(
        "Target 30: tdd",
        _normalize_workflow_phases(["T30"], default_fallback=False),
    )

  def test_extract_scar_metadata_preserves_existing_happy_path_keywords(self) -> None:
    """Verify extract_scar_metadata preserves existing happy-path keywords without copying title words."""
    meta_list = extract_scar_metadata({
        "id": "SCAR-SYS-0005",
        "title": "Cross-User Metadata Ownership Failure",
        "category": "SYS",
        "applies_when": "Promoting files across system users",
        "keywords": ["copy file", "promote file", "preserve permissions", "Copy File"],
        "wound": "shutil.copy2 fails with EPERM across system users.",
        "trap": "Using copystat across users.",
        "reflex": "Use shutil.copyfile instead.",
    })
    self.assertEqual(
        meta_list["keywords"],
        ["copy file", "promote file", "preserve permissions"],
    )
    self.assertNotIn("ownership", meta_list["keywords"])
    self.assertNotIn("failure", meta_list["keywords"])

    meta_json = extract_scar_metadata({
        "id": "SCAR-SYS-0005",
        "title": "Cross-User Metadata Ownership Failure",
        "category": "SYS",
        "keywords": json.dumps(["copy file", "promote file"]),
    })
    self.assertEqual(meta_json["keywords"], ["copy file", "promote file"])

  def test_enrich_and_upsert_preserve_happy_path_keywords(self) -> None:
    """Verify upsert_scar, enrich_scars_cursor, and enrich_scars_database preserve happy-path keywords."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "keywords_preserve.db")
      upsert_scar(
          db_path,
          {
              "id": "SCAR-LOCAL-SYS-0001",
              "title": "Cross-User Metadata Ownership Failure",
              "category": "SYS",
              "applies_when": "Promoting files across system users",
              "wound": "shutil.copy2 fails with EPERM across system users.",
              "trap": "Using copystat across users.",
              "reflex": "Use shutil.copyfile instead.",
              "socratic_probe": "Did you use shutil.copyfile across users?",
              "keywords": ["copy file", "promote file", "move file across users"],
          },
      )
      enrich_scars_database(db_path)
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      enrich_scars_cursor(cur, scar_ids=["SCAR-LOCAL-SYS-0001"])
      conn.commit()
      cur.execute("SELECT keywords FROM scars WHERE id = 'SCAR-LOCAL-SYS-0001'")
      stored_keywords = json.loads(cur.fetchone()[0])
      conn.close()

      self.assertEqual(
          stored_keywords,
          ["copy file", "promote file", "move file across users"],
      )
      matches = query_scars(db_path, query="promote file", limit=5)
      self.assertEqual([m["id"] for m in matches], ["SCAR-LOCAL-SYS-0001"])


class TestMaintainScarsCli(unittest.TestCase):
  """Hermetic unit and CLI tests for MaintainScarsScript (GH-357)."""

  def test_inherits_base_script(self) -> None:
    """Verify MaintainScarsScript subclasses BaseScript (SCAR-ARCH-05)."""
    self.assertTrue(issubclass(MaintainScarsScript, BaseScript))

  def test_pending_separates_reconciliation_processing_and_unvetted(self) -> None:
    """Verify pending subcommand emits counts and separated queues with raw and overridden fields."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "pending.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-API-0001",
                  "ss_id": "SCAR-API-01",
                  "title": "New Unprocessed Scar",
                  "raw_wound": "Raw API wound.",
                  "raw_trap": "Raw API trap.",
                  "raw_reflex": "Raw API reflex.",
              },
              {
                  "id": "SCAR-GIT-0018",
                  "ss_id": "SCAR-GIT-18",
                  "title": "Overridden Changed Scar",
                  "raw_wound": "Updated upstream wound.",
                  "raw_trap": "Updated upstream trap.",
                  "raw_reflex": "Updated upstream reflex.",
                  "wound": "Custom Makeflow wound.",
                  "trap": "Custom Makeflow trap.",
                  "circuit_breaker": "Custom halt.",
                  "reflex": "Custom Makeflow reflex.",
                  "socratic_probe": "Did you verify the combined tree?",
                  "keywords": ["trial merge", "open pr"],
                  "active": 1,
                  "vetted": 0,
                  "override": 1,
                  "override_notes": "Preserves trial-merge worktree invariant.",
              },
              {
                  "id": "SCAR-ARCH-0002",
                  "ss_id": "SCAR-ARCH-02",
                  "title": "Complete Unvetted Scar",
                  "wound": "Simple wound.",
                  "trap": "Simple trap.",
                  "circuit_breaker": "",
                  "reflex": "Simple reflex.",
                  "socratic_probe": "Did you check the module boundary?",
                  "keywords": ["module layout"],
                  "active": 1,
                  "vetted": 0,
                  "override": 0,
              },
              {
                  "id": "SCAR-ARCH-0003",
                  "ss_id": "SCAR-ARCH-03",
                  "title": "Vetted Complete Scar",
                  "wound": "Vetted wound.",
                  "trap": "Vetted trap.",
                  "circuit_breaker": "",
                  "reflex": "Vetted reflex.",
                  "socratic_probe": "Did you check vetted rule?",
                  "keywords": ["vetted rule"],
                  "active": 1,
                  "vetted": 1,
                  "override": 0,
              },
          ],
      )

      out = io.StringIO()
      err = io.StringIO()
      code = MaintainScarsScript().execute(
          ["pending", "--db-path", db_path], stdout=out, stderr=err
      )
      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
      payload = json.loads(out.getvalue())
      self.assertEqual(payload["counts"]["total"], 4)
      self.assertEqual(payload["counts"]["needs_processing"], 1)
      self.assertEqual(payload["counts"]["needs_reconciliation"], 1)
      self.assertEqual(
          [r["id"] for r in payload["needs_reconciliation"]],
          ["SCAR-GIT-0018"],
      )
      rec = payload["needs_reconciliation"][0]
      self.assertEqual(rec["raw_wound"], "Updated upstream wound.")
      self.assertEqual(rec["wound"], "Custom Makeflow wound.")
      self.assertEqual(
          rec["override_notes"], "Preserves trial-merge worktree invariant."
      )
      self.assertEqual(rec["keywords"], ["trial merge", "open pr"])
      self.assertEqual(
          [r["id"] for r in payload["needs_processing"]],
          ["SCAR-API-0001"],
      )
      self.assertEqual(
          [r["id"] for r in payload["unvetted_complete"]],
          ["SCAR-ARCH-0002"],
      )

      # Mode filter isolates reconcile queue only
      out_rec = io.StringIO()
      err_rec = io.StringIO()
      code_rec = MaintainScarsScript().execute(
          ["pending", "--db-path", db_path, "--mode", "reconcile"],
          stdout=out_rec,
          stderr=err_rec,
      )
      self.assertEqual(code_rec, 0)
      rec_payload = json.loads(out_rec.getvalue())
      self.assertEqual(len(rec_payload["needs_reconciliation"]), 1)
      self.assertEqual(rec_payload["needs_processing"], [])
      self.assertEqual(rec_payload["unvetted_complete"], [])

  def test_validate_enforces_normal_override_ignore_and_immutable_rules(self) -> None:
    """Verify validate subcommand enforces Simple English, raw parity, override notes, ignore, and immutability."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "validate.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-MATH-0001",
                  "ss_id": "SCAR-MATH-01",
                  "raw_wound": "Wound with $a + b = c$ math.",
                  "raw_trap": "Trap with ```python\nx = 1\n``` snippet.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Use $$y = 2x$$ formula.",
              },
              {
                  "id": "SCAR-GIT-0018",
                  "ss_id": "SCAR-GIT-18",
                  "raw_wound": "Wrong upstream $bad = 0$ claim.",
                  "raw_trap": "Wrong trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Wrong reflex.",
                  "override": 1,
                  "vetted": 0,
                  "override_notes": "Prior note.",
              },
              {
                  "id": "SCAR-UI-0001",
                  "ss_id": "SCAR-UI-01",
                  "raw_wound": "Irrelevant UI wound.",
                  "raw_trap": "Irrelevant trap.",
                  "raw_reflex": "Irrelevant reflex.",
              },
          ],
      )

      # 1. Valid batch containing normal, override (with diverged math/cb), and ignore
      valid_batch = [
          {
              "id": "SCAR-MATH-0001",
              "wound": "Simple wound keeps $a + b = c$ intact.",
              "trap": "Simple trap keeps ```python\nx = 1\n``` intact.",
              "circuit_breaker": "",
              "reflex": "Apply $$y = 2x$$ directly.",
              "socratic_probe": "What fails when inputs violate $a + b = c$? Did you check $$y = 2x$$?",
              "keywords": ["linear equation", "formula check", "math invariant"],
              "active": 1,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
          },
          {
              "id": "SCAR-GIT-0018",
              "wound": "Rebasing open pull requests breaks review diffs while skipping combined-tree tests ships drift.",
              "trap": "Agents assume GitHub mergeability proves combined-tree correctness.",
              "circuit_breaker": "Separate history hygiene from combined-tree verification.",
              "reflex": "Run trial-merge tests in an ephemeral worktree before landing.",
              "socratic_probe": "If origin/main moved ahead, will GitHub merge status catch semantic drift?",
              "keywords": ["pull request", "trial merge", "open pr"],
              "active": 1,
              "vetted": 1,
              "override": 1,
              "override_notes": "GH-357: Replaces wrong upstream formula with Makeflow trial-merge invariant.",
          },
          {
              "id": "SCAR-UI-0001",
              "active": 0,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
          },
      ]
      valid_path = os.path.join(tmpdir, "valid.json")
      with open(valid_path, "w", encoding="utf-8") as fh:
        json.dump(valid_batch, fh)

      out = io.StringIO()
      err = io.StringIO()
      code = MaintainScarsScript().execute(
          ["validate", "--db-path", db_path, "--input", valid_path],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(code, 0, f"Unexpected failure: {out.getvalue()} {err.getvalue()}")
      res = json.loads(out.getvalue())
      self.assertTrue(res["valid"])
      self.assertEqual(res["checked"], 3)
      self.assertEqual(res["errors"], [])

      # 2. Normal scar dropping $a + b = c$ fails raw-span parity
      bad_normal = dict(valid_batch[0], wound="Simple wound dropped the math.")
      bad_path = os.path.join(tmpdir, "bad_normal.json")
      with open(bad_path, "w", encoding="utf-8") as fh:
        json.dump(bad_normal, fh)
      out_bad = io.StringIO()
      code_bad = MaintainScarsScript().execute(
          ["validate", "--db-path", db_path, "--input", bad_path],
          stdout=out_bad,
          stderr=io.StringIO(),
      )
      self.assertEqual(code_bad, 1)
      bad_res = json.loads(out_bad.getvalue())
      self.assertFalse(bad_res["valid"])
      self.assertTrue(any("inline_math mismatch" in e for e in bad_res["errors"]))

      # 3. Override missing override_notes fails
      bad_override = dict(valid_batch[1], override_notes="")
      conn = sqlite3.connect(db_path)
      errs_notes = validate_maintenance_records(conn.cursor(), [bad_override])
      self.assertTrue(any("override_notes" in e for e in errs_notes))

      # 4. Non-override with override_notes fails
      bad_non_override = dict(valid_batch[0], override_notes="Stale note.")
      errs_stale = validate_maintenance_records(conn.cursor(), [bad_non_override])
      self.assertTrue(any("override_notes" in e for e in errs_stale))

      # 5. Mutating immutable upstream columns fails
      bad_immutable = dict(valid_batch[0], source="makeflow", ss_id="SCAR-HACK-99")
      errs_imm = validate_maintenance_records(conn.cursor(), [bad_immutable])
      self.assertTrue(any("immutable" in e.lower() and "source" in e for e in errs_imm))
      self.assertTrue(any("immutable" in e.lower() and "ss_id" in e for e in errs_imm))

      # 6. Ignore with vetted=0 fails
      bad_ignore = {"id": "SCAR-UI-0001", "active": 0, "vetted": 0}
      errs_ign = validate_maintenance_records(conn.cursor(), [bad_ignore])
      self.assertTrue(any("vetted" in e for e in errs_ign))

      # 7. Unknown typo keys fail deterministically
      bad_typo = dict(valid_batch[0], overide=1, override_note="typo")
      errs_typo = validate_maintenance_records(conn.cursor(), [bad_typo])
      self.assertTrue(any("unknown" in e.lower() and "overide" in e for e in errs_typo))
      self.assertTrue(any("unknown" in e.lower() and "override_note" in e for e in errs_typo))

      # 8. Mutating title, category, or applies_when fails as immutable (BLOCKER-2)
      bad_meta = dict(
          valid_batch[0],
          title="Edited Title",
          category="GIT",
          applies_when="Edited Scope",
      )
      errs_meta = validate_maintenance_records(conn.cursor(), [bad_meta])
      for col_name in ("title", "category", "applies_when"):
        self.assertTrue(
            any("immutable" in e.lower() and col_name in e for e in errs_meta),
            f"Expected immutable error for '{col_name}', got {errs_meta}",
        )

      # 9. Non-string circuit_breaker on override=1 fails (BLOCKER-3)
      bad_cb_override = dict(valid_batch[1], circuit_breaker=["not", "a", "string"])
      errs_cb_type = validate_maintenance_records(conn.cursor(), [bad_cb_override])
      self.assertTrue(
          any("circuit_breaker" in e and "string" in e.lower() for e in errs_cb_type),
          f"Expected circuit_breaker type error, got {errs_cb_type}",
      )

      # 10. Round-tripping pending row with null circuit_breaker on override=0 passes (BLOCKER-3)
      null_cb_normal = dict(valid_batch[0], circuit_breaker=None)
      self.assertEqual(
          validate_maintenance_records(conn.cursor(), [null_cb_normal]), []
      )
      conn.close()

  def test_save_commits_valid_batch_and_rolls_back_invalid_batch(self) -> None:
    """Verify save re-validates atomically, enriches, rebuilds FTS5, and protects immutable columns."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "save.db")
      orig_hash = compute_raw_fields_hash(
          "Raw wound.", "Raw trap.", "", "Raw reflex."
      )
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-SYS-0010",
                  "ss_id": "SCAR-SYS-10",
                  "raw_wound": "Raw wound.",
                  "raw_trap": "Raw trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw reflex.",
                  "raw_hash": orig_hash,
              },
              {
                  "id": "SCAR-SYS-0011",
                  "ss_id": "SCAR-SYS-11",
                  "raw_wound": "Ignored raw wound.",
                  "raw_trap": "Ignored raw trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Ignored raw reflex.",
              },
          ],
      )

      # Invalid batch (1 valid + 1 invalid) must write ZERO rows
      mixed_path = os.path.join(tmpdir, "mixed.json")
      with open(mixed_path, "w", encoding="utf-8") as fh:
        json.dump(
            [
                {
                    "id": "SCAR-SYS-0010",
                    "wound": "Simple wound.",
                    "trap": "Simple trap.",
                    "circuit_breaker": "",
                    "reflex": "Simple reflex.",
                    "socratic_probe": "What happens if this check fails?",
                    "keywords": ["signal handler", "process teardown"],
                    "active": 1,
                    "vetted": 1,
                    "override": 0,
                },
                {
                    "id": "SCAR-SYS-0011",
                    "wound": "Don't allow contractions.",
                    "trap": "Simple trap.",
                    "circuit_breaker": "",
                    "reflex": "Simple reflex.",
                    "socratic_probe": "Missing question mark.",
                    "keywords": ["bad row"],
                    "active": 1,
                    "vetted": 1,
                    "override": 0,
                },
            ],
            fh,
        )
      out_fail = io.StringIO()
      err_fail = io.StringIO()
      code_fail = MaintainScarsScript().execute(
          ["save", "--db-path", db_path, "--input", mixed_path],
          stdout=out_fail,
          stderr=err_fail,
      )
      self.assertEqual(code_fail, 1)
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute("SELECT wound, vetted FROM scars WHERE id = 'SCAR-SYS-0010'")
      self.assertEqual(cur.fetchone(), (None, 0))
      conn.close()

      # Valid batch commits atomically, preserves keywords/immutables, rebuilds FTS5
      valid_path = os.path.join(tmpdir, "valid_save.json")
      with open(valid_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "scars": [
                    {
                        "id": "SCAR-SYS-0010",
                        "wound": "Child workers survive exit when signals go unhandled.",
                        "trap": "Scripts assume child processes exit with the parent.",
                        "circuit_breaker": "",
                        "reflex": "Trap signals and terminate registered child processes.",
                        "socratic_probe": "If the parent receives SIGTERM, will child processes stay orphaned?",
                        "keywords": ["signal handler", "process teardown", "cleanup child"],
                        "active": 1,
                        "vetted": 1,
                        "override": 0,
                    },
                    {
                        "id": "SCAR-SYS-0011",
                        "active": 0,
                        "vetted": 1,
                        "override": 0,
                    },
                ]
            },
            fh,
        )
      out_ok = io.StringIO()
      err_ok = io.StringIO()
      code_ok = MaintainScarsScript().execute(
          ["save", "--db-path", db_path, "--input", valid_path],
          stdout=out_ok,
          stderr=err_ok,
      )
      self.assertEqual(code_ok, 0, f"Unexpected stderr: {err_ok.getvalue()}")
      saved_res = json.loads(out_ok.getvalue())
      self.assertEqual(saved_res["saved"], ["SCAR-SYS-0010", "SCAR-SYS-0011"])
      self.assertEqual(saved_res["count"], 2)

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT source, ss_id, raw_hash, wound, circuit_breaker, socratic_probe, "
          "keywords, active, vetted, override, override_notes "
          "FROM scars WHERE id = 'SCAR-SYS-0010'"
      )
      row = cur.fetchone()
      self.assertEqual(row[0], "upstream")
      self.assertEqual(row[1], "SCAR-SYS-10")
      self.assertEqual(row[2], orig_hash)
      self.assertEqual(row[3], "Child workers survive exit when signals go unhandled.")
      self.assertIsNone(row[4])
      self.assertIn("SIGTERM", row[5])
      self.assertEqual(
          json.loads(row[6]),
          ["signal handler", "process teardown", "cleanup child"],
      )
      self.assertEqual(row[7:11], (1, 1, 0, None))

      cur.execute(
          "SELECT active, vetted, override, override_notes FROM scars WHERE id = 'SCAR-SYS-0011'"
      )
      self.assertEqual(cur.fetchone(), (0, 1, 0, None))
      cur.execute("SELECT value FROM meta WHERE key = 'db_size_bytes'")
      self.assertGreater(int(cur.fetchone()[0]), 0)
      conn.close()

      # FTS5 query finds active saved scar via happy-path keyword and excludes inactive scar
      matches = query_scars(db_path, query="process teardown", limit=5)
      self.assertEqual([m["id"] for m in matches], ["SCAR-SYS-0010"])
      inactive_matches = query_scars(db_path, query="SCAR-SYS-0011", limit=5)
      self.assertEqual(inactive_matches, [])

  def test_finalize_and_thin_script_entrypoint(self) -> None:
    """Verify finalize subcommand and python3 scripts/maintain_scars.py CLI entrypoint."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "finalize.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-DOC-0001",
                  "ss_id": "SCAR-DOC-01",
                  "wound": "Simple wound.",
                  "trap": "Simple trap.",
                  "circuit_breaker": "",
                  "reflex": "Simple reflex.",
                  "socratic_probe": "Did you check docs?",
                  "keywords": ["api docs"],
                  "active": 1,
                  "vetted": 1,
                  "override": 0,
              }
          ],
      )
      script_path = os.path.join(_REPO_ROOT, "scripts", "maintain_scars.py")
      proc = subprocess.run(
          [sys.executable, script_path, "finalize", "--db-path", db_path],
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")
      data = json.loads(proc.stdout)
      self.assertEqual(data["counts"]["total"], 1)
      self.assertEqual(data["counts"]["complete"], 1)
      self.assertGreater(data["db_size_bytes"], 0)

  def test_read_only_pending_and_validate_do_not_mutate_db(self) -> None:
    """Verify pending and validate operate strictly read-only on 0444 SQLite files (BLOCKER-4)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "readonly.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-RO-0001",
                  "ss_id": "SCAR-RO-01",
                  "raw_wound": "Raw read-only wound.",
                  "raw_trap": "Raw read-only trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw read-only reflex.",
                  "wound": "Simple read-only wound.",
                  "trap": "Simple read-only trap.",
                  "circuit_breaker": None,
                  "reflex": "Simple read-only reflex.",
                  "socratic_probe": "Did you open SQLite read-only?",
                  "keywords": ["readonly query", "sqlite uri"],
                  "active": 1,
                  "vetted": 0,
                  "override": 0,
              }
          ],
      )
      before_bytes = open(db_path, "rb").read()
      os.chmod(db_path, 0o444)
      try:
        out_p = io.StringIO()
        err_p = io.StringIO()
        code_p = MaintainScarsScript().execute(
            ["pending", "--db-path", db_path], stdout=out_p, stderr=err_p
        )
        self.assertEqual(code_p, 0, f"stderr: {err_p.getvalue()}")
        pending_data = json.loads(out_p.getvalue())
        row = pending_data["unvetted_complete"][0]
        cand_path = os.path.join(tmpdir, "roundtrip.json")
        row["vetted"] = 1
        with open(cand_path, "w", encoding="utf-8") as fh:
          json.dump(row, fh)

        out_v = io.StringIO()
        err_v = io.StringIO()
        code_v = MaintainScarsScript().execute(
            ["validate", "--db-path", db_path, "--input", cand_path],
            stdout=out_v,
            stderr=err_v,
        )
        self.assertEqual(code_v, 0, f"out: {out_v.getvalue()} err: {err_v.getvalue()}")
        self.assertTrue(json.loads(out_v.getvalue())["valid"])
        after_bytes = open(db_path, "rb").read()
        self.assertEqual(before_bytes, after_bytes)
      finally:
        os.chmod(db_path, 0o644)

  def test_cli_boundary_errors_and_no_vacuum_flag(self) -> None:
    """Verify --limit 0, missing DB, malformed/empty JSON, duplicate IDs, and --no-vacuum (NBO-2)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      missing_db = os.path.join(tmpdir, "does_not_exist.db")
      err_missing = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["pending", "--db-path", missing_db],
              stdout=io.StringIO(),
              stderr=err_missing,
          ),
          1,
      )
      self.assertIn("not found", err_missing.getvalue())

      db_path = os.path.join(tmpdir, "bounds.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-BND-0001",
                  "ss_id": "SCAR-BND-01",
                  "raw_wound": "Raw wound.",
                  "raw_trap": "Raw trap.",
                  "raw_circuit_breaker": "Upstream halt.",
                  "raw_reflex": "Raw reflex.",
              }
          ],
      )

      # --limit 0 fails argument parsing with exit code 2
      self.assertEqual(
          MaintainScarsScript().execute(
              ["pending", "--db-path", db_path, "--limit", "0"],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          2,
      )

      # Malformed JSON file fails validate with exit code 1
      bad_json = os.path.join(tmpdir, "malformed.json")
      with open(bad_json, "w", encoding="utf-8") as fh:
        fh.write("{broken")
      out_mal = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["validate", "--db-path", db_path, "--input", bad_json],
              stdout=out_mal,
              stderr=io.StringIO(),
          ),
          1,
      )
      self.assertFalse(json.loads(out_mal.getvalue())["valid"])

      # Empty JSON array fails validate with exit code 1
      empty_json = os.path.join(tmpdir, "empty.json")
      with open(empty_json, "w", encoding="utf-8") as fh:
        fh.write("[]")
      out_emp = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["validate", "--db-path", db_path, "--input", empty_json],
              stdout=out_emp,
              stderr=io.StringIO(),
          ),
          1,
      )
      self.assertFalse(json.loads(out_emp.getvalue())["valid"])

      # Duplicate IDs in one batch fail validate with exit code 1
      valid_override = {
          "id": "SCAR-BND-0001",
          "wound": "Simple override wound.",
          "trap": "Simple override trap.",
          "circuit_breaker": "",
          "reflex": "Simple override reflex.",
          "socratic_probe": "Did you check the override boundary?",
          "keywords": ["override save", "no vacuum"],
          "active": 1,
          "vetted": 1,
          "override": 1,
          "override_notes": "Drops wrong upstream circuit breaker.",
      }
      dup_json = os.path.join(tmpdir, "dup.json")
      with open(dup_json, "w", encoding="utf-8") as fh:
        json.dump([valid_override, valid_override], fh)
      out_dup = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["validate", "--db-path", db_path, "--input", dup_json],
              stdout=out_dup,
              stderr=io.StringIO(),
          ),
          1,
      )
      self.assertTrue(
          any("duplicate" in e.lower() for e in json.loads(out_dup.getvalue())["errors"])
      )

      # save --no-vacuum commits override with cleared circuit_breaker and remains queryable (BLOCKER-1 + NBO-2)
      ok_json = os.path.join(tmpdir, "ok_override.json")
      with open(ok_json, "w", encoding="utf-8") as fh:
        json.dump(valid_override, fh)
      out_nv = io.StringIO()
      err_nv = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["save", "--db-path", db_path, "--input", ok_json, "--no-vacuum"],
              stdout=out_nv,
              stderr=err_nv,
          ),
          0,
          f"out: {out_nv.getvalue()} err: {err_nv.getvalue()}",
      )
      self.assertEqual(json.loads(out_nv.getvalue())["saved"], ["SCAR-BND-0001"])
      self.assertEqual(
          [m["id"] for m in query_scars(db_path, query="override save", limit=5)],
          ["SCAR-BND-0001"],
      )

  def test_scar_maintenance_doc_prose_within_simple_english_limit(self) -> None:
    """Verify prose sentences in docs/scar-maintenance.md stay within 25 words (NBO-1)."""
    doc_path = os.path.join(_REPO_ROOT, "docs", "scar-maintenance.md")
    with open(doc_path, "r", encoding="utf-8") as fh:
      lines = fh.readlines()
    in_fence = False
    long_sentences = []
    for lineno, raw_line in enumerate(lines, start=1):
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or not stripped or stripped.startswith("#") or stripped.startswith("|"):
        continue
      for sent in split_into_sentences(stripped):
        wcount = count_words_in_sentence(sent)
        if wcount > 25:
          long_sentences.append(f"L{lineno} ({wcount} words): {sent}")
    self.assertEqual(
        long_sentences,
        [],
        "docs/scar-maintenance.md has prose sentences > 25 words:\n"
        + "\n".join(long_sentences),
    )


if __name__ == "__main__":
  unittest.main()

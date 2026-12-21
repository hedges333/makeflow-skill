#!/usr/bin/env python3
"""Hermetic unit tests for Target 90 request history ledger CLI (GH-594).

Tests:
1. Canonical schema validation and Simple English title enforcement.
2. Deterministic Markdown table rendering from history.json records.
3. Atomic add updating history.json and history.md, duplicate rejection, and --upsert.
4. render and non-mutating render --check parity verification.
5. Compact query (--ticket, --recent, --stats) in JSON and Markdown formats.
6. validate subcommand schema + parity checks and --strict-unique enforcement.
7. HistoryLedgerScript(BaseScript) CLI flows, Makefile wiring, and SCAR-ARCH-0005/0008 thin-wrapper checks.
"""

import ast
import copy
import io
import json
import os
import re
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Tuple
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.history_ledger import (
    REQUIRED_RECORD_FIELDS,
    HistoryLedgerScript,
    add_history_record,
    format_query_markdown,
    load_history_records,
    query_history,
    render_history_file,
    render_history_markdown,
    validate_history_ledger,
    validate_history_record,
)


def _sample_gh_record(**overrides: Any) -> Dict[str, Any]:
  """Build a valid canonical GitHub ticket history record for tests."""
  rec: Dict[str, Any] = {
      "id": "GH-594",
      "issue_url": "https://github.com/hedges333/makeflow-skill/issues/594",
      "title": "Add history ledger CLI helper and changelog show-unreleased",
      "request": "Eliminate full-file Target 90 ledger reads with CLI helpers",
      "branch": "feat/594-history-ledger-cli",
      "subprojects": ["lib", "scripts", "tests"],
      "started_at": "2026-12-21T11:56:00Z",
      "completed_at": "2026-12-21T12:30:00Z",
      "commit_sha": "a1b2c3d4e5f6789012345678901234567890abcd",
      "pr_number": 607,
      "pr_url": "https://github.com/hedges333/makeflow-skill/pull/607",
      "closes_issue": True,
      "tests_added": 18,
      "scars_earned": [
          "SCAR-ARCH-0010: Derive history.md from canonical history.json"
      ],
  }
  rec.update(overrides)
  return rec


def _sample_local_record(**overrides: Any) -> Dict[str, Any]:
  """Build a valid canonical local ticket history record for tests."""
  rec: Dict[str, Any] = {
      "id": "LOCAL-1",
      "issue_url": None,
      "title": "Add health endpoint for local service",
      "request": "Expose uptime and readiness status on /api/health",
      "branch": "feat/local-1-health-endpoint",
      "subprojects": ["backend"],
      "started_at": "2026-10-29T11:00:00Z",
      "completed_at": "2026-10-29T11:30:00Z",
      "commit_sha": "f1e2d3c4b5a6789012345678901234567890ef01",
      "pr_number": None,
      "pr_url": None,
      "closes_issue": False,
      "tests_added": 0,
      "scars_earned": [],
  }
  rec.update(overrides)
  return rec


class TestHistoryRecordSchemaValidation(unittest.TestCase):
  """Tests canonical schema validation and Simple English title rules (GH-594)."""

  def test_accepts_valid_github_and_local_records_with_optional_audit(self) -> None:
    """Valid GH and LOCAL records normalize cleanly and strip local paths from session_audit."""
    gh = _sample_gh_record(
        id="gh-594",
        session_audit={
            "total_calls": 2,
            "hit_calls": 2,
            "transcript_path": "/home/user/.gemini/transcript.jsonl",
        },
    )
    validated_gh = validate_history_record(gh)
    self.assertEqual(validated_gh["id"], "GH-594")
    self.assertEqual(validated_gh["pr_number"], 607)
    self.assertNotIn("transcript_path", validated_gh["session_audit"])
    self.assertEqual(validated_gh["session_audit"]["total_calls"], 2)
    self.assertEqual(validated_gh["session_audit"]["hit_calls"], 2)

    local = _sample_local_record(id="local-1")
    validated_local = validate_history_record(local)
    self.assertEqual(validated_local["id"], "LOCAL-1")
    self.assertIsNone(validated_local["issue_url"])
    self.assertEqual(validated_local["tests_added"], 0)

  def test_rejects_missing_required_fields_and_non_dict(self) -> None:
    """Non-dict records and records missing any required key raise ValueError."""
    with self.assertRaises(ValueError) as ctx:
      validate_history_record(["not", "a", "dict"])  # type: ignore[arg-type]
    self.assertIn("JSON object", str(ctx.exception))

    self.assertEqual(len(REQUIRED_RECORD_FIELDS), 14)
    for field in REQUIRED_RECORD_FIELDS:
      with self.subTest(missing_field=field):
        broken = _sample_gh_record()
        del broken[field]
        with self.assertRaises(ValueError) as fctx:
          validate_history_record(broken)
        self.assertIn(field, str(fctx.exception))

  def test_rejects_bool_as_int_and_invalid_numeric_or_pair_fields(self) -> None:
    """Boolean values for pr_number/tests_added and mismatched PR pairs raise ValueError."""
    cases = (
        ("bool_pr_number", {"pr_number": True}, "pr_number"),
        ("zero_pr_number", {"pr_number": 0}, "pr_number"),
        ("bool_tests_added", {"tests_added": False}, "tests_added"),
        ("negative_tests_added", {"tests_added": -1}, "tests_added"),
        ("pr_number_without_url", {"pr_url": None}, "pr_url"),
        ("pr_url_without_number", {"pr_number": None}, "pr_number"),
        ("non_bool_closes_issue", {"closes_issue": "yes"}, "closes_issue"),
        ("bad_commit_sha_newline", {"commit_sha": "abcdef1\n"}, "commit_sha"),
        ("bad_commit_sha_short", {"commit_sha": "abc12"}, "commit_sha"),
        ("bad_started_at", {"started_at": "2026-12-21"}, "started_at"),
        ("impossible_started_at", {"started_at": "2026-99-99T99:99:99Z"}, "started_at"),
        ("bad_completed_at", {"completed_at": "not-a-date"}, "completed_at"),
        ("impossible_completed_at", {"completed_at": "2026-02-30T12:00:00Z"}, "completed_at"),
        ("non_dict_session_audit", {"session_audit": ["bad"]}, "session_audit"),
        ("non_list_subprojects", {"subprojects": "lib"}, "subprojects"),
        ("empty_subproject_item", {"subprojects": ["lib", "  "]}, "subprojects"),
        ("non_list_scars", {"scars_earned": "SCAR-1"}, "scars_earned"),
        ("empty_scar_item", {"scars_earned": [""]}, "scars_earned"),
    )
    for label, overrides, expected_token in cases:
      with self.subTest(case=label):
        rec = _sample_gh_record(**overrides)
        with self.assertRaises(ValueError) as ctx:
          validate_history_record(rec)
        self.assertIn(expected_token, str(ctx.exception))

  def test_rejects_ticket_id_and_issue_url_mismatches(self) -> None:
    """LOCAL records forbid issue_url while GH records require https:// issue_url."""
    with self.assertRaises(ValueError) as ctx_local:
      validate_history_record(
          _sample_local_record(issue_url="https://github.com/a/b/issues/1")
      )
    self.assertIn("issue_url", str(ctx_local.exception))

    with self.assertRaises(ValueError) as ctx_gh_none:
      validate_history_record(_sample_gh_record(issue_url=None))
    self.assertIn("issue_url", str(ctx_gh_none.exception))

    with self.assertRaises(ValueError) as ctx_bad_id:
      validate_history_record(_sample_gh_record(id="INVALID-1"))
    self.assertIn("id", str(ctx_bad_id.exception))

  def test_enforces_simple_english_on_title(self) -> None:
    """Titles reject contractions, semicolons, em-dashes (even with leading pipe), and >25 words with history-scoped errors."""
    long_title = " ".join(f"word{i}" for i in range(1, 27))
    bad_titles = (
        ("empty", "   ", "title"),
        ("multiline", "Line one\nLine two", "single line"),
        ("contraction", "Fix parser so it doesn't fail", "contraction"),
        ("semicolon", "Add helper; remove old reads", "semicolon"),
        ("pipe_prefixed_semicolon", "| Add helper; remove old reads", "semicolon"),
        ("em_dash", "Add helper\u2014remove old reads", "em-dash"),
        ("pipe_prefixed_em_dash", "| Add helper\u2014remove old reads", "em-dash"),
        ("too_long", long_title, "25-word"),
    )
    for label, bad_title, expected_msg in bad_titles:
      with self.subTest(case=label):
        with self.assertRaises(ValueError) as ctx:
          validate_history_record(_sample_gh_record(title=bad_title))
        msg = str(ctx.exception)
        self.assertIn(expected_msg, msg)
        self.assertNotIn("Changelog prose", msg)
        self.assertNotIn("Changelog sentence", msg)
        if label not in ("empty", "multiline"):
          self.assertIn("History record title", msg)

  def test_real_repository_history_json_passes_schema_validation(self) -> None:
    """All real records in .workflow/history.json pass canonical schema validation."""
    history_path = os.path.join(_REPO_ROOT, ".workflow", "history.json")
    with open(history_path, "r", encoding="utf-8") as fh:
      records = json.load(fh)
    self.assertGreaterEqual(len(records), 289)
    for idx, rec in enumerate(records):
      validated = validate_history_record(copy.deepcopy(rec))
      self.assertEqual(validated["id"], rec["id"], f"Record {idx} ID mismatch")


class TestDeterministicMarkdownRendering(unittest.TestCase):
  """Tests deterministic Markdown table rendering from history.json records (GH-594)."""

  def test_renders_exact_markdown_table_for_gh_and_local_records(self) -> None:
    """render_history_markdown emits canonical header, links, pipe escapes, and scar tags."""
    gh = _sample_gh_record(
        title="Add `a|b` pipe-safe helper",
        scars_earned=[
            "SCAR-ARCH-0010: Derive history.md from history.json",
            "SCAR-LANG-JAVASCRIPT-* (40 scars)",
        ],
    )
    local = _sample_local_record()

    rendered = render_history_markdown([gh, local])
    expected = (
        "# Repository Request History Log\n\n"
        "| Date | Ticket | Summary | Branch | PR | Tests | Scars Earned |\n"
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n"
        "| 2026-12-21 | [GH-594](https://github.com/hedges333/makeflow-skill/issues/594) "
        "| Add `a\\|b` pipe-safe helper | `feat/594-history-ledger-cli` "
        "| [PR #607](https://github.com/hedges333/makeflow-skill/pull/607) | +18 "
        "| `SCAR-ARCH-0010`, `SCAR-LANG-JAVASCRIPT-*` (40 scars) |\n"
        "| 2026-10-29 | LOCAL-1 | Add health endpoint for local service "
        "| `feat/local-1-health-endpoint` | - | +0 | - |\n"
    )
    self.assertEqual(rendered, expected)

  def test_renders_all_real_history_json_records_into_valid_seven_column_rows(self) -> None:
    """Rendering real .workflow/history.json yields 7 unescaped columns per row with zero legacy tags."""
    history_path = os.path.join(_REPO_ROOT, ".workflow", "history.json")
    with open(history_path, "r", encoding="utf-8") as fh:
      records = json.load(fh)

    rendered = render_history_markdown(records)
    self.assertNotIn("(Local)", rendered)
    self.assertIn("GH-1", rendered)
    table_lines = [ln for ln in rendered.splitlines() if ln.startswith("| ")]
    self.assertEqual(len(table_lines), len(records) + 2)
    for row in table_lines[2:]:
      unescaped_cols = row.replace("\\|", "<PIPE>").strip("|").split("|")
      self.assertEqual(len(unescaped_cols), 7, f"Broken column count in row: {row}")


class TestAtomicLedgerOperationsAndQuery(unittest.TestCase):
  """Tests atomic add, duplicate/--upsert, render --check, query, and validate (GH-594)."""

  def test_add_updates_json_and_md_atomically_and_rejects_duplicates_until_upsert(self) -> None:
    """add_history_record creates/updates both files, rejects duplicates, and supports upsert."""
    with tempfile.TemporaryDirectory() as tmpdir:
      json_path = os.path.join(tmpdir, ".workflow", "history.json")
      md_path = os.path.join(tmpdir, ".workflow", "history.md")

      res1 = add_history_record(json_path, md_path, _sample_local_record())
      self.assertEqual(res1["action"], "added")
      self.assertEqual(res1["ticket_id"], "LOCAL-1")
      self.assertEqual(res1["total_records"], 1)

      res2 = add_history_record(json_path, md_path, _sample_gh_record())
      self.assertEqual(res2["action"], "added")
      self.assertEqual(res2["total_records"], 2)

      with open(json_path, "r", encoding="utf-8") as fh:
        before_dup_json = fh.read()
      with open(md_path, "r", encoding="utf-8") as fh:
        before_dup_md = fh.read()
      self.assertIn("GH-594", before_dup_md)
      self.assertIn("LOCAL-1", before_dup_md)

      with self.assertRaises(ValueError) as dup_ctx:
        add_history_record(
            json_path,
            md_path,
            _sample_gh_record(title="Updated title rejected without upsert"),
            upsert=False,
        )
      self.assertIn("Duplicate", str(dup_ctx.exception))
      self.assertIn("GH-594", str(dup_ctx.exception))

      with open(json_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), before_dup_json)
      with open(md_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), before_dup_md)

      res3 = add_history_record(
          json_path,
          md_path,
          _sample_gh_record(title="Updated title via upsert", tests_added=25),
          upsert=True,
      )
      self.assertEqual(res3["action"], "updated")
      self.assertEqual(res3["total_records"], 2)

      with open(json_path, "r", encoding="utf-8") as fh:
        updated_records = json.load(fh)
      self.assertEqual(len(updated_records), 2)
      self.assertEqual(updated_records[1]["title"], "Updated title via upsert")
      self.assertEqual(updated_records[1]["tests_added"], 25)
      with open(md_path, "r", encoding="utf-8") as fh:
        updated_md = fh.read()
      self.assertIn("Updated title via upsert", updated_md)
      self.assertIn("| +25 |", updated_md)

  def test_add_rejects_nan_in_session_audit_without_writing_files(self) -> None:
    """allow_nan=False prevents NaN/Infinity tokens from entering history.json with explicit error."""
    with tempfile.TemporaryDirectory() as tmpdir:
      json_path = os.path.join(tmpdir, "history.json")
      md_path = os.path.join(tmpdir, "history.md")
      bad_rec = _sample_gh_record(session_audit={"hit_rate": float("nan")})
      with self.assertRaises(ValueError) as ctx:
        add_history_record(json_path, md_path, bad_rec)
      self.assertIn("Out of range float values", str(ctx.exception))
      self.assertFalse(os.path.exists(json_path))
      self.assertFalse(os.path.exists(md_path))

  def test_load_history_records_error_paths_and_nan_rejection(self) -> None:
    """load_history_records rejects missing, malformed, non-list, non-dict, and NaN/Infinity JSON."""
    with tempfile.TemporaryDirectory() as tmpdir:
      missing = os.path.join(tmpdir, "missing.json")
      with self.assertRaises(FileNotFoundError) as ctx_miss:
        load_history_records(missing, allow_missing=False)
      self.assertIn("History ledger not found", str(ctx_miss.exception))

      bad_cases = (
          ("malformed.json", "{not valid json", "Expecting property name"),
          ("object.json", '{"id": "GH-1"}', "JSON array"),
          ("bad_item.json", '["not-a-dict"]', "JSON object"),
          ("nan.json", '[{"id": "GH-1", "hit_rate": NaN}]', "Non-standard JSON constant"),
          ("inf.json", '[{"id": "GH-1", "hit_rate": Infinity}]', "Non-standard JSON constant"),
      )
      for fname, raw_text, expected_token in bad_cases:
        fpath = os.path.join(tmpdir, fname)
        with open(fpath, "w", encoding="utf-8") as fh:
          fh.write(raw_text)
        with self.subTest(file=fname):
          with self.assertRaises(ValueError) as ctx:
            load_history_records(fpath, allow_missing=False)
          self.assertIn(expected_token, str(ctx.exception))

  def test_atomic_write_cleans_up_staged_temp_files_on_replace_failure(self) -> None:
    """Failed os.replace cleans up all staged .tmp_history_* temp files without leaking orphans."""
    with tempfile.TemporaryDirectory() as tmpdir:
      json_path = os.path.join(tmpdir, "history.json")
      md_path = os.path.join(tmpdir, "history.md")
      with mock.patch("lib.history_ledger.os.replace", side_effect=OSError("disk full")):
        with self.assertRaises(OSError) as ctx:
          add_history_record(json_path, md_path, _sample_local_record())
      self.assertIn("disk full", str(ctx.exception))
      leftovers = [f for f in os.listdir(tmpdir) if f.startswith(".tmp_history_")]
      self.assertEqual(leftovers, [])
      self.assertFalse(os.path.exists(json_path))
      self.assertFalse(os.path.exists(md_path))

  def test_render_check_detects_drift_without_mutating_and_validate_verifies_parity(self) -> None:
    """render --check and validate fail closed on drift without mutating files."""
    with tempfile.TemporaryDirectory() as tmpdir:
      json_path = os.path.join(tmpdir, "history.json")
      md_path = os.path.join(tmpdir, "history.md")
      add_history_record(json_path, md_path, _sample_local_record())
      add_history_record(json_path, md_path, _sample_gh_record())

      check_ok = render_history_file(json_path, md_path, check=True)
      self.assertTrue(check_ok["in_sync"])
      val_ok = validate_history_ledger(json_path, md_path)
      self.assertTrue(val_ok["valid"])
      self.assertEqual(val_ok["record_count"], 2)
      self.assertEqual(val_ok["duplicate_ids"], [])

      drifted = "# Stale manually edited ledger\n"
      with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(drifted)

      with self.assertRaises(ValueError) as drift_ctx:
        render_history_file(json_path, md_path, check=True)
      self.assertIn("out of sync", str(drift_ctx.exception))
      with open(md_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), drifted)

      with self.assertRaises(ValueError) as val_ctx:
        validate_history_ledger(json_path, md_path)
      self.assertIn("out of sync", str(val_ctx.exception))

      rebuilt = render_history_file(json_path, md_path, check=False)
      self.assertTrue(rebuilt["changed"])
      self.assertTrue(render_history_file(json_path, md_path, check=True)["in_sync"])

  def test_validate_reports_duplicate_ids_and_enforces_strict_unique(self) -> None:
    """validate allows historical multi-PR duplicates by default and fails under strict_unique."""
    with tempfile.TemporaryDirectory() as tmpdir:
      json_path = os.path.join(tmpdir, "history.json")
      md_path = os.path.join(tmpdir, "history.md")
      records = [
          _sample_gh_record(id="GH-83", pr_number=87, pr_url="https://github.com/o/r/pull/87"),
          _sample_gh_record(id="GH-83", pr_number=91, pr_url="https://github.com/o/r/pull/91"),
      ]
      with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(records, fh, indent=2)
      with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(render_history_markdown(records))

      relaxed = validate_history_ledger(json_path, md_path, strict_unique=False)
      self.assertTrue(relaxed["valid"])
      self.assertEqual(relaxed["duplicate_ids"], ["GH-83"])

      with self.assertRaises(ValueError) as strict_ctx:
        validate_history_ledger(json_path, md_path, strict_unique=True)
      self.assertIn("GH-83", str(strict_ctx.exception))

  def test_query_ticket_recent_and_stats_return_compact_output(self) -> None:
    """query_history strips verbose session_audit by default and supports stats and Markdown."""
    noisy_audit = {
        "total_calls": 5,
        "citation_comparison": {"returned_not_cited": [f"SCAR-X-{i:04d}" for i in range(100)]},
    }
    records = [
        _sample_local_record(id="LOCAL-1", tests_added=4),
        _sample_gh_record(
            id="GH-594",
            tests_added=18,
            scars_earned=["SCAR-ARCH-0010: Derive history.md"],
            session_audit=noisy_audit,
        ),
    ]

    by_ticket = query_history(records, ticket_id="gh-594")
    self.assertEqual(by_ticket["count"], 1)
    self.assertNotIn("session_audit", by_ticket["matches"][0])
    self.assertLess(len(json.dumps(by_ticket)), 1024)

    with_audit = query_history(records, ticket_id="GH-594", include_audit=True)
    self.assertEqual(with_audit["matches"][0]["session_audit"], noisy_audit)

    recent_one = query_history(records, recent=1)
    self.assertEqual(recent_one["count"], 1)
    self.assertEqual(recent_one["total_records"], 2)
    self.assertEqual(recent_one["records"][0]["id"], "GH-594")
    self.assertNotIn("session_audit", recent_one["records"][0])
    md_recent = format_query_markdown(recent_one)
    self.assertIn("| 2026-12-21 | [GH-594]", md_recent)

    stats = query_history(records, stats=True)
    self.assertEqual(stats["total_records"], 2)
    self.assertEqual(stats["github_count"], 1)
    self.assertEqual(stats["local_count"], 1)
    self.assertEqual(stats["total_tests_added"], 22)
    self.assertEqual(stats["total_scars_earned"], 1)
    self.assertEqual(stats["latest_ticket_id"], "GH-594")
    md_stats = format_query_markdown(stats)
    self.assertIn("Total Records", md_stats)
    self.assertIn("GH-594", md_stats)

    with self.assertRaises(ValueError) as miss_ctx:
      query_history(records, ticket_id="GH-99999")
    self.assertIn("GH-99999", str(miss_ctx.exception))

    with self.assertRaises(ValueError) as bad_recent:
      query_history(records, recent=True)  # type: ignore[arg-type]
    self.assertIn("positive integer", str(bad_recent.exception))

    md_ticket = format_query_markdown(by_ticket)
    self.assertIn("| 2026-12-21 | [GH-594]", md_ticket)
    with self.assertRaises(ValueError) as bad_mode:
      format_query_markdown({"mode": "unknown"})
    self.assertIn("Unsupported query result mode", str(bad_mode.exception))

    empty_stats = query_history([], stats=True)
    self.assertEqual(empty_stats["total_records"], 0)
    self.assertIsNone(empty_stats["first_completed_at"])
    self.assertIsNone(empty_stats["latest_ticket_id"])
    empty_recent = query_history([], recent=5)
    self.assertEqual(empty_recent["records"], [])
    self.assertEqual(empty_recent["count"], 0)

    alt_records = [_sample_gh_record(id="#594")]
    alt_match = query_history(alt_records, ticket_id="GH-594")
    self.assertEqual(alt_match["count"], 1)
    self.assertEqual(alt_match["matches"][0]["id"], "#594")


class TestHistoryLedgerScriptCLI(unittest.TestCase):
  """Tests HistoryLedgerScript(BaseScript) subcommands via in-memory StringIO (GH-594)."""

  def _run_cli(self, args: List[str]) -> Tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    code = HistoryLedgerScript().execute(args=args, stdout=stdout, stderr=stderr)
    return code, stdout.getvalue(), stderr.getvalue()

  def test_cli_add_via_record_file_and_flags_plus_render_query_validate(self) -> None:
    """CLI supports add (--record-file and explicit flags), render, query, and validate."""
    with tempfile.TemporaryDirectory() as tmpdir:
      json_path = os.path.join(tmpdir, "history.json")
      md_path = os.path.join(tmpdir, "history.md")
      rec_file = os.path.join(tmpdir, "record.json")
      with open(rec_file, "w", encoding="utf-8") as fh:
        json.dump(_sample_gh_record(), fh)

      code_add, out_add, err_add = self._run_cli([
          "add",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--record-file",
          rec_file,
          "--json",
      ])
      self.assertEqual(code_add, 0, err_add)
      payload = json.loads(out_add)
      self.assertEqual(payload["action"], "added")
      self.assertEqual(payload["ticket_id"], "GH-594")

      code_flag, out_flag, err_flag = self._run_cli([
          "add",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--id",
          "LOCAL-1",
          "--title",
          "Add local CLI task",
          "--request",
          "Record local task via CLI flags",
          "--branch",
          "feat/local-1-cli-task",
          "--subprojects",
          "lib,scripts",
          "--started-at",
          "2026-12-21T10:00:00Z",
          "--completed-at",
          "2026-12-21T10:15:00Z",
          "--commit-sha",
          "1234567",
          "--tests-added",
          "5",
          "--no-closes-issue",
          "--scar",
          "SCAR-ARCH-0005: Use BaseScript",
      ])
      self.assertEqual(code_flag, 0, err_flag)
      self.assertIn("LOCAL-1", out_flag)

      code_dup, out_dup, err_dup = self._run_cli([
          "add",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--record-file",
          rec_file,
      ])
      self.assertEqual(code_dup, 2)
      self.assertEqual(out_dup, "")
      self.assertIn("Duplicate", err_dup)

      code_chk, out_chk, err_chk = self._run_cli([
          "render",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--check",
      ])
      self.assertEqual(code_chk, 0, err_chk)
      self.assertIn("OK:", out_chk)

      code_q, out_q, err_q = self._run_cli([
          "query",
          "--history-json",
          json_path,
          "--stats",
          "--format",
          "json",
      ])
      self.assertEqual(code_q, 0, err_q)
      stats_data = json.loads(out_q)
      self.assertEqual(stats_data["total_records"], 2)

      code_q_md, out_q_md, err_q_md = self._run_cli([
          "query",
          "--history-json",
          json_path,
          "--recent",
          "1",
          "--format",
          "markdown",
      ])
      self.assertEqual(code_q_md, 0, err_q_md)
      self.assertIn("LOCAL-1", out_q_md)

      code_val, out_val, err_val = self._run_cli([
          "validate",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--json",
      ])
      self.assertEqual(code_val, 0, err_val)
      val_data = json.loads(out_val)
      self.assertTrue(val_data["valid"])
      self.assertEqual(val_data["record_count"], 2)

      # CLI add --upsert replaces existing record cleanly
      updated_rec = _sample_gh_record(title="Updated CLI record via upsert", tests_added=21)
      with open(rec_file, "w", encoding="utf-8") as fh:
        json.dump(updated_rec, fh)
      code_up, out_up, err_up = self._run_cli([
          "add",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--record-file",
          rec_file,
          "--upsert",
      ])
      self.assertEqual(code_up, 0, err_up)
      self.assertIn("Updated GH-594", out_up)

      # CLI render --check fails with exit code 2 on drift without mutating, then mutating render repairs it
      with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("# Drifted\n")
      code_drift, out_drift, err_drift = self._run_cli([
          "render",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--check",
      ])
      self.assertEqual(code_drift, 2)
      self.assertEqual(out_drift, "")
      self.assertIn("out of sync", err_drift)
      with open(md_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "# Drifted\n")

      code_fix, out_fix, err_fix = self._run_cli([
          "render",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
      ])
      self.assertEqual(code_fix, 0, err_fix)
      self.assertIn("Rendered", out_fix)

      code_noop, out_noop, err_noop = self._run_cli([
          "render",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
      ])
      self.assertEqual(code_noop, 0, err_noop)
      self.assertIn("Already up to date", out_noop)

      # CLI validate --strict-unique fails with exit code 2 when duplicates exist
      dup_json = os.path.join(tmpdir, "dup.json")
      dup_md = os.path.join(tmpdir, "dup.md")
      dup_records = [_sample_local_record(id="LOCAL-1"), _sample_local_record(id="LOCAL-1")]
      with open(dup_json, "w", encoding="utf-8") as fh:
        json.dump(dup_records, fh)
      with open(dup_md, "w", encoding="utf-8") as fh:
        fh.write(render_history_markdown(dup_records))
      code_su, out_su, err_su = self._run_cli([
          "validate",
          "--history-json",
          dup_json,
          "--history-md",
          dup_md,
          "--strict-unique",
      ])
      self.assertEqual(code_su, 2)
      self.assertEqual(out_su, "")
      self.assertIn("LOCAL-1", err_su)

  def test_cli_session_audit_file_sanitizes_paths_and_rejects_bad_files(self) -> None:
    """--session-audit-file strips transcript_path and rejects missing or non-object files."""
    with tempfile.TemporaryDirectory() as tmpdir:
      json_path = os.path.join(tmpdir, "history.json")
      md_path = os.path.join(tmpdir, "history.md")
      rec_file = os.path.join(tmpdir, "record.json")
      audit_file = os.path.join(tmpdir, "audit.json")
      bad_audit_file = os.path.join(tmpdir, "bad_audit.json")

      with open(rec_file, "w", encoding="utf-8") as fh:
        json.dump(_sample_gh_record(), fh)
      with open(audit_file, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "total_calls": 3,
                "hit_calls": 2,
                "transcript_path": "/home/secret/.gemini/transcript.jsonl",
            },
            fh,
        )
      with open(bad_audit_file, "w", encoding="utf-8") as fh:
        json.dump(["not", "an", "object"], fh)

      code_ok, out_ok, err_ok = self._run_cli([
          "add",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--record-file",
          rec_file,
          "--session-audit-file",
          audit_file,
      ])
      self.assertEqual(code_ok, 0, err_ok)
      self.assertIn("Added GH-594", out_ok)

      with open(json_path, "r", encoding="utf-8") as fh:
        stored = json.load(fh)
      self.assertNotIn("transcript_path", stored[0]["session_audit"])
      self.assertEqual(stored[0]["session_audit"]["total_calls"], 3)

      code_miss, out_miss, err_miss = self._run_cli([
          "add",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--record-file",
          rec_file,
          "--upsert",
          "--session-audit-file",
          os.path.join(tmpdir, "missing_audit.json"),
      ])
      self.assertEqual(code_miss, 2)
      self.assertEqual(out_miss, "")
      self.assertIn("Session audit file not found", err_miss)

      code_bad, out_bad, err_bad = self._run_cli([
          "add",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--record-file",
          rec_file,
          "--upsert",
          "--session-audit-file",
          bad_audit_file,
      ])
      self.assertEqual(code_bad, 2)
      self.assertEqual(out_bad, "")
      self.assertIn("Session audit file must contain a JSON object", err_bad)

  def test_cli_explicit_flags_require_tests_added_fail_closed(self) -> None:
    """Omitting --tests-added in explicit-flag mode fails closed with exit code 2."""
    with tempfile.TemporaryDirectory() as tmpdir:
      json_path = os.path.join(tmpdir, "history.json")
      md_path = os.path.join(tmpdir, "history.md")
      code, out, err = self._run_cli([
          "add",
          "--history-json",
          json_path,
          "--history-md",
          md_path,
          "--id",
          "LOCAL-2",
          "--title",
          "Missing tests added count",
          "--request",
          "Verify missing tests_added fails closed",
          "--branch",
          "feat/local-2-missing-tests",
          "--subprojects",
          "lib",
          "--started-at",
          "2026-12-21T10:00:00Z",
          "--completed-at",
          "2026-12-21T10:15:00Z",
          "--commit-sha",
          "1234567",
          "--no-closes-issue",
      ])
      self.assertEqual(code, 2)
      self.assertEqual(out, "")
      self.assertIn("tests_added", err)

  def test_cli_rejects_missing_subcommand_and_invalid_query_args(self) -> None:
    """Missing subcommands and contradictory flags fail with exit code 2 and Error: on stderr."""
    bad_vectors = (
        [],
        ["query"],
        ["query", "--ticket", "GH-1", "--stats"],
        ["query", "--recent", "0"],
        ["add", "--record-file", "r.json", "--id", "GH-1"],
    )
    for argv in bad_vectors:
      with self.subTest(argv=argv):
        code, out, err = self._run_cli(argv)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("Error:", err)


class TestHistoryLedgerArchitectureAndMakefile(unittest.TestCase):
  """Verifies SCAR-ARCH-0005/0008 thin-wrapper rules and Makefile wiring (GH-594)."""

  def test_lib_has_no_shebang_and_script_is_thin_wrapper(self) -> None:
    """lib/history_ledger.py omits shebang; scripts/history_ledger.py is a thin wrapper."""
    lib_path = os.path.join(_REPO_ROOT, "lib", "history_ledger.py")
    script_path = os.path.join(_REPO_ROOT, "scripts", "history_ledger.py")

    with open(lib_path, "r", encoding="utf-8") as fh:
      lib_src = fh.read()
    self.assertFalse(lib_src.startswith("#!"), "lib/history_ledger.py must not have a shebang")

    with open(script_path, "r", encoding="utf-8") as fh:
      script_src = fh.read()
    self.assertTrue(script_src.startswith("#!/usr/bin/env python3"))

    tree = ast.parse(script_src, filename=script_path)
    for node in ast.walk(tree):
      if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        self.fail(f"Thin wrapper scripts/history_ledger.py must not define {node.name}")
      if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("scripts"):
        self.fail(f"Thin wrapper must not import peer scripts: {node.module}")

    import scripts.history_ledger as cli_mod

    for sym in (
        "REQUIRED_RECORD_FIELDS",
        "HistoryLedgerCliError",
        "HistoryLedgerScript",
        "add_history_record",
        "format_query_markdown",
        "query_history",
        "render_history_file",
        "render_history_markdown",
        "validate_history_ledger",
        "validate_history_record",
    ):
      self.assertIn(sym, cli_mod.__all__)
      self.assertTrue(hasattr(cli_mod, sym))

  def test_makefile_declares_test_history_ledger_target(self) -> None:
    """Makefile .PHONY, help, and recipe invoke tests/test_history_ledger.py via $(PYTHON)."""
    makefile_path = os.path.join(_REPO_ROOT, "Makefile")
    with open(makefile_path, "r", encoding="utf-8") as fh:
      mk_text = fh.read()

    phony_line = next((ln for ln in mk_text.splitlines() if ln.startswith(".PHONY:")), "")
    self.assertIn("test-history-ledger", phony_line.split())
    self.assertIn("make test-history-ledger", mk_text)
    recipe_match = re.search(r"(?ms)^test-history-ledger:.*?(?=^\S|\Z)", mk_text)
    self.assertIsNotNone(recipe_match)
    recipe = recipe_match.group(0)
    self.assertIn("$(PYTHON)", recipe)
    self.assertIn("test_history_ledger.py", recipe)


class TestWorkflowDocsAndRepositoryLedgerParity(unittest.TestCase):
  """Verifies Target 90 docs use CLI helpers and real repo ledger stays in parity (GH-594)."""

  def test_workflow_docs_mandate_cli_helpers_without_full_file_reads(self) -> None:
    """12_request_history_ledger.md, SKILL.md, and rules/AGENTS.md direct Target 90 through CLI helpers."""
    ledger_doc = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "references", "12_request_history_ledger.md"
    )
    skill_doc = os.path.join(_REPO_ROOT, "skills", "makeflow", "SKILL.md")
    agents_doc = os.path.join(_REPO_ROOT, "rules", "AGENTS.md")

    with open(ledger_doc, "r", encoding="utf-8") as fh:
      ledger_text = fh.read()
    for token in (
        "scripts/history_ledger.py add",
        "scripts/history_ledger.py render",
        "scripts/history_ledger.py query",
        "scripts/history_ledger.py validate",
        "scripts/changelog.py show-unreleased",
        "never read",
    ):
      self.assertIn(token, ledger_text.lower() if token == "never read" else ledger_text)

    with open(skill_doc, "r", encoding="utf-8") as fh:
      skill_text = fh.read()
    self.assertIn("scripts/history_ledger.py add", skill_text)
    self.assertIn("show-unreleased", skill_text)

    with open(agents_doc, "r", encoding="utf-8") as fh:
      agents_text = fh.read()
    self.assertIn("scripts/history_ledger.py add", agents_text)
    self.assertIn("show-unreleased", agents_text)

    # Verify JSON schema example and Markdown table example in 12_request_history_ledger.md match deterministically
    json_match = re.search(r"### JSON Schema \(`history\.json`\)\s+```json\n(.*?)\n```", ledger_text, re.S)
    md_match = re.search(r"### Markdown Table Format \(`history\.md`\).*?```markdown\n(.*?)\n```", ledger_text, re.S)
    self.assertIsNotNone(json_match)
    self.assertIsNotNone(md_match)
    example_records = json.loads(json_match.group(1))
    self.assertEqual(render_history_markdown(example_records), md_match.group(1) + "\n")
    self.assertIn("--issue-url", ledger_text)

  def test_real_repository_ledger_passes_render_check_and_validate(self) -> None:
    """Repository .workflow/history.json and .workflow/history.md pass render --check and validate."""
    repo_json = os.path.join(_REPO_ROOT, ".workflow", "history.json")
    repo_md = os.path.join(_REPO_ROOT, ".workflow", "history.md")

    out_r, err_r = io.StringIO(), io.StringIO()
    code_r = HistoryLedgerScript().execute(
        args=["render", "--check", "--history-json", repo_json, "--history-md", repo_md],
        stdout=out_r,
        stderr=err_r,
    )
    self.assertEqual(code_r, 0, err_r.getvalue())
    self.assertIn("OK:", out_r.getvalue())

    out_v, err_v = io.StringIO(), io.StringIO()
    code_v = HistoryLedgerScript().execute(
        args=["validate", "--history-json", repo_json, "--history-md", repo_md],
        stdout=out_v,
        stderr=err_v,
    )
    self.assertEqual(code_v, 0, err_v.getvalue())
    self.assertIn("OK:", out_v.getvalue())


if __name__ == "__main__":
  unittest.main()

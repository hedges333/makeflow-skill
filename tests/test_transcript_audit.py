#!/usr/bin/env python3
"""Hermetic unit tests for agy transcript workflow_query_scars auditor (GH-365)."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.transcript_audit import (
    AuditTranscriptsScript,
    CitationComparison,
    ScarQueryCall,
    TranscriptAuditReport,
    audit_transcripts,
    compare_scar_citations,
    discover_transcript_files,
    extract_cited_scar_ids,
    extract_scar_query_calls,
    format_audit_report,
)


def _write_text(path: str, content: str) -> None:
  """Write UTF-8 text to disk, creating parent directories as needed."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as handle:
    handle.write(content)


def _write_jsonl(path: str, lines: list) -> None:
  """Write JSON objects or raw strings as newline-delimited lines."""
  rendered = []
  for item in lines:
    if isinstance(item, str):
      rendered.append(item)
    else:
      rendered.append(json.dumps(item))
  _write_text(path, "\n".join(rendered) + "\n")


class TestTranscriptDiscoveryAndExtraction(unittest.TestCase):
  """Tests recursive transcript discovery and workflow_query_scars extraction."""

  def test_discover_transcript_files_finds_nested_transcripts_and_single_file(
      self,
  ) -> None:
    """Finds nested transcript.jsonl files while ignoring transcript_full.jsonl."""
    with tempfile.TemporaryDirectory() as tmpdir:
      t1 = os.path.join(tmpdir, "sess-b", ".system_generated", "logs", "transcript.jsonl")
      t2 = os.path.join(tmpdir, "sess-a", ".system_generated", "logs", "transcript.jsonl")
      full = os.path.join(
          tmpdir, "sess-a", ".system_generated", "logs", "transcript_full.jsonl"
      )
      _write_text(t1, "")
      _write_text(t2, "")
      _write_text(full, "")

      found = discover_transcript_files(tmpdir)
      self.assertEqual(found, [os.path.abspath(t2), os.path.abspath(t1)])
      self.assertEqual(discover_transcript_files(t1), [os.path.abspath(t1)])

      with self.assertRaises(FileNotFoundError):
        discover_transcript_files(os.path.join(tmpdir, "does-not-exist"))

  def test_extract_scar_query_calls_handles_inline_spilled_direct_and_malformed(
      self,
  ) -> None:
    """Extracts call_mcp_tool, direct calls, multi-tool batches, and spilled outputs."""
    with tempfile.TemporaryDirectory() as tmpdir:
      spilled_path = os.path.join(tmpdir, "steps", "4", "output.txt")
      _write_text(
          spilled_path,
          json.dumps({
              "status": "OK",
              "totalResults": 2,
              "scars": [
                  {"id": "SCAR-ARCH-0010", "title": "Preserve Structured Data"},
                  {"id": "SCAR-LOCAL-DATA-0001", "title": "Track Fenced Code"},
              ],
              "alreadyLoaded": [
                  {"id": "SCAR-ARCH-0010", "title": "Duplicate already loaded"},
              ],
          }),
      )

      transcript_path = os.path.join(tmpdir, "logs", "transcript.jsonl")
      inline_zero_hit = json.dumps({
          "status": "OK",
          "totalResults": 0,
          "scars": [],
          "alreadyLoaded": [],
      })
      direct_hit = json.dumps({
          "status": "OK",
          "totalResults": 1,
          "scars": [],
          "alreadyLoaded": [{"id": "SCAR-TEST-0008"}],
      })

      _write_jsonl(
          transcript_path,
          [
              "{not valid json",
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "read_file",
                          "args": {"Path": '"/tmp/foo.py"'},
                      },
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": '"makeflow_makeflow"',
                              "ToolName": '"workflow_query_scars"',
                              "Arguments": json.dumps({
                                  "language": "python",
                                  "query": "BaseScript CLI JSONL",
                                  "limit": 5,
                                  "workflowPhase": "Target 15: archaeology",
                              }),
                          },
                      },
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ServerName": '"makeflow_makeflow"',
                              "ToolName": '"workflow_query_scars"',
                              "Arguments": json.dumps({
                                  "language": "universal",
                                  "query": "structured JSON parser",
                                  "excludeCategories": ["WORKFLOW"],
                                  "limit": 5,
                              }),
                          },
                      },
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Created At: 2026-12-04\nShowing lines 1-5 of 5\n",
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-04T15:27:34-08:00\n"
                      "Completed At: 2026-12-04T15:27:35-08:00\n"
                      + inline_zero_hit
                  ),
              },
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-04T15:27:34-08:00\n"
                      "Completed At: 2026-12-04T15:27:35-08:00\n"
                      f"The output was large and was saved to: file://{spilled_path}"
                  ),
              },
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "workflow_query_scars",
                          "args": {
                              "language": "python",
                              "query": "tempfile",
                          },
                      }
                  ],
              },
              {
                  "step_index": 6,
                  "type": "GENERIC",
                  "content": "Created At: 2026-12-04\n" + direct_hit,
              },
          ],
      )

      calls, malformed = extract_scar_query_calls(transcript_path)
      self.assertEqual(malformed, 1)
      self.assertEqual(len(calls), 3)

      first, second, third = calls
      self.assertIsInstance(first, ScarQueryCall)
      self.assertEqual(first.step_index, 1)
      self.assertEqual(first.arguments["query"], "BaseScript CLI JSONL")
      self.assertEqual(first.arguments["language"], "python")
      self.assertEqual(first.returned_scar_ids, ())
      self.assertEqual(first.total_results, 0)
      self.assertFalse(first.response_missing)

      self.assertEqual(second.arguments["query"], "structured JSON parser")
      self.assertEqual(
          second.returned_scar_ids, ("SCAR-ARCH-0010", "SCAR-LOCAL-DATA-0001")
      )
      self.assertEqual(second.total_results, 2)
      self.assertFalse(second.response_missing)

      self.assertEqual(third.step_index, 5)
      self.assertEqual(third.arguments["query"], "tempfile")
      self.assertEqual(third.returned_scar_ids, ("SCAR-TEST-0008",))
      self.assertEqual(third.total_results, 1)

  def test_extract_falls_back_to_sibling_transcript_full_jsonl_on_truncated_content(
      self,
  ) -> None:
    """Recovers truncated GENERIC JSON from sibling transcript_full.jsonl by step_index."""
    with tempfile.TemporaryDirectory() as tmpdir:
      logs_dir = os.path.join(tmpdir, "sess-1", ".system_generated", "logs")
      transcript_path = os.path.join(logs_dir, "transcript.jsonl")
      full_path = os.path.join(logs_dir, "transcript_full.jsonl")

      full_payload = json.dumps({
          "status": "OK",
          "totalResults": 2,
          "scars": [
              {"id": "SCAR-LOCAL-DATA-0001"},
              {"id": "SCAR-ARCH-0010"},
          ],
          "alreadyLoaded": [],
      })

      _write_jsonl(
          transcript_path,
          [
              {
                  "step_index": 10,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ToolName": '"workflow_query_scars"',
                              "Arguments": json.dumps({"query": "medium hit"}),
                          },
                      },
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ToolName": '"workflow_query_scars"',
                              "Arguments": json.dumps({"query": "missing in full"}),
                          },
                      },
                  ],
              },
              {
                  "step_index": 11,
                  "type": "GENERIC",
                  "truncated_fields": ["content"],
                  "content": (
                      "Created At: 2026-12-04T15:30:08-08:00\n"
                      '{\n  "status": "OK",\n  "totalResults": 2,\n'
                      "<truncated 3200 bytes>\n}"
                  ),
              },
              {
                  "step_index": 12,
                  "type": "GENERIC",
                  "truncated_fields": ["content"],
                  "content": '{\n  "status": "OK",\n<truncated 1000 bytes>',
              },
          ],
      )
      _write_jsonl(
          full_path,
          [
              "{malformed line in full transcript",
              {
                  "step_index": 11,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-04T15:30:08-08:00\n" + full_payload
                  ),
              },
          ],
      )

      calls, malformed = extract_scar_query_calls(transcript_path)
      self.assertEqual(malformed, 0)
      self.assertEqual(len(calls), 2)

      recovered, missing_step = calls
      self.assertFalse(recovered.response_missing)
      self.assertEqual(recovered.total_results, 2)
      self.assertEqual(
          recovered.returned_scar_ids,
          ("SCAR-LOCAL-DATA-0001", "SCAR-ARCH-0010"),
      )

      self.assertTrue(missing_step.response_missing)
      self.assertEqual(missing_step.returned_scar_ids, ())
      self.assertEqual(missing_step.total_results, 0)

      # When no sibling transcript_full.jsonl exists, degrade gracefully.
      no_full_path = os.path.join(tmpdir, "sess-2", "transcript.jsonl")
      _write_jsonl(
          no_full_path,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "workflow_query_scars", "args": {"query": "orphan"}}
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "truncated_fields": ["content"],
                  "content": '{"status": "OK", <truncated>',
              },
          ],
      )
      orphan_calls, _ = extract_scar_query_calls(no_full_path)
      self.assertEqual(len(orphan_calls), 1)
      self.assertTrue(orphan_calls[0].response_missing)


class TestMetricsAggregationAndCitations(unittest.TestCase):
  """Tests hit/zero-hit rates, word count distribution, top scars, and citations."""

  def test_audit_transcripts_computes_rates_word_counts_top_scars_and_citations(
      self,
  ) -> None:
    """Aggregates metrics across transcripts and compares against plan/review docs."""
    with tempfile.TemporaryDirectory() as tmpdir:
      t1 = os.path.join(tmpdir, "s1", ".system_generated", "logs", "transcript.jsonl")
      _write_jsonl(
          t1,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ToolName": '"workflow_query_scars"',
                              "Arguments": json.dumps({
                                  "language": "python",
                                  "query": "BaseScript CLI JSONL",
                              }),
                          },
                      },
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ToolName": '"workflow_query_scars"',
                              "Arguments": json.dumps({
                                  "language": "universal",
                                  "query": "structured JSON",
                              }),
                          },
                      },
                      {
                          "name": "call_mcp_tool",
                          "args": {
                              "ToolName": '"workflow_query_scars"',
                              "Arguments": json.dumps({
                                  "language": "python",
                              }),
                          },
                      },
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": json.dumps({"totalResults": 0, "scars": []}),
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": json.dumps({
                      "totalResults": 2,
                      "scars": [
                          {"id": "SCAR-ARCH-0010"},
                          {"id": "SCAR-LOCAL-DATA-0001"},
                      ],
                  }),
              },
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": json.dumps({
                      "totalResults": 1,
                      "scars": [{"id": "SCAR-ARCH-0010"}],
                  }),
              },
          ],
      )

      plan_path = os.path.join(tmpdir, "20_plan.md")
      _write_text(
          plan_path,
          "# Plan\n- Enforce `SCAR-ARCH-0010` and `SCAR-TEST-0008`.\n",
      )
      review_path = os.path.join(tmpdir, "40_critic_review.md")
      _write_text(
          review_path,
          "# Review\nVerified SCAR-ARCH-0010 only.\n",
      )

      report = audit_transcripts(
          tmpdir,
          plan_path=plan_path,
          review_path=review_path,
          top_n=1,
      )
      self.assertIsInstance(report, TranscriptAuditReport)
      self.assertEqual(report.transcripts_scanned, 1)
      self.assertEqual(report.total_calls, 3)
      self.assertEqual(report.hit_calls, 2)
      self.assertEqual(report.zero_hit_calls, 1)
      self.assertAlmostEqual(report.hit_rate, 2 / 3)
      self.assertAlmostEqual(report.zero_hit_rate, 1 / 3)
      self.assertEqual(len(report.zero_hit_queries), 1)
      self.assertEqual(
          report.zero_hit_queries[0].arguments,
          {"language": "python", "query": "BaseScript CLI JSONL"},
      )
      self.assertEqual(report.query_word_count_distribution, {0: 1, 2: 1, 3: 1})
      self.assertEqual(report.top_returned_scars, (("SCAR-ARCH-0010", 2),))

      self.assertIsNotNone(report.citation_comparison)
      comp = report.citation_comparison
      assert comp is not None
      self.assertIsInstance(comp, CitationComparison)
      self.assertEqual(comp.cited_scar_ids, ("SCAR-ARCH-0010", "SCAR-TEST-0008"))
      self.assertEqual(comp.returned_and_cited, ("SCAR-ARCH-0010",))
      self.assertEqual(comp.returned_not_cited, ("SCAR-LOCAL-DATA-0001",))
      self.assertEqual(comp.cited_not_returned, ("SCAR-TEST-0008",))

      self.assertEqual(
          extract_cited_scar_ids(plan_path),
          ("SCAR-ARCH-0010", "SCAR-TEST-0008"),
      )
      direct_comp = compare_scar_citations(
          ("SCAR-ARCH-0010",), (plan_path,)
      )
      self.assertEqual(direct_comp.cited_not_returned, ("SCAR-TEST-0008",))

  def test_empty_directory_missing_spilled_file_and_fenced_code_blocks(
      self,
  ) -> None:
    """Handles empty dirs, unreadable spilled files, fenced code blocks, and invalid top_n."""
    with tempfile.TemporaryDirectory() as tmpdir:
      empty_dir = os.path.join(tmpdir, "empty")
      os.makedirs(empty_dir, exist_ok=True)
      empty_report = audit_transcripts(empty_dir)
      self.assertEqual(empty_report.transcripts_scanned, 0)
      self.assertEqual(empty_report.total_calls, 0)
      self.assertEqual(empty_report.hit_rate, 0.0)
      self.assertEqual(empty_report.zero_hit_rate, 0.0)

      with self.assertRaises(ValueError):
        audit_transcripts(empty_dir, top_n=0)

      plan_path = os.path.join(tmpdir, "20_plan.md")
      _write_text(
          plan_path,
          (
              "Cited: `SCAR-ARCH-0010`.\n"
              "```markdown\n"
              "Example only: SCAR-DOC-9999\n"
              "```\n"
              "Also cited: SCAR-LOCAL-DATA-0001\n"
          ),
      )
      self.assertEqual(
          extract_cited_scar_ids(plan_path),
          ("SCAR-ARCH-0010", "SCAR-LOCAL-DATA-0001"),
      )

      missing_spill = os.path.join(tmpdir, "missing_output.txt")
      transcript_path = os.path.join(tmpdir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "workflow_query_scars",
                          "args": {"query": "missing"},
                      }
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      f"The output was large and was saved to: file://{missing_spill}"
                  ),
              },
          ],
      )
      report = audit_transcripts(transcript_path)
      self.assertEqual(report.total_calls, 1)
      self.assertEqual(report.missing_response_calls, 1)
      self.assertEqual(report.zero_hit_calls, 0)
      self.assertEqual(report.hit_calls, 0)

  def test_nbo1_and_nbo3_flushes_on_empty_planner_turn_eof_and_bad_step_index(
      self,
  ) -> None:
    """Flushes pending calls on empty PLANNER_RESPONSE and EOF, and guards step_index."""
    with tempfile.TemporaryDirectory() as tmpdir:
      transcript_path = os.path.join(tmpdir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {
                  "step_index": None,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "workflow_query_scars",
                          "args": {"query": "unmatched-before-empty"},
                      }
                  ],
              },
              {
                  "step_index": "bad-index",
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [],
              },
              {
                  "step_index": 7,
                  "type": "GENERIC",
                  "content": json.dumps({"totalResults": 1, "scars": [{"id": "SCAR-ARCH-0010"}]}),
              },
              {
                  "step_index": 8,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "workflow_query_scars",
                          "args": {"query": "truncated-at-eof"},
                      }
                  ],
              },
          ],
      )

      calls, malformed = extract_scar_query_calls(transcript_path)
      self.assertEqual(malformed, 0)
      self.assertEqual(len(calls), 2)
      self.assertEqual(calls[0].step_index, -1)
      self.assertTrue(calls[0].response_missing)
      self.assertEqual(calls[0].returned_scar_ids, ())
      self.assertEqual(calls[1].step_index, 8)
      self.assertTrue(calls[1].response_missing)
      self.assertEqual(calls[1].returned_scar_ids, ())

  def test_nbo2_citation_comparison_matches_padded_and_short_ids_without_namespace_collision(
      self,
  ) -> None:
    """Matches SCAR-ARCH-0010 with SCAR-ARCH-0010 while keeping LOCAL and public namespaces separate."""
    with tempfile.TemporaryDirectory() as tmpdir:
      plan_path = os.path.join(tmpdir, "20_plan.md")
      _write_text(
          plan_path,
          "Enforce `SCAR-ARCH-0010` and `SCAR-DATA-0001`.\n",
      )

      comp = compare_scar_citations(
          ("SCAR-ARCH-0010", "SCAR-LOCAL-DATA-0001"),
          (plan_path,),
      )
      self.assertEqual(comp.cited_scar_ids, ("SCAR-ARCH-0010", "SCAR-DATA-0001"))
      self.assertEqual(comp.returned_and_cited, ("SCAR-ARCH-0010",))
      self.assertEqual(comp.returned_not_cited, ("SCAR-LOCAL-DATA-0001",))
      self.assertEqual(comp.cited_not_returned, ("SCAR-DATA-0001",))


class TestFormattingAndCli(unittest.TestCase):
  """Tests text/JSON report formatting, BaseScript CLI, and thin wrapper."""

  def _build_fixture(self, tmpdir: str) -> tuple:
    """Create a synthetic transcript and plan file inside tmpdir."""
    transcript_path = os.path.join(
        tmpdir, "sess-1", ".system_generated", "logs", "transcript.jsonl"
    )
    _write_jsonl(
        transcript_path,
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {
                        "name": "call_mcp_tool",
                        "args": {
                            "ToolName": '"workflow_query_scars"',
                            "Arguments": json.dumps({
                                "language": "python",
                                "query": "BaseScript CLI",
                            }),
                        },
                    },
                    {
                        "name": "call_mcp_tool",
                        "args": {
                            "ToolName": '"workflow_query_scars"',
                            "Arguments": json.dumps({
                                "language": "universal",
                                "query": "structured JSON",
                            }),
                        },
                    },
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "content": json.dumps({"totalResults": 0, "scars": []}),
            },
            {
                "step_index": 3,
                "type": "GENERIC",
                "content": json.dumps({
                    "totalResults": 1,
                    "scars": [{"id": "SCAR-ARCH-0010"}],
                }),
            },
        ],
    )
    plan_path = os.path.join(tmpdir, "20_plan.md")
    _write_text(plan_path, "Cite `SCAR-ARCH-0010` and `SCAR-TEST-0008`.\n")
    return transcript_path, plan_path

  def test_format_audit_report_and_base_script_cli_modes(self) -> None:
    """Renders text and JSON reports and handles help and error exit codes."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _, plan_path = self._build_fixture(tmpdir)

      report = audit_transcripts(tmpdir, plan_path=plan_path)
      text = format_audit_report(report)
      self.assertIn("Total workflow_query_scars calls: 2", text)
      self.assertIn("Zero-hit calls: 1 (50.0%)", text)
      self.assertIn("BaseScript CLI", text)
      self.assertIn("SCAR-ARCH-0010: 1", text)
      self.assertIn("Cited but not returned: SCAR-TEST-0008", text)

      out_text = io.StringIO()
      err_text = io.StringIO()
      code = AuditTranscriptsScript().execute(
          args=["--path", tmpdir, "--plan", plan_path, "--top", "5"],
          stdout=out_text,
          stderr=err_text,
      )
      self.assertEqual(code, 0)
      self.assertEqual(err_text.getvalue(), "")
      self.assertIn("Total workflow_query_scars calls: 2", out_text.getvalue())

      out_json = io.StringIO()
      err_json = io.StringIO()
      code_json = AuditTranscriptsScript().execute(
          args=["--path", tmpdir, "--plan", plan_path, "--json"],
          stdout=out_json,
          stderr=err_json,
      )
      self.assertEqual(code_json, 0)
      parsed = json.loads(out_json.getvalue())
      self.assertEqual(parsed["total_calls"], 2)
      self.assertEqual(parsed["zero_hit_calls"], 1)
      self.assertEqual(parsed["top_returned_scars"], [{"id": "SCAR-ARCH-0010", "count": 1}])
      self.assertEqual(
          parsed["citation_comparison"],
          {
              "source_paths": [os.path.abspath(plan_path)],
              "cited_scar_ids": ["SCAR-ARCH-0010", "SCAR-TEST-0008"],
              "returned_and_cited": ["SCAR-ARCH-0010"],
              "returned_not_cited": [],
              "cited_not_returned": ["SCAR-TEST-0008"],
          },
      )

      out_err = io.StringIO()
      err_err = io.StringIO()
      code_missing = AuditTranscriptsScript().execute(
          args=["--path", os.path.join(tmpdir, "missing")],
          stdout=out_err,
          stderr=err_err,
      )
      self.assertEqual(code_missing, 1)
      self.assertIn("Error:", err_err.getvalue())

      out_bad = io.StringIO()
      err_bad = io.StringIO()
      code_bad = AuditTranscriptsScript().execute(
          args=["--unknown-flag"],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertEqual(code_bad, 2)
      self.assertIn("Error:", err_bad.getvalue())

      out_help = io.StringIO()
      err_help = io.StringIO()
      code_help = AuditTranscriptsScript().execute(
          args=["--help"],
          stdout=out_help,
          stderr=err_help,
      )
      self.assertEqual(code_help, 0)
      self.assertIn("--path", out_help.getvalue())

  def test_scripts_wrapper_executes_cleanly_via_python_interpreter(self) -> None:
    """Runs scripts/audit_transcripts.py via python3 and parses JSON stdout."""
    with tempfile.TemporaryDirectory() as tmpdir:
      self._build_fixture(tmpdir)
      script_path = os.path.join(REPO_ROOT, "scripts", "audit_transcripts.py")
      proc = subprocess.run(
          [sys.executable, script_path, "--path", tmpdir, "--json"],
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      payload = json.loads(proc.stdout)
      self.assertEqual(payload["total_calls"], 2)
      self.assertEqual(payload["hit_calls"], 1)

  def test_flight_recorder_summary_reports_denials_retries_and_compactions(
      self,
  ) -> None:
    """GH-402: --flight-recorder summarizes PreToolUse denials, repeated retries, and compactions."""
    with tempfile.TemporaryDirectory() as tmpdir:
      transcript_path = os.path.join(tmpdir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {"CommandLine": "git push origin main"},
                      }
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      "BLOCKED: [SCAR-ID: PROC-0102] Pause-gated command at T60 denied."
                  ),
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {"CommandLine": "git push origin main"},
                      }
                  ],
              },
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": (
                      '{"decision": "deny", "reason": "BLOCKED: still at T60"}'
                  ),
              },
              {
                  "step_index": 5,
                  "type": "CONTEXT_COMPACTION",
                  "content": "Conversation compacted.",
              },
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "read_file",
                          "args": {"Path": "/tmp/a.py"},
                      }
                  ],
              },
              {
                  "step_index": 7,
                  "type": "GENERIC",
                  "content": "ok",
              },
          ],
      )

      # Default mode omits flight_recorder for backward compatibility
      default_report = audit_transcripts(tmpdir)
      self.assertIsNone(default_report.flight_recorder)
      self.assertNotIn("flight_recorder", default_report.to_dict())

      # Enabled mode reports exact denials, retries, and compactions
      fr_report = audit_transcripts(tmpdir, include_flight_recorder=True)
      self.assertIsNotNone(fr_report.flight_recorder)
      fr = fr_report.flight_recorder
      self.assertEqual(fr.pre_tool_denials, 2)
      self.assertEqual(fr.repeated_tool_retries, 1)
      self.assertEqual(fr.compaction_events, 1)
      self.assertEqual(fr.retry_clusters[0]["tool_name"], "run_command")
      self.assertEqual(fr.retry_clusters[0]["count"], 2)

      text = format_audit_report(fr_report)
      self.assertIn("Flight-Recorder Summary:", text)
      self.assertIn("PreToolUse denials: 2", text)
      self.assertIn("Repeated tool retry clusters: 1", text)
      self.assertIn("Compaction boundaries: 1", text)

      # CLI --flight-recorder --json emits structured flight_recorder block
      out_json = io.StringIO()
      err_json = io.StringIO()
      code = AuditTranscriptsScript().execute(
          args=["--path", tmpdir, "--flight-recorder", "--json"],
          stdout=out_json,
          stderr=err_json,
      )
      self.assertEqual(code, 0, err_json.getvalue())
      data = json.loads(out_json.getvalue())
      self.assertEqual(data["flight_recorder"]["pre_tool_denials"], 2)
      self.assertEqual(data["flight_recorder"]["repeated_tool_retries"], 1)
      self.assertEqual(data["flight_recorder"]["compaction_events"], 1)

  def test_flight_recorder_ignores_read_file_scar_mentions_and_handles_step_zero(
      self,
  ) -> None:
    """GH-402 NBO-1: read_file outputs mentioning [SCAR-ID:] do not inflate pre_tool_denials and step 0 is preserved."""
    with tempfile.TemporaryDirectory() as tmpdir:
      transcript_path = os.path.join(tmpdir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {
                  "step_index": 0,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "read_file", "args": {"Path": "lib/reflex.py"}}
                  ],
              },
              {
                  "step_index": 0,
                  "type": "GENERIC",
                  "content": "Showing lines 1-5: [SCAR-ID: ARCH-0006] docs text",
              },
              {
                  "step_index": 0,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "git push"}}
                  ],
              },
              {
                  "step_index": 0,
                  "type": "GENERIC",
                  "content": "BLOCKED: [SCAR-ID: PROC-0102] denied at T60",
              },
          ],
      )
      report = audit_transcripts(tmpdir, include_flight_recorder=True)
      fr = report.flight_recorder
      self.assertIsNotNone(fr)
      self.assertEqual(fr.pre_tool_denials, 1)
      self.assertEqual(fr.denial_details[0]["tool_name"], "run_command")
      self.assertEqual(fr.denial_details[0]["step_index"], 0)

  def test_flight_recorder_denial_classification_distinguishes_hook_denials_from_executed_commands(
      self,
  ) -> None:
    """GH-419: Counts real PreToolUse hook denials and excludes executed run_command reflex/test output."""
    with tempfile.TemporaryDirectory() as tmpdir:
      transcript_path = os.path.join(tmpdir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              # 1. Executed run_command exit code 2 emitting Make gate Vector 4 reflex (NOT a PreToolUse denial)
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "make check-plan"}}
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-08T10:00:00-08:00\n"
                      "Completed At: 2026-12-08T10:00:01-08:00\n"
                      "Command exited with code 2.\n\n"
                      "Command output:\n"
                      "================================================================================\n"
                      "[SCAR-ID: PROC-0160] INVALID_PLAN_SPEC\n"
                      "--------------------------------------------------------------------------------\n"
                      "TRIGGER (THIS):  Missing required heading.\n"
                  ),
              },
              # 2. Executed run_command running unit tests whose stdout mentions denial strings (NOT a PreToolUse denial)
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "python3 -m unittest tests/test_pre_tool_guard.py"}}
                  ],
              },
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": (
                      "Command exited with code 0.\n\n"
                      "Command output:\n"
                      "tool call denied by pre-tool hook: BLOCKED: [SCAR-ID: PROC-0102]\n"
                      '{"decision": "deny", "reason": "test output"}\n'
                  ),
              },
              # 3. Executed run_command raw reflex without Command exited header (NOT a PreToolUse denial)
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "python3 scripts/emit_reflex.py"}}
                  ],
              },
              {
                  "step_index": 6,
                  "type": "GENERIC",
                  "content": (
                      "================================================================================\n"
                      "[SCAR-ID: ARCH-0006] TEST_REFLEX\n"
                      "TRIGGER (THIS):  Emitted from executed command.\n"
                  ),
              },
              # 4. Passive read_file whose content starts with BLOCKED: (NOT a PreToolUse denial)
              {
                  "step_index": 7,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "read_file", "args": {"Path": "docs/example.md"}}
                  ],
              },
              {
                  "step_index": 8,
                  "type": "GENERIC",
                  "content": "BLOCKED: example doc text mentioning [SCAR-ID: PROC-0102]",
              },
              # 5. Real PreToolUse hook denial wrapped by Antigravity runtime with timestamp headers (IS a denial)
              {
                  "step_index": 9,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "git push origin main"}}
                  ],
              },
              {
                  "step_index": 10,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-08T10:01:00-08:00\n"
                      "Completed At: 2026-12-08T10:01:00-08:00\n"
                      "tool call denied by pre-tool hook: BLOCKED: [SCAR-ID: PROC-0102] Pause gate T60.\n"
                  ),
              },
              # 6. Real PreToolUse hook denial on read_file (SCAR-PROC-0124 harness boundary) (IS a denial)
              {
                  "step_index": 11,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "read_file", "args": {"Path": ".workflow/state/gate_entry.json"}}
                  ],
              },
              {
                  "step_index": 12,
                  "type": "GENERIC",
                  "content": (
                      "Error: tool call denied by pre-tool hook: "
                      "[SCAR-ID: PROC-0124] Harness internals are off-limits."
                  ),
              },
              # 7. Real PreToolUse JSON deny with timestamp headers (IS a denial)
              {
                  "step_index": 13,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "write_file", "args": {"Path": ".workflow/state/approvals.json"}}
                  ],
              },
              {
                  "step_index": 14,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-08T10:02:00-08:00\n"
                      '{"decision": "deny", "reason": "Protected state file."}'
                  ),
              },
          ],
      )

      report = audit_transcripts(transcript_path, include_flight_recorder=True)
      fr = report.flight_recorder
      self.assertIsNotNone(fr)
      assert fr is not None
      self.assertEqual(fr.pre_tool_denials, 3)
      self.assertEqual(
          [d["step_index"] for d in fr.denial_details],
          [10, 12, 14],
      )
      self.assertEqual(
          [d["tool_name"] for d in fr.denial_details],
          ["run_command", "read_file", "write_file"],
      )


class TestActiveSessionResolutionAndScopedAudit(unittest.TestCase):
  """Tests active-session transcript resolution and Target 90 scoped audit helpers (GH-419)."""

  def test_resolve_active_session_transcript_precedence_and_no_brain_scan(
      self,
  ) -> None:
    """GH-419: Resolves explicit path, gate_entry, compaction_cursor, or env without scanning brain dir."""
    from lib.transcript_audit import resolve_active_session_transcript

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)

      sess_a_dir = os.path.join(tmpdir, "brain", "sess-a")
      sess_a_log = os.path.join(
          sess_a_dir, ".system_generated", "logs", "transcript.jsonl"
      )
      sess_b_log = os.path.join(
          tmpdir, "brain", "sess-b", ".system_generated", "logs", "transcript.jsonl"
      )
      sess_c_log = os.path.join(
          tmpdir, "brain", "sess-c", ".system_generated", "logs", "transcript.jsonl"
      )
      _write_text(sess_a_log, "")
      _write_text(sess_b_log, "")
      _write_text(sess_c_log, "")

      # Empty state + empty env returns empty string (never scans brain dir)
      self.assertEqual(
          resolve_active_session_transcript(state_dir, env={}),
          "",
      )

      # Env fallback works when no state JSON exists
      self.assertEqual(
          resolve_active_session_transcript(
              state_dir, env={"MAKEFLOW_TRANSCRIPT_PATH": sess_c_log}
          ),
          os.path.abspath(sess_c_log),
      )

      # compaction_cursor.json picks highest lastCompactionStep over env
      _write_text(
          os.path.join(state_dir, "compaction_cursor.json"),
          json.dumps({
              "conversations": {
                  "conv-old": {
                      "lastCompactionStep": 10,
                      "transcriptPath": sess_c_log,
                  },
                  "conv-new": {
                      "lastCompactionStep": 42,
                      "transcriptPath": sess_b_log,
                  },
              }
          }),
      )
      self.assertEqual(
          resolve_active_session_transcript(
              state_dir, env={"MAKEFLOW_TRANSCRIPT_PATH": sess_c_log}
          ),
          os.path.abspath(sess_b_log),
      )

      # gate_entry.json takes precedence over compaction_cursor.json
      _write_text(
          os.path.join(state_dir, "gate_entry.json"),
          json.dumps({"gate": "T90", "transcriptPath": sess_a_log}),
      )
      self.assertEqual(
          resolve_active_session_transcript(state_dir, env={}),
          os.path.abspath(sess_a_log),
      )

      # Explicit path (file or session dir) takes precedence over gate_entry.json
      self.assertEqual(
          resolve_active_session_transcript(
              state_dir, explicit_path=sess_b_log, env={}
          ),
          os.path.abspath(sess_b_log),
      )
      self.assertEqual(
          resolve_active_session_transcript(
              state_dir, explicit_path=sess_a_dir, env={}
          ),
          os.path.abspath(sess_a_log),
      )

      # Missing explicit path returns "" without silently falling back to another session
      self.assertEqual(
          resolve_active_session_transcript(
              state_dir,
              explicit_path=os.path.join(tmpdir, "does-not-exist.jsonl"),
              env={},
          ),
          "",
      )

  def test_audit_active_session_scopes_to_current_transcript_with_plan_and_review(
      self,
  ) -> None:
    """GH-419: Audits only active session transcript with 20_plan.md, optional 40_critic_review.md, and flight-recorder."""
    from lib.transcript_audit import (
        audit_active_session,
        build_session_audit_summary,
        format_session_audit_summary,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)

      # Sibling unrelated session that MUST NOT be scanned
      other_log = os.path.join(
          tmpdir, "brain", "other", ".system_generated", "logs", "transcript.jsonl"
      )
      _write_jsonl(
          other_log,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "workflow_query_scars",
                          "args": {"query": "other-session"},
                      }
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": json.dumps({
                      "totalResults": 1,
                      "scars": [{"id": "SCAR-OTHER-9999"}],
                  }),
              },
          ],
      )

      # Active session transcript
      active_log = os.path.join(
          tmpdir, "brain", "active", ".system_generated", "logs", "transcript.jsonl"
      )
      _write_jsonl(
          active_log,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {
                          "name": "workflow_query_scars",
                          "args": {"language": "universal", "query": "wire"},
                      }
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": json.dumps({
                      "totalResults": 2,
                      "scars": [
                          {"id": "SCAR-WIRE-0001"},
                          {"id": "SCAR-LOCAL-DATA-0001"},
                      ],
                  }),
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "git push"}}
                  ],
              },
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": "tool call denied by pre-tool hook: BLOCKED: T60 gate.",
              },
          ],
      )
      _write_text(
          os.path.join(state_dir, "gate_entry.json"),
          json.dumps({"gate": "T90", "transcriptPath": active_log}),
      )
      _write_text(
          os.path.join(state_dir, "20_plan.md"),
          "# Plan\nCarry forward `SCAR-WIRE-0001` and `SCAR-ARCH-0008`.\n",
      )
      _write_text(
          os.path.join(state_dir, "40_critic_review.md"),
          "# Review\nVerified `SCAR-WIRE-0001`.\n",
      )

      report = audit_active_session(state_dir, env={})
      self.assertIsNotNone(report)
      assert report is not None
      self.assertEqual(report.transcripts_scanned, 1)
      self.assertEqual(report.total_calls, 1)
      self.assertIsNotNone(report.citation_comparison)
      assert report.citation_comparison is not None
      self.assertEqual(
          report.citation_comparison.returned_and_cited, ("SCAR-WIRE-0001",)
      )
      self.assertEqual(
          report.citation_comparison.returned_not_cited, ("SCAR-LOCAL-DATA-0001",)
      )
      self.assertEqual(
          report.citation_comparison.cited_not_returned, ("SCAR-ARCH-0008",)
      )
      self.assertIsNotNone(report.flight_recorder)
      assert report.flight_recorder is not None
      self.assertEqual(report.flight_recorder.pre_tool_denials, 1)

      full_summary = build_session_audit_summary(report, include_path=True)
      self.assertEqual(full_summary["transcript_path"], os.path.abspath(active_log))
      self.assertEqual(full_summary["total_calls"], 1)
      self.assertEqual(
          full_summary["citation_comparison"]["returned_and_cited"],
          ["SCAR-WIRE-0001"],
      )
      self.assertEqual(full_summary["flight_recorder"]["pre_tool_denials"], 1)

      portable_summary = build_session_audit_summary(report, include_path=False)
      self.assertNotIn("transcript_path", portable_summary)
      self.assertNotIn("source_paths", portable_summary["citation_comparison"])

      brief = format_session_audit_summary(full_summary)
      self.assertIn("Session audit:", brief)
      self.assertIn("calls=1", brief)
      self.assertIn("denials=1", brief)

      # Works cleanly when 40_critic_review.md is absent (plan only)
      os.unlink(os.path.join(state_dir, "40_critic_review.md"))
      plan_only = audit_active_session(state_dir, env={})
      self.assertIsNotNone(plan_only)
      assert plan_only is not None
      assert plan_only.citation_comparison is not None
      self.assertEqual(len(plan_only.citation_comparison.source_paths), 1)

      # Returns None cleanly when no active session transcript exists
      os.unlink(os.path.join(state_dir, "gate_entry.json"))
      self.assertIsNone(audit_active_session(state_dir, env={}))


if __name__ == "__main__":
  unittest.main()

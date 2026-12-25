#!/usr/bin/env python3
"""Hermetic unit tests for SCAR-TOOL-0025 PreToolUse multi-agent fan-out guard (GH-658, SCAR-TEST-0008).

Tests cover:
1. Summary formatting for run_workflow and swarm arguments (including non-finite and bool guards).
2. Two-stage fail-closed confirmation checks on every run_workflow and swarm invocation.
3. Rejection of unrelated ask_question prompts (BDD mode, SemVer release, scar triage, cross-tool).
4. Rejection of declined, ambiguous, interrogative, denied, and prior-turn confirmations.
5. Acceptance of completed operator-approved ask_question confirmations in the current turn.
6. Fail-closed force_ask behavior when transcriptPath is missing, empty, or unreadable.
"""

import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


def _write_transcript(path: str, steps: list) -> None:
  """Writes JSONL transcript steps to path with UTF-8 encoding."""
  with open(path, "w", encoding="utf-8") as fh:
    for step in steps:
      fh.write(json.dumps(step) + "\n")


class TestFanoutGuardCore(unittest.TestCase):
  """Unit tests for lib/guards/fanout_guard.py classification and formatting."""

  def test_summarize_fanout_args_handles_workflow_swarm_and_edge_types(self):
    """Formats concise summaries for run_workflow and swarm while rejecting bool and NaN counts."""
    from lib.guards.fanout_guard import summarize_fanout_args

    wf_summary = summarize_fanout_args(
        "run_workflow",
        {
            "Description": "Fan out across 12 modules to audit docstrings",
            "ScriptPath": "/tmp/work/audit_docs.py",
        },
    )
    self.assertIn("run_workflow", wf_summary)
    self.assertIn("audit_docs.py", wf_summary)
    self.assertIn("Fan out across 12 modules", wf_summary)

    swarm_summary = summarize_fanout_args(
        "swarm",
        {
            "action": "add",
            "name": "auditor",
            "n": 4,
            "model": "flash",
        },
    )
    self.assertIn("swarm", swarm_summary)
    self.assertIn("action=add", swarm_summary)
    self.assertIn("name=auditor", swarm_summary)
    self.assertIn("n=4", swarm_summary)
    self.assertIn("model=flash", swarm_summary)

    swarm_tasks_summary = summarize_fanout_args(
        "swarm",
        {
            "action": "add",
            "name": "shard",
            "tasks": ["a.py", "b.py", "c.py"],
        },
    )
    self.assertIn("tasks=3", swarm_tasks_summary)

    # Booleans and non-finite floats must not appear as valid worker counts (SCAR-LANG-PYTHON-MATH-0001)
    for bad_n in (True, False, float("nan"), float("inf"), -2, 0):
      bad_summary = summarize_fanout_args(
          "swarm", {"action": "add", "name": "w", "n": bad_n}
      )
      self.assertNotIn(" n=", bad_summary)

    self.assertEqual(summarize_fanout_args("run_workflow", None), "run_workflow")

  def test_missing_confirmation_in_current_turn_denies_with_scar_tool_0025_reflex(
      self,
  ):
    """Denies run_workflow and swarm lacking completed current-turn ask_question confirmation."""
    from lib.guards.fanout_guard import (
        VIOLATION_CODE,
        evaluate_fanout_safety,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      transcript_path = os.path.join(tmp_dir, "transcript.jsonl")
      _write_transcript(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Fix GH-586."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Running parallel workers now.",
                  "tool_calls": [],
              },
          ],
      )

      for tool_name, tool_args in (
          ("run_workflow", {"Description": "Audit 20 files in parallel"}),
          ("swarm", {"action": "add", "name": "worker", "n": 6, "model": "pro"}),
          ("swarm", {"action": "status"}),
      ):
        with self.subTest(tool_name=tool_name, tool_args=tool_args):
          dec, reason = evaluate_fanout_safety(
              tool_name, tool_args, transcript_path=transcript_path
          )
          self.assertEqual(dec, "deny")
          self.assertIn("[SCAR-ID: TOOL-0025]", reason)
          self.assertIn(VIOLATION_CODE, reason)
          self.assertIn(tool_name, reason)
          for required_hint in (
              "worker count",
              "model tier",
              "token",
              "single-session",
              "ask_question",
              "SCAR-HCI-0008",
          ):
            self.assertIn(
                required_hint.lower(),
                reason.lower(),
                f"Reflex missing '{required_hint}': {reason}",
            )

  def test_unrelated_ask_question_calls_never_satisfy_fanout_approval(self):
    """Rejects BDD mode, SemVer release, scar triage, and cross-tool ask_question calls."""
    from lib.guards.fanout_guard import (
        VIOLATION_CODE,
        evaluate_fanout_safety,
    )

    unrelated_prompts = [
        (
            "bdd_mode",
            "run_workflow",
            {
                "questions": [
                    {
                        "question": "Which BDD mode should we use for this workflow?",
                        "options": ["adaptive", "full_gherkin", "planning_only"],
                    }
                ]
            },
            "A1: adaptive",
        ),
        (
            "semver_release",
            "run_workflow",
            {
                "questions": [
                    {
                        "question": "Should we cut a SemVer release after run_workflow?",
                        "options": ["Unreleased", "patch", "minor", "major"],
                    }
                ]
            },
            "A1: Unreleased",
        ),
        (
            "scar_triage",
            "swarm",
            {
                "questions": [
                    {
                        "question": "How should we classify this swarm regret signal?",
                        "options": [
                            "Save scar to project-local",
                            "Dismiss (Axis 1 one-off AI slip)",
                        ],
                    }
                ]
            },
            "A1: Save scar to project-local",
        ),
        (
            "storage_tier",
            "run_workflow",
            {
                "questions": [
                    {
                        "question": "Where should Makeflow store the run_workflow scar?",
                        "options": ["project-local", "user-wide", "custom"],
                    }
                ]
            },
            "A1: project-local",
        ),
        (
            "cross_tool_workflow_for_swarm",
            "swarm",
            {
                "questions": [
                    {
                        "question": "Approve run_workflow with 3 flash workers?",
                        "options": [
                            "Approve run_workflow (3 flash workers)",
                            "Decline (stay in single session)",
                        ],
                    }
                ]
            },
            "A1: Approve run_workflow (3 flash workers)",
        ),
        (
            "cross_tool_swarm_for_workflow",
            "run_workflow",
            {
                "questions": [
                    {
                        "question": "Approve launching swarm with 2 workers?",
                        "options": [
                            "Approve swarm (2 workers)",
                            "Decline (stay in single session)",
                        ],
                    }
                ]
            },
            "A1: Approve swarm (2 workers)",
        ),
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
      for label, target_tool, ask_args, answer_text in unrelated_prompts:
        with self.subTest(label=label, target_tool=target_tool):
          transcript_path = os.path.join(tmp_dir, f"{label}.jsonl")
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Proceed."},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "Options explained in chat.",
                      "tool_calls": [{"name": "ask_question", "args": ask_args}],
                  },
                  {"step_index": 3, "type": "GENERIC", "content": answer_text},
              ],
          )
          dec, reason = evaluate_fanout_safety(
              target_tool, {"Description": "Test fan-out"}, transcript_path=transcript_path
          )
          self.assertEqual(dec, "deny", f"{label} must stay denied: {reason}")
          self.assertIn("[SCAR-ID: TOOL-0025]", reason)
          self.assertIn(VIOLATION_CODE, reason)

  def test_declined_ambiguous_denied_and_prior_turn_confirmations_stay_denied(
      self,
  ):
    """Denies declined, ambiguous, interrogative, hook-denied, and prior-turn approvals."""
    from lib.guards.fanout_guard import (
        VIOLATION_CODE,
        evaluate_fanout_safety,
    )

    fanout_ask_args = {
        "questions": [
            {
                "question": "Approve run_workflow with 4 flash workers?",
                "options": [
                    "Approve run_workflow (4 flash workers)",
                    "Decline (stay in single session)",
                ],
            }
        ]
    }

    declined_or_ambiguous_answers = [
        "A1: Decline (stay in single session)",
        "A1: No, stay sequential",
        "A1: Cancel fan-out",
        "A1: Reject and handle directly in this session",
        "A1: Do not launch run_workflow",
        "A1: Skip fan-out",
        "Q1: Approve run_workflow with 4 flash workers?\nA1: Decline (stay in single session)",
        'User has answered your questions: "Approve run_workflow?"="Decline"',
        "A1: How many tokens will that cost?",
        "A1: Maybe later",
        "BLOCKED: [SCAR-ID: HCI-0008] ask_question denied",
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
      for idx, answer in enumerate(declined_or_ambiguous_answers):
        with self.subTest(answer=answer):
          transcript_path = os.path.join(tmp_dir, f"decline_{idx}.jsonl")
          _write_transcript(
              transcript_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Go."},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "Disclosing run_workflow worker count, model, cost, alternative.",
                      "tool_calls": [
                          {"name": "ask_question", "args": fanout_ask_args}
                      ],
                  },
                  {"step_index": 3, "type": "GENERIC", "content": answer},
              ],
          )
          dec, reason = evaluate_fanout_safety(
              "run_workflow",
              {"Description": "Parallel scan"},
              transcript_path=transcript_path,
          )
          self.assertEqual(dec, "deny", f"Answer {answer!r} must deny")
          self.assertIn("[SCAR-ID: TOOL-0025]", reason)
          self.assertIn(VIOLATION_CODE, reason)

      # Prior-turn approval must NOT carry over after a new human USER_INPUT turn
      stale_path = os.path.join(tmp_dir, "stale_turn.jsonl")
      _write_transcript(
          stale_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Turn 1"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Disclosing run_workflow details.",
                  "tool_calls": [
                      {"name": "ask_question", "args": fanout_ask_args}
                  ],
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "A1: Approve run_workflow (4 flash workers)",
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Done with Turn 1.",
                  "tool_calls": [
                      {"name": "run_workflow", "args": {"Description": "Turn 1"}}
                  ],
              },
              {"step_index": 5, "type": "USER_INPUT", "content": "Now do Turn 2"},
          ],
      )
      dec_stale, reason_stale = evaluate_fanout_safety(
          "run_workflow",
          {"Description": "Turn 2 fan-out"},
          transcript_path=stale_path,
      )
      self.assertEqual(dec_stale, "deny")
      self.assertIn(VIOLATION_CODE, reason_stale)

      # Approved then later declined in the same turn -> latest wins (deny)
      revoked_path = os.path.join(tmp_dir, "revoked.jsonl")
      _write_transcript(
          revoked_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Go."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Disclosing run_workflow.",
                  "tool_calls": [
                      {"name": "ask_question", "args": fanout_ask_args}
                  ],
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "A1: Approve run_workflow (4 flash workers)",
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Need 20 workers instead.",
                  "tool_calls": [
                      {"name": "ask_question", "args": fanout_ask_args}
                  ],
              },
              {
                  "step_index": 5,
                  "type": "GENERIC",
                  "content": "A1: Decline (stay in single session)",
              },
          ],
      )
      dec_rev, reason_rev = evaluate_fanout_safety(
          "run_workflow",
          {"Description": "20-worker scan"},
          transcript_path=revoked_path,
      )
      self.assertEqual(dec_rev, "deny")
      self.assertIn(VIOLATION_CODE, reason_rev)

  def test_approved_fanout_ask_question_in_current_turn_allows_execution(self):
    """Allows run_workflow and swarm after matching approved ask_question in current turn."""
    from lib.guards.fanout_guard import evaluate_fanout_safety

    cases = [
        (
            "generic_workflow",
            "run_workflow",
            {"Description": "Audit 4 modules"},
            [
                {"step_index": 1, "type": "USER_INPUT", "content": "Audit modules."},
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "content": "Disclosing run_workflow: 4 flash workers, ~4x token cost, vs single session.",
                    "tool_calls": [
                        {
                            "name": "ask_question",
                            "args": {
                                "questions": [
                                    {
                                        "question": "Approve run_workflow with 4 flash workers?",
                                        "options": [
                                            "Approve run_workflow (4 flash workers)",
                                            "Decline (stay in single session)",
                                        ],
                                    }
                                ]
                            },
                        }
                    ],
                },
                {
                    "step_index": 3,
                    "type": "GENERIC",
                    "content": "A1: Approve run_workflow (4 flash workers)",
                },
            ],
        ),
        (
            "tool_result_swarm_opencode",
            "swarm",
            {"action": "add", "name": "worker", "n": 3, "model": "flash"},
            [
                {"step_index": 1, "type": "USER_INPUT", "content": "Split work."},
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "content": "Disclosing swarm: 3 flash workers, cost, single-session alternative.",
                    "tool_calls": [
                        {
                            "name": "question",
                            "args": {
                                "questions": [
                                    {
                                        "question": "Confirm launching swarm with 3 flash workers?",
                                        "options": [
                                            {"label": "Approve swarm", "description": "Spawn 3 workers"},
                                            {"label": "Decline", "description": "Stay single session"},
                                        ],
                                    }
                                ]
                            },
                        }
                    ],
                },
                {
                    "step_index": 3,
                    "type": "TOOL_RESULT",
                    "content": 'User has answered your questions: "Confirm launching swarm with 3 flash workers?"="Approve swarm"',
                },
            ],
        ),
        (
            "paired_user_input_reply",
            "swarm",
            {"action": "title", "title": "Docs audit"},
            [
                {"step_index": 1, "type": "USER_INPUT", "content": "Audit docs."},
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "content": "Disclosing swarm details.",
                    "tool_calls": [
                        {
                            "name": "ask_question",
                            "args": {
                                "questions": [
                                    {
                                        "question": "Approve swarm for docs audit?",
                                        "options": [
                                            "Yes, approve swarm",
                                            "No, stay in single session",
                                        ],
                                    }
                                ]
                            },
                        }
                    ],
                },
                {
                    "step_index": 3,
                    "type": "USER_INPUT",
                    "content": "Yes, approve swarm",
                },
            ],
        ),
        (
            "system_reminder_between_approval_and_call",
            "run_workflow",
            {"Description": "Run 2 workers"},
            [
                {"step_index": 1, "type": "USER_INPUT", "content": "Proceed."},
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "content": "Disclosing run_workflow details.",
                    "tool_calls": [
                        {
                            "name": "ask_question",
                            "args": {
                                "questions": [
                                    {
                                        "question": "Approve run_workflow (2 workers)?",
                                        "options": ["Approve", "Decline"],
                                    }
                                ]
                            },
                        }
                    ],
                },
                {"step_index": 3, "type": "GENERIC", "content": "A1: Approve"},
                {
                    "step_index": 4,
                    "type": "USER_INPUT",
                    "source": "SYSTEM",
                    "content": "Reminder: follow plan.",
                },
            ],
        ),
        (
            "declined_then_revised_approved_latest_wins",
            "run_workflow",
            {"Description": "Revised 2-worker workflow"},
            [
                {"step_index": 1, "type": "USER_INPUT", "content": "Proceed."},
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "content": "Proposing 20 pro workers.",
                    "tool_calls": [
                        {
                            "name": "ask_question",
                            "args": {
                                "questions": [
                                    {
                                        "question": "Approve run_workflow (20 pro workers)?",
                                        "options": ["Approve", "Decline"],
                                    }
                                ]
                            },
                        }
                    ],
                },
                {"step_index": 3, "type": "GENERIC", "content": "A1: Decline"},
                {
                    "step_index": 4,
                    "type": "PLANNER_RESPONSE",
                    "content": "Proposing 2 flash workers instead.",
                    "tool_calls": [
                        {
                            "name": "ask_question",
                            "args": {
                                "questions": [
                                    {
                                        "question": "Approve run_workflow (2 flash workers)?",
                                        "options": ["Approve", "Decline"],
                                    }
                                ]
                            },
                        }
                    ],
                },
                {"step_index": 5, "type": "GENERIC", "content": "A1: Approve"},
            ],
        ),
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
      for label, tool_name, tool_args, steps in cases:
        with self.subTest(label=label):
          transcript_path = os.path.join(tmp_dir, f"{label}.jsonl")
          _write_transcript(transcript_path, steps)
          dec, reason = evaluate_fanout_safety(
              tool_name, tool_args, transcript_path=transcript_path
          )
          self.assertEqual(dec, "allow", f"{label} expected allow, got {dec}: {reason}")
          self.assertEqual(reason, "")

  def test_missing_empty_or_unreadable_transcript_fails_closed_to_force_ask(self):
    """Fails closed to force_ask when transcriptPath is missing, nonexistent, empty, or invalid."""
    from lib.guards.fanout_guard import evaluate_fanout_safety

    with tempfile.TemporaryDirectory() as tmp_dir:
      empty_file = os.path.join(tmp_dir, "empty.jsonl")
      with open(empty_file, "w", encoding="utf-8") as fh:
        fh.write("")

      corrupt_file = os.path.join(tmp_dir, "corrupt.jsonl")
      with open(corrupt_file, "w", encoding="utf-8") as fh:
        fh.write("{not valid json\n")

      nonexistent_file = os.path.join(tmp_dir, "does_not_exist.jsonl")

      for bad_path in ("", nonexistent_file, empty_file, corrupt_file, tmp_dir):
        for tool_name in ("run_workflow", "swarm"):
          with self.subTest(bad_path=bad_path, tool_name=tool_name):
            dec, reason = evaluate_fanout_safety(
                tool_name,
                {"action": "add", "name": "w", "n": 4}
                if tool_name == "swarm"
                else {"Description": "Parallel scan"},
                transcript_path=bad_path,
            )
            self.assertEqual(dec, "force_ask")
            self.assertIn("SCAR-TOOL-0025", reason)
            self.assertIn(tool_name, reason)

  def test_multi_question_json_answers_slot_pairing_and_non_confirmation_rejection(
      self,
  ):
    """Handles multi-question responses, JSON answers, slot pairing, and non-confirmation questions."""
    from lib.guards.fanout_guard import (
        VIOLATION_CODE,
        evaluate_fanout_safety,
        is_fanout_ask_question_call,
    )

    # Non-confirmation architectural question mentioning swarm must NOT match
    arch_q = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": "How should we structure the swarm guard module?",
                    "options": ["Option A: dataclass", "Option B: named tuple"],
                }
            ]
        },
    }
    self.assertFalse(is_fanout_ask_question_call(arch_q, target_tool="swarm"))

    with tempfile.TemporaryDirectory() as tmp_dir:
      # Multi-question: Q1 approves run_workflow while Q2 answers No
      multi_q_path = os.path.join(tmp_dir, "multi_q.jsonl")
      _write_transcript(
          multi_q_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Run audit."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Disclosing run_workflow details and doc update.",
                  "tool_calls": [
                      {"name": "read_file", "args": {"Path": "README.md"}},
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Approve run_workflow (3 flash workers)?",
                                      "options": ["Approve run_workflow", "Decline"],
                                  },
                                  {
                                      "question": "Also update changelog now?",
                                      "options": ["Yes", "No"],
                                  },
                              ]
                          },
                      },
                  ],
              },
              {"step_index": 3, "type": "GENERIC", "content": "README content"},
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": "A1: Approve run_workflow\nA2: No",
              },
          ],
      )
      dec_mq, reason_mq = evaluate_fanout_safety(
          "run_workflow",
          {"Description": "Audit 3 modules"},
          transcript_path=multi_q_path,
      )
      self.assertEqual(dec_mq, "allow", reason_mq)

      # Structured JSON answers payload
      json_ans_path = os.path.join(tmp_dir, "json_ans.jsonl")
      _write_transcript(
          json_ans_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Launch swarm."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Disclosing swarm cost.",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Approve swarm with 2 flash workers?",
                                      "options": ["Approve swarm", "Decline"],
                                  }
                              ]
                          },
                      }
                  ],
              },
              {
                  "step_index": 3,
                  "type": "TOOL_RESULT",
                  "content": json.dumps(
                      {"answers": [{"answer": "Approve swarm"}]}
                  ),
              },
          ],
      )
      dec_js, reason_js = evaluate_fanout_safety(
          "swarm", {"action": "add", "name": "w", "n": 2}, transcript_path=json_ans_path
      )
      self.assertEqual(dec_js, "allow", reason_js)

      # Non-confirmation architectural question about swarm stays denied
      arch_path = os.path.join(tmp_dir, "arch_q.jsonl")
      _write_transcript(
          arch_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Design guard."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Comparing dataclass vs namedtuple.",
                  "tool_calls": [arch_q],
              },
              {"step_index": 3, "type": "GENERIC", "content": "A1: Option A: dataclass"},
          ],
      )
      dec_arch, reason_arch = evaluate_fanout_safety(
          "swarm", {"action": "add", "name": "w", "n": 2}, transcript_path=arch_path
      )
      self.assertEqual(dec_arch, "deny")
      self.assertIn(VIOLATION_CODE, reason_arch)

  def test_blocker1_fail_closed_on_unanswered_multi_question_and_q_echoes(self):
    """BLOCKER-1: Unanswered/blank fan-out Q2, JSON fallbacks, and Q1-only echoes must deny."""
    from lib.guards.fanout_guard import (
        VIOLATION_CODE,
        evaluate_fanout_safety,
    )

    multi_q_args = {
        "questions": [
            {
                "question": "Should we update docs?",
                "options": ["Yes", "No"],
            },
            {
                "question": "Approve run_workflow with 4 flash workers?",
                "options": ["Approve run_workflow", "Decline (stay in single session)"],
            },
        ]
    }
    single_q_args = {
        "questions": [
            {
                "question": "Approve run_workflow with 4 flash workers?",
                "options": ["Approve run_workflow", "Decline (stay in single session)"],
            }
        ]
    }

    bypass_cases = [
        ("a_lines_missing_q2", multi_q_args, "GENERIC", "A1: Yes"),
        ("a_lines_blank_q2", multi_q_args, "GENERIC", "A1: Yes\nA2:   "),
        (
            "json_list_short_missing_q2",
            multi_q_args,
            "TOOL_RESULT",
            json.dumps({"answers": [{"answer": "Yes"}]}),
        ),
        (
            "json_list_empty_q2",
            multi_q_args,
            "TOOL_RESULT",
            json.dumps({"answers": [{"answer": "Yes"}, {"answer": ""}]}),
        ),
        (
            "json_dict_1based_missing_key2_must_not_read_key1",
            multi_q_args,
            "TOOL_RESULT",
            json.dumps({"answers": {"1": "Yes"}}),
        ),
        (
            "json_dict_1based_empty_key2_must_not_read_key1",
            multi_q_args,
            "TOOL_RESULT",
            json.dumps({"answers": {"1": "Yes", "2": ""}}),
        ),
        (
            "opencode_qa_missing_fanout_pair",
            multi_q_args,
            "TOOL_RESULT",
            'User has answered your questions: "Should we update docs?"="Yes"',
        ),
        (
            "opencode_qa_blank_fanout_answer",
            multi_q_args,
            "TOOL_RESULT",
            'User has answered your questions: "Should we update docs?"="Yes", "Approve run_workflow with 4 flash workers?"=""',
        ),
        (
            "q_echo_only_without_answer",
            single_q_args,
            "GENERIC",
            "Q1: Approve run_workflow with 4 flash workers?",
        ),
        (
            "plain_text_for_q2_without_markers",
            multi_q_args,
            "GENERIC",
            "Yes",
        ),
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
      for label, ask_args, step_type, resp_content in bypass_cases:
        with self.subTest(label=label):
          tx_path = os.path.join(tmp_dir, f"{label}.jsonl")
          _write_transcript(
              tx_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Go."},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "Disclosing run_workflow details.",
                      "tool_calls": [{"name": "ask_question", "args": ask_args}],
                  },
                  {"step_index": 3, "type": step_type, "content": resp_content},
              ],
          )
          dec, reason = evaluate_fanout_safety(
              "run_workflow", {"Description": "Audit"}, transcript_path=tx_path
          )
          self.assertEqual(dec, "deny", f"{label} must fail closed: {reason}")
          self.assertIn("[SCAR-ID: TOOL-0025]", reason)
          self.assertIn(VIOLATION_CODE, reason)

      # Verify genuine 0-based JSON dict (with key "0") still works for Q2 at key "1"
      zero_based_path = os.path.join(tmp_dir, "zero_based_ok.jsonl")
      _write_transcript(
          zero_based_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Go."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Disclosing run_workflow details.",
                  "tool_calls": [{"name": "ask_question", "args": multi_q_args}],
              },
              {
                  "step_index": 3,
                  "type": "TOOL_RESULT",
                  "content": json.dumps(
                      {"answers": {"0": "No", "1": "Approve run_workflow"}}
                  ),
              },
          ],
      )
      dec_zb, reason_zb = evaluate_fanout_safety(
          "run_workflow", {"Description": "Audit"}, transcript_path=zero_based_path
      )
      self.assertEqual(dec_zb, "allow", reason_zb)

  def test_blocker2_negated_and_deferred_refusals_never_invert_to_approved(self):
    """BLOCKER-2: Standard English negations and deferrals around approval verbs stay denied."""
    from lib.guards.fanout_guard import (
        VIOLATION_CODE,
        evaluate_fanout_safety,
    )

    ask_args = {
        "questions": [
            {
                "question": "Approve launching swarm with 4 flash workers?",
                "options": [
                    "Approve swarm (4 flash workers)",
                    "Decline (stay in single session)",
                ],
            }
        ]
    }
    negated_refusals = [
        "A1: Not allowed",
        "A1: Not authorized",
        "A1: Not confirmed",
        "A1: Not okay",
        "A1: Cannot approve",
        "A1: Can't allow",
        "A1: Won't allow",
        "A1: Never launch",
        "A1: Haven't approved",
        "A1: Shouldn't proceed",
        "A1: Hold off on launch",
        "A1: Wait before launching swarm",
        "A1: Defer launch until later",
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
      for idx, refusal in enumerate(negated_refusals):
        with self.subTest(refusal=refusal):
          tx_path = os.path.join(tmp_dir, f"neg_{idx}.jsonl")
          _write_transcript(
              tx_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Go."},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "Disclosing swarm details.",
                      "tool_calls": [{"name": "ask_question", "args": ask_args}],
                  },
                  {"step_index": 3, "type": "GENERIC", "content": refusal},
              ],
          )
          dec, reason = evaluate_fanout_safety(
              "swarm",
              {"action": "add", "name": "w", "n": 4},
              transcript_path=tx_path,
          )
          self.assertEqual(dec, "deny", f"{refusal!r} must deny")
          self.assertIn("[SCAR-ID: TOOL-0025]", reason)
          self.assertIn(VIOLATION_CODE, reason)

  def test_nbo1_and_nbo2_huge_int_malformed_tool_calls_and_negative_only_options(
      self,
  ):
    """NBO-1 & NBO-2: Handles huge int counts, non-list tool_calls, and negative-only options."""
    from lib.guards.fanout_guard import (
        VIOLATION_CODE,
        evaluate_fanout_safety,
        is_fanout_ask_question_call,
        summarize_fanout_args,
    )

    # NBO-1: Huge integer > 10**308 must not raise OverflowError
    huge_summary = summarize_fanout_args(
        "swarm", {"action": "add", "name": "w", "n": 10**400}
    )
    self.assertIn(f"n={10**400}", huge_summary)

    # NBO-1: Malformed non-list tool_calls must not raise TypeError
    with tempfile.TemporaryDirectory() as tmp_dir:
      tx_path = os.path.join(tmp_dir, "malformed_tc.jsonl")
      _write_transcript(
          tx_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Go."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Broken tool_calls.",
                  "tool_calls": 12345,
              },
          ],
      )
      dec, reason = evaluate_fanout_safety(
          "run_workflow", {"Description": "Audit"}, transcript_path=tx_path
      )
      self.assertEqual(dec, "deny")
      self.assertIn(VIOLATION_CODE, reason)

    # NBO-2: Negative-only option like "Do not launch run_workflow" must not count as approve option
    neg_only_call = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": "Confirm staying single session instead of run_workflow?",
                    "options": [
                        "Do not launch run_workflow",
                        "Cancel and stay sequential",
                    ],
                }
            ]
        },
    }
    self.assertFalse(
        is_fanout_ask_question_call(neg_only_call, target_tool="run_workflow")
    )


class TestPreToolUseFanoutParity(unittest.TestCase):
  """Integration and governance parity checks for hooks.json and fanout_guard.py."""

  def test_hooks_json_matcher_and_governance_registration_parity(self):
    """hooks.json matches run_workflow and swarm; fanout_guard.py is registered in governance sets."""
    import re
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import GOVERNANCE_FILE_RELPATHS

    hooks_path = os.path.join(REPO_ROOT, "hooks.json")
    with open(hooks_path, "r", encoding="utf-8") as fh:
      hooks_data = json.load(fh)
    pre_entries = hooks_data["makeflow-guard"]["PreToolUse"]
    matchers = [entry.get("matcher", "") for entry in pre_entries]
    for tool_name in ("run_workflow", "swarm"):
      self.assertTrue(
          any(re.search(m, tool_name) for m in matchers if m),
          f"PreToolUse matcher in hooks.json must match '{tool_name}': {matchers}",
      )

    self.assertIn("lib/guards/fanout_guard.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/guards/fanout_guard.py", HARNESS_INTERNAL_RELPATHS)
    guard_path = os.path.join(REPO_ROOT, "lib", "guards", "fanout_guard.py")
    with open(guard_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))


class TestScarTool0025AndDocsContract(unittest.TestCase):
  """Verifies SCAR-TOOL-0025 JSON, SQLite FTS5 indexing, spoke parity, and workflow docs."""

  def test_scar_tool_0025_json_sqlite_spoke_and_docs_parity(self):
    """SCAR-TOOL-0025 passes schema, Simple English, FTS5 recall, spoke parity, and rule docs."""
    import re
    from lib.scars.candidate import (
        ScarCandidateValidator,
        validate_keywords,
        validate_socratic_probe,
    )
    from lib.scars.db import query_scars
    from tests.scar_contract_helpers import FORBIDDEN_KEYWORD_FAILURE_WORDS

    scar_json_path = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "data",
        "scars",
        "universal",
        "SCAR-TOOL-0025.json",
    )
    self.assertTrue(
        os.path.isfile(scar_json_path),
        f"Missing {scar_json_path}",
    )
    with open(scar_json_path, "r", encoding="utf-8") as fh:
      scar_rec = json.load(fh)

    self.assertEqual(
        ScarCandidateValidator().validate(scar_rec, enforce_raw_parity=False),
        [],
    )
    self.assertEqual(scar_rec["id"], "SCAR-TOOL-0025")
    self.assertEqual(scar_rec["category"], "TOOL")
    self.assertEqual(scar_rec["languages"], ["universal"])
    self.assertEqual(scar_rec["lifecycle"], "hybrid")
    self.assertEqual(scar_rec["enforced_by"], "lib/guards/fanout_guard.py")
    self.assertEqual(scar_rec["license"], "MIT")
    self.assertEqual(
        validate_socratic_probe(scar_rec["socratic_probe"], "SCAR-TOOL-0025"),
        [],
    )
    self.assertEqual(
        validate_keywords(scar_rec["keywords"], "SCAR-TOOL-0025"), []
    )
    for kw in scar_rec["keywords"]:
      for bad_word in FORBIDDEN_KEYWORD_FAILURE_WORDS:
        self.assertNotIn(
            bad_word,
            kw.lower(),
            f"SCAR-TOOL-0025 keyword '{kw}' must stay happy-path without '{bad_word}'",
        )
    for field in ("wound", "trap", "circuit_breaker", "reflex", "socratic_probe"):
      for sent in re.split(r"(?<=[.!?])\s+", scar_rec[field].strip()):
        words = [w for w in sent.split() if w]
        self.assertLessEqual(
            len(words),
            25,
            f"SCAR-TOOL-0025.json {field} sentence exceeds 25 words ({len(words)}): {sent}",
        )

    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    for query_text in (
        "run_workflow",
        "swarm",
        "multi-agent fan-out",
        "ask_question confirmation",
    ):
      with self.subTest(query_text=query_text):
        rows = query_scars(bundled_db, query=query_text, limit=25)
        self.assertIn(
            "SCAR-TOOL-0025",
            [r["id"] for r in rows],
            f"SCAR-TOOL-0025 missing from query {query_text!r}",
        )
    hybrid_rows = query_scars(
        bundled_db, query="SCAR-TOOL-0025", lifecycle="hybrid", limit=5
    )
    self.assertEqual([r["id"] for r in hybrid_rows], ["SCAR-TOOL-0025"])
    self.assertEqual(hybrid_rows[0]["enforced_by"], "lib/guards/fanout_guard.py")

    spoke_path = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "references",
        "scars",
        "tooling_and_hci.md",
    )
    with open(spoke_path, "r", encoding="utf-8") as fh:
      spoke_text = fh.read()
    sec_match = re.search(
        r"(?ms)^###\s+SCAR-TOOL-0025\b.*?(?=^###\s+SCAR-|\Z)", spoke_text
    )
    self.assertIsNotNone(sec_match, "SCAR-TOOL-0025 missing from tooling_and_hci.md")
    sec = sec_match.group(0)
    self.assertIn("lib/guards/fanout_guard.py", sec)
    self.assertIn("run_workflow", sec)
    self.assertIn("swarm", sec)
    self.assertIn("ask_question", sec)
    for line in sec.splitlines():
      stripped = line.strip()
      if not stripped.startswith("- **"):
        continue
      body = stripped.split(":", 1)[1].strip()
      for sent in re.split(r"(?<=[.!?])\s+", body):
        words = [w for w in sent.split() if w]
        self.assertLessEqual(
            len(words),
            25,
            f"tooling_and_hci.md sentence exceeds 25 words ({len(words)}): {sent}",
        )

    catalog_path = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "references",
        "09_synthetic_scars_catalog.md",
    )
    with open(catalog_path, "r", encoding="utf-8") as fh:
      catalog_text = fh.read()
    self.assertIn("`SCAR-TOOL-0025`", catalog_text)

    for rel_path, required_tokens in (
        (
            os.path.join("rules", "AGENTS.md"),
            ("SCAR-TOOL-0025", "run_workflow", "swarm", "ask_question", "lib/guards/fanout_guard.py"),
        ),
        (
            os.path.join("skills", "makeflow", "SKILL.md"),
            ("SCAR-TOOL-0025", "run_workflow", "swarm", "ask_question"),
        ),
        (
            os.path.join("skills", "makeflow", "references", "08_subagent_orchestration.md"),
            ("SCAR-TOOL-0025", "run_workflow", "swarm", "ask_question", "lib/guards/fanout_guard.py"),
        ),
        (
            os.path.join("docs", "architecture.md"),
            ("SCAR-TOOL-0025", "lib/guards/fanout_guard.py"),
        ),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        doc_text = fh.read()
      for tok in required_tokens:
        self.assertIn(tok, doc_text, f"{rel_path} missing '{tok}'")


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic behavioral tests for Target 50 commit/autopilot ask_question flow (GH-857).

Covers four vertical slices:
1. Cohesive prompt matcher, multi-format answer extractor, polarity classifier,
   Stop-hook signal detector, and governance file registration parity.
2. PreToolUse ask_question carve-out at Target 50 preserving SCAR-PROC-0161 and
   SCAR-HCI-0008.
3. Post-answer Target 50 autopilot arming, direct git commit on Option 1,
   transition boundaries, and fail-closed declines.
4. Target 50 Stop hook enforcement and documentation contract parity.
"""

import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


def _write_jsonl(path: str, records: list) -> None:
  """Writes JSONL transcript steps to path using UTF-8 encoding."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    for rec in records:
      fh.write(json.dumps(rec) + "\n")


def _t50_ask_args(
    question: str = "How would you like to proceed with the Target 50 commit?",
    opt_standard: str = (
        "(Recommended) Approve commit and continue to the next stage"
        " without autopilot"
    ),
    opt_autopilot: str = (
        "Approve commit and continue to make finish with Post-Commit Autopilot"
    ),
) -> dict:
  """Builds a canonical Target 50 commit/autopilot ask_question args payload."""
  return {
      "questions": [
          {
              "question": question,
              "options": [opt_standard, opt_autopilot],
          }
      ]
  }


class TestT50CommitPromptCore(unittest.TestCase):
  """Slice 1: Matcher, extractor, classifier, signal detector, and governance parity."""

  def test_is_t50_commit_autopilot_ask_question_call_accepts_valid_and_rejects_unrelated(
      self,
  ) -> None:
    """GH-857: Accepts structured T50 commit/autopilot pickers and rejects unrelated pickers."""
    from lib.guards.t50_commit_prompt import (
        is_t50_commit_autopilot_ask_question_call,
    )

    for tool_name in ("ask_question", "question"):
      with self.subTest(tool_name=tool_name):
        self.assertTrue(
            is_t50_commit_autopilot_ask_question_call({
                "name": tool_name,
                "args": _t50_ask_args(),
            })
        )
        self.assertTrue(
            is_t50_commit_autopilot_ask_question_call({
                "name": tool_name,
                "args": {
                    "questions": [
                        {
                            "question": "Commit approval for Target 50",
                            "options": [
                                "Continue to next stage without autopilot",
                                "Continue to the end with autopilot",
                            ],
                        }
                    ]
                },
            })
        )

    unrelated_calls = [
        ("empty_args", {"name": "ask_question", "args": {}}),
        ("wrong_tool", {"name": "run_command", "args": _t50_ask_args()}),
        (
            "single_option",
            {
                "name": "ask_question",
                "args": {
                    "questions": [
                        {
                            "question": "Approve commit?",
                            "options": ["Approve commit with autopilot"],
                        }
                    ]
                },
            },
        ),
        (
            "missing_autopilot_option",
            {
                "name": "ask_question",
                "args": {
                    "questions": [
                        {
                            "question": "Commit message ok?",
                            "options": ["Approve commit", "Edit commit message"],
                        }
                    ]
                },
            },
        ),
        (
            "missing_standard_option",
            {
                "name": "ask_question",
                "args": {
                    "questions": [
                        {
                            "question": "Autopilot mode?",
                            "options": [
                                "Approve commit with autopilot to T90",
                                "Cancel commit",
                            ],
                        }
                    ]
                },
            },
        ),
        (
            "semver_release",
            {
                "name": "ask_question",
                "args": {
                    "questions": [
                        {
                            "question": "Cut a SemVer release?",
                            "options": ["Unreleased", "patch", "minor", "major"],
                        }
                    ]
                },
            },
        ),
        (
            "bdd_mode",
            {
                "name": "ask_question",
                "args": {
                    "questions": [
                        {
                            "question": "Which BDD mode?",
                            "options": [
                                "adaptive",
                                "full_gherkin",
                                "planning_only",
                            ],
                        }
                    ]
                },
            },
        ),
        (
            "fanout_prompt",
            {
                "name": "ask_question",
                "args": {
                    "questions": [
                        {
                            "question": "Approve run_workflow without autopilot?",
                            "options": [
                                "Approve run_workflow with autopilot",
                                "Decline run_workflow without autopilot",
                            ],
                        }
                    ]
                },
            },
        ),
    ]
    for label, call in unrelated_calls:
      with self.subTest(rejected=label):
        self.assertFalse(is_t50_commit_autopilot_ask_question_call(call))

  def test_extract_t50_ask_question_answer_supports_antigravity_opencode_json_and_truncation(
      self,
  ) -> None:
    """GH-857: Extracts answers across Antigravity, OpenCode, JSON, USER_INPUT, and full transcript."""
    from lib.guards.t50_commit_prompt import extract_t50_ask_question_answer

    self.assertEqual(
        extract_t50_ask_question_answer(
            {
                "type": "GENERIC",
                "content": (
                    "Q1: How to proceed?\n"
                    "A1: Approve commit and continue to make finish with"
                    " Post-Commit Autopilot"
                ),
            },
            [1],
        ),
        "Approve commit and continue to make finish with Post-Commit Autopilot",
    )
    self.assertEqual(
        extract_t50_ask_question_answer(
            {
                "type": "TOOL_RESULT",
                "content": (
                    'User has answered your questions: "How to proceed?"='
                    '"Continue to next stage without autopilot"'
                ),
            },
            [1],
        ),
        "Continue to next stage without autopilot",
    )
    self.assertEqual(
        extract_t50_ask_question_answer(
            {
                "type": "GENERIC",
                "content": {
                    "answers": [
                        "Approve commit and continue to next stage without autopilot"
                    ]
                },
            },
            [1],
        ),
        "Approve commit and continue to next stage without autopilot",
    )
    self.assertEqual(
        extract_t50_ask_question_answer(
            {
                "type": "USER_INPUT",
                "content": "Continue to the end with autopilot",
            },
            [1],
        ),
        "Continue to the end with autopilot",
    )
    # Truncation recovery from sibling transcript_full.jsonl
    with tempfile.TemporaryDirectory() as tmp:
      tr_path = os.path.join(tmp, "transcript.jsonl")
      full_path = os.path.join(tmp, "transcript_full.jsonl")
      _write_jsonl(
          full_path,
          [
              {
                  "step_index": 7,
                  "type": "GENERIC",
                  "content": (
                      "A1: Approve commit and continue to make finish with"
                      " Post-Commit Autopilot"
                  ),
              }
          ],
      )
      extracted = extract_t50_ask_question_answer(
          {
              "step_index": 7,
              "type": "GENERIC",
              "content": "A1: Approve commit...",
              "truncated_fields": ["content"],
          },
          [1],
          transcript_path=tr_path,
      )
      self.assertEqual(
          extracted,
          "Approve commit and continue to make finish with Post-Commit Autopilot",
      )

  def test_classify_t50_commit_answer_distinguishes_autopilot_standard_and_declined(
      self,
  ) -> None:
    """GH-857: Strictly classifies approved_autopilot, approved_no_autopilot, and declined."""
    from lib.guards.t50_commit_prompt import classify_t50_commit_answer

    for auto_ans in (
        "Approve commit and continue to make finish with Post-Commit Autopilot",
        "Continue to the end with autopilot",
        "Commit approved with autopilot to make finish",
        "Proceed with autopilot through Target 90",
        "(Recommended) Approve commit and run autopilot to make finish",
    ):
      with self.subTest(expected="approved_autopilot", answer=auto_ans):
        self.assertEqual(classify_t50_commit_answer(auto_ans), "approved_autopilot")

    for std_ans in (
        "(Recommended) Approve commit and continue to the next stage without autopilot",
        "Continue to next stage without autopilot",
        "Approve commit (standard pause gates, no autopilot)",
        "Commit approved without autopilot",
        "Approve commit and continue to Target 60",
    ):
      with self.subTest(expected="approved_no_autopilot", answer=std_ans):
        self.assertEqual(
            classify_t50_commit_answer(std_ans), "approved_no_autopilot"
        )

    for bad_ans in (
        "",
        "   ",
        "No, do not commit yet",
        "Hold on, revise the commit message",
        "Edit the scope to docs",
        "Cancel commit",
        "Decline and stop",
        "Wait, why did file X change?",
        "What does autopilot do?",
        "Maybe later",
        "Change commit description first",
        "Fix typo in 50_commit_msg.txt",
        "Stop autopilot and hold commit",
    ):
      with self.subTest(expected="declined", answer=bad_ans):
        self.assertEqual(classify_t50_commit_answer(bad_ans), "declined")

  def test_find_latest_decision_and_verify_step_respect_t50_boundary_and_denials(
      self,
  ) -> None:
    """GH-857: Tracks post-T50 paired responses and rejects pre-T50 or denied calls."""
    from lib.guards.t50_commit_prompt import (
        find_latest_t50_commit_prompt_decision,
        verify_t50_autopilot_ask_question_step,
    )

    steps = [
        {"step_index": 1, "type": "USER_INPUT", "content": "Review approved"},
        {
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "content": "Entering T50",
            "tool_calls": [
                {
                    "name": "run_command",
                    "args": {
                        "CommandLine": (
                            "make -f .workflow/state/Makefile commit APPROVED=1"
                        )
                    },
                }
            ],
        },
        {"step_index": 3, "type": "GENERIC", "content": "SUCCESS: T45 -> T50"},
        {
            "step_index": 4,
            "type": "PLANNER_RESPONSE",
            "content": "Commit proposal and options",
            "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
        },
        {
            "step_index": 5,
            "type": "GENERIC",
            "content": "BLOCKED: [SCAR-ID: HCI-0008] denied",
        },
        {
            "step_index": 6,
            "type": "PLANNER_RESPONSE",
            "content": "Full commit proposal with 50_commit_msg.txt",
            "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
        },
        {
            "step_index": 7,
            "type": "GENERIC",
            "content": (
                "A1: Approve commit and continue to make finish with"
                " Post-Commit Autopilot"
            ),
        },
    ]

    decision = find_latest_t50_commit_prompt_decision(
        steps, last_t50_entry_pos=1, entry_step_idx=2
    )
    self.assertEqual(decision.status, "approved_autopilot")
    self.assertEqual(decision.response_pos, 6)
    self.assertEqual(decision.response_step_idx, 7)
    self.assertTrue(verify_t50_autopilot_ask_question_step(steps, 6))
    self.assertFalse(verify_t50_autopilot_ask_question_step(steps, 4))

    # Pre-T50 entry must return missing
    pre_only = find_latest_t50_commit_prompt_decision(
        steps[:5], last_t50_entry_pos=1, entry_step_idx=2
    )
    self.assertEqual(pre_only.status, "missing")

  def test_has_t50_commit_prompt_signals_matches_proposals_and_excludes_conflicts_or_errors(
      self,
  ) -> None:
    """GH-857: Matches plain-text T50 commit approval prompts while staying fail-open on conflicts/errors."""
    from lib.guards.t50_commit_prompt import has_t50_commit_prompt_signals

    for prompt_text in (
        (
            "Target 50 commit proposal is ready. Review `.workflow/state/50_commit_msg.txt`"
            " and reply to approve the commit (or approve with autopilot to make finish)."
        ),
        (
            "Awaiting commit approval for `50_commit_msg.txt` before running `git commit`."
            " Reply to proceed to Target 60 or enable Post-Commit Autopilot."
        ),
        (
            "Commit gate reached. Please approve the commit message below to run git commit."
        ),
    ):
      with self.subTest(expected=True, text=prompt_text[:40]):
        self.assertTrue(has_t50_commit_prompt_signals(prompt_text))

    for non_prompt in (
        "",
        "BLOCKED: [SCAR-ID: GIT-0020] Merge conflict detected against origin/main.",
        "Upstream origin/main introduced a merge conflict in lib/guards/turn_boundary.py. Please approve a conflict-resolution plan.",
        "Pre-commit check failed with exit code 2. Fix ruff errors before committing.",
        "**Wound**: X\n**Trap**: Y\n**Permanent Reflex**: Z\n**Socratic Probe**: Q?",
        "Status check complete. No changes to commit.",
    ):
      with self.subTest(expected=False, text=non_prompt[:40]):
        self.assertFalse(has_t50_commit_prompt_signals(non_prompt))

  def test_t50_commit_prompt_module_registered_in_governance_sets_with_zero_shebang(
      self,
  ) -> None:
    """SCAR-ARCH-0008: lib/guards/t50_commit_prompt.py has zero shebang and governance parity."""
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import GOVERNANCE_FILE_RELPATHS

    rel = "lib/guards/t50_commit_prompt.py"
    mod_path = os.path.join(REPO_ROOT, rel)
    self.assertTrue(os.path.isfile(mod_path))
    with open(mod_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))
    self.assertIn(rel, GOVERNANCE_FILE_RELPATHS)
    self.assertIn(rel, HARNESS_INTERNAL_RELPATHS)


class TestT50PreToolAskQuestionBoundary(unittest.TestCase):
  """Slice 2: PreToolUse ask_question carve-out at T50 under SCAR-PROC-0161 and SCAR-HCI-0008."""

  def _setup_gate_ws(self, ws_dir: str, gate: str, prev: str = "T45") -> str:
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    with open(
        os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump({"target": gate, "previousTarget": prev}, fh)
    return state_dir

  def test_t50_structured_ask_question_allowed_with_fresh_chat_context_same_turn(
      self,
  ) -> None:
    """GH-857: Allows T50 commit/autopilot ask_question (and OpenCode question) at T50 with fresh context."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as ws_dir:
      self._setup_gate_ws(ws_dir, "T50", prev="T45")
      tr_path = os.path.join(ws_dir, "transcript.jsonl")
      ask_args = _t50_ask_args()
      for tool_name in ("ask_question", "question"):
        with self.subTest(tool_name=tool_name):
          _write_jsonl(
              tr_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Review approved"},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "Entering Target 50",
                      "tool_calls": [
                          {
                              "name": "run_command",
                              "args": {
                                  "CommandLine": (
                                      "make -f .workflow/state/Makefile commit APPROVED=1"
                                  )
                              },
                          }
                      ],
                  },
                  {"step_index": 3, "type": "GENERIC", "content": "SUCCESS: T45 -> T50"},
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "content": (
                          "Target 50 commit proposal ready: [50_commit_msg.txt]"
                          "(file:///tmp/50_commit_msg.txt). Choose standard or autopilot."
                      ),
                      "tool_calls": [{"name": tool_name, "args": ask_args}],
                  },
              ],
          )
          res = evaluate_tool_call({
              "transcriptPath": tr_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": tool_name, "args": ask_args},
          })
          self.assertEqual(res["decision"], "allow", res)

  def test_t50_ask_question_without_fresh_chat_context_denied_scar_hci_0008(
      self,
  ) -> None:
    """GH-857 / SCAR-HCI-0008: Empty content on T50 ask_question still fails closed."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as ws_dir:
      self._setup_gate_ws(ws_dir, "T50", prev="T45")
      tr_path = os.path.join(ws_dir, "transcript.jsonl")
      ask_args = _t50_ask_args()
      _write_jsonl(
          tr_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Review approved"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Running commit gate.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": (
                                  "make -f .workflow/state/Makefile commit APPROVED=1"
                              )
                          },
                      }
                  ],
              },
              {"step_index": 3, "type": "GENERIC", "content": "SUCCESS: T45 -> T50"},
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{"name": "ask_question", "args": ask_args}],
              },
          ],
      )
      res = evaluate_tool_call({
          "transcriptPath": tr_path,
          "workspacePaths": [ws_dir],
          "toolCall": {"name": "ask_question", "args": ask_args},
      })
      self.assertEqual(res["decision"], "deny", res)
      self.assertIn("[SCAR-ID: HCI-0008]", res.get("reason", ""))
      self.assertIn("ASK_QUESTION_WITHOUT_CHAT_CONTEXT", res.get("reason", ""))

  def test_non_t50_pause_gates_and_arbitrary_t50_pickers_remain_denied_scar_proc_0161(
      self,
  ) -> None:
    """GH-857 / SCAR-PROC-0161: T20/T42/T45/T60/T75 and arbitrary T50 ask_question stay blocked."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as ws_dir:
      tr_path = os.path.join(ws_dir, "transcript.jsonl")
      ask_args = _t50_ask_args()
      _write_jsonl(
          tr_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Continue"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Summary with [link](file:///tmp/x.md).",
                  "tool_calls": [{"name": "ask_question", "args": ask_args}],
              },
          ],
      )
      for gate_id in ("T20", "T42", "T45", "T60", "T75"):
        with self.subTest(gate=gate_id):
          self._setup_gate_ws(ws_dir, gate_id, prev="T15")
          res = evaluate_tool_call({
              "transcriptPath": tr_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": ask_args},
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("[SCAR-ID: PROC-0161]", res.get("reason", ""))
          self.assertIn("ASK_QUESTION_AT_PAUSE_GATE", res.get("reason", ""))

      # Arbitrary non-T50 picker at T50 stays denied
      self._setup_gate_ws(ws_dir, "T50", prev="T45")
      for bad_args in (
          {},
          {
              "questions": [
                  {
                      "question": "Pick a color?",
                      "options": ["Red", "Blue"],
                  }
              ]
          },
      ):
        with self.subTest(bad_args=bad_args):
          res = evaluate_tool_call({
              "transcriptPath": tr_path,
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question", "args": bad_args},
          })
          self.assertEqual(res["decision"], "deny", res)
          self.assertIn("[SCAR-ID: PROC-0161]", res.get("reason", ""))
          self.assertIn("ASK_QUESTION_AT_PAUSE_GATE", res.get("reason", ""))


class TestT50PostAnswerCommitAndAutopilotFlow(unittest.TestCase):
  """Slice 3: Post-answer autopilot arming, direct Option 1 commit, transitions, and declines."""

  def _setup_t50_repo(
      self,
      ws_dir: str,
      *,
      with_review: bool = True,
      ticket_id: str = "GH-857",
  ) -> tuple:
    import subprocess
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.approval_state import ApprovalStateStore
    from lib.guards.turn_boundary import record_gate_entry
    from lib.ticket_state import TicketMetadata, TicketStateStore

    os.makedirs(ws_dir, exist_ok=True)
    subprocess.run(
        ["git", "init", "-b", "feat/857-t50-test"],
        cwd=ws_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=ws_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=ws_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "commit.gpgsign", "false"],
        cwd=ws_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "git",
            "remote",
            "add",
            "origin",
            "https://github.com/example/repo.git",
        ],
        cwd=ws_dir,
        check=True,
        capture_output=True,
    )
    with open(os.path.join(ws_dir, "README.md"), "w", encoding="utf-8") as fh:
      fh.write("seed\n")
    subprocess.run(
        ["git", "add", "README.md"], cwd=ws_dir, check=True, capture_output=True
    )
    tree_sha = subprocess.check_output(
        ["git", "write-tree"], cwd=ws_dir, text=True
    ).strip()

    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    with open(
        os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
    ) as fh:
      fh.write(tree_sha + "\n")
    TicketStateStore(state_dir).save(
        TicketMetadata(
            ticket_id=ticket_id,
            branch="feat/857-t50-test",
            title="Test T50 ask_question",
        )
    )
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target="T50",
            target_name="commit",
            previous_target="T45",
            ticket_id=ticket_id,
            branch="feat/857-t50-test",
        )
    )
    if with_review:
      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=tree_sha
      )
    msg_path = os.path.join(state_dir, "50_commit_msg.txt")
    with open(msg_path, "w", encoding="utf-8") as fh:
      fh.write(
          "feat(guards): support Target 50 ask_question commit picker (closes #857)\n\n"
          "Allow structured Target 50 commit and autopilot selection via ask_question.\n\n"
          "Issue: #857\n"
          "Reviewed-by: adversarial-critic\n"
      )
    tr_path = os.path.join(ws_dir, "transcript.jsonl")
    _write_jsonl(
        tr_path,
        [
            {"step_index": 1, "type": "USER_INPUT", "content": "Review approved"},
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "content": "Entering Target 50",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {
                            "CommandLine": (
                                "make -f .workflow/state/Makefile commit APPROVED=1"
                            )
                        },
                    }
                ],
            },
            {"step_index": 3, "type": "GENERIC", "content": "SUCCESS: T45 -> T50"},
        ],
    )
    record_gate_entry(state_dir, "T45", "T50", transcript_path=tr_path)
    return state_dir, tr_path

  def test_option2_autopilot_answer_arms_autopilot_allows_commit_and_honors_disarm(
      self,
  ) -> None:
    """GH-857: Option 2 across GENERIC, TOOL_RESULT, and USER_INPUT arms autopilot and allows commit."""
    import io
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import is_verified_autopilot_armed

    response_variants = [
        (
            "antigravity_generic",
            {
                "step_index": 5,
                "type": "GENERIC",
                "content": (
                    "A1: Approve commit and continue to make finish with"
                    " Post-Commit Autopilot"
                ),
            },
        ),
        (
            "opencode_tool_result",
            {
                "step_index": 5,
                "type": "TOOL_RESULT",
                "content": (
                    'User has answered your questions: "How would you like to'
                    ' proceed with the Target 50 commit?"="Approve commit and'
                    ' continue to make finish with Post-Commit Autopilot"'
                ),
            },
        ),
        (
            "user_input_answer",
            {
                "step_index": 5,
                "type": "USER_INPUT",
                "content": "Continue to the end with autopilot",
            },
        ),
    ]

    for label, resp_step in response_variants:
      with self.subTest(variant=label), tempfile.TemporaryDirectory() as ws_dir:
        state_dir, tr_path = self._setup_t50_repo(ws_dir, with_review=True)
        with open(tr_path, "a", encoding="utf-8") as fh:
          fh.write(
              json.dumps({
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Commit proposal ready with 50_commit_msg.txt.",
                  "tool_calls": [
                      {"name": "ask_question", "args": _t50_ask_args()}
                  ],
              })
              + "\n"
          )
          fh.write(json.dumps(resp_step) + "\n")

        res_arm = evaluate_tool_call({
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": "make -f .workflow/state/Makefile arm-autopilot"
                },
            },
            "workspacePaths": [ws_dir],
            "transcriptPath": tr_path,
        })
        self.assertEqual(res_arm["decision"], "allow", res_arm)

        out, err = io.StringIO(), io.StringIO()
        rc = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                ws_dir,
                "arm-autopilot",
                "--transcript",
                tr_path,
            ],
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 0, err.getvalue())
        self.assertTrue(is_verified_autopilot_armed(state_dir, tr_path))

        res_commit = evaluate_tool_call({
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
                },
            },
            "workspacePaths": [ws_dir],
            "transcriptPath": tr_path,
        })
        self.assertEqual(res_commit["decision"], "allow", res_commit)

        # Remains verified at T60
        ActiveStateStore(state_dir).save(
            ActiveTargetState(
                target="T60",
                target_name="push",
                previous_target="T50",
                ticket_id="GH-857",
                branch="feat/857-t50-test",
            )
        )
        self.assertTrue(is_verified_autopilot_armed(state_dir, tr_path))

        # Later human USER_INPUT disarm revokes autopilot fail-closed
        with open(tr_path, "a", encoding="utf-8") as fh:
          fh.write(
              json.dumps({
                  "step_index": 6,
                  "type": "USER_INPUT",
                  "content": "Stop autopilot now.",
              })
              + "\n"
          )
        self.assertFalse(is_verified_autopilot_armed(state_dir, tr_path))

  def test_option1_no_autopilot_blocks_arm_allows_direct_commit_and_t50_exit(
      self,
  ) -> None:
    """GH-857: Option 1 denies arm-autopilot, allows direct git commit (with review), and allows T50->T60/T70."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import record_gate_entry

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir, tr_path = self._setup_t50_repo(ws_dir, with_review=True)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal ready with 50_commit_msg.txt.",
                "tool_calls": [
                    {"name": "ask_question", "args": _t50_ask_args()}
                ],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "GENERIC",
                "content": (
                    "A1: (Recommended) Approve commit and continue to the next"
                    " stage without autopilot"
                ),
            })
            + "\n"
        )

      # arm-autopilot must be denied fail-closed
      res_arm = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "make -f .workflow/state/Makefile arm-autopilot"
              },
          },
          "workspacePaths": [ws_dir],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_arm["decision"], "deny", res_arm)
      self.assertIn("SCAR-PROC-0102", res_arm.get("reason", ""))

      # git commit is allowed directly (no duplicate force_ask) when Target 45 review is valid
      res_commit = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
          "workspacePaths": [ws_dir],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_commit["decision"], "allow", res_commit)

      # T50 -> T60 and zero-remote T50 -> T70 transitions are allowed
      for cmd in (
          "make -f .workflow/state/Makefile push APPROVED=1",
          "make -f .workflow/state/Makefile bot-quiescence APPROVED=1",
      ):
        with self.subTest(cmd=cmd):
          res_adv = evaluate_tool_call({
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": cmd},
              },
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "readOnly": True,
          })
          self.assertEqual(res_adv["decision"], "allow", res_adv)

      # Once at T60, T60 -> T70 without new human turn stays blocked
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T60",
              target_name="push",
              previous_target="T50",
              ticket_id="GH-857",
              branch="feat/857-t50-test",
          )
      )
      record_gate_entry(state_dir, "T50", "T60", transcript_path=tr_path)
      res_t60 = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "make -f .workflow/state/Makefile bot-quiescence APPROVED=1"
              },
          },
          "workspacePaths": [ws_dir],
          "transcriptPath": tr_path,
          "readOnly": True,
      })
      self.assertEqual(res_t60["decision"], "deny", res_t60)
      self.assertIn("SCAR-PROC-0102", res_t60.get("reason", ""))

    # Missing Target 45 review approval must still emit force_ask even after Option 1
    with tempfile.TemporaryDirectory() as ws_no_rev:
      _, tr_no_rev = self._setup_t50_repo(ws_no_rev, with_review=False)
      with open(tr_no_rev, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal ready.",
                "tool_calls": [
                    {"name": "ask_question", "args": _t50_ask_args()}
                ],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "GENERIC",
                "content": "A1: Continue to the next stage without autopilot",
            })
            + "\n"
        )
      res_no_rev = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
          "workspacePaths": [ws_no_rev],
          "transcriptPath": tr_no_rev,
      })
      self.assertEqual(res_no_rev["decision"], "force_ask", res_no_rev)

    # Legacy plain-text USER_INPUT without ask_question preserves force_ask on git commit
    with tempfile.TemporaryDirectory() as ws_plain:
      _, tr_plain = self._setup_t50_repo(ws_plain, with_review=True)
      with open(tr_plain, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "USER_INPUT",
                "content": "Commit approved.",
            })
            + "\n"
        )
      res_plain = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
          "workspacePaths": [ws_plain],
          "transcriptPath": tr_plain,
      })
      self.assertEqual(res_plain["decision"], "force_ask", res_plain)

  def test_declined_or_revise_t50_answer_fails_closed_across_all_actions(
      self,
  ) -> None:
    """GH-857 / SCAR-TEST-0050: Declined/revise answers block arm-autopilot, git commit, and T50->T60."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    decline_variants = [
        (
            "generic_revise",
            {
                "step_index": 5,
                "type": "GENERIC",
                "content": "A1: Hold on, fix the commit message typo first",
            },
        ),
        (
            "tool_result_cancel",
            {
                "step_index": 5,
                "type": "TOOL_RESULT",
                "content": 'User has answered your questions: "Proceed?"="Cancel commit"',
            },
        ),
        (
            "paired_user_input_decline",
            {
                "step_index": 5,
                "type": "USER_INPUT",
                "content": "No, do not commit yet, edit scope to docs",
            },
        ),
    ]

    for label, resp_step in decline_variants:
      with self.subTest(variant=label), tempfile.TemporaryDirectory() as ws_dir:
        _, tr_path = self._setup_t50_repo(ws_dir, with_review=True)
        with open(tr_path, "a", encoding="utf-8") as fh:
          fh.write(
              json.dumps({
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Commit proposal ready.",
                  "tool_calls": [
                      {"name": "ask_question", "args": _t50_ask_args()}
                  ],
              })
              + "\n"
          )
          fh.write(json.dumps(resp_step) + "\n")

        for cmd in (
            "make -f .workflow/state/Makefile arm-autopilot",
            "git commit -F .workflow/state/50_commit_msg.txt",
            "make -f .workflow/state/Makefile push APPROVED=1",
        ):
          with self.subTest(cmd=cmd):
            res = evaluate_tool_call({
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
                "workspacePaths": [ws_dir],
                "transcriptPath": tr_path,
                "readOnly": True,
            })
            self.assertEqual(res["decision"], "deny", f"{label} / {cmd}: {res}")
            self.assertIn("SCAR-PROC-0102", res.get("reason", ""))

  def test_chronological_human_user_input_overrides_earlier_t50_ask_question(
      self,
  ) -> None:
    """GH-857: Later human USER_INPUT overrides earlier T50 ask_question in both directions."""
    from lib.guards.turn_boundary import verify_human_autopilot_authorization

    # Case 1: Option 1 (no autopilot) -> later USER_INPUT enables autopilot
    with tempfile.TemporaryDirectory() as ws1:
      state_dir, tr_path = self._setup_t50_repo(ws1, with_review=True)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal.",
                "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "GENERIC",
                "content": "A1: Continue to next stage without autopilot",
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 6,
                "type": "USER_INPUT",
                "content": "Actually commit approved with autopilot to make finish.",
            })
            + "\n"
        )
      ok, reason, step_idx, _ = verify_human_autopilot_authorization(
          state_dir, transcript_path=tr_path
      )
      self.assertTrue(ok, reason)
      self.assertEqual(step_idx, 6)

    # Case 2: Option 2 (autopilot) -> later USER_INPUT disarms autopilot
    with tempfile.TemporaryDirectory() as ws2:
      state_dir, tr_path = self._setup_t50_repo(ws2, with_review=True)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal.",
                "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "GENERIC",
                "content": (
                    "A1: Approve commit and continue to make finish with"
                    " Post-Commit Autopilot"
                ),
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 6,
                "type": "USER_INPUT",
                "content": "No autopilot, pause at Target 60.",
            })
            + "\n"
        )
      ok, reason, step_idx, _ = verify_human_autopilot_authorization(
          state_dir, transcript_path=tr_path
      )
      self.assertFalse(ok)
      self.assertIsNone(step_idx)
      self.assertIn("SCAR-PROC-0102", reason)


class TestT50StopHookAndDocsContract(unittest.TestCase):
  """Slice 4: Target 50 Stop hook enforcement and documentation/scar sync."""

  def _make_t50_stop_workspace(self, ws_dir: str) -> tuple:
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.guards.turn_boundary import record_gate_entry
    from lib.ticket_state import TicketMetadata, TicketStateStore

    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    TicketStateStore(state_dir).save(
        TicketMetadata(
            ticket_id="GH-857",
            branch="feat/857-t50-stop",
            title="T50 Stop hook test",
        )
    )
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target="T50",
            target_name="commit",
            previous_target="T45",
            ticket_id="GH-857",
            branch="feat/857-t50-stop",
        )
    )
    tr_path = os.path.join(ws_dir, "transcript.jsonl")
    _write_jsonl(
        tr_path,
        [
            {"step_index": 1, "type": "USER_INPUT", "content": "Review approved"},
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "content": "Entering Target 50",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {
                            "CommandLine": (
                                "make -f .workflow/state/Makefile commit APPROVED=1"
                            )
                        },
                    }
                ],
            },
            {"step_index": 3, "type": "GENERIC", "content": "SUCCESS: T45 -> T50"},
        ],
    )
    record_gate_entry(state_dir, "T45", "T50", transcript_path=tr_path)
    return state_dir, tr_path

  def test_stop_hook_continues_on_plain_text_t50_commit_proposal(self) -> None:
    """GH-857: Stop hook forces ask_question once when T50 yields plain-text commit prompt."""
    from lib.guards.stop_guard import evaluate_stop_hook

    with tempfile.TemporaryDirectory() as ws_dir:
      _, tr_path = self._make_t50_stop_workspace(ws_dir)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": (
                    "Target 50 commit proposal ready. Review `.workflow/state/50_commit_msg.txt`"
                    " and reply to approve the commit or enable Post-Commit Autopilot."
                ),
                "tool_calls": [],
            })
            + "\n"
        )

      for extra in ({"continuationActive": False}, {}):
        with self.subTest(extra=extra):
          payload = {
              "terminationReason": "NO_TOOL_CALL",
              "fullyIdle": True,
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              **extra,
          }
          res = evaluate_stop_hook(payload)
          self.assertEqual(res["decision"], "continue", res)
          self.assertIn("[SCAR-ID: HCI-0008]", res.get("reason", ""))
          self.assertIn("TARGET50_COMMIT_PROMPT_REQUIRED", res.get("reason", ""))
          self.assertIn("ask_question", res.get("reason", ""))

      # Loop guard: continuationActive=True must allow
      res_loop = evaluate_stop_hook({
          "terminationReason": "NO_TOOL_CALL",
          "fullyIdle": True,
          "continuationActive": True,
          "workspacePaths": [ws_dir],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_loop["decision"], "allow", res_loop)

  def test_stop_hook_allows_t50_conflicts_errors_completed_prompts_and_user_replies(
      self,
  ) -> None:
    """GH-857: Stop hook stays fail-open on conflicts, errors, completed ask_question, and USER_INPUT."""
    from lib.guards.stop_guard import evaluate_stop_hook

    # 1. Merge conflict pause must allow
    with tempfile.TemporaryDirectory() as ws_conflict:
      _, tr_path = self._make_t50_stop_workspace(ws_conflict)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": (
                    "Upstream origin/main introduced a merge conflict in lib/guards/turn_boundary.py"
                    " (SCAR-GIT-0020). Please approve a conflict-resolution plan before committing."
                ),
                "tool_calls": [],
            })
            + "\n"
        )
      res = evaluate_stop_hook({
          "terminationReason": "NO_TOOL_CALL",
          "fullyIdle": True,
          "continuationActive": False,
          "workspacePaths": [ws_conflict],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res["decision"], "allow", res)

    # 2. Completed post-T50 ask_question must allow
    with tempfile.TemporaryDirectory() as ws_answered:
      _, tr_path = self._make_t50_stop_workspace(ws_answered)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal ready with 50_commit_msg.txt.",
                "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "GENERIC",
                "content": "A1: Hold on, fix typo in 50_commit_msg.txt",
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "content": "Waiting for your revised wording for 50_commit_msg.txt before commit approval.",
                "tool_calls": [],
            })
            + "\n"
        )
      res = evaluate_stop_hook({
          "terminationReason": "NO_TOOL_CALL",
          "fullyIdle": True,
          "continuationActive": False,
          "workspacePaths": [ws_answered],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res["decision"], "allow", res)

    # 3. Existing post-T50 human USER_INPUT reply must allow
    with tempfile.TemporaryDirectory() as ws_replied:
      _, tr_path = self._make_t50_stop_workspace(ws_replied)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "USER_INPUT",
                "content": "Hold on, let us talk about the commit message.",
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "PLANNER_RESPONSE",
                "content": "Sure, here is `.workflow/state/50_commit_msg.txt` for commit approval.",
                "tool_calls": [],
            })
            + "\n"
        )
      res = evaluate_stop_hook({
          "terminationReason": "NO_TOOL_CALL",
          "fullyIdle": True,
          "continuationActive": False,
          "workspacePaths": [ws_replied],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res["decision"], "allow", res)

  def test_docs_scars_rules_and_skill_document_t50_ask_question_within_budgets(
      self,
  ) -> None:
    """GH-857 / GH-868 / SCAR-PROC-0159: Manuals, scars, rules, adapters, SKILL.md, and docs/usage.md document 3-option T50 ask_question."""
    checks = {
        "skills/makeflow/references/05_pre_commit_hygiene.md": (
            "ask_question",
            "without autopilot",
            "arm-autopilot",
            "Pause in chat",
            "/compact",
            "/model",
            "Commit approved with autopilot to make finish",
            "Commit approved",
        ),
        "skills/makeflow/references/scars/process.md": (
            "SCAR-PROC-0161",
            "T50",
            "commit-and-autopilot",
            "/compact",
            "/model",
        ),
        "skills/makeflow/references/scars/tooling_and_hci.md": (
            "SCAR-HCI-0008",
            "Target 50",
        ),
        "rules/AGENTS.md": (
            "SCAR-PROC-0161",
            "Target 50",
            "ask_question",
            "/compact",
            "/model",
            "Commit approved with autopilot to make finish",
        ),
        "skills/makeflow/SKILL.md": (
            "ask_question",
            "arm-autopilot",
            "/compact",
            "/model",
            "Commit approved with autopilot to make finish",
        ),
        "docs/usage.md": (
            "ask_question",
            "without autopilot",
            "arm-autopilot",
            "/compact",
            "/model",
            "Commit approved with autopilot to make finish",
        ),
        "adapters/opencode/AGENTS.md": (
            "SCAR-PROC-0161",
            "/compact",
            "/model",
            "Commit approved with autopilot to make finish",
        ),
        "adapters/chatgpt/instructions.md": (
            "SCAR-PROC-0161",
            "/compact",
            "/model",
            "Commit approved with autopilot to make finish",
        ),
        "adapters/grok/AGENTS.md": (
            "SCAR-PROC-0161",
            "/compact",
            "/model",
            "Commit approved with autopilot to make finish",
        ),
    }
    for rel, tokens in checks.items():
      with open(os.path.join(REPO_ROOT, rel), "r", encoding="utf-8") as fh:
        content = fh.read()
      for tok in tokens:
        with self.subTest(file=rel, token=tok):
          self.assertIn(tok, content)

    with open(
        os.path.join(REPO_ROOT, "skills/makeflow/SKILL.md"), "rb"
    ) as fh:
      self.assertLessEqual(len(fh.read()), 24576)
    with open(os.path.join(REPO_ROOT, "rules/AGENTS.md"), "rb") as fh:
      self.assertLessEqual(len(fh.read()), 24000)


class TestRound1CriticBlockerAndNboRemediations(unittest.TestCase):
  """Round 1 critic blocker (BLOCKER-1..4) and NBO-4 regression tests (GH-857)."""

  def test_blocker1_mid_sentence_negations_queries_and_benign_option_labels(
      self,
  ) -> None:
    """BLOCKER-1: Rejects mid-sentence negations and topic queries; allows benign commit option labels."""
    from lib.guards.t50_commit_prompt import (
        classify_t50_commit_answer,
        is_t50_commit_autopilot_ask_question_call,
    )

    for deceptive_reply in (
        "I do not approve this commit",
        "Please stop and let me inspect the commit",
        "I am not happy with the commit message",
        "Show me the commit message",
        "Explain what autopilot does before we commit",
        "Just looking at the manual commit steps",
        "End of review",
        "Let me review the commit before proceeding",
        "I cannot approve this commit yet",
    ):
      with self.subTest(rejected=deceptive_reply):
        self.assertEqual(
            classify_t50_commit_answer(deceptive_reply),
            "declined",
            f"Expected 'declined' for {deceptive_reply!r}",
        )

    # Benign commit descriptions containing words like 'changes' or 'fix' must not be rejected
    self.assertTrue(
        is_t50_commit_autopilot_ask_question_call({
            "name": "ask_question",
            "args": {
                "questions": [
                    {
                        "question": "Approve Target 50 commit for these fix changes?",
                        "options": [
                            "Approve commit of these changes without autopilot",
                            "Approve commit of this fix with Post-Commit Autopilot",
                        ],
                    }
                ]
            },
        })
    )
    self.assertEqual(
        classify_t50_commit_answer(
            "Approve commit of these changes without autopilot"
        ),
        "approved_no_autopilot",
    )
    self.assertEqual(
        classify_t50_commit_answer(
            "Approve commit of this fix with Post-Commit Autopilot"
        ),
        "approved_autopilot",
    )

  def test_blocker2_anti_bundling_and_option2_requires_arm_autopilot_before_commit(
      self,
  ) -> None:
    """BLOCKER-2: Option 2 requires arm-autopilot first; bundling gated git with arm/push/cancel is denied."""
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import read_gate_entry

    helper = TestT50PostAnswerCommitAndAutopilotFlow()

    # Case A: Option 2 (autopilot) must NOT bypass force_ask before arm-autopilot,
    # and bundling arm-autopilot && git commit must return deny (never allow).
    with tempfile.TemporaryDirectory() as ws_opt2:
      state_dir, tr_path = helper._setup_t50_repo(ws_opt2, with_review=True)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal ready with 50_commit_msg.txt.",
                "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "GENERIC",
                "content": (
                    "A1: Approve commit and continue to make finish with"
                    " Post-Commit Autopilot"
                ),
            })
            + "\n"
        )

      res_unarmed = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "git commit -F .workflow/state/50_commit_msg.txt"
              },
          },
          "workspacePaths": [ws_opt2],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_unarmed["decision"], "force_ask", res_unarmed)

      res_bundled_arm = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile arm-autopilot && "
                      "git commit -F .workflow/state/50_commit_msg.txt"
                  )
              },
          },
          "workspacePaths": [ws_opt2],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_bundled_arm["decision"], "deny", res_bundled_arm)
      self.assertIn("SCAR-PROC-0102", res_bundled_arm.get("reason", ""))
      self.assertIn("arm-autopilot", res_bundled_arm.get("reason", ""))

    # Case B: Option 1 (no autopilot) must still deny git commit && push APPROVED=1
    # and make cancel && git commit without mutating gate_entry.json.
    with tempfile.TemporaryDirectory() as ws_opt1:
      state_dir, tr_path = helper._setup_t50_repo(ws_opt1, with_review=True)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal ready with 50_commit_msg.txt.",
                "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "GENERIC",
                "content": (
                    "A1: Approve commit and continue to the next stage"
                    " without autopilot"
                ),
            })
            + "\n"
        )

      res_bundle_push = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "git commit -F .workflow/state/50_commit_msg.txt && "
                      "make -f .workflow/state/Makefile push APPROVED=1"
                  )
              },
          },
          "workspacePaths": [ws_opt1],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_bundle_push["decision"], "deny", res_bundle_push)
      self.assertIn("SCAR-PROC-0102", res_bundle_push.get("reason", ""))
      entry_after = read_gate_entry(state_dir)
      self.assertIsNotNone(entry_after)
      self.assertEqual(entry_after.get("gate"), "T50", entry_after)

      res_bundle_cancel = evaluate_tool_call({
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile cancel && "
                      "git commit -F .workflow/state/50_commit_msg.txt"
                  )
              },
          },
          "workspacePaths": [ws_opt1],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_bundle_cancel["decision"], "deny", res_bundle_cancel)
      self.assertIn("SCAR-PROC-0102", res_bundle_cancel.get("reason", ""))

  def test_blocker3_rejects_multi_question_smuggling_and_non_commit_pickers(
      self,
  ) -> None:
    """BLOCKER-3: Requires strictly one Target 50 commit/autopilot question with commit anchor."""
    from lib.guards.t50_commit_prompt import (
        is_t50_commit_autopilot_ask_question_call,
    )

    # Bundled multi-question call smuggling an extra unrelated question must be rejected
    smuggled = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": "How to proceed with Target 50 commit?",
                    "options": [
                        "Approve commit and continue without autopilot",
                        "Approve commit and continue to make finish with autopilot",
                    ],
                },
                {
                    "question": "Should we also refactor unrelated module X?",
                    "options": ["Yes", "No"],
                },
            ]
        },
    }
    self.assertFalse(is_t50_commit_autopilot_ask_question_call(smuggled))

    # Non-commit picker mentioning without/with autopilot must be rejected
    non_commit = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": "Choose flight simulator mode",
                    "options": [
                        "Continue manually without autopilot",
                        "Continue with autopilot enabled",
                    ],
                }
            ]
        },
    }
    self.assertFalse(is_t50_commit_autopilot_ask_question_call(non_commit))

  def test_blocker4_post_compaction_live_transcript_t50_ask_decline_disarms_autopilot(
      self,
  ) -> None:
    """BLOCKER-4: Resumed/compacted live transcript T50 ask_question decline revokes autopilot."""
    import io
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards.turn_boundary import is_verified_autopilot_armed

    helper = TestT50PostAnswerCommitAndAutopilotFlow()
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir, anchor_tr = helper._setup_t50_repo(ws_dir, with_review=True)
      with open(anchor_tr, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal ready with 50_commit_msg.txt.",
                "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "GENERIC",
                "content": (
                    "A1: Approve commit and continue to make finish with"
                    " Post-Commit Autopilot"
                ),
            })
            + "\n"
        )

      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              ws_dir,
              "arm-autopilot",
              "--transcript",
              anchor_tr,
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertTrue(is_verified_autopilot_armed(state_dir, anchor_tr))

      # Resumed/compacted live transcript receives a GENERIC no-autopilot or decline answer
      live_tr = os.path.join(ws_dir, "live_resumed.jsonl")
      _write_jsonl(
          live_tr,
          [
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "Commit proposal ready after rebase.",
                  "tool_calls": [{"name": "ask_question", "args": _t50_ask_args()}],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      "A1: Approve commit and continue to the next stage"
                      " without autopilot"
                  ),
              },
          ],
      )
      self.assertFalse(is_verified_autopilot_armed(state_dir, live_tr))

  def test_nbo4_opencode_option_objects_and_stop_hook_armed_or_non_t50_allows(
      self,
  ) -> None:
    """NBO-4: Supports OpenCode {label, description} option dicts and Stop hook armed/non-T50 allows."""
    import io
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards.stop_guard import evaluate_stop_hook
    from lib.guards.t50_commit_prompt import (
        is_t50_commit_autopilot_ask_question_call,
    )

    opencode_call = {
        "name": "question",
        "args": {
            "questions": [
                {
                    "question": "How would you like to proceed with Target 50 commit?",
                    "options": [
                        {
                            "label": "Standard gates",
                            "description": "Approve commit and continue to next stage without autopilot",
                        },
                        {
                            "label": "Autopilot",
                            "description": "Approve commit and continue to make finish with Post-Commit Autopilot",
                        },
                    ],
                }
            ]
        },
    }
    self.assertTrue(is_t50_commit_autopilot_ask_question_call(opencode_call))

    # Stop hook must return allow when autopilot is already armed at T50
    helper = TestT50PostAnswerCommitAndAutopilotFlow()
    with tempfile.TemporaryDirectory() as ws_armed:
      _, tr_path = helper._setup_t50_repo(ws_armed, with_review=True)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "USER_INPUT",
                "content": "Commit approved with autopilot to make finish.",
            })
            + "\n"
        )
      out, err = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              ws_armed,
              "arm-autopilot",
              "--transcript",
              tr_path,
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 5,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal `.workflow/state/50_commit_msg.txt` ready for approval.",
                "tool_calls": [],
            })
            + "\n"
        )
      res_armed = evaluate_stop_hook({
          "terminationReason": "NO_TOOL_CALL",
          "fullyIdle": True,
          "continuationActive": False,
          "workspacePaths": [ws_armed],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_armed["decision"], "allow", res_armed)

    # Stop hook must return allow for non-T50 active targets (T45, T60)
    stop_helper = TestT50StopHookAndDocsContract()
    for other_target, target_name in (("T45", "approved-review"), ("T60", "push")):
      with self.subTest(target=other_target), tempfile.TemporaryDirectory() as ws_other:
        state_dir, tr_path = stop_helper._make_t50_stop_workspace(ws_other)
        ActiveStateStore(state_dir).save(
            ActiveTargetState(
                target=other_target,
                target_name=target_name,
                previous_target="T40" if other_target == "T45" else "T50",
                ticket_id="GH-857",
                branch="feat/857-t50-stop",
            )
        )
        with open(tr_path, "a", encoding="utf-8") as fh:
          fh.write(
              json.dumps({
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Target 50 commit proposal `.workflow/state/50_commit_msg.txt` ready for approval.",
                  "tool_calls": [],
              })
              + "\n"
          )
        res_other = evaluate_stop_hook({
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
            "workspacePaths": [ws_other],
            "transcriptPath": tr_path,
        })
        self.assertEqual(res_other["decision"], "allow", res_other)


def _t50_three_option_ask_args(
    question: str = "How would you like to proceed with Target 50 commit?",
) -> dict:
  """Builds the canonical three-option Target 50 commit/autopilot/pause picker."""
  return {
      "questions": [
          {
              "question": question,
              "options": [
                  "Commit and continue with standard pause gates (T60 / T75).",
                  "Commit and continue with Post-Commit Autopilot (T50 -> T90).",
                  "Pause in chat first (to run /compact or switch /model).",
              ],
          }
      ]
  }


class TestT50PauseOptionThreeFlow(unittest.TestCase):
  """GH-868: Three-option Target 50 picker, Option 3 pause classification, Stop hook, and recovery."""

  def test_three_option_picker_matching_and_option3_fail_closed_classification(
      self,
  ) -> None:
    """GH-868 Slice 1: Accepts 3-option T50 pickers and classifies Option 3 fail-closed across formats."""
    from lib.guards.t50_commit_prompt import (
        classify_t50_commit_answer,
        find_latest_t50_commit_prompt_decision,
        is_t50_commit_autopilot_ask_question_call,
    )

    for tool_name in ("ask_question", "question", "AskUserQuestion"):
      with self.subTest(tool_name=tool_name):
        self.assertTrue(
            is_t50_commit_autopilot_ask_question_call({
                "name": tool_name,
                "args": _t50_three_option_ask_args(),
            })
        )

    opencode_three_opt = {
        "name": "question",
        "args": {
            "questions": [
                {
                    "question": "How would you like to proceed with Target 50 commit?",
                    "options": [
                        {
                            "label": "Standard pause gates",
                            "description": "Commit and continue with standard pause gates (T60 / T75).",
                        },
                        {
                            "label": "Post-Commit Autopilot",
                            "description": "Commit and continue with Post-Commit Autopilot (T50 -> T90).",
                        },
                        {
                            "label": "Pause in chat first",
                            "description": "Pause in chat first (to run /compact or switch /model).",
                        },
                    ],
                }
            ]
        },
    }
    self.assertTrue(is_t50_commit_autopilot_ask_question_call(opencode_three_opt))

    # Option 3 wording mentioning autopilot/continue must never count as a valid autopilot option
    deceptive_two_opt = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": "How would you like to proceed with Target 50 commit?",
                    "options": [
                        "Commit and continue with standard pause gates (T60 / T75).",
                        "Pause in chat first to run /compact or switch /model before continuing with autopilot.",
                    ],
                }
            ]
        },
    }
    self.assertFalse(is_t50_commit_autopilot_ask_question_call(deceptive_two_opt))

    # Option 1 ("standard pause gates") and Option 2 keep exact approval polarity
    self.assertEqual(
        classify_t50_commit_answer(
            "Commit and continue with standard pause gates (T60 / T75)."
        ),
        "approved_no_autopilot",
    )
    self.assertEqual(
        classify_t50_commit_answer(
            "Commit and continue with Post-Commit Autopilot (T50 -> T90)."
        ),
        "approved_autopilot",
    )

    # Option 3 pause, /compact, /model, and mixed wordings must fail closed as declined
    for pause_answer in (
        "Pause in chat first (to run /compact or switch /model).",
        "Pause in chat",
        "Pause first",
        "Pausing before commit",
        "/compact",
        "/model",
        "Run /compact or switch /model first",
        "Switch /model before continuing",
        "Pause in chat first to run /compact or switch /model before continuing with autopilot.",
        "Approve commit after I /compact and switch models",
        "Continue with autopilot after /model switch",
        "Downgrade model before committing",
    ):
      with self.subTest(pause_answer=pause_answer):
        self.assertEqual(classify_t50_commit_answer(pause_answer), "declined")

    # Multi-format Option 3 response extraction (Antigravity GENERIC, OpenCode "Q"="A", USER_INPUT)
    format_cases = (
        (
            "antigravity_generic",
            {
                "step_index": 5,
                "type": "GENERIC",
                "content": "A1: Pause in chat first (to run /compact or switch /model).",
            },
        ),
        (
            "opencode_qa_pair",
            {
                "step_index": 5,
                "type": "TOOL_RESULT",
                "content": (
                    '"How would you like to proceed with Target 50 commit?"='
                    '"Pause in chat first (to run /compact or switch /model)."'
                ),
            },
        ),
        (
            "user_input_reply",
            {
                "step_index": 5,
                "type": "USER_INPUT",
                "content": "Pause in chat first (to run /compact or switch /model).",
            },
        ),
    )
    for label, resp_step in format_cases:
      with self.subTest(format=label):
        steps = [
            {"step_index": 1, "type": "USER_INPUT", "content": "Review approved"},
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "content": "Entering T50",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {
                            "CommandLine": (
                                "make -f .workflow/state/Makefile commit APPROVED=1"
                            )
                        },
                    }
                ],
            },
            {"step_index": 3, "type": "GENERIC", "content": "SUCCESS: T45 -> T50"},
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": "Commit proposal ready with 50_commit_msg.txt.",
                "tool_calls": [
                    {
                        "name": "ask_question",
                        "args": _t50_three_option_ask_args(),
                    }
                ],
            },
            resp_step,
        ]
        dec = find_latest_t50_commit_prompt_decision(steps, last_t50_entry_pos=1)
        self.assertEqual(dec.status, "declined", dec)
        self.assertEqual(dec.response_pos, 4, dec)

  def test_stop_hook_allows_option3_pause_reply_and_reflex_lists_three_options(
      self,
  ) -> None:
    """GH-868 Slice 2: Stop hook allows Option 3 pause reply printing autopilot phrase and lists 3 options on plain-text continue."""
    from lib.guards.stop_guard import evaluate_stop_hook

    stop_helper = TestT50StopHookAndDocsContract()

    # 1. Option 3 completed answer followed by agent pause reply printing exact continuation phrase must allow
    resp_formats = (
        (
            "antigravity_generic",
            {
                "step_index": 5,
                "type": "GENERIC",
                "content": "A1: Pause in chat first (to run /compact or switch /model).",
            },
        ),
        (
            "opencode_qa_pair",
            {
                "step_index": 5,
                "type": "TOOL_RESULT",
                "content": (
                    '"How would you like to proceed with Target 50 commit?"='
                    '"Pause in chat first (to run /compact or switch /model)."'
                ),
            },
        ),
        (
            "user_input_reply",
            {
                "step_index": 5,
                "type": "USER_INPUT",
                "content": "Pause in chat first (to run /compact or switch /model).",
            },
        ),
    )
    for label, resp_step in resp_formats:
      with self.subTest(format=label), tempfile.TemporaryDirectory() as ws_dir:
        _, tr_path = stop_helper._make_t50_stop_workspace(ws_dir)
        with open(tr_path, "a", encoding="utf-8") as fh:
          fh.write(
              json.dumps({
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Commit proposal ready with `.workflow/state/50_commit_msg.txt`.",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": _t50_three_option_ask_args(),
                      }
                  ],
              })
              + "\n"
          )
          fh.write(json.dumps(resp_step) + "\n")
          fh.write(
              json.dumps({
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": (
                      "Paused in chat at Target 50 before committing. Run `/compact` or"
                      " switch `/model` now. When ready, reply with:\n"
                      "- `Commit approved with autopilot to make finish` (Post-Commit Autopilot)\n"
                      "- `Commit approved` (standard pause gates without autopilot)"
                  ),
                  "tool_calls": [],
              })
              + "\n"
          )
        res = evaluate_stop_hook({
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
            "workspacePaths": [ws_dir],
            "transcriptPath": tr_path,
        })
        self.assertEqual(res["decision"], "allow", res)

    # 2. Plain-text Target 50 prompt without ask_question must instruct calling ask_question with three options
    with tempfile.TemporaryDirectory() as ws_plain:
      _, tr_path = stop_helper._make_t50_stop_workspace(ws_plain)
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "content": (
                    "Target 50 commit proposal ready. Review `.workflow/state/50_commit_msg.txt`"
                    " and reply to approve the commit or enable Post-Commit Autopilot."
                ),
                "tool_calls": [],
            })
            + "\n"
        )
      res_plain = evaluate_stop_hook({
          "terminationReason": "NO_TOOL_CALL",
          "fullyIdle": True,
          "continuationActive": False,
          "workspacePaths": [ws_plain],
          "transcriptPath": tr_path,
      })
      self.assertEqual(res_plain["decision"], "continue", res_plain)
      reason = res_plain.get("reason", "")
      self.assertIn("three options", reason)
      self.assertIn("pausing in chat", reason)
      self.assertIn("/compact", reason)
      self.assertIn("/model", reason)

  def test_option3_pause_blocks_actions_and_plain_chat_recovery_supersedes_with_compaction(
      self,
  ) -> None:
    """GH-868 Slice 3: Option 3 blocks commit/autopilot; later plain-chat reply (with /compact CHECKPOINT) cleanly recovers."""
    import io
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import (
        evaluate_advance_target_turn_boundary,
        evaluate_command_turn_boundary,
        has_verified_t50_ask_question_commit_approval,
        is_verified_autopilot_armed,
        verify_human_autopilot_authorization,
    )

    flow_helper = TestT50PostAnswerCommitAndAutopilotFlow()
    option3_variants = (
        (
            "antigravity_generic",
            {
                "step_index": 5,
                "type": "GENERIC",
                "content": (
                    "A1: Pause in chat first (to run /compact or switch /model)."
                ),
            },
        ),
        (
            "opencode_tool_result",
            {
                "step_index": 5,
                "type": "TOOL_RESULT",
                "content": (
                    '"How would you like to proceed with Target 50 commit?"='
                    '"Pause in chat first (to run /compact or switch /model)."'
                ),
            },
        ),
        (
            "user_input_answer",
            {
                "step_index": 5,
                "type": "USER_INPUT",
                "content": "Pause in chat first (to run /compact or switch /model).",
            },
        ),
    )

    for label, opt3_step in option3_variants:
      # Path A: Option 3 alone fails closed; subsequent plain-chat autopilot phrase (after CHECKPOINT) arms and allows commit
      with (
          self.subTest(path="autopilot_recovery", variant=label),
          tempfile.TemporaryDirectory() as ws_dir,
      ):
        state_dir, tr_path = flow_helper._setup_t50_repo(ws_dir, with_review=True)
        with open(tr_path, "a", encoding="utf-8") as fh:
          fh.write(
              json.dumps({
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Commit proposal ready with `.workflow/state/50_commit_msg.txt`.",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": _t50_three_option_ask_args(),
                      }
                  ],
              })
              + "\n"
          )
          fh.write(json.dumps(opt3_step) + "\n")
          fh.write(
              json.dumps({
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": (
                      "Paused in chat. Run /compact or switch /model, then reply"
                      ' "Commit approved with autopilot to make finish" or'
                      ' "Commit approved".'
                  ),
                  "tool_calls": [],
              })
              + "\n"
          )

        # Option 3 alone MUST block arm-autopilot, git commit, and T50 -> T60
        out, err = io.StringIO(), io.StringIO()
        rc_opt3 = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                ws_dir,
                "arm-autopilot",
                "--transcript",
                tr_path,
            ],
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc_opt3, 2, out.getvalue() + err.getvalue())
        self.assertIn("PROC-0102", err.getvalue())
        self.assertFalse(is_verified_autopilot_armed(state_dir, tr_path))
        self.assertFalse(
            has_verified_t50_ask_question_commit_approval(state_dir, tr_path)
        )

        res_commit_blocked = evaluate_tool_call({
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": (
                        "git commit -F .workflow/state/50_commit_msg.txt"
                    )
                },
            },
            "workspacePaths": [ws_dir],
            "transcriptPath": tr_path,
        })
        self.assertEqual(res_commit_blocked["decision"], "deny", res_commit_blocked)
        self.assertIn("SCAR-PROC-0102", res_commit_blocked.get("reason", ""))

        ok_exit, reason_exit = evaluate_advance_target_turn_boundary(
            "T50", "T60", tr_path, state_dir=state_dir
        )
        self.assertFalse(ok_exit)
        self.assertIn("SCAR-PROC-0102", reason_exit)

        # Operator runs /compact (CHECKPOINT) and replies with exact autopilot continuation phrase
        with open(tr_path, "a", encoding="utf-8") as fh:
          fh.write(
              json.dumps({
                  "step_index": 7,
                  "type": "CHECKPOINT",
                  "content": "Compacted conversation at Target 50.",
              })
              + "\n"
          )
          fh.write(
              json.dumps({
                  "step_index": 8,
                  "type": "USER_INPUT",
                  "content": "Commit approved with autopilot to make finish",
              })
              + "\n"
          )

        ok_auth, auth_reason, auth_step, _ = verify_human_autopilot_authorization(
            state_dir, transcript_path=tr_path
        )
        self.assertTrue(ok_auth, auth_reason)
        self.assertEqual(auth_step, 8)

        out2, err2 = io.StringIO(), io.StringIO()
        rc_arm = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                ws_dir,
                "arm-autopilot",
                "--transcript",
                tr_path,
            ],
            stdout=out2,
            stderr=err2,
        )
        self.assertEqual(rc_arm, 0, err2.getvalue())
        self.assertTrue(is_verified_autopilot_armed(state_dir, tr_path))

        res_commit_auto = evaluate_tool_call({
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": (
                        "git commit -F .workflow/state/50_commit_msg.txt"
                    )
                },
            },
            "workspacePaths": [ws_dir],
            "transcriptPath": tr_path,
        })
        self.assertEqual(res_commit_auto["decision"], "allow", res_commit_auto)

        ok_exit_auto, reason_exit_auto = evaluate_advance_target_turn_boundary(
            "T50", "T60", tr_path, state_dir=state_dir
        )
        self.assertTrue(ok_exit_auto, reason_exit_auto)

      # Path B: Option 3 + CHECKPOINT + plain-chat "Commit approved" recovers standard pause gates (no autopilot)
      with (
          self.subTest(path="standard_gates_recovery", variant=label),
          tempfile.TemporaryDirectory() as ws_std,
      ):
        state_dir, tr_path = flow_helper._setup_t50_repo(ws_std, with_review=True)
        with open(tr_path, "a", encoding="utf-8") as fh:
          fh.write(
              json.dumps({
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Commit proposal ready with `.workflow/state/50_commit_msg.txt`.",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": _t50_three_option_ask_args(),
                      }
                  ],
              })
              + "\n"
          )
          fh.write(json.dumps(opt3_step) + "\n")
          fh.write(
              json.dumps({
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": (
                      "Paused in chat. Reply 'Commit approved with autopilot to"
                      " make finish' or 'Commit approved'."
                  ),
                  "tool_calls": [],
              })
              + "\n"
          )
          fh.write(
              json.dumps({
                  "step_index": 7,
                  "type": "CHECKPOINT",
                  "content": "Compacted conversation at Target 50.",
              })
              + "\n"
          )
          fh.write(
              json.dumps({
                  "step_index": 8,
                  "type": "USER_INPUT",
                  "content": "Commit approved",
              })
              + "\n"
          )

        # arm-autopilot MUST stay blocked on plain "Commit approved"
        out_std, err_std = io.StringIO(), io.StringIO()
        rc_std_arm = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                ws_std,
                "arm-autopilot",
                "--transcript",
                tr_path,
            ],
            stdout=out_std,
            stderr=err_std,
        )
        self.assertEqual(rc_std_arm, 2, out_std.getvalue() + err_std.getvalue())
        self.assertIn("PROC-0102", err_std.getvalue())
        self.assertFalse(is_verified_autopilot_armed(state_dir, tr_path))

        # Turn boundary and PreToolUse MUST supersede Option 3 decline for standard-gate commit
        ok_cmd, reason_cmd = evaluate_command_turn_boundary(
            "T50", tr_path, state_dir=state_dir
        )
        self.assertTrue(ok_cmd, reason_cmd)

        res_commit_std = evaluate_tool_call({
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": (
                        "git commit -F .workflow/state/50_commit_msg.txt"
                    )
                },
            },
            "workspacePaths": [ws_std],
            "transcriptPath": tr_path,
        })
        self.assertEqual(res_commit_std["decision"], "force_ask", res_commit_std)

        ok_exit_std, reason_exit_std = evaluate_advance_target_turn_boundary(
            "T50", "T60", tr_path, state_dir=state_dir
        )
        self.assertTrue(ok_exit_std, reason_exit_std)

  def test_round1_blocker1_and_blocker2_branch_isolated_option3_falsification(
      self,
  ) -> None:
    """GH-868 Round 1 BLOCKER-1/2 & NBO-2: Falsifies each Option 3 decline branch in isolation."""
    from lib.guards.t50_commit_prompt import (
        classify_t50_commit_answer,
        is_t50_commit_autopilot_ask_question_call,
    )

    def _picker_with_option2(opt2: str) -> dict:
      return {
          "name": "ask_question",
          "args": {
              "questions": [
                  {
                      "question": "How would you like to proceed with Target 50 commit?",
                      "options": [
                          "Commit and continue with standard pause gates (T60 / T75).",
                          opt2,
                      ],
                  }
              ]
          },
      }

    # Branch 1 (pause/paused/pauses/pausing) isolated with affirmative verb + autopilot, no /compact or /model
    for ans in (
        "Pause in chat before continuing with autopilot",
        "Pause first before proceeding",
        "Pauses in chat before continuing with autopilot",
        "Pausing in chat before continuing",
    ):
      with self.subTest(branch="pause", answer=ans):
        self.assertEqual(classify_t50_commit_answer(ans), "declined")
    for deceptive in (
        "Pause in chat before continuing with autopilot",
        "Pauses in chat before continuing with autopilot",
    ):
      with self.subTest(branch="pause_option", option=deceptive):
        self.assertFalse(
            is_t50_commit_autopilot_ask_question_call(_picker_with_option2(deceptive))
        )

    # Branch 2 (compact/compacting/compaction) isolated with affirmative verb + autopilot, no / or pause or model
    for ans in (
        "Compact first and continue with autopilot",
        "Continue after compacting context",
        "Proceed with autopilot after compaction",
    ):
      with self.subTest(branch="compact", answer=ans):
        self.assertEqual(classify_t50_commit_answer(ans), "declined")
    self.assertFalse(
        is_t50_commit_autopilot_ask_question_call(
            _picker_with_option2(
                "Compact context first before continuing with autopilot"
            )
        )
    )

    # Branch 3 (natural-language model switching with direction/qualifier adjectives) isolated, no /model or pause
    for ans in (
        "Switch to a faster model before continuing with autopilot",
        "Continue with autopilot after switching to a cheaper model",
        "Switch back to my fast model before continuing",
        "Downgrade to a smaller model before proceeding with autopilot",
        "Change to a different model and then proceed",
        "Switch models before continuing with autopilot",
        "Upgrade to a smarter model before continuing with autopilot",
    ):
      with self.subTest(branch="model_switch", answer=ans):
        self.assertEqual(classify_t50_commit_answer(ans), "declined")
    for deceptive in (
        "Switch to a faster model before continuing with autopilot",
        "Switch back to my fast model before continuing with autopilot",
        "Downgrade to a cheaper model before continuing with autopilot",
    ):
      with self.subTest(branch="model_switch_option", option=deceptive):
        self.assertFalse(
            is_t50_commit_autopilot_ask_question_call(_picker_with_option2(deceptive))
        )

    # Branch 4 (slash commands /compact and /model) isolated with affirmative verb + autopilot
    for ans in (
        "Continue with autopilot after /compact",
        "Continue with autopilot after /model",
    ):
      with self.subTest(branch="slash_cmd", answer=ans):
        self.assertEqual(classify_t50_commit_answer(ans), "declined")
    self.assertFalse(
        is_t50_commit_autopilot_ask_question_call(
            _picker_with_option2("Continue with autopilot after /model")
        )
    )

    # Benign commit labels mentioning domain word "model" or "pause gates" must NOT false-positive
    self.assertEqual(
        classify_t50_commit_answer(
            "Approve commit of user model refactor and continue without autopilot"
        ),
        "approved_no_autopilot",
    )
    self.assertEqual(
        classify_t50_commit_answer(
            "Approve commit of data model changes and continue with autopilot"
        ),
        "approved_autopilot",
    )
    self.assertEqual(
        classify_t50_commit_answer(
            "Commit and continue with standard pause gates (T60 / T75)."
        ),
        "approved_no_autopilot",
    )


if __name__ == "__main__":
  unittest.main()

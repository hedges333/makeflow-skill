#!/usr/bin/env python3
"""Hermetic unit and CLI boundary tests for Target 90 Stop hook guard (GH-479)."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.active_state import ActiveStateStore, ActiveTargetState  # noqa: E402
from lib.guards.stop_guard import (  # noqa: E402
    STOP_HOOK_SYSTEM_MARKER,
    evaluate_stop_hook,
    extract_final_turn_planner_text,
    has_release_prompt_signals,
    main as stop_guard_main,
)
from lib.guards.turn_boundary import (  # noqa: E402
    evaluate_ask_question_turn_boundary,
    is_human_approval_step,
    is_subagent_wakeup_step,
    resolve_t90_entry_step_index,
)

STOP_GUARD_SCRIPT = os.path.join(_REPO_ROOT, "scripts", "stop_guard.py")


def _write_jsonl(path, records):
  """Writes JSONL step dictionaries into ``path``."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    for rec in records:
      fh.write(json.dumps(rec) + "\n")


def _clean_env(home_dir):
  """Returns an environment scrubbed of MAKEFILE_WORKFLOW_* overrides and host HOME."""
  env = {
      k: v
      for k, v in os.environ.items()
      if not k.startswith("MAKEFILE_WORKFLOW_")
  }
  env["HOME"] = home_dir
  env["MAKEFLOW_DISABLE_ALERTS"] = "1"
  env["MAKEFLOW_DISABLE_TERMINAL_TITLE"] = "1"
  return env


@contextlib.contextmanager
def _isolated_workspace(
    target="T90",
    complete=False,
    status="ACTIVE",
    prompt_on_finish=True,
    gate_entry=None,
    supervisor_conversation_id="",
):
  """Yields ``(ws_dir, state_dir, transcript_path, fake_home)`` in isolated temp dirs."""
  with (
      tempfile.TemporaryDirectory() as ws_dir,
      tempfile.TemporaryDirectory() as fake_home,
      tempfile.TemporaryDirectory() as hook_cwd,
  ):
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)

    if target is not None:
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target=target,
              target_name="finish" if target == "T90" else "work",
              previous_target="T80" if target == "T90" else "T10",
              status="COMPLETE" if complete else status,
              complete=complete,
              ticket_id="GH-479",
              branch="main" if target == "T90" else "feat/479-stop-hook",
              supervisor_conversation_id=supervisor_conversation_id,
          )
      )

    cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
    with open(cfg_path, "w", encoding="utf-8") as fh:
      json.dump({"release": {"promptOnFinish": prompt_on_finish}}, fh)

    if gate_entry is not None:
      with open(
          os.path.join(state_dir, "gate_entry.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(gate_entry, fh)

    transcript_path = os.path.join(ws_dir, "logs", "transcript.jsonl")
    with (
        mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
        mock.patch("os.getcwd", return_value=hook_cwd),
    ):
      yield ws_dir, state_dir, transcript_path, fake_home


def _release_ask_question_step(step_index):
  """Builds a PLANNER_RESPONSE step invoking ask_question with SemVer options."""
  return {
      "step_index": step_index,
      "type": "PLANNER_RESPONSE",
      "content": (
          "Choose a release level: Unreleased, patch, minor, or major."
      ),
      "tool_calls": [
          {
              "name": "ask_question",
              "args": {
                  "questions": [
                      {
                          "question": "Which SemVer release action?",
                          "options": [
                              "(Recommended) Keep Unreleased",
                              "Cut patch release",
                              "Cut minor release",
                              "Cut major release",
                          ],
                      }
                  ]
              },
          }
      ],
  }


def _plain_release_prompt_step(step_index):
  """Builds a plain-text PLANNER_RESPONSE printing SemVer release choices."""
  return {
      "step_index": step_index,
      "type": "PLANNER_RESPONSE",
      "content": (
          "Ledger updates are pushed. Would you like to keep changes "
          "Unreleased, or cut a patch, minor, or major release?"
      ),
      "tool_calls": [],
  }


def _stop_payload(
    ws_dir,
    transcript_path,
    termination_reason="NO_TOOL_CALL",
    fully_idle=True,
    continuation_active=False,
    omit_continuation_active=False,
):
  """Builds a Stop hook stdin payload dictionary."""
  payload = {
      "hookEventName": "Stop",
      "terminationReason": termination_reason,
      "fullyIdle": fully_idle,
      "workspacePaths": [ws_dir],
      "transcriptPath": transcript_path,
      "conversationId": "conv-gh-479",
  }
  if not omit_continuation_active:
    payload["continuationActive"] = continuation_active
  return payload


class TestStopGuardSignalsAndTranscriptExtraction(unittest.TestCase):
  """Tests SemVer release prompt signal matching and turn text extraction (GH-479)."""

  def test_has_release_prompt_signals_matches_semver_options(self):
    """Detects Unreleased plus patch/minor/major tokens across prose and markdown."""
    self.assertTrue(
        has_release_prompt_signals(
            "Would you like to stay Unreleased or cut a patch, minor, or major release?"
        )
    )
    self.assertTrue(
        has_release_prompt_signals(
            "Options:\n- **Unreleased** (Recommended)\n- `patch` (v1.2.3)\n- `minor` (v1.3.0)"
        )
    )

  def test_has_release_prompt_signals_rejects_false_positives_and_scar_drafts(self):
    """Rejects single accidental word hits, substring collisions, error escalations, and Class 1 scar drafts."""
    self.assertFalse(has_release_prompt_signals(""))
    self.assertFalse(has_release_prompt_signals(None))
    self.assertFalse(
        has_release_prompt_signals(
            "Push of Unreleased CHANGELOG.md patch failed with exit code 1. Please advise."
        )
    )
    self.assertFalse(
        has_release_prompt_signals(
            "The unreleased feature was patched for a minority and majority of users."
        )
    )
    self.assertFalse(
        has_release_prompt_signals(
            "Here is the Class 1 scar draft for review:\n"
            "- **Title**: Enforce ask_question on Target 90 release prompts\n"
            "- **Category**: HCI\n"
            "- **Wound**: Agents printed Unreleased, patch, minor, and major in plain chat.\n"
            "- **Trap**: Relying only on PreToolUse at make finish.\n"
            "- **Permanent Reflex**: Invoke ask_question for SemVer release choices.\n"
            "- **Socratic Probe**: Did you call ask_question before stopping?\n"
        )
    )

  def test_extract_final_turn_planner_text_handles_truncation_and_boundaries(self):
    """Recovers truncated content from transcript_full.jsonl and ignores pre-entry or tool-call steps."""
    with tempfile.TemporaryDirectory() as tmpdir:
      tr_path = os.path.join(tmpdir, "transcript.jsonl")
      full_path = os.path.join(tmpdir, "transcript_full.jsonl")
      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Finish GH-479"},
          {
              "step_index": 5,
              "type": "PLANNER_RESPONSE",
              "content": "Ledger updated... [truncated]",
              "truncated_fields": ["content"],
              "tool_calls": [],
          },
      ]
      _write_jsonl(tr_path, steps)
      _write_jsonl(
          full_path,
          [
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "content": (
                      "Ledger updated.\nChoose Unreleased, patch, minor, or major."
                  ),
              }
          ],
      )

      recovered = extract_final_turn_planner_text(
          steps, transcript_path=tr_path, entry_step_idx=2
      )
      self.assertIn("Unreleased", recovered)
      self.assertIn("major", recovered)

      # Step at or before entry_step_idx is ignored
      self.assertEqual(
          extract_final_turn_planner_text(
              steps, transcript_path=tr_path, entry_step_idx=5
          ),
          "",
      )

      # PLANNER_RESPONSE with tool_calls is ignored
      with_tools = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Finish"},
          {
              "step_index": 6,
              "type": "PLANNER_RESPONSE",
              "content": "Unreleased, patch, minor, major",
              "tool_calls": [{"name": "ask_question", "args": {}}],
          },
      ]
      self.assertEqual(
          extract_final_turn_planner_text(with_tools, entry_step_idx=2),
          "",
      )

      # Earlier-turn plain-text release prompt before latest USER_INPUT is ignored
      prior_turn_only = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Finish"},
          _plain_release_prompt_step(4),
          {"step_index": 7, "type": "USER_INPUT", "content": "New question"},
      ]
      self.assertEqual(
          extract_final_turn_planner_text(prior_turn_only, entry_step_idx=2),
          "",
      )

  def test_resolve_t90_entry_step_index_uses_gate_entry_or_transcript(self):
    """Resolves T90 entry step index from gate_entry.json or T90 transition step."""
    steps = [
        {"step_index": 1, "type": "USER_INPUT", "content": "Land PR"},
        {
            "step_index": 4,
            "type": "PLANNER_RESPONSE",
            "content": "Entering T90",
            "tool_calls": [
                {
                    "name": "run_command",
                    "args": {
                        "CommandLine": "make -f .workflow/state/Makefile codified-scars-consolidated"
                    },
                }
            ],
        },
        _plain_release_prompt_step(9),
    ]
    self.assertEqual(
        resolve_t90_entry_step_index(
            steps, entry={"gate": "T90", "entryStepIndex": 6}
        ),
        6,
    )
    self.assertEqual(resolve_t90_entry_step_index(steps, entry=None), 4)
    for bad_idx in (True, False, -3):
      with self.subTest(entryStepIndex=bad_idx):
        self.assertEqual(
            resolve_t90_entry_step_index(
                steps, entry={"gate": "T90", "entryStepIndex": bad_idx}
            ),
            4,
        )


class TestEvaluateStopHook(unittest.TestCase):
  """Tests evaluate_stop_hook continue, allow, loop-guard, and safety preconditions (GH-479)."""

  def test_continue_on_plain_text_t90_release_prompt(self):
    """Returns decision=continue when all Target 90 Stop guard preconditions hold."""
    with _isolated_workspace(
        target="T90",
        complete=False,
        prompt_on_finish=True,
        gate_entry={"gate": "T90", "entryStepIndex": 2},
    ) as (ws_dir, _state_dir, tr_path, _home):
      _write_jsonl(
          tr_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Merge and finish"},
              _plain_release_prompt_step(5),
          ],
      )
      res = evaluate_stop_hook(_stop_payload(ws_dir, tr_path))
      self.assertEqual(res["decision"], "continue")
      reason = res["reason"]
      self.assertIn(STOP_HOOK_SYSTEM_MARKER, reason)
      self.assertIn("TARGET90_RELEASE_PROMPT_REQUIRED", reason)
      self.assertIn("SCAR-HCI-0008", reason)
      self.assertIn("ask_question", reason)
      for token in ("Unreleased", "patch", "minor", "major"):
        self.assertIn(token, reason)

  def test_continue_when_continuation_active_omitted_proto3_default(self):
    """Treats omitted continuationActive (proto3 default false) as non-continuing."""
    with _isolated_workspace(
        target="T90",
        gate_entry={"gate": "T90", "entryStepIndex": 1},
    ) as (ws_dir, _state_dir, tr_path, _home):
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Proceed"},
              _plain_release_prompt_step(4),
          ],
      )
      res = evaluate_stop_hook(
          _stop_payload(ws_dir, tr_path, omit_continuation_active=True)
      )
      self.assertEqual(res["decision"], "continue")

  def test_continue_falls_back_to_gate_entry_transcript_path_when_payload_omits_it(
      self,
  ):
    """Uses gate_entry.json transcriptPath fallback when Stop payload omits transcriptPath."""
    with _isolated_workspace(target="T90") as (ws_dir, state_dir, tr_path, _home):
      with open(
          os.path.join(state_dir, "gate_entry.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "gate": "T90",
                "entryStepIndex": 1,
                "transcriptPath": tr_path,
            },
            fh,
        )
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Finish"},
              _plain_release_prompt_step(4),
          ],
      )
      payload = _stop_payload(ws_dir, tr_path)
      payload.pop("transcriptPath")
      res = evaluate_stop_hook(payload)
      self.assertEqual(res["decision"], "continue")

  def test_continue_when_transcript_content_truncated_and_recovered_from_full(self):
    """Recovers release options from transcript_full.jsonl when compact transcript truncates content."""
    with _isolated_workspace(
        target="T90",
        gate_entry={"gate": "T90", "entryStepIndex": 2},
    ) as (ws_dir, _state_dir, tr_path, _home):
      full_path = os.path.join(os.path.dirname(tr_path), "transcript_full.jsonl")
      _write_jsonl(
          tr_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Finish"},
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "content": "Target 90 summary... [truncated]",
                  "truncated_fields": ["content"],
                  "tool_calls": [],
              },
          ],
      )
      _write_jsonl(
          full_path,
          [
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "content": (
                      "Target 90 summary.\n"
                      "Select Unreleased, patch, minor, or major."
                  ),
              }
          ],
      )
      res = evaluate_stop_hook(_stop_payload(ws_dir, tr_path))
      self.assertEqual(res["decision"], "continue")

  def test_continue_when_post_t90_release_ask_question_was_denied_or_pre_t90(self):
    """Requires a completed post-T90 release ask_question; denied or pre-T90 calls do not satisfy it."""
    with _isolated_workspace(
        target="T90",
        gate_entry={"gate": "T90", "entryStepIndex": 5},
    ) as (ws_dir, _state_dir, tr_path, _home):
      _write_jsonl(
          tr_path,
          [
              _release_ask_question_step(2),
              {"step_index": 3, "type": "TOOL_RESULT", "content": "Keep Unreleased"},
              {"step_index": 6, "type": "USER_INPUT", "content": "Continue T90"},
              _release_ask_question_step(7),
              {
                  "step_index": 8,
                  "type": "TOOL_RESULT",
                  "content": "BLOCKED: [SCAR-HCI-0008] ASK_QUESTION_WITHOUT_CHAT_CONTEXT",
              },
              _plain_release_prompt_step(9),
          ],
      )
      res = evaluate_stop_hook(_stop_payload(ws_dir, tr_path))
      self.assertEqual(res["decision"], "continue")

  def test_allow_when_completed_post_t90_release_ask_question_exists(self):
    """Returns decision=allow once a post-T90 release ask_question completed."""
    for response_step in (
        {"step_index": 6, "type": "TOOL_RESULT", "content": "Keep Unreleased"},
        {"step_index": 6, "type": "USER_INPUT", "content": "Keep Unreleased"},
    ):
      with self.subTest(response_type=response_step["type"]):
        with _isolated_workspace(
            target="T90",
            gate_entry={"gate": "T90", "entryStepIndex": 2},
        ) as (ws_dir, _state_dir, tr_path, _home):
          _write_jsonl(
              tr_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Finish"},
                  _release_ask_question_step(5),
                  response_step,
                  _plain_release_prompt_step(8),
              ],
          )
          res = evaluate_stop_hook(_stop_payload(ws_dir, tr_path))
          self.assertEqual(res, {"decision": "allow"})

  def test_allow_on_loop_guard_continuation_active_true(self):
    """Never forces a second continuation when continuationActive is True."""
    with _isolated_workspace(
        target="T90",
        gate_entry={"gate": "T90", "entryStepIndex": 1},
    ) as (ws_dir, _state_dir, tr_path, _home):
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Finish"},
              _plain_release_prompt_step(4),
          ],
      )
      res = evaluate_stop_hook(
          _stop_payload(ws_dir, tr_path, continuation_active=True)
      )
      self.assertEqual(res, {"decision": "allow"})

  def test_allow_on_non_no_tool_call_or_not_fully_idle(self):
    """Allows stopping for non-NO_TOOL_CALL reasons or when fullyIdle is not True."""
    with _isolated_workspace(
        target="T90",
        gate_entry={"gate": "T90", "entryStepIndex": 1},
    ) as (ws_dir, _state_dir, tr_path, _home):
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Finish"},
              _plain_release_prompt_step(4),
          ],
      )
      for reason in ("ERROR", "USER_CANCELED", "MAX_INVOCATIONS", "TERMINAL_STEP_TYPE", ""):
        with self.subTest(terminationReason=reason):
          res = evaluate_stop_hook(
              _stop_payload(ws_dir, tr_path, termination_reason=reason)
          )
          self.assertEqual(res, {"decision": "allow"})

      for idle_val in (False, None, "true", 1):
        with self.subTest(fullyIdle=idle_val):
          res = evaluate_stop_hook(
              _stop_payload(ws_dir, tr_path, fully_idle=idle_val)
          )
          self.assertEqual(res, {"decision": "allow"})

  def test_allow_on_non_t90_or_complete_t90_or_prompt_on_finish_false(self):
    """Allows stopping outside active T90, after make finish, or when promptOnFinish is false."""
    cases = [
        ("T20", False, True),
        ("T30", False, True),
        ("T75", False, True),
        ("T80", False, True),
        ("T90", True, True),
        ("T90", False, False),
        (None, False, True),
    ]
    for target, complete, prompt_on_finish in cases:
      with self.subTest(
          target=target, complete=complete, prompt_on_finish=prompt_on_finish
      ):
        with _isolated_workspace(
            target=target,
            complete=complete,
            prompt_on_finish=prompt_on_finish,
            gate_entry={"gate": "T90", "entryStepIndex": 1},
        ) as (ws_dir, _state_dir, tr_path, _home):
          _write_jsonl(
              tr_path,
              [
                  {"step_index": 0, "type": "USER_INPUT", "content": "Finish"},
                  _plain_release_prompt_step(4),
              ],
          )
          res = evaluate_stop_hook(_stop_payload(ws_dir, tr_path))
          self.assertEqual(res, {"decision": "allow"})

  def test_allow_on_class1_scar_draft_and_error_escalation_pauses(self):
    """Leaves legitimate Target 90 Class 1 scar draft reviews and error escalations unblocked."""
    pauses = [
        (
            "class1_scar_draft",
            "Please review this Class 1 synthetic scar draft before saving:\n"
            "- **Title**: Enforce ask_question on release prompts\n"
            "- **Wound**: Plain-text Unreleased, patch, minor, major prompts bypassed picker.\n"
            "- **Trap**: Checking only PreToolUse at make finish.\n"
            "- **Permanent Reflex**: Add a Stop hook guard.\n"
            "- **Socratic Probe**: Does the hook allow Class 1 scar drafts?",
        ),
        (
            "error_escalation",
            "Target 90 blocked: git push origin main failed with non-fast-forward "
            "while pushing Unreleased changelog patch. Please advise.",
        ),
    ]
    for label, text in pauses:
      with self.subTest(pause=label):
        with _isolated_workspace(
            target="T90",
            gate_entry={"gate": "T90", "entryStepIndex": 1},
        ) as (ws_dir, _state_dir, tr_path, _home):
          _write_jsonl(
              tr_path,
              [
                  {"step_index": 0, "type": "USER_INPUT", "content": "Finish"},
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "content": text,
                      "tool_calls": [],
                  },
              ],
          )
          res = evaluate_stop_hook(_stop_payload(ws_dir, tr_path))
          self.assertEqual(res, {"decision": "allow"})

  def test_allow_on_malformed_or_missing_context(self):
    """Fails open with decision=allow on non-dict payloads or missing transcripts."""
    self.assertEqual(evaluate_stop_hook(None), {"decision": "allow"})
    self.assertEqual(evaluate_stop_hook({}), {"decision": "allow"})
    with _isolated_workspace(target="T90") as (ws_dir, _state_dir, tr_path, _home):
      res = evaluate_stop_hook(_stop_payload(ws_dir, tr_path))
      self.assertEqual(res, {"decision": "allow"})


class TestStopGuardCliAndSystemMessageSafety(unittest.TestCase):
  """Tests scripts/stop_guard.py CLI, hooks.json wiring, and turn-boundary markers (GH-479)."""

  def test_hooks_json_registers_stop_hook_handler(self):
    """Verifies hooks.json registers a flat Stop handler invoking python3 ./scripts/stop_guard.py."""
    hooks_path = os.path.join(_REPO_ROOT, "hooks.json")
    with open(hooks_path, "r", encoding="utf-8") as fh:
      data = json.load(fh)
    guard = data.get("makeflow-guard", {})
    self.assertIn("Stop", guard)
    handlers = guard["Stop"]
    self.assertIsInstance(handlers, list)
    self.assertTrue(handlers)
    self.assertEqual(handlers[0].get("type"), "command")
    self.assertEqual(handlers[0].get("command"), "python3 ./scripts/stop_guard.py")

  def test_cli_subprocess_continue_allow_and_fail_open(self):
    """Verifies scripts/stop_guard.py handles continue, cwd fallback, empty stdin, and bad JSON."""
    self.assertTrue(os.path.isfile(STOP_GUARD_SCRIPT))
    with _isolated_workspace(
        target="T90",
        gate_entry={"gate": "T90", "entryStepIndex": 1},
    ) as (ws_dir, _state_dir, tr_path, fake_home):
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Finish GH-479"},
              _plain_release_prompt_step(4),
          ],
      )
      env = _clean_env(fake_home)
      payload_cwd_only = {
          "hookEventName": "Stop",
          "terminationReason": "NO_TOOL_CALL",
          "fullyIdle": True,
          "continuationActive": False,
          "cwd": ws_dir,
          "transcriptPath": tr_path,
      }
      proc_cont = subprocess.run(
          [sys.executable, STOP_GUARD_SCRIPT],
          input=json.dumps(payload_cwd_only),
          text=True,
          capture_output=True,
          cwd=_REPO_ROOT,
          env=env,
          check=True,
      )
      res_cont = json.loads(proc_cont.stdout)
      self.assertEqual(res_cont["decision"], "continue")
      self.assertIn("ask_question", res_cont["reason"])

      # Malformed JSON fails open with exit 0 and decision=allow
      proc_bad = subprocess.run(
          [sys.executable, STOP_GUARD_SCRIPT],
          input="{malformed-json",
          text=True,
          capture_output=True,
          cwd=_REPO_ROOT,
          env=env,
          check=True,
      )
      self.assertEqual(json.loads(proc_bad.stdout), {"decision": "allow"})

      # Empty stdin via in-process main() fails open with exit 0 and decision=allow
      out = io.StringIO()
      err = io.StringIO()
      code = stop_guard_main(
          args=[], stdout=out, stderr=err, stdin=io.StringIO("")
      )
      self.assertEqual(code, 0)
      self.assertEqual(err.getvalue(), "")
      self.assertEqual(json.loads(out.getvalue()), {"decision": "allow"})

  def test_stop_hook_system_message_does_not_spoof_wakeup_approval_or_break_chat_context(
      self,
  ):
    """Verifies Stop hook system messages stay excluded from wakeups/T20 approvals and keep SCAR-HCI-0008 chat context."""
    stop_sys_step = {
        "step_index": 6,
        "type": "SYSTEM_MESSAGE",
        "source": "SYSTEM",
        "content": (
            f"{STOP_HOOK_SYSTEM_MARKER} [SCAR-ID: SCAR-HCI-0008] "
            "TARGET90_RELEASE_PROMPT_REQUIRED [Approved] plan.md"
        ),
    }
    generic_stop_step = {
        "step_index": 6,
        "type": "SYSTEM_MESSAGE",
        "source": "SYSTEM",
        "content": "Continuation reason injected by a Stop hook.",
    }
    self.assertFalse(is_subagent_wakeup_step(stop_sys_step))
    self.assertFalse(is_subagent_wakeup_step(generic_stop_step))
    self.assertFalse(is_human_approval_step(stop_sys_step, gate="T20"))

    with _isolated_workspace(
        target="T90",
        gate_entry={"gate": "T90", "entryStepIndex": 1},
    ) as (_ws_dir, state_dir, tr_path, _home):
      _write_jsonl(
          tr_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Finish"},
              _plain_release_prompt_step(5),
              stop_sys_step,
              {
                  "step_index": 7,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {
                          "name": "ask_question",
                          "args": {
                              "questions": [
                                  {
                                      "question": "Release?",
                                      "options": [
                                          "Unreleased",
                                          "patch",
                                          "minor",
                                          "major",
                                      ],
                                  }
                              ]
                          },
                      }
                  ],
              },
          ],
      )
      allowed, reason = evaluate_ask_question_turn_boundary(
          tr_path, state_dir=state_dir
      )
      self.assertTrue(allowed, reason)


class TestStopHookAlertNotifications(unittest.TestCase):
  """Verifies GH-783 Stop hook allowlist audio alert policy, ownership, finish chime, and logging."""

  def _run_stop_script(self, payload, *, spawned_out):
    from lib.guards.stop_guard import StopGuardScript

    def _fake_popen(argv, **kwargs):
      spawned_out.append((argv, kwargs))
      return mock.MagicMock()

    out = io.StringIO()
    err = io.StringIO()
    with mock.patch("lib.alert_sound.shutil.which", side_effect=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None), \
         mock.patch("lib.alert_sound.subprocess.Popen", side_effect=_fake_popen), \
         mock.patch("lib.alert_sound.sys.platform", "linux"), \
         mock.patch("lib.alert_sound._is_wsl", return_value=False), \
         mock.patch("lib.guards.alert_policy.is_temporary_directory_name", return_value=False), \
         mock.patch.dict(
             os.environ,
             {
                 "MAKEFLOW_DISABLE_TERMINAL_TITLE": "1",
                 "MAKEFILE_WORKFLOW_NOTIFICATIONS_LOG_FILE": "",
             },
             clear=False,
         ):
      os.environ.pop("MAKEFLOW_DISABLE_ALERTS", None)
      rc = StopGuardScript().execute(
          args=[],
          stdin=io.StringIO(json.dumps(payload)),
          stdout=out,
          stderr=err,
      )
    self.assertEqual(rc, 0, f"stderr={err.getvalue()}")
    return json.loads(out.getvalue())

  def test_stop_guard_plays_on_idle_normal_and_error_stops_respecting_toggles(
      self,
  ) -> None:
    """Plays detached sound on supervisor idle NO_TOOL_CALL/error Stops and respects onStop/onError toggles."""
    with _isolated_workspace(
        target="T20", supervisor_conversation_id="sup-cid-1"
    ) as (ws_dir, _state_dir, tr_path, _home):
      sound_file = os.path.join(ws_dir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "onStop": True,
                    "onError": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      # Normal stop for supervisor plays
      spawned = []
      dec = self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(dec, {"decision": "allow"})
      self.assertEqual(len(spawned), 1)

      # Error stop for supervisor plays
      spawned.clear()
      dec = self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "ERROR",
          },
          spawned_out=spawned,
      )
      self.assertEqual(dec, {"decision": "allow"})
      self.assertEqual(len(spawned), 1)

      # onStop=False silences normal stop while onError=True still plays limit stop
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "onStop": False,
                    "onError": True,
                }
            },
            f,
        )
      spawned.clear()
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(spawned, [])

      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "MAX_TOKEN_BUDGET_EXCEEDED",
          },
          spawned_out=spawned,
      )
      self.assertEqual(len(spawned), 1)

      # onError=False silences error stop
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "onStop": True,
                    "onError": False,
                }
            },
            f,
        )
      spawned.clear()
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "MAX_INVOCATIONS",
          },
          spawned_out=spawned,
      )
      self.assertEqual(spawned, [])

  def test_stop_guard_silences_continue_non_idle_canceled_and_inactive_ticket(
      self,
  ) -> None:
    """Stays silent on continue, fullyIdle=False, USER_CANCELED, and inactive ticket."""
    with _isolated_workspace(
        target="T90",
        gate_entry={"gate": "T90", "entryStepIndex": 1},
        supervisor_conversation_id="sup-cid-1",
    ) as (ws_dir, state_dir, tr_path, _home):
      sound_file = os.path.join(ws_dir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump({"notifications": {"soundFile": sound_file}}, f)
      _write_jsonl(
          tr_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Finish"},
              _plain_release_prompt_step(2),
          ],
      )

      # 1. decision == "continue" stays silent
      spawned = []
      dec = self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(dec["decision"], "continue")
      self.assertEqual(spawned, [])

      # 2. fullyIdle=False (background command or subagent wait) stays silent
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": False,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(spawned, [])

      # 3. USER_CANCELED stays silent
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "USER_CANCELED",
          },
          spawned_out=spawned,
      )
      self.assertEqual(spawned, [])

      # 4. Inactive (COMPLETE) ticket stays silent when activeTicketOnly=True
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="finish",
              status="COMPLETE",
              complete=True,
              ticket_id="GH-641",
              supervisor_conversation_id="sup-cid-1",
          )
      )
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(spawned, [])

  def test_stop_guard_enforces_supervisor_conversation_id_allowlist(
      self,
  ) -> None:
    """Only Stop payloads matching active_target.json supervisorConversationId may ring (GH-783)."""
    from lib.guards.alert_policy import maybe_play_stop_alert

    with _isolated_workspace(
        target="T40", supervisor_conversation_id="sup-cid-1"
    ) as (ws_dir, state_dir, _tr_path, home_dir):
      sound_file = os.path.join(ws_dir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "logFile": "",
                    "flashTerminal": False,
                    "onStop": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      def _eval(conv_id, extra=None):
        spawned = []
        payload = {
            "workspacePaths": [ws_dir],
            "conversationId": conv_id,
            "fullyIdle": True,
            "terminationReason": "NO_TOOL_CALL",
        }
        if extra:
          payload.update(extra)
        out = maybe_play_stop_alert(
            payload,
            {"decision": "allow"},
            env={},
            home_dir=home_dir,
            which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
            popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
            is_temp_dir_fn=lambda _p: False,
        )
        return out, spawned

      # 1. Matching supervisorConversationId rings
      out_ok, spawned = _eval("sup-cid-1")
      self.assertTrue(out_ok.played)
      self.assertEqual(out_ok.reason, "ok")
      self.assertEqual(len(spawned), 1)

      # 2. Child subagent or run_workflow worker with different conversationId stays silent
      for other_cid in ("subagent-cid-99", "wf-worker-1", ""):
        with self.subTest(conversationId=other_cid):
          out_no, spawned = _eval(other_cid)
          self.assertFalse(out_no.played)
          self.assertEqual(out_no.reason, "not_supervisor_session")
          self.assertEqual(spawned, [])

      # 3. Active ticket lacking supervisorConversationId fails closed (allowlist-only)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T40",
              target_name="adversarial-review",
              status="ACTIVE",
              ticket_id="GH-783",
              supervisor_conversation_id="",
          )
      )
      out_missing, spawned = _eval("sup-cid-1")
      self.assertFalse(out_missing.played)
      self.assertEqual(out_missing.reason, "not_supervisor_session")
      self.assertEqual(spawned, [])

      # 4. Non-ticket chat with activeTicketOnly=False plays for normal Stop, silences explicit subagent payload
      ActiveStateStore(state_dir).clear()
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "logFile": "",
                    "flashTerminal": False,
                    "onStop": True,
                    "activeTicketOnly": False,
                }
            },
            f,
        )
      out_free, spawned = _eval("free-chat-1")
      self.assertTrue(out_free.played)
      self.assertEqual(len(spawned), 1)

      out_sub, spawned = _eval("free-sub-1", extra={"isSubagent": True})
      self.assertFalse(out_sub.played)
      self.assertEqual(out_sub.reason, "subagent_payload")
      self.assertEqual(spawned, [])

  def test_stop_guard_silences_compact_terminal_custom_hook_and_injected_response(
      self,
  ) -> None:
    """Only NO_TOOL_CALL and _ERROR_STOP_REASONS may ring; /compact TERMINAL_CUSTOM_HOOK stays silent (GH-783)."""
    from lib.guards.alert_policy import maybe_play_stop_alert

    with _isolated_workspace(
        target="T50", supervisor_conversation_id="sup-cid-1"
    ) as (ws_dir, _state_dir, _tr_path, home_dir):
      sound_file = os.path.join(ws_dir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "logFile": "",
                    "flashTerminal": False,
                    "onStop": True,
                    "onError": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      for reason in (
          "TERMINAL_CUSTOM_HOOK",
          "INJECTED_RESPONSE",
          "TERMINAL_STEP_TYPE",
      ):
        with self.subTest(terminationReason=reason):
          spawned = []
          outcome = maybe_play_stop_alert(
              {
                  "workspacePaths": [ws_dir],
                  "conversationId": "sup-cid-1",
                  "fullyIdle": True,
                  "terminationReason": reason,
              },
              {"decision": "allow"},
              env={},
              home_dir=home_dir,
              which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
              popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
              is_temp_dir_fn=lambda _p: False,
          )
          self.assertFalse(outcome.played)
          self.assertEqual(outcome.reason, "unrecognized_termination_reason")
          self.assertEqual(spawned, [])

      # Control: NO_TOOL_CALL still plays for supervisor
      spawned = []
      outcome_ok = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertTrue(outcome_ok.played)
      self.assertEqual(len(spawned), 1)

  def test_stop_guard_fails_open_when_alert_helper_raises(self) -> None:
    """Unexpected exception in maybe_play_stop_alert never breaks Stop stdout JSON (NBO-4)."""
    from lib.guards.stop_guard import StopGuardScript

    with _isolated_workspace(
        target="T20", supervisor_conversation_id="sup-cid-1"
    ) as (ws_dir, _state_dir, tr_path, _home):
      out = io.StringIO()
      err = io.StringIO()
      with mock.patch(
          "lib.guards.stop_guard.maybe_play_stop_alert",
          side_effect=RuntimeError("unexpected stop audio failure"),
      ):
        rc = StopGuardScript().execute(
            args=[],
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "conversationId": "sup-cid-1",
                    "transcriptPath": tr_path,
                    "fullyIdle": True,
                    "terminationReason": "NO_TOOL_CALL",
                })
            ),
            stdout=out,
            stderr=err,
        )
      self.assertEqual(rc, 0, f"stderr={err.getvalue()}")
      self.assertEqual(json.loads(out.getvalue()), {"decision": "allow"})

  def test_stop_guard_plays_one_shot_finish_sound_after_make_finish_under_active_ticket_only(
      self,
  ) -> None:
    """make finish preserves supervisor ownership; non-supervisor Stop leaves finish marker intact while supervisor plays finishSoundFile once (GH-692, GH-783)."""
    from lib.active_state import FINISH_ALERT_PENDING_FILENAME
    from lib.config.agent_paths import AgentPathRegistry
    from lib.gates.state_machine import _finalize_completed_ticket
    from lib.guards.alert_policy import maybe_play_stop_alert

    with _isolated_workspace(
        target="T90", supervisor_conversation_id="sup-cid-1"
    ) as (ws_dir, state_dir, _tr_path, home_dir):
      with open(
          os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"ticket_id": "GH-692", "title": "Alert bells"}, f)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "notifications": {
                    "logFile": "",
                    "flashTerminal": False,
                    "onStop": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      _finalize_completed_ticket(state_dir, ws_dir, "T90")
      marker_path = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
      self.assertTrue(os.path.isfile(marker_path))

      # 1. Non-supervisor Stop stays silent and does NOT consume the finish marker
      spawned = []
      outcome_child = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "child-cid-99",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertFalse(outcome_child.played)
      self.assertEqual(outcome_child.reason, "not_supervisor_session")
      self.assertEqual(spawned, [])
      self.assertTrue(os.path.isfile(marker_path))

      # 2. Supervisor Stop consumes marker and plays default horns_tada.mp3
      outcome = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertTrue(outcome.played)
      self.assertTrue(outcome.resolved_path.endswith("horns_tada.mp3"))
      self.assertEqual(len(spawned), 1)
      self.assertFalse(os.path.exists(marker_path))

      # 3. Subsequent idle Stop in completed workspace stays silent
      spawned.clear()
      outcome2 = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertFalse(outcome2.played)
      self.assertEqual(outcome2.reason, "no_active_ticket")
      self.assertEqual(spawned, [])

      # 4. Disabling finishSoundFile independently silences completion chime
      _finalize_completed_ticket(state_dir, ws_dir, "T90")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "notifications": {
                    "finishSoundFile": "off",
                    "logFile": "",
                    "flashTerminal": False,
                    "onStop": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )
      outcome_off = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertFalse(outcome_off.played)
      self.assertEqual(outcome_off.reason, "disabled")
      self.assertFalse(os.path.exists(marker_path))

      # 5. Relative finishSoundFile resolves against its declaring config layer
      profile = AgentPathRegistry(home_dir=home_dir).get_profile("gemini")
      global_dir = os.path.dirname(profile.global_config_path)
      os.makedirs(global_dir, exist_ok=True)
      custom_tada = os.path.join(global_dir, "my_tada.mp3")
      with open(custom_tada, "wb") as f:
        f.write(b"ID3tada")
      with open(profile.global_config_path, "w", encoding="utf-8") as f:
        json.dump({"notifications": {"finishSoundFile": "my_tada.mp3"}}, f)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": "local_only.mp3",
                    "logFile": "",
                    "flashTerminal": False,
                    "onStop": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )
      _finalize_completed_ticket(state_dir, ws_dir, "T90")
      spawned.clear()
      outcome_rel = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          agent="gemini",
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertTrue(outcome_rel.played)
      self.assertEqual(
          os.path.normpath(outcome_rel.resolved_path),
          os.path.normpath(custom_tada),
      )

  def test_stop_guard_logs_jsonl_and_flashes_terminal_on_ring(
      self,
  ) -> None:
    """Logs 14-field JSONL records, flashes terminal on ring only, and skips all side effects when disabled (GH-692, GH-783)."""
    from lib.guards.alert_policy import maybe_play_stop_alert

    with _isolated_workspace(
        target="T45", supervisor_conversation_id="sup-cid-1"
    ) as (ws_dir, _state_dir, _tr_path, home_dir):
      sound_file = os.path.join(ws_dir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      log_file = os.path.join(ws_dir, "alerts.log")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "logFile": log_file,
                    "flashTerminal": True,
                    "onStop": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      flashes = []
      spawned = []
      # 1. Suppressed Stop logs played=False, flashed=False and never flashes
      out_suppressed = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "other-cid-2",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("flash") or True,
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertFalse(out_suppressed.played)
      self.assertEqual(out_suppressed.reason, "not_supervisor_session")
      self.assertEqual(flashes, [])

      # 2. Supervisor Stop rings, flashes, and logs played=True, flashed=True
      out_played = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("flash") or True,
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertTrue(out_played.played)
      self.assertTrue(out_played.flashed)
      self.assertEqual(len(flashes), 1)

      with open(log_file, "r", encoding="utf-8") as fh:
        records = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(len(records), 2)
      self.assertEqual(records[0]["reason"], "not_supervisor_session")
      self.assertFalse(records[0]["flashed"])
      self.assertTrue(records[1]["played"])
      self.assertTrue(records[1]["flashed"])
      self.assertEqual(records[1]["hook"], "Stop")
      self.assertEqual(records[1]["conversationId"], "sup-cid-1")
      for key in (
          "timestamp",
          "hook",
          "ticketId",
          "workspace",
          "conversationId",
          "target",
          "toolName",
          "decision",
          "terminationReason",
          "fullyIdle",
          "played",
          "backend",
          "flashed",
          "reason",
      ):
        self.assertIn(key, records[1])

      # 3. MAKEFLOW_DISABLE_ALERTS=1 skips playback, flash, and log writes
      out_disabled = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={"MAKEFLOW_DISABLE_ALERTS": "1"},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("flash") or True,
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertFalse(out_disabled.played)
      self.assertEqual(out_disabled.reason, "disabled_by_env")
      with open(log_file, "r", encoding="utf-8") as fh:
        self.assertEqual(len([line for line in fh if line.strip()]), 2)

  def test_stop_guard_silences_temporary_workspace_without_playback_flash_or_log_writes(
      self,
  ) -> None:
    """Stripped-env temp workspaces never play audio, flash, or write to alerts.log (GH-783)."""
    from lib.guards.alert_policy import maybe_play_stop_alert

    with _isolated_workspace(
        target="T45", supervisor_conversation_id="sup-cid-1"
    ) as (ws_dir, _state_dir, _tr_path, home_dir):
      sound_file = os.path.join(ws_dir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      log_file = os.path.join(ws_dir, "alerts.log")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "logFile": log_file,
                    "flashTerminal": True,
                    "onStop": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )
      spawned = []
      flashes = []
      outcome = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-1",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("flash") or True,
      )
      self.assertFalse(outcome.played)
      self.assertFalse(outcome.flashed)
      self.assertEqual(outcome.reason, "temporary_workspace")
      self.assertEqual(spawned, [])
      self.assertEqual(flashes, [])
      self.assertFalse(os.path.exists(log_file))

  def test_stop_guard_delegate_flash_and_include_alert_meta_contract(
      self,
  ) -> None:
    """StopGuardScript omits alertEvent by default, attaches alertEvent when requested, and delegateFlash skips daemon PTY flash (GH-925)."""
    from lib.guards.alert_policy import maybe_play_stop_alert
    from lib.guards.stop_guard import StopGuardScript

    with _isolated_workspace(
        target="T45", supervisor_conversation_id="sup-cid-925"
    ) as (ws_dir, _state_dir, _tr_path, home_dir):
      sound_file = os.path.join(ws_dir, "chime.mp3")
      with open(sound_file, "wb") as fh:
        fh.write(b"ID3dummy")
      log_file = os.path.join(ws_dir, "alerts.log")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "notifications": {
                    "soundFile": sound_file,
                    "logFile": log_file,
                    "flashTerminal": True,
                    "onStop": True,
                    "activeTicketOnly": True,
                }
            },
            fh,
        )

      spawned = []
      flashes = []
      outcome = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-925",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
              "delegateFlash": True,
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("daemon_flash") or True,
          is_temp_dir_fn=lambda _p: False,
      )
      self.assertTrue(outcome.played)
      self.assertTrue(outcome.flashed)
      self.assertEqual(len(spawned), 1)
      self.assertEqual(flashes, [])

      # Default StopGuardScript stdout keeps strict protojson without alertEvent
      with mock.patch(
          "lib.guards.stop_guard.maybe_play_stop_alert", return_value=outcome
      ):
        out_default = io.StringIO()
        rc1 = StopGuardScript().execute(
            args=[],
            stdout=out_default,
            stderr=io.StringIO(),
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "conversationId": "sup-cid-925",
                    "fullyIdle": True,
                    "terminationReason": "NO_TOOL_CALL",
                })
            ),
        )
        self.assertEqual(rc1, 0)
        parsed_default = json.loads(out_default.getvalue())
        self.assertEqual(parsed_default, {"decision": "allow"})
        self.assertNotIn("alertEvent", parsed_default)

        out_meta = io.StringIO()
        rc2 = StopGuardScript().execute(
            args=[],
            stdout=out_meta,
            stderr=io.StringIO(),
            stdin=io.StringIO(
                json.dumps({
                    "workspacePaths": [ws_dir],
                    "conversationId": "sup-cid-925",
                    "fullyIdle": True,
                    "terminationReason": "NO_TOOL_CALL",
                    "delegateFlash": True,
                    "includeAlertMeta": True,
                })
            ),
        )
        self.assertEqual(rc2, 0)
        parsed_meta = json.loads(out_meta.getvalue())
        self.assertEqual(parsed_meta["decision"], "allow")
        self.assertIn("alertEvent", parsed_meta)
        self.assertTrue(parsed_meta["alertEvent"]["played"])
        self.assertTrue(parsed_meta["alertEvent"]["flash"])
        self.assertEqual(parsed_meta["alertEvent"]["hook"], "Stop")
        self.assertEqual(parsed_meta["alertEvent"]["pulses"], 3)

      # Finish alert marker ticketId propagates into alertEvent even when active_target.json is COMPLETE with empty ticketId
      from lib.guards.alert_policy import write_finish_alert_marker

      ActiveStateStore(_state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="finish",
              previous_target="T80",
              ticket_id="",
              branch="main",
              status="COMPLETE",
              supervisor_conversation_id="sup-cid-925",
          )
      )
      write_finish_alert_marker(
          _state_dir,
          ticket_id="GH-925",
          supervisor_conversation_id="sup-cid-925",
      )
      out_finish = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "sup-cid-925",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
              "delegateFlash": True,
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("daemon_flash") or True,
          is_temp_dir_fn=lambda _p: False,
      )
      from lib.guards.alert_policy import build_alert_event_metadata

      finish_meta = build_alert_event_metadata(
          out_finish,
          hook="Stop",
          payload={"workspacePaths": [ws_dir]},
          state_dir=_state_dir,
      )
      self.assertEqual(finish_meta["ticketId"], "GH-925")


if __name__ == "__main__":
  unittest.main()

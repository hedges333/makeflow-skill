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
  """Verifies GH-641 Stop hook audio alert gating, subagent suppression, and toggles."""

  def _run_stop_script(self, payload, *, spawned_out):
    from unittest import mock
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
    """Plays detached sound on idle normal/error Stops and respects onStop/onError toggles."""
    with _isolated_workspace(target="T20") as (ws_dir, _state_dir, tr_path, _home):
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

      # Normal stop plays
      spawned = []
      dec = self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(dec, {"decision": "allow"})
      self.assertEqual(len(spawned), 1)

      # Error stop plays
      spawned.clear()
      dec = self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "ERROR",
          },
          spawned_out=spawned,
      )
      self.assertEqual(dec, {"decision": "allow"})
      self.assertEqual(len(spawned), 1)

      # onStop=False silences normal stop while onError=True still plays ERROR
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
        target="T90", gate_entry={"gate": "T90", "entryStepIndex": 1}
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
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(dec["decision"], "continue")
      self.assertEqual(spawned, [])

      # 2. fullyIdle=False stays silent
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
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
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "USER_CANCELED",
          },
          spawned_out=spawned,
      )
      self.assertEqual(spawned, [])

      # 4. Inactive (COMPLETE) ticket stays silent when activeTicketOnly=True
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as f:
        json.dump(
            {
                "target": "T90",
                "targetName": "finish",
                "status": "COMPLETE",
                "complete": True,
                "ticketId": "GH-641",
            },
            f,
        )
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(spawned, [])

  def test_stop_guard_suppresses_active_subagent_and_resumes_after_wakeup(
      self,
  ) -> None:
    """Suppresses child subagent Stop and pre-wakeup supervisor Stop; plays after wakeup."""
    from lib.guards.turn_boundary import record_active_subagent

    with _isolated_workspace(target="T40") as (ws_dir, state_dir, tr_path, _home):
      sound_file = os.path.join(ws_dir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump({"notifications": {"soundFile": sound_file}}, f)

      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Review diff"},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "",
              "tool_calls": [
                  {
                      "name": "invoke_subagent",
                      "args": {"TypeName": "adversarial-critic"},
                  }
              ],
          },
      ]
      _write_jsonl(tr_path, steps)
      record_active_subagent(
          state_dir, "sup-cid-1", "adversarial-critic", transcript_path=tr_path
      )

      # 1. Child subagent Stop event -> silent
      spawned = []
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "subagent-cid-99",
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(spawned, [])

      # 2. Supervisor Stop yield before wakeup -> silent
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

      # 3. After subagent wakeup arrives in supervisor transcript -> plays!
      steps.append({
          "step_index": 3,
          "type": "SYSTEM_MESSAGE",
          "source": "SYSTEM",
          "content": "[Message] Critic review complete.",
      })
      _write_jsonl(tr_path, steps)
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
      self.assertEqual(len(spawned), 1)

  def test_stop_guard_fails_open_when_alert_helper_raises(self) -> None:
    """Unexpected exception in maybe_play_stop_alert never breaks Stop stdout JSON (NBO-4)."""
    from unittest import mock
    from lib.guards.stop_guard import StopGuardScript

    with _isolated_workspace(target="T20") as (ws_dir, _state_dir, tr_path, _home):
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

  def test_stop_guard_suppresses_terminal_step_type_even_when_on_stop_enabled(
      self,
  ) -> None:
    """Suppresses TERMINAL_STEP_TYPE Stop alerts even when onStop=True while keeping NO_TOOL_CALL active (GH-657)."""
    from lib.alert_sound import maybe_play_stop_alert

    with _isolated_workspace(target="T20") as (ws_dir, _state_dir, tr_path, _home):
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
                    "onStop": True,
                    "onError": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Work on GH-657"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "Ready for review.",
                  "tool_calls": [],
              },
          ],
      )

      spawned = []
      dec = self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "TERMINAL_STEP_TYPE",
          },
          spawned_out=spawned,
      )
      self.assertEqual(dec, {"decision": "allow"})
      self.assertEqual(spawned, [])

      outcome = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "TERMINAL_STEP_TYPE",
          },
          {"decision": "allow"},
          env={},
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
      )
      self.assertFalse(outcome.played)
      self.assertEqual(outcome.reason, "unrecognized_termination_reason")

      # Control: legitimate human NO_TOOL_CALL stop still plays
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(len(spawned), 1)

  def test_stop_guard_suppresses_non_human_subagent_transcripts_without_lock(
      self,
  ) -> None:
    """Suppresses subagent Stop alerts when transcript lacks human USER_INPUT even without active_subagent.json (GH-657)."""
    from lib.alert_sound import maybe_play_stop_alert

    with _isolated_workspace(target="T40") as (ws_dir, _state_dir, tr_path, _home):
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
                    "onStop": True,
                    "onError": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      # Subagent transcript (e.g. post-wakeup adversarial-critic race or research/self subagent)
      _write_jsonl(
          tr_path,
          [
              {
                  "step_index": 0,
                  "type": "SYSTEM_MESSAGE",
                  "source": "SYSTEM",
                  "content": "You are adversarial-critic.",
              },
              {
                  "step_index": 1,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Synthetic parent prompt.",
              },
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Review submitted.",
                  "tool_calls": [],
              },
          ],
      )

      spawned = []
      for reason in ("NO_TOOL_CALL", "ERROR"):
        with self.subTest(terminationReason=reason):
          dec = self._run_stop_script(
              {
                  "workspacePaths": [ws_dir],
                  "transcriptPath": tr_path,
                  "fullyIdle": True,
                  "terminationReason": reason,
              },
              spawned_out=spawned,
          )
          self.assertEqual(dec, {"decision": "allow"})
      self.assertEqual(spawned, [])

      outcome = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
      )
      self.assertFalse(outcome.played)
      self.assertEqual(outcome.reason, "non_human_transcript")

      # Control: human USER_INPUT transcript plays normally
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Review PR"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "Pausing for approval.",
                  "tool_calls": [],
              },
          ],
      )
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(len(spawned), 1)

  def test_stop_guard_suppresses_run_workflow_finish_tool_transcript(
      self,
  ) -> None:
    """Suppresses Stop alerts when final PLANNER_RESPONSE invoked finish tool, but plays on later human turn (GH-657)."""
    from lib.alert_sound import maybe_play_stop_alert

    with _isolated_workspace(target="T30") as (ws_dir, _state_dir, tr_path, _home):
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
                    "onStop": True,
                    "onError": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      # Final PLANNER_RESPONSE invokes finish followed by trailing tool-result step
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run shard"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "finish", "args": {"summary": "done"}}
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "source": "MODEL",
                  "content": "ok",
              },
          ],
      )

      spawned = []
      dec = self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(dec, {"decision": "allow"})
      self.assertEqual(spawned, [])

      outcome = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
      )
      self.assertFalse(outcome.played)
      self.assertEqual(outcome.reason, "workflow_finish_step")

      # Control: earlier turn called finish, later human turn ends normally -> plays
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run shard"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{"name": "finish", "args": {}}],
              },
              {"step_index": 2, "type": "USER_INPUT", "content": "Next task"},
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "Ready for your decision.",
                  "tool_calls": [],
              },
          ],
      )
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          spawned_out=spawned,
      )
      self.assertEqual(len(spawned), 1)

      # NBO-2: Earlier finish followed by new human USER_INPUT and pre-response ERROR plays
      spawned.clear()
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run shard"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{"name": "finish", "args": {}}],
              },
              {"step_index": 2, "type": "USER_INPUT", "content": "Follow-up"},
          ],
      )
      self._run_stop_script(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "ERROR",
          },
          spawned_out=spawned,
      )
      self.assertEqual(len(spawned), 1)

  def test_stop_guard_fails_open_on_empty_or_malformed_transcript_file(
      self,
  ) -> None:
    """Fails open and plays Stop alert when transcriptPath exists but is empty or malformed JSONL (NBO-1, GH-657)."""
    with _isolated_workspace(target="T20") as (ws_dir, _state_dir, tr_path, _home):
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
                    "onStop": True,
                    "onError": True,
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      os.makedirs(os.path.dirname(tr_path), exist_ok=True)
      for label, raw_content in (
          ("empty_file", ""),
          ("malformed_jsonl", "{not valid json\n[]\n"),
      ):
        with self.subTest(case=label):
          with open(tr_path, "w", encoding="utf-8") as fh:
            fh.write(raw_content)
          spawned = []
          dec = self._run_stop_script(
              {
                  "workspacePaths": [ws_dir],
                  "transcriptPath": tr_path,
                  "fullyIdle": True,
                  "terminationReason": "NO_TOOL_CALL",
              },
              spawned_out=spawned,
          )
          self.assertEqual(dec, {"decision": "allow"})
          self.assertEqual(len(spawned), 1)

  def test_stop_guard_suppresses_pending_background_run_command_and_resumes_after_completion(
      self,
  ) -> None:
    """Suppresses Stop alert while background run_command tasks are unresolved and resumes on completion (GH-692)."""
    from lib.alert_sound import maybe_play_stop_alert

    with _isolated_workspace(target="T70") as (ws_dir, _state_dir, tr_path, home_dir):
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

      def _eval_stop():
        spawned = []
        outcome = maybe_play_stop_alert(
            {
                "workspacePaths": [ws_dir],
                "transcriptPath": tr_path,
                "fullyIdle": True,
                "terminationReason": "NO_TOOL_CALL",
            },
            {"decision": "allow"},
            env={},
            home_dir=home_dir,
            which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
            popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
        )
        return outcome, spawned

      # 1. Single unresolved background run_command suppresses with pending_background_task
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Poll CI"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "wait_ci.py"}}
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-25T13:51:42Z\n"
                      "Completed At: 2026-12-25T13:51:42Z\n"
                      "Tool is running as a background task with task id: bg-ci-42"
                  ),
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "Waiting for wait_ci.py to finish.",
                  "tool_calls": [],
              },
          ],
      )
      outcome, spawned = _eval_stop()
      self.assertFalse(outcome.played)
      self.assertEqual(outcome.reason, "pending_background_task")
      self.assertEqual(spawned, [])

      # 2. Partial completion (bg-1 finishes, bg-2 still pending; Reminder does not clear bg-2)
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run checks"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "cmd1"}},
                      {"name": "run_command", "args": {"CommandLine": "cmd2"}},
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: bg-1",
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: bg-2",
              },
              {
                  "step_index": 4,
                  "type": "SYSTEM_MESSAGE",
                  "content": "Background task bg-1 exited with code 0.",
              },
              {
                  "step_index": 5,
                  "type": "SYSTEM_MESSAGE",
                  "content": "Reminder: background task bg-2 is still running.",
              },
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Still waiting for bg-2.",
                  "tool_calls": [],
              },
          ],
      )
      outcome, spawned = _eval_stop()
      self.assertFalse(outcome.played)
      self.assertEqual(outcome.reason, "pending_background_task")
      self.assertEqual(spawned, [])

      # 3. Once bg-2 completion SYSTEM_MESSAGE arrives, legitimate human pause plays normally
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run checks"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "cmd2"}}
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: bg-2",
              },
              {
                  "step_index": 3,
                  "type": "SYSTEM_MESSAGE",
                  "content": "Background task bg-2 finished with exit code 0.",
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "CI checks passed. Ready for landing approval.",
                  "tool_calls": [],
              },
          ],
      )
      outcome, spawned = _eval_stop()
      self.assertTrue(outcome.played)
      self.assertEqual(len(spawned), 1)

      # 4. Synchronous command output, read_file, or prose quoting the phrase does not suppress
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Read issue"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "gh issue view 692"}},
                      {"name": "read_file", "args": {"Path": "lib/alert_sound.py"}},
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      "Command exited with code 0.\n\nCommand output:\n"
                      "Tool is running as a background task with task id: doc-example-1"
                  ),
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": (
                      "Showing lines 1-3 of 3\n"
                      "Tool is running as a background task with task id: read-file-2"
                  ),
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Tool is running as a background task with task id: prose-3",
                  "tool_calls": [],
              },
          ],
      )
      outcome, spawned = _eval_stop()
      self.assertTrue(outcome.played)
      self.assertEqual(len(spawned), 1)

      # 5. Explicitly killing a background task via manage_task clears pending suppression
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Cancel task"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "sleep 999"}}
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: bg-kill-1",
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {
                          "name": "manage_task",
                          "args": {"Action": "kill", "TaskId": "bg-kill-1"},
                      }
                  ],
              },
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": "Task bg-kill-1 terminated.",
              },
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "content": "Stopped the task. How should we proceed?",
                  "tool_calls": [],
              },
          ],
      )
      outcome, spawned = _eval_stop()
      self.assertTrue(outcome.played)
      self.assertEqual(len(spawned), 1)

  def test_stop_guard_hardens_post_wakeup_child_subagent_stop_races(
      self,
  ) -> None:
    """Suppresses child Stop races via payload fields, mismatched transcriptPath, and non-human USER_INPUT source (GH-692)."""
    from lib.alert_sound import maybe_play_stop_alert
    from lib.guards.turn_boundary import record_active_subagent

    with _isolated_workspace(target="T40") as (ws_dir, state_dir, tr_path, home_dir):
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

      # 1. Payload subagent metadata suppresses even without active_subagent.json or transcript
      for extra in (
          {"isSubagent": True},
          {"parentConversationId": "parent-cid-1"},
          {"subagentType": "adversarial-critic"},
      ):
        with self.subTest(payload_extra=extra):
          spawned = []
          payload = {
              "workspacePaths": [ws_dir],
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
              **extra,
          }
          outcome = maybe_play_stop_alert(
              payload,
              {"decision": "allow"},
              env={},
              home_dir=home_dir,
              which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
              popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          )
          self.assertFalse(outcome.played)
          self.assertEqual(outcome.reason, "subagent_payload")
          self.assertEqual(spawned, [])

      # 2. Mismatched transcriptPath with omitted conversationId while active_subagent.json exists
      sup_tr = os.path.join(ws_dir, "supervisor_transcript.jsonl")
      child_tr = os.path.join(ws_dir, "child_transcript.jsonl")
      _write_jsonl(
          sup_tr,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Review"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {
                          "name": "invoke_subagent",
                          "args": {"TypeName": "adversarial-critic"},
                      }
                  ],
              },
          ],
      )
      _write_jsonl(
          child_tr,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Audit diff"},
              {
                  "step_index": 5,
                  "type": "SYSTEM_MESSAGE",
                  "content": "Internal child message.",
              },
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "Done.",
                  "tool_calls": [],
              },
          ],
      )
      record_active_subagent(
          state_dir,
          "sup-cid-1",
          "adversarial-critic",
          transcript_path=sup_tr,
      )
      spawned = []
      outcome = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": child_tr,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
      )
      self.assertFalse(outcome.played)
      self.assertEqual(outcome.reason, "subagent_active")
      self.assertEqual(spawned, [])

      # Clear active_subagent.json to simulate post-wakeup child Stop race
      os.unlink(os.path.join(state_dir, "active_subagent.json"))

      # 3. Non-human USER_INPUT sources (SUBAGENT, AGENT, WORKFLOW) suppress as non_human_transcript
      for src in ("SUBAGENT", "AGENT", "TOOL", "WORKFLOW"):
        with self.subTest(user_input_source=src):
          _write_jsonl(
              tr_path,
              [
                  {
                      "step_index": 0,
                      "type": "USER_INPUT",
                      "source": src,
                      "content": "Run adversarial review.",
                  },
                  {
                      "step_index": 1,
                      "type": "PLANNER_RESPONSE",
                      "content": "Review sent to supervisor.",
                      "tool_calls": [],
                  },
              ],
          )
          spawned = []
          outcome = maybe_play_stop_alert(
              {
                  "workspacePaths": [ws_dir],
                  "transcriptPath": tr_path,
                  "fullyIdle": True,
                  "terminationReason": "NO_TOOL_CALL",
              },
              {"decision": "allow"},
              env={},
              home_dir=home_dir,
              which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
              popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          )
          self.assertFalse(outcome.played)
          self.assertEqual(outcome.reason, "non_human_transcript")
          self.assertEqual(spawned, [])

  def test_stop_guard_plays_one_shot_finish_sound_after_make_finish_under_active_ticket_only(
      self,
  ) -> None:
    """make finish writes one-shot finish marker; closing Stop plays finishSoundFile once then stays silent (GH-692)."""
    from lib.active_state import FINISH_ALERT_PENDING_FILENAME
    from lib.alert_sound import maybe_play_stop_alert
    from lib.config.agent_paths import AgentPathRegistry
    from lib.gates.state_machine import _finalize_completed_ticket

    with _isolated_workspace(target="T90") as (ws_dir, state_dir, tr_path, home_dir):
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
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Finish ticket"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "GH-692 complete.",
                  "tool_calls": [],
              },
          ],
      )

      _finalize_completed_ticket(state_dir, ws_dir, "T90")
      marker_path = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
      self.assertTrue(os.path.isfile(marker_path))

      # 1. Closing Target 90 Stop consumes marker and plays default horns_tada.mp3
      spawned = []
      outcome = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
      )
      self.assertTrue(outcome.played)
      self.assertTrue(outcome.resolved_path.endswith("horns_tada.mp3"))
      self.assertEqual(len(spawned), 1)
      self.assertFalse(os.path.exists(marker_path))

      # 2. Subsequent idle Stop in completed workspace stays silent
      spawned.clear()
      outcome2 = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
      )
      self.assertFalse(outcome2.played)
      self.assertEqual(outcome2.reason, "no_active_ticket")
      self.assertEqual(spawned, [])

      # 3. Disabling finishSoundFile independently silences completion chime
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
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
      )
      self.assertFalse(outcome_off.played)
      self.assertEqual(outcome_off.reason, "disabled")
      self.assertFalse(os.path.exists(marker_path))

      # 4. Relative finishSoundFile resolves against its declaring config layer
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
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          agent="gemini",
          env={},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
      )
      self.assertTrue(outcome_rel.played)
      self.assertEqual(
          os.path.normpath(outcome_rel.resolved_path),
          os.path.normpath(custom_tada),
      )

  def test_stop_guard_tracks_slash_task_ids_and_logs_and_flashes_on_ring(
      self,
  ) -> None:
    """Tracks Antigravity slash task IDs, logs 14-field JSONL records, and flashes terminal on ring (GH-692)."""
    from lib.alert_sound import maybe_play_stop_alert

    with _isolated_workspace(target="T70") as (ws_dir, _state_dir, tr_path, home_dir):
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

      # 1. Two Antigravity slash task IDs sharing one conversation UUID prefix
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run two jobs"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "job1"}},
                      {"name": "run_command", "args": {"CommandLine": "job2"}},
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: cid-123/task-1",
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: cid-123/task-2",
              },
              {
                  "step_index": 4,
                  "type": "SYSTEM_MESSAGE",
                  "content": '[Message] sender=cid-123/task-1 content=Task id "cid-123/task-1" finished.',
              },
              {
                  "step_index": 5,
                  "type": "PLANNER_RESPONSE",
                  "content": "Waiting for task-2.",
                  "tool_calls": [],
              },
          ],
      )
      spawned = []
      flashes = []
      out_suppressed = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "cid-123",
              "transcriptPath": tr_path,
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
      self.assertFalse(out_suppressed.played)
      self.assertFalse(out_suppressed.flashed)
      self.assertEqual(out_suppressed.reason, "pending_background_task")
      self.assertEqual(flashes, [])

      # 2. Once task-2 completes, playback rings, flashes terminal, and appends JSONL record
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run two jobs"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "job2"}}
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: cid-123/task-2",
              },
              {
                  "step_index": 3,
                  "type": "SYSTEM_MESSAGE",
                  "content": '[Message] sender=cid-123/task-2 content=Task id "cid-123/task-2" finished.',
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "All done.",
                  "tool_calls": [],
              },
          ],
      )
      out_played = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "cid-123",
              "transcriptPath": tr_path,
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
      self.assertTrue(out_played.played)
      self.assertTrue(out_played.flashed)
      self.assertEqual(len(flashes), 1)

      with open(log_file, "r", encoding="utf-8") as fh:
        records = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(len(records), 2)
      required_keys = {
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
      }
      for rec in records:
        self.assertTrue(required_keys.issubset(rec.keys()))
      self.assertEqual(records[0]["hook"], "Stop")
      self.assertFalse(records[0]["played"])
      self.assertEqual(records[0]["reason"], "pending_background_task")
      self.assertTrue(records[1]["played"])
      self.assertTrue(records[1]["flashed"])
      self.assertEqual(records[1]["conversationId"], "cid-123")
      self.assertEqual(records[1]["target"], "T70")

      # 3. MAKEFLOW_DISABLE_ALERTS=1 skips playback, flash, and log writes
      prev_count = len(records)
      out_disabled = maybe_play_stop_alert(
          {
              "workspacePaths": [ws_dir],
              "conversationId": "cid-123",
              "transcriptPath": tr_path,
              "fullyIdle": True,
              "terminationReason": "NO_TOOL_CALL",
          },
          {"decision": "allow"},
          env={"MAKEFLOW_DISABLE_ALERTS": "1"},
          home_dir=home_dir,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
          flash_fn=lambda: flashes.append("flash") or True,
      )
      self.assertFalse(out_disabled.played)
      self.assertFalse(out_disabled.flashed)
      with open(log_file, "r", encoding="utf-8") as fh:
        after_records = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(len(after_records), prev_count)

  def test_stop_guard_handles_out_of_order_parallel_tools_and_quoted_grep_and_prefix_task_ids(
      self,
  ) -> None:
    """Handles out-of-order parallel [run_command, read_file], ignores grep quotes, and enforces task-ID token boundaries (GH-692 Round 1 BLOCKER-1/BLOCKER-2)."""
    from lib.alert_sound import maybe_play_stop_alert

    with _isolated_workspace(target="T30") as (ws_dir, _state_dir, tr_path, home_dir):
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
                    "activeTicketOnly": True,
                }
            },
            f,
        )

      def _eval_stop():
        spawned = []
        outcome = maybe_play_stop_alert(
            {
                "workspacePaths": [ws_dir],
                "transcriptPath": tr_path,
                "fullyIdle": True,
                "terminationReason": "NO_TOOL_CALL",
            },
            {"decision": "allow"},
            env={},
            home_dir=home_dir,
            which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
            popen_fn=lambda argv, **kw: spawned.append((argv, kw)),
        )
        return outcome, spawned

      # BLOCKER-1(a): Out-of-order parallel [run_command(bg), read_file] where read_file completes FIRST
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run tests and read file"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "make test"}},
                      {"name": "read_file", "args": {"Path": "README.md"}},
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Showing lines 1-10 of 10\n# Makeflow",
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-25T23:55:00Z\n"
                      "Tool is running as a background task with task id: cid-par/task-7\n"
                      "Task logs are available at: /tmp/task-7.log"
                  ),
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Waiting for background test run.",
                  "tool_calls": [],
              },
          ],
      )
      out_par, spawned = _eval_stop()
      self.assertFalse(out_par.played)
      self.assertEqual(out_par.reason, "pending_background_task")
      self.assertEqual(spawned, [])

      # BLOCKER-1(b): Multi-line output from call_mcp_tool / grep_search quoting the phrase does not suppress
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Search repo"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "call_mcp_tool", "args": {"ToolName": "workflow_repo_grep"}},
                      {"name": "grep_search", "args": {"Query": "background task"}},
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      '{"matches": ["lib/alert_sound.py:99"]}\n'
                      "Tool is running as a background task with task id: phantom-mcp-1"
                  ),
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": (
                      "Tool is running as a background task with task id: phantom-grep-2"
                  ),
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Found two matches. Ready for review.",
                  "tool_calls": [],
              },
          ],
      )
      out_grep, spawned = _eval_stop()
      self.assertTrue(out_grep.played)
      self.assertEqual(len(spawned), 1)

      # BLOCKER-1(c): Even alongside run_command, unanchored line 2+ quote does not suppress
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Check log"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "echo hi"}},
                      {"name": "call_mcp_tool", "args": {"ToolName": "workflow_repo_grep"}},
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": (
                      "Match header:\n"
                      "Tool is running as a background task with task id: unanchored-3"
                  ),
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": "Done.",
                  "tool_calls": [],
              },
          ],
      )
      out_unanchored, spawned = _eval_stop()
      self.assertTrue(out_unanchored.played)
      self.assertEqual(len(spawned), 1)

      # BLOCKER-2: Completing cid-123/task-10 and bg-10 must NOT clear still-running cid-123/task-1 and bg-1
      _write_jsonl(
          tr_path,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "Run 10 jobs"},
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [
                      {"name": "run_command", "args": {"CommandLine": "job1"}},
                      {"name": "run_command", "args": {"CommandLine": "job10"}},
                      {"name": "run_command", "args": {"CommandLine": "bg1"}},
                      {"name": "run_command", "args": {"CommandLine": "bg10"}},
                  ],
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: cid-123/task-1",
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: cid-123/task-10",
              },
              {
                  "step_index": 4,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: bg-1",
              },
              {
                  "step_index": 5,
                  "type": "GENERIC",
                  "content": "Tool is running as a background task with task id: bg-10",
              },
              {
                  "step_index": 6,
                  "type": "SYSTEM_MESSAGE",
                  "content": (
                      '[Message] sender=cid-123/task-10 content=Task id "cid-123/task-10" finished.'
                  ),
              },
              {
                  "step_index": 7,
                  "type": "SYSTEM_MESSAGE",
                  "content": 'Background task bg-10 exited with code 0.',
              },
              {
                  "step_index": 8,
                  "type": "PLANNER_RESPONSE",
                  "content": "Waiting for task-1 and bg-1.",
                  "tool_calls": [],
              },
          ],
      )
      out_prefix, spawned = _eval_stop()
      self.assertFalse(out_prefix.played)
      self.assertEqual(out_prefix.reason, "pending_background_task")
      self.assertEqual(spawned, [])

      # Once cid-123/task-1 and bg-1 complete, playback resumes
      with open(tr_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 9,
                "type": "SYSTEM_MESSAGE",
                "content": 'Task id "cid-123/task-1" finished; bg-1 finished.',
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 10,
                "type": "PLANNER_RESPONSE",
                "content": "All jobs done.",
                "tool_calls": [],
            })
            + "\n"
        )
      out_done, spawned = _eval_stop()
      self.assertTrue(out_done.played)
      self.assertEqual(len(spawned), 1)


if __name__ == "__main__":
  unittest.main()

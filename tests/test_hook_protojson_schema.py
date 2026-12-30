#!/usr/bin/env python3
"""Strict Antigravity protojson schema-compliance tests for all hooks (GH-889)."""

import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.active_state import ActiveStateStore, ActiveTargetState
from lib.config.defaults import PLUGIN_ROOT
from lib.guards.pre_tool_guard import PreToolGuardScript
from lib.guards.stop_guard import StopGuardScript
from lib.parking_state import ParkingState, ParkingStateStore
from lib.post_tool_use import PostToolUseScript
from lib.pre_invocation import PreInvocationScript
from lib.session_start import SessionStartScript
from lib.state_reports import ARCHAEOLOGY_JSON_FILENAME

_HOOKS_JSON_PATH = os.path.join(_REPO_ROOT, "hooks.json")

# Independent literal Antigravity protojson top-level key allowlists (GH-889).
ANTIGRAVITY_HOOK_ALLOWED_KEYS = {
    "SessionStart": frozenset({"injectSteps"}),
    "PreInvocation": frozenset({"injectSteps", "terminationBehavior"}),
    "PreToolUse": frozenset({
        "decision",
        "reason",
        "permissionOverrides",
        "overwrite",
    }),
    "PostToolUse": frozenset({"overwriteResult"}),
    "Stop": frozenset({"decision", "reason"}),
}


def _isolated_env(fake_home: str) -> dict:
  """Builds a hermetic environment without host Makeflow variables or audio."""
  env = {
      key: val
      for key, val in os.environ.items()
      if not key.startswith("MAKEFILE_WORKFLOW_")
  }
  env["HOME"] = fake_home
  env["XDG_CONFIG_HOME"] = os.path.join(fake_home, ".config")
  env["MAKEFLOW_DISABLE_ALERTS"] = "1"
  env["MAKEFLOW_DISABLE_TERMINAL_TITLE"] = "1"
  return env


def _reject_json_constant(token: str) -> None:
  """Rejects non-standard NaN and Infinity JSON constants (SCAR-LANG-PYTHON-WIRE-0001)."""
  raise ValueError(f"Non-standard JSON constant emitted on hook stdout: {token}")


def _run_script(script_cls, payload_text: str):
  """Executes a hook BaseScript subclass in memory and returns (code, json_obj, stderr_text)."""
  out_stream = io.StringIO()
  err_stream = io.StringIO()
  code = script_cls().execute(
      args=[],
      stdout=out_stream,
      stderr=err_stream,
      stdin=io.StringIO(payload_text),
  )
  raw_out = out_stream.getvalue()
  parsed = json.loads(raw_out, parse_constant=_reject_json_constant)
  return code, parsed, err_stream.getvalue()


class TestHookProtojsonSchemaCompliance(unittest.TestCase):
  """Verifies all five hooks.json hooks emit strict Antigravity protojson schemas (GH-889)."""

  def _assert_strict_protojson(self, hook_event: str, data: object) -> None:
    """Asserts ``data`` conforms strictly to Antigravity protojson key allowlists."""
    self.assertIsInstance(data, dict)
    allowed = ANTIGRAVITY_HOOK_ALLOWED_KEYS[hook_event]
    unexpected = set(data.keys()) - allowed
    self.assertEqual(
        unexpected,
        set(),
        f"{hook_event} emitted undeclared protojson top-level keys: {sorted(unexpected)}",
    )
    if "injectSteps" in data:
      steps = data["injectSteps"]
      self.assertIsInstance(steps, list)
      self.assertGreater(len(steps), 0)
      for step in steps:
        self.assertIsInstance(step, dict)
        self.assertEqual(set(step.keys()), {"systemMessage"})
        inner = step["systemMessage"]
        self.assertIsInstance(inner, dict)
        self.assertEqual(set(inner.keys()), {"systemMessage"})
        self.assertIsInstance(inner["systemMessage"], str)
        self.assertTrue(inner["systemMessage"].strip())
    if "decision" in data:
      self.assertIsInstance(data["decision"], str)
      self.assertTrue(data["decision"].strip())
    if "reason" in data:
      self.assertIsInstance(data["reason"], str)

  def test_hooks_json_events_match_protojson_allowlist(self) -> None:
    """Verifies every hook event declared in hooks.json is covered by the strict allowlist (GH-889)."""
    with open(_HOOKS_JSON_PATH, "r", encoding="utf-8") as fh:
      hooks_cfg = json.load(fh)
    declared_events = set(hooks_cfg["makeflow-guard"].keys())
    self.assertEqual(declared_events, set(ANTIGRAVITY_HOOK_ALLOWED_KEYS.keys()))

  def test_session_start_strict_protojson_across_lifecycle_and_fail_open(
      self,
  ) -> None:
    """Verifies SessionStart emits only injectSteps or {} across clean, active, parked, and error paths (GH-889)."""
    with (
        tempfile.TemporaryDirectory() as root_dir,
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True),
        mock.patch("lib.terminal_title.set_terminal_title"),
        mock.patch(
            "lib.session_start.refresh_state_makefile_if_ignored",
            return_value=False,
        ),
        mock.patch(
            "lib.session_start.resolve_gnu_make",
            return_value="/usr/bin/make",
        ),
    ):
      # 1. Clean workspace -> T00 inline breadcrumbs, strictly {"injectSteps"}
      ws_clean = os.path.join(root_dir, "clean")
      os.makedirs(ws_clean)
      code, clean_data, err = _run_script(
          SessionStartScript, json.dumps({"workspacePaths": [ws_clean]})
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("SessionStart", clean_data)
      clean_msg = clean_data["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/01_intake_and_branching.md"
          ),
          clean_msg,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/13_configuration_and_user_preferences.md",
          ),
          clean_msg,
      )

      # 2. Active T15 with detected language -> polyglot guides stay inline, zero top-level keys
      ws_t15 = os.path.join(root_dir, "t15")
      t15_state = os.path.join(ws_t15, ".workflow", "state")
      os.makedirs(t15_state)
      ActiveStateStore(t15_state).save(
          ActiveTargetState(
              target="T15",
              target_name="archaeology-verified",
              status="ACTIVE",
              ticket_id="GH-889",
              branch="fix/889-session-start-protojson-keys",
          )
      )
      with open(
          os.path.join(t15_state, ARCHAEOLOGY_JSON_FILENAME),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump({"subprojects": ["python"]}, fh)
      code, t15_data, err = _run_script(
          SessionStartScript, json.dumps({"workspacePaths": [ws_t15]})
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("SessionStart", t15_data)
      t15_msg = t15_data["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/02_archaeology_and_planning.md",
          ),
          t15_msg,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/polyglot/python.md",
          ),
          t15_msg,
      )

      # 3. Active T20 -> nextAfterApprovalManual stays inline, zero top-level keys
      ws_t20 = os.path.join(root_dir, "t20")
      t20_state = os.path.join(ws_t20, ".workflow", "state")
      os.makedirs(t20_state)
      ActiveStateStore(t20_state).save(
          ActiveTargetState(
              target="T20",
              target_name="approved-plan",
              status="ACTIVE",
              ticket_id="GH-889",
              branch="fix/889-session-start-protojson-keys",
          )
      )
      code, t20_data, err = _run_script(
          SessionStartScript, json.dumps({"workspacePaths": [ws_t20]})
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("SessionStart", t20_data)
      t20_msg = t20_data["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/02_archaeology_and_planning.md",
          ),
          t20_msg,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/03_tdd_and_code_quality.md",
          ),
          t20_msg,
      )

      # 4. Active T40 and T60
      for target, target_name, expected_manual in (
          (
              "T40",
              "adversarial-review",
              "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          ),
          (
              "T60",
              "push",
              "skills/makeflow/references/06_clean_commit_and_pr.md",
          ),
      ):
        with self.subTest(target=target):
          ws_target = os.path.join(root_dir, target.lower())
          state_dir = os.path.join(ws_target, ".workflow", "state")
          os.makedirs(state_dir)
          ActiveStateStore(state_dir).save(
              ActiveTargetState(
                  target=target,
                  target_name=target_name,
                  status="ACTIVE",
                  ticket_id="GH-889",
                  branch="fix/889-session-start-protojson-keys",
              )
          )
          code, target_data, err = _run_script(
              SessionStartScript, json.dumps({"workspacePaths": [ws_target]})
          )
          self.assertEqual(code, 0)
          self.assertEqual(err, "")
          self._assert_strict_protojson("SessionStart", target_data)
          self.assertIn(
              os.path.join(PLUGIN_ROOT, expected_manual),
              target_data["injectSteps"][0]["systemMessage"]["systemMessage"],
          )

      # 5. Parked T70 session
      ws_parked = os.path.join(root_dir, "parked")
      parked_state = os.path.join(ws_parked, ".workflow", "state")
      os.makedirs(parked_state)
      with open(
          os.path.join(parked_state, "70_bot_triage.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Target 70\n")
      ParkingStateStore(parked_state).save(
          ParkingState(
              parked=True,
              pr_number=889,
              head_branch="fix/889-session-start-protojson-keys",
              reason="Awaiting CI",
          )
      )
      code, parked_data, err = _run_script(
          SessionStartScript, json.dumps({"workspacePaths": [ws_parked]})
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("SessionStart", parked_data)
      parked_msg = parked_data["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/07_ci_and_bot_triage.md"
          ),
          parked_msg,
      )
      self.assertIn("resume-parked", parked_msg)

      # 6. Malformed stdin fail-open -> {}
      code, bad_data, err = _run_script(SessionStartScript, "{not-valid-json")
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("SessionStart", bad_data)
      self.assertEqual(bad_data, {})

  def test_pre_invocation_strict_protojson_normal_and_compaction(self) -> None:
    """Verifies PreInvocation emits only allowed protojson keys on idle, compaction, and error paths (GH-889)."""
    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True),
        mock.patch("lib.terminal_title.restore_hook_terminal_title"),
    ):
      # Clean workspace -> {}
      code, idle_data, err = _run_script(
          PreInvocationScript, json.dumps({"workspacePaths": [ws_dir]})
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PreInvocation", idle_data)
      self.assertEqual(idle_data, {})

      # Active workspace with completed compaction CHECKPOINT -> {"injectSteps": [...]}
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T30",
              target_name="implementation-diff",
              status="ACTIVE",
              ticket_id="GH-889",
              branch="fix/889-session-start-protojson-keys",
          )
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      with open(transcript_path, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {"type": "CHECKPOINT", "status": "DONE", "step_index": 7}
            )
            + "\n"
        )
      code, compact_data, err = _run_script(
          PreInvocationScript,
          json.dumps({
              "workspacePaths": [ws_dir],
              "conversationId": "conv-gh-889",
              "transcriptPath": transcript_path,
          }),
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PreInvocation", compact_data)
      self.assertIn("injectSteps", compact_data)

      # Malformed stdin fail-open -> {}
      code, bad_data, err = _run_script(PreInvocationScript, "{bad-json")
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PreInvocation", bad_data)
      self.assertEqual(bad_data, {})

  def test_pre_tool_use_strict_protojson_across_decisions(self) -> None:
    """Verifies PreToolUse emits only allowed protojson keys across allow, deny, force_ask, and fail-open (GH-889)."""
    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True),
    ):
      # Blank stdin -> allow
      code, blank_data, err = _run_script(PreToolGuardScript, "")
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PreToolUse", blank_data)
      self.assertEqual(blank_data["decision"], "allow")

      # Allowed command -> allow
      code, allow_data, err = _run_script(
          PreToolGuardScript,
          json.dumps({
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git status"},
              },
          }),
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PreToolUse", allow_data)
      self.assertEqual(allow_data["decision"], "allow")

      # Denied destructive git command -> deny + reason
      code, deny_data, err = _run_script(
          PreToolGuardScript,
          json.dumps({
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git reset --hard HEAD"},
              },
          }),
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PreToolUse", deny_data)
      self.assertEqual(deny_data["decision"], "deny")
      self.assertIn("git reset --hard", deny_data["reason"])

      # Justified output limit -> force_ask + reason
      code, ask_data, err = _run_script(
          PreToolGuardScript,
          json.dumps({
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "MAKEFLOW_LIMIT_REASON='Inspect five recent commits"
                          " for triage' git log | head -n 5"
                      )
                  },
              },
          }),
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PreToolUse", ask_data)
      self.assertEqual(ask_data["decision"], "force_ask")
      self.assertIn("TOOL-0016", ask_data["reason"])

      # Malformed JSON fail-open -> allow + Hook error reason
      code, err_data, err = _run_script(PreToolGuardScript, "{bad-json")
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PreToolUse", err_data)
      self.assertEqual(err_data["decision"], "allow")
      self.assertIn("Hook error:", err_data["reason"])

  def test_post_tool_use_strict_protojson_across_branches(self) -> None:
    """Verifies PostToolUse emits only allowed protojson keys across active, ignored, and error paths (GH-889)."""
    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True),
        mock.patch(
            "lib.terminal_title.restore_hook_terminal_title"
        ) as mock_restore,
    ):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T30",
              target_name="implementation-diff",
              status="ACTIVE",
              ticket_id="GH-889",
              branch="fix/889-session-start-protojson-keys",
          )
      )

      # Active ask_question restore
      code, active_data, err = _run_script(
          PostToolUseScript,
          json.dumps({
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "ask_question"},
          }),
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PostToolUse", active_data)
      self.assertEqual(active_data, {})
      mock_restore.assert_called_once_with(state_dir)

      # Non-matching tool
      code, ignored_data, err = _run_script(
          PostToolUseScript,
          json.dumps({
              "workspacePaths": [ws_dir],
              "toolCall": {"name": "read_file"},
          }),
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PostToolUse", ignored_data)
      self.assertEqual(ignored_data, {})

      # Malformed JSON fail-open
      code, bad_data, err = _run_script(PostToolUseScript, "{bad-json")
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("PostToolUse", bad_data)
      self.assertEqual(bad_data, {})

  def test_stop_guard_strict_protojson_across_allow_continue_and_fail_open(
      self,
  ) -> None:
    """Verifies Stop hook emits only allowed protojson keys across allow, continue, and fail-open (GH-889)."""
    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True),
    ):
      # Clean workspace allow
      code, allow_data, err = _run_script(
          StopGuardScript,
          json.dumps({
              "terminationReason": "NO_TOOL_CALL",
              "fullyIdle": True,
              "continuationActive": False,
              "workspacePaths": [ws_dir],
          }),
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("Stop", allow_data)
      self.assertEqual(allow_data, {"decision": "allow"})

      # Active Target 90 plain-text SemVer release prompt -> continue + reason
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="finish",
              status="ACTIVE",
              ticket_id="GH-889",
              branch="fix/889-session-start-protojson-keys",
          )
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      with open(transcript_path, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {"type": "USER_INPUT", "step_index": 0, "content": "proceed"}
            )
            + "\n"
        )
        fh.write(
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "step_index": 1,
                "tool_calls": [],
                "content": (
                    "Would you like to leave CHANGELOG.md Unreleased, or cut "
                    "a patch, minor, or major release?"
                ),
            })
            + "\n"
        )

      code, cont_data, err = _run_script(
          StopGuardScript,
          json.dumps({
              "terminationReason": "NO_TOOL_CALL",
              "fullyIdle": True,
              "continuationActive": False,
              "workspacePaths": [ws_dir],
              "transcriptPath": transcript_path,
          }),
      )
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("Stop", cont_data)
      self.assertEqual(cont_data["decision"], "continue")
      self.assertIn("SCAR-HCI-0008", cont_data["reason"])

      # Malformed JSON fail-open -> allow
      code, bad_data, err = _run_script(StopGuardScript, "{bad-json")
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self._assert_strict_protojson("Stop", bad_data)
      self.assertEqual(bad_data, {"decision": "allow"})


if __name__ == "__main__":
  unittest.main()

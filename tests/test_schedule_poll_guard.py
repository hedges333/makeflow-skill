#!/usr/bin/env python3
"""Hermetic unit tests for SCAR-TOOL-0024 PreToolUse schedule-polling guard (GH-593, SCAR-TEST-0008).

Tests cover:
1. Classification of DurationSeconds timers and 5-field CronExpression intervals (<15m vs >=15m).
2. MAKEFLOW_TIMER_REASON extraction and non-trivial rationale validation.
3. All four guards.schedulePollMode modes (approve, reason, strict, allow) and transcript speed-bump.
4. Config and MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE environment override cascade.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


def _clean_env(fake_home: str, **extra: str) -> dict:
  """Returns an isolated environment stripped of MAKEFILE_WORKFLOW_* vars."""
  env = {
      k: v
      for k, v in os.environ.items()
      if not k.startswith("MAKEFILE_WORKFLOW_")
  }
  env["HOME"] = fake_home
  env.update(extra)
  return env


def _write_transcript(path: str, steps: list) -> None:
  """Writes JSONL transcript steps to path with UTF-8 encoding."""
  with open(path, "w", encoding="utf-8") as fh:
    for step in steps:
      fh.write(json.dumps(step) + "\n")


class TestSchedulePollGuardCore(unittest.TestCase):
  """Unit tests for lib/guards/schedule_poll_guard.py classification and modes."""

  def test_duration_seconds_and_short_cron_denied_while_long_cron_allowed(self):
    """Denies DurationSeconds and <15m crons; allows >=15m long-horizon crons."""
    from lib.guards.schedule_poll_guard import (
        VIOLATION_CODE,
        classify_schedule_args,
        evaluate_schedule_poll_safety,
    )

    for blocked_args, expected_rule in (
        (
            {"DurationSeconds": 30, "Prompt": "Check CI status on PR #593"},
            "schedule_duration_timer",
        ),
        (
            {"DurationSeconds": 5, "Prompt": "Continue after brief pause"},
            "schedule_duration_timer",
        ),
        (
            {"CronExpression": "* * * * *", "Prompt": "Poll build every minute"},
            "schedule_short_cron",
        ),
        (
            {"CronExpression": "*/5 * * * *", "Prompt": "Check deployment"},
            "schedule_short_cron",
        ),
        (
            {"CronExpression": "*/10 * * * *", "Prompt": "Check PR status"},
            "schedule_short_cron",
        ),
        (
            {"CronExpression": "*/14 * * * *", "Prompt": "Boundary 14m poll"},
            "schedule_short_cron",
        ),
        (
            {"CronExpression": "55,5 * * * *", "Prompt": "Wrap-around 10m poll"},
            "schedule_short_cron",
        ),
    ):
      with self.subTest(args=blocked_args):
        verdict = classify_schedule_args(blocked_args)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, expected_rule)
        dec, reason = evaluate_schedule_poll_safety(blocked_args, mode="approve")
        self.assertEqual(dec, "deny")
        self.assertIn("[SCAR-ID: TOOL-0024]", reason)
        self.assertIn(VIOLATION_CODE, reason)
        self.assertIn("temporary", reason.lower())
        self.assertIn("permanent", reason.lower())
        self.assertIn("MAKEFLOW_TIMER_REASON", reason)
        self.assertIn("MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE", reason)
        self.assertIn(
            os.path.join(REPO_ROOT, "scripts", "wait_ci.py"), reason
        )

    for allowed_args in (
        {"CronExpression": "*/15 * * * *", "Prompt": "Parked PR check"},
        {"CronExpression": "*/30 * * * *", "Prompt": "Parked PR check"},
        {"CronExpression": "0 * * * *", "Prompt": "Hourly report"},
        {"CronExpression": "0 9 * * *", "Prompt": "Daily digest"},
        {"CronExpression": "15 10 * * 1-5", "Prompt": "Weekday standup"},
        {"CronExpression": "*/0 * * * *", "Prompt": "Malformed step zero"},
        {"CronExpression": "60 * * * *", "Prompt": "Malformed minute 60"},
        {"CronExpression": "10-5 * * * *", "Prompt": "Malformed reversed range"},
        {"CronExpression": "not a cron", "Prompt": "Malformed cron text"},
        {"DurationSeconds": True, "Prompt": "Boolean is not an integer timer"},
        {"DurationSeconds": 0, "Prompt": "Zero duration"},
        {"DurationSeconds": -5, "Prompt": "Negative duration"},
        {"DurationSeconds": float("nan"), "Prompt": "NaN duration"},
        {"DurationSeconds": float("inf"), "Prompt": "Infinite duration"},
        {"Prompt": "Missing duration and cron"},
    ):
      with self.subTest(allowed=allowed_args):
        verdict = classify_schedule_args(allowed_args)
        self.assertEqual(verdict.decision, "allow")
        dec, reason = evaluate_schedule_poll_safety(allowed_args, mode="strict")
        self.assertEqual(dec, "allow")
        self.assertEqual(reason, "")

  def test_four_modes_and_reason_validation_and_turn_local_bump(self):
    """Enforces approve (force_ask), reason (turn-local bump), strict (deny), and allow."""
    from lib.guards.schedule_poll_guard import (
        VIOLATION_CODE,
        evaluate_schedule_poll_safety,
        extract_timer_reason,
        is_valid_timer_reason,
    )

    self.assertEqual(
        extract_timer_reason(
            'MAKEFLOW_TIMER_REASON="Wait 60s for DNS TTL propagation once" Verify DNS record'
        ),
        "Wait 60s for DNS TTL propagation once",
    )
    self.assertFalse(is_valid_timer_reason("too short"))
    self.assertFalse(is_valid_timer_reason("one_long_single_word_token"))
    self.assertTrue(
        is_valid_timer_reason("Wait 60s for DNS TTL propagation once")
    )

    reasoned_args = {
        "DurationSeconds": 60,
        "Prompt": (
            'MAKEFLOW_TIMER_REASON="Wait 60s for one-shot DNS TTL propagation"'
            " Check DNS propagation once"
        ),
    }

    # approve -> force_ask showing agent rationale
    dec_app, msg_app = evaluate_schedule_poll_safety(
        reasoned_args, mode="approve"
    )
    self.assertEqual(dec_app, "force_ask")
    self.assertIn("SCAR-TOOL-0024", msg_app)
    self.assertIn("Wait 60s for one-shot DNS TTL propagation", msg_app)

    # strict -> always deny even with MAKEFLOW_TIMER_REASON
    dec_strict, msg_strict = evaluate_schedule_poll_safety(
        reasoned_args, mode="strict"
    )
    self.assertEqual(dec_strict, "deny")
    self.assertIn("strict", msg_strict.lower())

    # allow -> always allow even without MAKEFLOW_TIMER_REASON
    dec_allow, msg_allow = evaluate_schedule_poll_safety(
        {"DurationSeconds": 30, "Prompt": "Check CI"}, mode="allow"
    )
    self.assertEqual(dec_allow, "allow")
    self.assertEqual(msg_allow, "")

    # reason -> requires turn-local SCAR-TOOL-0024 bump when transcript_path is given
    with tempfile.TemporaryDirectory() as tmpdir:
      t_fresh = os.path.join(tmpdir, "fresh.jsonl")
      _write_transcript(
          t_fresh,
          [
              {"type": "USER_INPUT", "content": "Check DNS once"},
          ],
      )
      dec_no_bump, msg_no_bump = evaluate_schedule_poll_safety(
          reasoned_args, mode="reason", transcript_path=t_fresh
      )
      self.assertEqual(dec_no_bump, "deny")
      self.assertIn(VIOLATION_CODE, msg_no_bump)

      t_bumped = os.path.join(tmpdir, "bumped.jsonl")
      _write_transcript(
          t_bumped,
          [
              {"type": "USER_INPUT", "content": "Check DNS once"},
              {
                  "type": "TOOL_RESULT",
                  "content": (
                      f"[SCAR-ID: TOOL-0024] {VIOLATION_CODE}: Denied timer."
                  ),
              },
          ],
      )
      dec_bumped, msg_bumped = evaluate_schedule_poll_safety(
          reasoned_args, mode="reason", transcript_path=t_bumped
      )
      self.assertEqual(dec_bumped, "allow")
      self.assertEqual(msg_bumped, "")

      # Cross-turn stale bump from an earlier turn must NOT satisfy a newer turn (BLOCKER-3)
      t_stale = os.path.join(tmpdir, "stale.jsonl")
      _write_transcript(
          t_stale,
          [
              {"type": "USER_INPUT", "content": "First turn request"},
              {
                  "type": "TOOL_RESULT",
                  "content": (
                      f"[SCAR-ID: TOOL-0024] {VIOLATION_CODE}: Denied timer."
                  ),
              },
              {"type": "USER_INPUT", "content": "Second turn new request"},
          ],
      )
      dec_stale, msg_stale = evaluate_schedule_poll_safety(
          reasoned_args, mode="reason", transcript_path=t_stale
      )
      self.assertEqual(dec_stale, "deny")
      self.assertIn(VIOLATION_CODE, msg_stale)

    # Empty-quoted and unclosed-quote MAKEFLOW_TIMER_REASON must never swallow trailing text (BLOCKER-1)
    for bad_prompt in (
        'MAKEFLOW_TIMER_REASON="" Check CI status on PR #593 repeatedly',
        "MAKEFLOW_TIMER_REASON='' Check CI status on PR #593 repeatedly",
        'MAKEFLOW_TIMER_REASON="   " Check CI status on PR #593 repeatedly',
        'MAKEFLOW_TIMER_REASON="unclosed quote with plenty of trailing words',
        "MAKEFLOW_TIMER_REASON='unclosed single quote with trailing words",
    ):
      with self.subTest(bad_prompt=bad_prompt):
        self.assertEqual(extract_timer_reason(bad_prompt), "")
        for mode in ("approve", "reason"):
          dec_bad, msg_bad = evaluate_schedule_poll_safety(
              {"DurationSeconds": 30, "Prompt": bad_prompt}, mode=mode
          )
          self.assertEqual(dec_bad, "deny")
          self.assertIn(VIOLATION_CODE, msg_bad)

  def test_config_and_env_override_cascade_for_schedule_poll_mode(self):
    """Cascades default -> config.json -> MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE."""
    from lib.config import (
        DEFAULT_GUARDS_SCHEDULE_POLL_MODE,
        GUARDS_SCHEDULE_POLL_MODE_ENV_VAR,
        load_schedule_poll_mode,
        resolve_workflow_config,
    )

    self.assertEqual(DEFAULT_GUARDS_SCHEDULE_POLL_MODE, "approve")
    self.assertEqual(
        GUARDS_SCHEDULE_POLL_MODE_ENV_VAR,
        "MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE",
    )

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        cfg = resolve_workflow_config(ws_dir)
        self.assertEqual(cfg["guards"]["schedulePollMode"], "approve")
        self.assertEqual(
            load_schedule_poll_mode({"workspacePaths": [ws_dir]}), "approve"
        )

        wf_dir = os.path.join(ws_dir, ".workflow")
        os.makedirs(wf_dir)
        with open(
            os.path.join(wf_dir, "config.json"), "w", encoding="utf-8"
        ) as fh:
          json.dump({"guards": {"schedulePollMode": "reason"}}, fh)

        self.assertEqual(
            resolve_workflow_config(ws_dir)["guards"]["schedulePollMode"],
            "reason",
        )
        self.assertEqual(
            load_schedule_poll_mode({"workspacePaths": [ws_dir]}), "reason"
        )

        # Invalid config value falls back safely to approve
        with open(
            os.path.join(wf_dir, "config.json"), "w", encoding="utf-8"
        ) as fh:
          json.dump({"guards": {"schedulePollMode": "invalid_mode"}}, fh)
        self.assertEqual(
            resolve_workflow_config(ws_dir)["guards"]["schedulePollMode"],
            "approve",
        )

      # Env override takes precedence over workspace config
      env_strict = _clean_env(
          fake_home, MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE="allow"
      )
      with mock.patch.dict(os.environ, env_strict, clear=True):
        self.assertEqual(
            resolve_workflow_config(ws_dir)["guards"]["schedulePollMode"],
            "allow",
        )
        self.assertEqual(
            load_schedule_poll_mode({"workspacePaths": [ws_dir]}), "allow"
        )


class TestPreToolUseScheduleHookIntegration(unittest.TestCase):
  """Integration tests for PreToolUse schedule interception, hooks.json, and governance parity."""

  def test_evaluate_tool_call_and_pre_tool_subprocess_gate_schedule(self):
    """PreToolUse denies unreasoned DurationSeconds, asks on reasoned retry, and allows long cron."""
    import subprocess
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.schedule_poll_guard import VIOLATION_CODE

    pre_tool_script = os.path.join(REPO_ROOT, "scripts", "pre_tool_guard.py")
    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      clean_env = _clean_env(fake_home)
      with mock.patch.dict(os.environ, clean_env, clear=True):
        # 1. Default approve mode denies bare DurationSeconds timer
        res_deny = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "schedule",
                "args": {
                    "DurationSeconds": 30,
                    "Prompt": "Poll CI status on PR #593",
                },
            },
        })
        self.assertEqual(res_deny["decision"], "deny")
        self.assertIn(VIOLATION_CODE, res_deny["reason"])

        # 2. Retry with MAKEFLOW_TIMER_REASON escalates to force_ask
        res_ask = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "schedule",
                "args": {
                    "DurationSeconds": 45,
                    "Prompt": (
                        'MAKEFLOW_TIMER_REASON="Wait 45s for external webhook'
                        ' cool down once" Check webhook delivery'
                    ),
                },
            },
        })
        self.assertEqual(res_ask["decision"], "force_ask")
        self.assertIn("SCAR-TOOL-0024", res_ask["reason"])

        # 3. Long-horizon cron (>= 15m) allowed cleanly
        res_cron = evaluate_tool_call({
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "schedule",
                "args": {
                    "CronExpression": "*/30 * * * *",
                    "Prompt": "Check parked PR status",
                },
            },
        })
        self.assertEqual(res_cron["decision"], "allow")

      # 4. Subprocess check with default env (deny) and operator override env (allow)
      payload = {
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "schedule",
              "args": {"DurationSeconds": 20, "Prompt": "Poll server health"},
          },
      }
      proc_deny = subprocess.run(
          [sys.executable, pre_tool_script],
          input=json.dumps(payload),
          text=True,
          capture_output=True,
          cwd=REPO_ROOT,
          env=clean_env,
          check=True,
      )
      out_deny = json.loads(proc_deny.stdout)
      self.assertEqual(out_deny["decision"], "deny")
      self.assertIn(VIOLATION_CODE, out_deny["reason"])

      allow_env = _clean_env(
          fake_home, MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE="allow"
      )
      proc_allow = subprocess.run(
          [sys.executable, pre_tool_script],
          input=json.dumps(payload),
          text=True,
          capture_output=True,
          cwd=REPO_ROOT,
          env=allow_env,
          check=True,
      )
      out_allow = json.loads(proc_allow.stdout)
      self.assertEqual(out_allow["decision"], "allow")

  def test_hooks_json_matcher_and_governance_registration_parity(self):
    """hooks.json matches schedule and schedule_poll_guard.py is registered in governance sets."""
    import re
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import GOVERNANCE_FILE_RELPATHS

    hooks_path = os.path.join(REPO_ROOT, "hooks.json")
    with open(hooks_path, "r", encoding="utf-8") as fh:
      hooks_data = json.load(fh)
    pre_entries = hooks_data["makeflow-guard"]["PreToolUse"]
    matchers = [entry.get("matcher", "") for entry in pre_entries]
    self.assertTrue(
        any(re.search(m, "schedule") for m in matchers if m),
        f"PreToolUse matcher in hooks.json must match 'schedule': {matchers}",
    )

    self.assertIn(
        "lib/guards/schedule_poll_guard.py", GOVERNANCE_FILE_RELPATHS
    )
    self.assertIn(
        "lib/guards/schedule_poll_guard.py", HARNESS_INTERNAL_RELPATHS
    )
    guard_path = os.path.join(
        REPO_ROOT, "lib", "guards", "schedule_poll_guard.py"
    )
    with open(guard_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))


if __name__ == "__main__":
  unittest.main()

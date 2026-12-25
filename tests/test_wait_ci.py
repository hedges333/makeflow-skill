#!/usr/bin/env python3
"""Hermetic unit tests for background CI watcher CLI and wait_ci.py (GH-593, SCAR-TEST-0008).

Tests cover:
1. Clean CI pass followed by bot quiescence settle via injected wait/progress callbacks.
2. Early exit on CI failure, branch mismatch, and armed Post-Commit Autopilot disarm.
3. Clean timeout handling when --max-wait-seconds expires and --output-json writing.
4. SIGTERM graceful exit behavior under SignalTrap without hanging.
5. Thin-wrapper and zero-shebang architectural contract checks (SCAR-ARCH-0005).
"""

import datetime
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

WAIT_CI_SCRIPT = os.path.join(REPO_ROOT, "scripts", "wait_ci.py")


def _clean_env(fake_home: str, **extra: str) -> dict:
  """Returns an isolated environment map stripped of MAKEFILE_WORKFLOW_* vars."""
  env = {
      k: v
      for k, v in os.environ.items()
      if not k.startswith("MAKEFILE_WORKFLOW_")
  }
  env["HOME"] = fake_home
  env.update(extra)
  return env


def _make_graphql_pr(
    *,
    pr_number: int = 593,
    head_branch: str = "feat/593-bg-ci-watcher",
    checks=None,
    comments=None,
    reviews=None,
    state: str = "OPEN",
) -> dict:
  """Builds a realistic GraphQL pullRequest response payload."""
  return {
      "data": {
          "repository": {
              "pullRequest": {
                  "number": pr_number,
                  "url": f"https://github.com/org/repo/pull/{pr_number}",
                  "state": state,
                  "updatedAt": "2026-12-21T10:00:00Z",
                  "isDraft": False,
                  "headRefName": head_branch,
                  "headRefOid": "sha_head_593",
                  "baseRefName": "main",
                  "mergeable": "MERGEABLE",
                  "mergeStateStatus": "CLEAN",
                  "reviewDecision": "",
                  "commits": {
                      "nodes": [{
                          "commit": {
                              "oid": "sha_head_593",
                              "statusCheckRollup": {
                                  "contexts": {"nodes": checks or []},
                              },
                          }
                      }]
                  },
                  "reviewRequests": {"nodes": []},
                  "latestOpinionatedReviews": {"nodes": []},
                  "reviews": {"nodes": reviews or []},
                  "reviewThreads": {"nodes": []},
                  "comments": {"nodes": comments or []},
              }
          }
      }
  }


class TestWaitCiWatcher(unittest.TestCase):
  """Hermetic unit tests for WaitCiScript and poll_ci_status wait/progress seams."""

  def test_ci_pass_then_quiescence_settle_emits_json_and_progress(self):
    """Transitions from IN_PROGRESS -> COMPLETED -> quiescence satisfied with zero real sleeps."""
    from lib.ci_polling import WaitCiScript

    base_ts = datetime.datetime(
        2026, 12, 21, 10, 0, 0, tzinfo=datetime.timezone.utc
    ).timestamp()
    pending_pr = _make_graphql_pr(
        checks=[{
            "__typename": "CheckRun",
            "name": "tests",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }]
    )
    completed_pr = _make_graphql_pr(
        checks=[{
            "__typename": "CheckRun",
            "name": "tests",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "completedAt": "2026-12-21T10:00:10Z",
        }]
    )
    clock = [base_ts]
    waited_secs = []

    def fake_wait(sec: float) -> bool:
      waited_secs.append(sec)
      clock[0] += sec
      return False

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      out_json = os.path.join(ws_dir, "out", "poll_result.json")
      stdout = io.StringIO()
      stderr = io.StringIO()
      with (
          mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
          mock.patch("lib.ci_polling.detect_hosting_mode", return_value="github"),
          mock.patch(
              "subprocess.run",
              side_effect=[
                  mock.MagicMock(
                      stdout=json.dumps(pending_pr), stderr="", returncode=0
                  ),
                  mock.MagicMock(
                      stdout=json.dumps(completed_pr), stderr="", returncode=0
                  ),
                  mock.MagicMock(
                      stdout=json.dumps(completed_pr), stderr="", returncode=0
                  ),
              ],
          ),
          mock.patch("time.monotonic", side_effect=lambda: clock[0]),
          mock.patch("time.time", side_effect=lambda: clock[0]),
      ):
        script = WaitCiScript(wait_fn=fake_wait)
        rc = script.execute(
            args=[
                "--pr",
                "593",
                "--repo-root",
                ws_dir,
                "--expected-branch",
                "feat/593-bg-ci-watcher",
                "--poll-interval",
                "10",
                "--quiescence",
                "10",
                "--max-wait-seconds",
                "120",
                "--output-json",
                out_json,
            ],
            stdout=stdout,
            stderr=stderr,
        )

      self.assertEqual(rc, 0, stderr.getvalue())
      data = json.loads(stdout.getvalue())
      self.assertEqual(data["ciStatus"], "SUCCESS")
      self.assertIs(data["quiescenceSatisfied"], True)
      self.assertIs(data["readyToLand"], True)
      self.assertEqual(data["sessionStatus"], "READY")
      self.assertEqual(waited_secs, [10.0, 10.0])
      self.assertIn("poll #1", stderr.getvalue())
      self.assertTrue(os.path.isfile(out_json))
      with open(out_json, "r", encoding="utf-8") as fh:
        file_data = json.load(fh)
      self.assertEqual(file_data, data)

  def test_early_exit_on_ci_failure_branch_mismatch_and_autopilot_disarm(self):
    """Exits on first poll for CI FAILURE or branchMismatch and disarms armed autopilot."""
    from lib.approval_state import ApprovalStateStore
    from lib.ci_polling import WaitCiScript

    failed_pr = _make_graphql_pr(
        checks=[{
            "__typename": "CheckRun",
            "name": "unit-tests",
            "status": "COMPLETED",
            "conclusion": "FAILURE",
            "completedAt": "2026-12-21T10:00:05Z",
        }]
    )
    wrong_branch_pr = _make_graphql_pr(head_branch="feat/999-other")
    wait_calls = []

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ApprovalStateStore(state_dir).arm_autopilot(
          ticket_id="GH-593",
          human_turn_step_index=5,
          transcript_path="/tmp/t.jsonl",
      )

      stdout_fail = io.StringIO()
      stderr_fail = io.StringIO()
      with (
          mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
          mock.patch("lib.ci_polling.detect_hosting_mode", return_value="github"),
          mock.patch(
              "subprocess.run",
              return_value=mock.MagicMock(
                  stdout=json.dumps(failed_pr), stderr="", returncode=0
              ),
          ),
      ):
        rc_fail = WaitCiScript(
            wait_fn=lambda sec: wait_calls.append(sec) or False
        ).execute(
            args=[
                "--pr",
                "593",
                "--repo-root",
                ws_dir,
                "--expected-branch",
                "feat/593-bg-ci-watcher",
                "--max-wait-seconds",
                "60",
            ],
            stdout=stdout_fail,
            stderr=stderr_fail,
        )

      self.assertEqual(rc_fail, 0)
      fail_data = json.loads(stdout_fail.getvalue())
      self.assertEqual(fail_data["ciStatus"], "FAILURE")
      self.assertEqual(fail_data["failedChecks"], ["unit-tests"])
      self.assertIs(fail_data["readyToLand"], False)
      self.assertIs(fail_data["autopilotDisarmed"], True)
      self.assertFalse(
          ApprovalStateStore(state_dir).load().has_armed_autopilot()
      )
      self.assertEqual(wait_calls, [])

      # Branch mismatch exits immediately
      stdout_bm = io.StringIO()
      stderr_bm = io.StringIO()
      with (
          mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
          mock.patch("lib.ci_polling.detect_hosting_mode", return_value="github"),
          mock.patch(
              "subprocess.run",
              return_value=mock.MagicMock(
                  stdout=json.dumps(wrong_branch_pr), stderr="", returncode=0
              ),
          ),
      ):
        rc_bm = WaitCiScript(
            wait_fn=lambda sec: wait_calls.append(sec) or False
        ).execute(
            args=[
                "--pr",
                "593",
                "--repo-root",
                ws_dir,
                "--expected-branch",
                "feat/593-bg-ci-watcher",
                "--max-wait-seconds",
                "60",
            ],
            stdout=stdout_bm,
            stderr=stderr_bm,
        )

      self.assertEqual(rc_bm, 0)
      bm_data = json.loads(stdout_bm.getvalue())
      self.assertEqual(bm_data["ciStatus"], "ERROR")
      self.assertIs(bm_data["branchMismatch"], True)
      self.assertEqual(bm_data["actualBranch"], "feat/999-other")
      self.assertEqual(wait_calls, [])

  def test_clean_timeout_caps_wait_to_max_wait_seconds(self):
    """Returns TIMEOUT cleanly without oversleeping past --max-wait-seconds."""
    from lib.ci_polling import WaitCiScript

    pending_pr = _make_graphql_pr(
        checks=[{
            "__typename": "CheckRun",
            "name": "slow-ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }]
    )
    clock = [1000.0]
    waited = []

    def fake_wait(sec: float) -> bool:
      waited.append(sec)
      clock[0] += sec
      return False

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      stdout = io.StringIO()
      stderr = io.StringIO()
      with (
          mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
          mock.patch("lib.ci_polling.detect_hosting_mode", return_value="github"),
          mock.patch(
              "subprocess.run",
              return_value=mock.MagicMock(
                  stdout=json.dumps(pending_pr), stderr="", returncode=0
              ),
          ),
          mock.patch("time.monotonic", side_effect=lambda: clock[0]),
          mock.patch("time.time", side_effect=lambda: clock[0]),
      ):
        rc = WaitCiScript(wait_fn=fake_wait).execute(
            args=[
                "--pr",
                "593",
                "--repo-root",
                ws_dir,
                "--poll-interval",
                "30",
                "--max-wait-seconds",
                "25",
                "--quiet",
            ],
            stdout=stdout,
            stderr=stderr,
        )

      self.assertEqual(rc, 0)
      data = json.loads(stdout.getvalue())
      self.assertEqual(data["ciStatus"], "TIMEOUT")
      self.assertIs(data["readyToLand"], False)
      self.assertEqual(waited, [25.0])
      self.assertEqual(stderr.getvalue(), "")

  def test_sigterm_graceful_exit_via_signal_trap(self):
    """SIGTERM during wait wakes SignalTrap event and exits cleanly with 128 + SIGTERM."""
    from lib.ci_polling import WaitCiScript
    from lib.signal_trap import SignalTrap

    pending_pr = _make_graphql_pr(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }]
    )
    captured_traps = []

    def trap_factory(**kwargs):
      trap = SignalTrap(**kwargs)
      captured_traps.append(trap)
      return trap

    def trigger_sigterm(_sec: float) -> bool:
      captured_traps[-1].handle_signal(signal.SIGTERM, None)
      return False

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      stdout = io.StringIO()
      stderr = io.StringIO()
      with (
          mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
          mock.patch("lib.ci_polling.detect_hosting_mode", return_value="github"),
          mock.patch(
              "subprocess.run",
              return_value=mock.MagicMock(
                  stdout=json.dumps(pending_pr), stderr="", returncode=0
              ),
          ),
      ):
        script = WaitCiScript(
            wait_fn=trigger_sigterm,
            signal_trap_factory=trap_factory,
        )
        rc = script.execute(
            args=[
                "--pr",
                "593",
                "--repo-root",
                ws_dir,
                "--poll-interval",
                "30",
                "--max-wait-seconds",
                "120",
            ],
            stdout=stdout,
            stderr=stderr,
        )

      self.assertEqual(rc, 128 + signal.SIGTERM)
      data = json.loads(stdout.getvalue())
      self.assertEqual(data["ciStatus"], "INTERRUPTED")
      self.assertIs(data["interrupted"], True)
      self.assertEqual(data["signal"], int(signal.SIGTERM))
      self.assertIs(data["readyToLand"], False)
      self.assertFalse(captured_traps[-1].is_installed)

  def test_gh_subprocess_timeout_exits_cleanly_disarms_autopilot_and_caps_timeout(
      self,
  ):
    """Subprocess TimeoutExpired exits 0 without hanging, caps timeout to --max-wait-seconds, and disarms autopilot (GH-603)."""
    from lib.approval_state import ApprovalStateStore
    from lib.ci_polling import WaitCiScript
    from lib.signal_trap import SignalTrap

    captured_traps = []
    seen_timeouts = []
    wait_calls = []

    def trap_factory(**kwargs):
      trap = SignalTrap(**kwargs)
      captured_traps.append(trap)
      return trap

    def timeout_subprocess(cmd, **kwargs):
      seen_timeouts.append(kwargs.get("timeout"))
      raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout"))

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ApprovalStateStore(state_dir).arm_autopilot(
          ticket_id="GH-603",
          human_turn_step_index=7,
          transcript_path="/tmp/t.jsonl",
      )
      out_json = os.path.join(ws_dir, "out", "timeout_result.json")
      stdout = io.StringIO()
      stderr = io.StringIO()
      with (
          mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
          mock.patch("lib.ci_polling.detect_hosting_mode", return_value="github"),
          mock.patch("subprocess.run", side_effect=timeout_subprocess),
          mock.patch("time.monotonic", return_value=1700000000.0),
          mock.patch("time.time", return_value=1700000000.0),
      ):
        script = WaitCiScript(
            wait_fn=lambda sec: wait_calls.append(sec) or False,
            signal_trap_factory=trap_factory,
        )
        rc = script.execute(
            args=[
                "--pr",
                "603",
                "--repo-root",
                ws_dir,
                "--expected-branch",
                "feat/603-github-poll-timeout",
                "--max-wait-seconds",
                "12",
                "--output-json",
                out_json,
            ],
            stdout=stdout,
            stderr=stderr,
        )

      self.assertEqual(rc, 0, stderr.getvalue())
      self.assertEqual(seen_timeouts, [12.0])
      self.assertEqual(wait_calls, [])
      self.assertFalse(captured_traps[-1].is_installed)

      data = json.loads(stdout.getvalue())
      self.assertEqual(data["mode"], "github_error")
      self.assertEqual(data["ciStatus"], "ERROR")
      self.assertEqual(data["sessionStatus"], "ERROR")
      self.assertIs(data["readyToLand"], False)
      self.assertIs(data["retryable"], True)
      self.assertIs(data["autopilotDisarmed"], True)
      self.assertEqual(
          data["message"], "gh api graphql timed out after 12s."
      )
      self.assertFalse(
          ApprovalStateStore(state_dir).load().has_armed_autopilot()
      )
      self.assertTrue(os.path.isfile(out_json))
      with open(out_json, "r", encoding="utf-8") as fh:
        self.assertEqual(json.load(fh), data)

  def test_cli_bounds_pr_zero_config_inheritance_tilde_output_and_legacy_forge(self):
    """Covers CLI negative bounds, --pr 0 Pure Git, config inheritance, ~ output path, and legacy forge kwargs."""
    from lib.ci_polling import WaitCiScript, poll_ci_status
    from lib.forges.base import GitForgeProvider

    # 1. All four CLI invalid-bound rejections return exit code 2 with specific error text
    for bad_args, expected_flag in (
        (["--pr", "-1"], "--pr"),
        (["--pr", "593", "--poll-interval", "0"], "--poll-interval"),
        (["--pr", "593", "--quiescence", "-1"], "--quiescence"),
        (["--pr", "593", "--max-wait-seconds", "0"], "--max-wait-seconds"),
    ):
      with self.subTest(bad_args=bad_args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        rc = WaitCiScript().execute(args=bad_args, stdout=stdout, stderr=stderr)
        self.assertEqual(rc, 2)
        self.assertIn(expected_flag, stderr.getvalue())

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      # 2. --pr 0 Pure Git fallback and ~ expansion on --output-json (NBO-4)
      stdout_pg = io.StringIO()
      stderr_pg = io.StringIO()
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        rc_pg = WaitCiScript().execute(
            args=[
                "--pr",
                "0",
                "--repo-root",
                ws_dir,
                "--output-json",
                "~/ci_out/result.json",
            ],
            stdout=stdout_pg,
            stderr=stderr_pg,
        )
      self.assertEqual(rc_pg, 0, stderr_pg.getvalue())
      pg_data = json.loads(stdout_pg.getvalue())
      self.assertEqual(pg_data["mode"], "pure_git")
      self.assertEqual(pg_data["ciStatus"], "SKIPPED")
      self.assertIs(pg_data["readyToLand"], True)
      expected_home_out = os.path.join(fake_home, "ci_out", "result.json")
      self.assertTrue(os.path.isfile(expected_home_out))
      self.assertFalse(os.path.exists(os.path.join(ws_dir, "~")))

      # 3. .workflow/config.json default inheritance when --poll-interval/--quiescence omitted
      wf_dir = os.path.join(ws_dir, ".workflow")
      os.makedirs(wf_dir, exist_ok=True)
      with open(
          os.path.join(wf_dir, "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {"ci": {"pollIntervalSeconds": 12, "quiescenceSeconds": 7}}, fh
        )

      base_ts = datetime.datetime(
          2026, 12, 21, 10, 0, 0, tzinfo=datetime.timezone.utc
      ).timestamp()
      pending_pr = _make_graphql_pr(
          checks=[{
              "__typename": "CheckRun",
              "name": "ci",
              "status": "IN_PROGRESS",
              "conclusion": None,
          }]
      )
      completed_pr = _make_graphql_pr(
          checks=[{
              "__typename": "CheckRun",
              "name": "ci",
              "status": "COMPLETED",
              "conclusion": "SUCCESS",
              "completedAt": "2026-12-21T10:00:00Z",
          }]
      )
      clock = [base_ts]
      waited = []

      def fake_wait(sec: float) -> bool:
        waited.append(sec)
        clock[0] += sec
        return False

      stdout_cfg = io.StringIO()
      stderr_cfg = io.StringIO()
      with (
          mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
          mock.patch("lib.ci_polling.detect_hosting_mode", return_value="github"),
          mock.patch(
              "subprocess.run",
              side_effect=[
                  mock.MagicMock(
                      stdout=json.dumps(pending_pr), stderr="", returncode=0
                  ),
                  mock.MagicMock(
                      stdout=json.dumps(completed_pr), stderr="", returncode=0
                  ),
              ],
          ),
          mock.patch("time.monotonic", side_effect=lambda: clock[0]),
          mock.patch("time.time", side_effect=lambda: clock[0]),
      ):
        rc_cfg = WaitCiScript(wait_fn=fake_wait).execute(
            args=[
                "--pr",
                "593",
                "--repo-root",
                ws_dir,
                "--expected-branch",
                "feat/593-bg-ci-watcher",
            ],
            stdout=stdout_cfg,
            stderr=stderr_cfg,
        )
      self.assertEqual(rc_cfg, 0, stderr_cfg.getvalue())
      cfg_data = json.loads(stdout_cfg.getvalue())
      self.assertEqual(cfg_data["pollIntervalSeconds"], 12)
      self.assertEqual(cfg_data["quiescenceSeconds"], 7)
      self.assertIs(cfg_data["readyToLand"], True)
      self.assertEqual(waited, [12.0])

      # 4. Legacy custom forge omitting wait_fn/progress_fn works without TypeError
      class LegacyCustomForge(GitForgeProvider):
        provider_name = "legacy_custom"

        @classmethod
        def detect(cls, repo_root: str) -> bool:
          return False

        def create_change_request(
            self, title, body="", base_branch="", head_branch="", draft=False
        ):
          return {"created": False}

        def poll_change_request(
            self,
            pr_number,
            ws,
            quiescence_sec=180,
            poll_interval_sec=30,
            max_wait_sec=600,
            expected_branch=None,
            enable_peer_reviews=False,
            min_approvals=0,
            require_code_owner_reviews=False,
            enable_session_parking=False,
        ):
          return {
              "mode": "legacy_custom",
              "ciStatus": "SUCCESS",
              "quiescenceSatisfied": True,
              "readyToLand": True,
              "sessionStatus": "READY",
          }

        def merge_change_request(
            self, pr_number=0, branch="", strategy="squash", delete_branch=True
        ):
          return {"merged": False}

      with (
          mock.patch.dict(os.environ, _clean_env(fake_home), clear=True),
          mock.patch(
              "lib.ci_polling.resolve_forge_provider",
              return_value=LegacyCustomForge(repo_root=ws_dir),
          ),
      ):
        legacy_res = poll_ci_status(
            pr_number=593,
            ws=ws_dir,
            hosting_mode="legacy_custom",
            wait_fn=lambda _s: False,
            progress_fn=lambda _snap: None,
        )
      self.assertEqual(legacy_res["mode"], "legacy_custom")
      self.assertIs(legacy_res["readyToLand"], True)

  def test_thin_wrapper_help_and_no_shebang_contract(self):
    """scripts/wait_ci.py is a thin BaseScript entrypoint and lib/ci_polling.py has no shebang."""
    self.assertTrue(os.path.isfile(WAIT_CI_SCRIPT))
    with open(WAIT_CI_SCRIPT, "r", encoding="utf-8") as fh:
      script_text = fh.read()
    self.assertTrue(script_text.startswith("#!/usr/bin/env python3"))
    self.assertIn("from lib.ci_polling import", script_text)
    self.assertNotIn("from scripts.", script_text)
    self.assertLessEqual(len(script_text.splitlines()), 35)

    lib_path = os.path.join(REPO_ROOT, "lib", "ci_polling.py")
    with open(lib_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))

    proc = subprocess.run(
        [sys.executable, WAIT_CI_SCRIPT, "--help"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=10,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    self.assertIn("--pr", proc.stdout)
    self.assertIn("--max-wait-seconds", proc.stdout)
    self.assertIn("--output-json", proc.stdout)


class TestUniversalBackgroundWatcherScarAndDocs(unittest.TestCase):
  """Verifies SCAR-TOOL-0024 JSON schema, SQLite FTS5 indexing, and workflow docs."""

  def test_scar_tool_0024_schema_sqlite_parity_and_fts5_retrieval(self):
    """SCAR-TOOL-0024 passes schema validation, DB parity, and realistic FTS5 queries."""
    from lib.scars.builder import validate_scar_json_record
    from lib.scars.db import query_scars

    scar_json = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "data",
        "scars",
        "universal",
        "SCAR-TOOL-0024.json",
    )
    self.assertTrue(os.path.isfile(scar_json), f"Missing {scar_json}")
    with open(scar_json, "r", encoding="utf-8") as fh:
      rec = json.load(fh)

    scars_dir = os.path.join(REPO_ROOT, "skills", "makeflow", "data", "scars")
    errs = validate_scar_json_record(
        rec, file_path=scar_json, scars_dir=scars_dir
    )
    self.assertEqual(errs, [], f"SCAR-TOOL-0024 schema errors: {errs}")
    self.assertEqual(rec["id"], "SCAR-TOOL-0024")
    self.assertEqual(rec["lifecycle"], "hybrid")
    self.assertEqual(rec["enforced_by"], "lib/guards/schedule_poll_guard.py")
    self.assertEqual(rec["license"], "MIT")
    self.assertIn("temporary script", rec["reflex"].lower())
    self.assertIn("permanent script", rec["reflex"].lower())

    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    for query_text in (
        "wait for ci status",
        "background watcher script",
        "wait for server readiness",
        "schedule timer status check",
    ):
      with self.subTest(query_text=query_text):
        rows = query_scars(bundled_db, query=query_text, limit=25)
        ids = [r["id"] for r in rows]
        self.assertIn("SCAR-TOOL-0024", ids, f"Missing from {query_text!r}: {ids}")

    hybrid_rows = query_scars(
        bundled_db, query="SCAR-TOOL-0024", lifecycle="hybrid", limit=5
    )
    self.assertEqual([r["id"] for r in hybrid_rows], ["SCAR-TOOL-0024"])
    self.assertEqual(
        hybrid_rows[0]["enforced_by"], "lib/guards/schedule_poll_guard.py"
    )

    check_proc = subprocess.run(
        [
            sys.executable,
            os.path.join(REPO_ROOT, "scripts", "build_scars_db.py"),
            "--check",
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=30,
    )
    self.assertEqual(
        check_proc.returncode,
        0,
        f"build_scars_db.py --check failed:\n{check_proc.stdout}\n{check_proc.stderr}",
    )

  def test_workflow_and_configuration_docs_cover_wait_ci_and_schedule_guard(self):
    """Workflow, config, and architecture docs cover wait_ci.py and guards.schedulePollMode."""
    for rel_path, expected in (
        (
            "skills/makeflow/references/07_ci_and_bot_triage.md",
            (
                "<plugin_root>/scripts/wait_ci.py",
                "WaitMsBeforeAsync",
                "NotificationTimeoutSeconds",
                "workflow_poll_ci",
                "MAKEFLOW_TIMER_REASON",
            ),
        ),
        (
            "skills/makeflow/SKILL.md",
            (
                "<plugin_root>/scripts/wait_ci.py",
                "NotificationTimeoutSeconds",
                "workflow_poll_ci",
            ),
        ),
        (
            "docs/configuration.md",
            (
                "schedulePollMode",
                "MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE",
                "MAKEFLOW_TIMER_REASON",
                "SCAR-TOOL-0024",
            ),
        ),
        (
            "skills/makeflow/references/13_configuration_and_user_preferences.md",
            (
                "schedulePollMode",
                "MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE",
                "SCAR-TOOL-0024",
            ),
        ),
        (
            "docs/architecture.md",
            (
                "SCAR-TOOL-0024",
                "lib/guards/schedule_poll_guard.py",
                "scripts/wait_ci.py",
            ),
        ),
    ):
      full_path = os.path.join(REPO_ROOT, rel_path)
      with open(full_path, "r", encoding="utf-8") as fh:
        text = fh.read()
      for token in expected:
        with self.subTest(file=rel_path, token=token):
          self.assertIn(token, text)


if __name__ == "__main__":
  unittest.main()

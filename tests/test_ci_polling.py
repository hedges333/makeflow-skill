#!/usr/bin/env python3
"""Unit tests for hosting discovery and CI quiescence polling in lib/ci_polling.py (GH-213)."""

import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

import lib.ci_polling as ci_polling  # noqa: E402
from lib.ci_polling import detect_hosting_mode, poll_ci_status  # noqa: E402
import mcp.server as mcp_server  # noqa: E402


def _clean_env(fake_home, **extra):
  env = {
      k: v
      for k, v in os.environ.items()
      if not k.startswith("MAKEFILE_WORKFLOW_")
  }
  env["HOME"] = fake_home
  env.update(extra)
  return env


class TestDetectHostingMode(unittest.TestCase):
  """Hermetic unit tests for detect_hosting_mode in lib/ci_polling.py (GH-213)."""

  def test_no_origin_or_empty_remote_returns_pure_git(self):
    """Returns pure_git when origin remote is missing or empty."""
    with mock.patch("subprocess.run") as mock_run:
      mock_run.return_value = mock.MagicMock(
          returncode=128, stdout="", stderr="fatal: No such remote 'origin'"
      )
      self.assertEqual(detect_hosting_mode("/fake/repo"), "pure_git")

    with mock.patch("subprocess.run") as mock_run:
      mock_run.return_value = mock.MagicMock(returncode=0, stdout="   \n", stderr="")
      self.assertEqual(detect_hosting_mode("/fake/repo"), "pure_git")

  def test_non_github_remote_returns_pure_git(self):
    """Returns pure_git for unauthenticated GitLab, Bitbucket, and local file remotes."""
    for url in (
        "git@gitlab.com:org/repo.git",
        "https://bitbucket.org/org/repo.git",
        "file:///local/repo.git",
    ):
      with self.subTest(url=url):
        with mock.patch("subprocess.run") as mock_run, mock.patch(
            "shutil.which", return_value=None
        ), mock.patch.dict(os.environ, {}, clear=True):
          mock_run.return_value = mock.MagicMock(
              returncode=0, stdout=url + "\n", stderr=""
          )
          self.assertEqual(detect_hosting_mode("/fake/repo"), "pure_git")

  def test_missing_gh_cli_or_failed_auth_or_repo_view_returns_pure_git(self):
    """Returns pure_git when gh is absent, unauthenticated, or repo view fails."""
    with mock.patch("subprocess.run") as mock_run, mock.patch(
        "shutil.which", return_value=None
    ):
      mock_run.return_value = mock.MagicMock(
          returncode=0, stdout="git@github.com:org/repo.git\n", stderr=""
      )
      self.assertEqual(detect_hosting_mode("/fake/repo"), "pure_git")

    def auth_fail(cmd, **kwargs):
      if cmd[:3] == ["git", "remote", "get-url"]:
        return mock.MagicMock(
            returncode=0, stdout="https://github.com/org/repo.git\n", stderr=""
        )
      return mock.MagicMock(returncode=1, stdout="", stderr="not logged in")

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run", side_effect=auth_fail
    ):
      self.assertEqual(detect_hosting_mode("/fake/repo"), "pure_git")

    def repo_fail(cmd, **kwargs):
      if cmd[:3] == ["git", "remote", "get-url"]:
        return mock.MagicMock(
            returncode=0, stdout="https://github.com/org/repo.git\n", stderr=""
        )
      if cmd[:3] == ["gh", "auth", "status"]:
        return mock.MagicMock(returncode=0, stdout="ok\n", stderr="")
      return mock.MagicMock(returncode=1, stdout="", stderr="no repo")

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run", side_effect=repo_fail
    ):
      self.assertEqual(detect_hosting_mode("/fake/repo"), "pure_git")

  def test_subprocess_or_os_error_returns_pure_git(self):
    """Returns pure_git cleanly on SubprocessError or OSError."""
    for exc in (
        subprocess.TimeoutExpired(cmd=["git"], timeout=10),
        OSError("git not executable"),
    ):
      with self.subTest(exc=type(exc).__name__):
        with mock.patch("subprocess.run", side_effect=exc):
          self.assertEqual(detect_hosting_mode("/fake/repo"), "pure_git")

  def test_valid_github_remote_auth_and_repo_returns_github(self):
    """Returns github when origin is GitHub and gh auth/repo checks succeed."""
    def all_pass(cmd, **kwargs):
      if cmd[:3] == ["git", "remote", "get-url"]:
        return mock.MagicMock(
            returncode=0, stdout="git@github.com:org/repo.git\n", stderr=""
        )
      return mock.MagicMock(returncode=0, stdout="ok\n", stderr="")

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run", side_effect=all_pass
    ):
      self.assertEqual(detect_hosting_mode("/fake/repo"), "github")


class TestPollCiStatus(unittest.TestCase):
  """Hermetic unit tests for poll_ci_status in lib/ci_polling.py (GH-213)."""

  def test_pure_git_mode_and_non_positive_pr_number_skip_polling(self):
    """Returns SKIPPED and readyToLand=True for pure_git mode or pr_number <= 0."""
    with tempfile.TemporaryDirectory() as ws_dir:
      with mock.patch(
          "lib.ci_polling.detect_hosting_mode", return_value="pure_git"
      ):
        res = poll_ci_status(pr_number=42, ws=ws_dir)
      self.assertEqual(res["mode"], "pure_git")
      self.assertEqual(res["ciStatus"], "SKIPPED")
      self.assertIs(res["quiescenceSatisfied"], True)
      self.assertIs(res["readyToLand"], True)
      self.assertEqual(res["unresolvedBotCommentsCount"], 0)

      res_zero = poll_ci_status(
          pr_number=0, ws=ws_dir, hosting_mode="github"
      )
      self.assertEqual(res_zero["mode"], "pure_git")
      self.assertEqual(res_zero["ciStatus"], "SKIPPED")

  def test_timeout_called_process_error_and_json_parse_error(self):
    """Returns TIMEOUT on deadline breach and github_error on gh CLI or JSON failure."""
    with tempfile.TemporaryDirectory() as ws_dir:
      clock = [1000.0, 1700.0]
      with (
          mock.patch("time.monotonic", side_effect=clock),
          mock.patch(
              "subprocess.run",
              side_effect=AssertionError("must time out before calling gh"),
          ),
      ):
        res_timeout = poll_ci_status(
            pr_number=10, ws=ws_dir, max_wait_sec=600, hosting_mode="github"
        )
      self.assertEqual(res_timeout["ciStatus"], "TIMEOUT")
      self.assertIs(res_timeout["readyToLand"], False)

      # Monotonic timeout triggers even if wall-clock time.time() jumps backward (SCAR-LANG-PYTHON-TIME-0002).
      with (
          mock.patch("time.monotonic", side_effect=[500.0, 1200.0]),
          mock.patch("time.time", side_effect=[2000.0, 1000.0]),
          mock.patch(
              "subprocess.run",
              side_effect=AssertionError("must time out before calling gh"),
          ),
      ):
        res_ntp = poll_ci_status(
            pr_number=10, ws=ws_dir, max_wait_sec=600, hosting_mode="github"
        )
      self.assertEqual(res_ntp["ciStatus"], "TIMEOUT")
      self.assertIs(res_ntp["readyToLand"], False)

      with mock.patch(
          "subprocess.run",
          side_effect=subprocess.CalledProcessError(
              returncode=1, cmd=["gh"], stderr="auth required"
          ),
      ):
        res_err = poll_ci_status(
            pr_number=10, ws=ws_dir, max_wait_sec=60, hosting_mode="github"
        )
      self.assertEqual(res_err["mode"], "github_error")
      self.assertEqual(res_err["ciStatus"], "ERROR")
      self.assertIn("auth required", res_err["message"])

      with mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(stdout="{bad json", stderr="", returncode=0),
      ):
        res_json = poll_ci_status(
            pr_number=10, ws=ws_dir, max_wait_sec=60, hosting_mode="github"
        )
      self.assertEqual(res_json["mode"], "github_error")
      self.assertEqual(res_json["ciStatus"], "ERROR")
      self.assertIn("Error parsing gh output", res_json["message"])

  def test_failed_checks_return_failure_with_check_names(self):
    """Returns FAILURE and lists failing check names across all failure conclusions."""
    payload = {
        "statusCheckRollup": [
            {"name": "unit", "status": "COMPLETED", "conclusion": "FAILURE"},
            {"context": "lint", "status": "COMPLETED", "conclusion": "TIMED_OUT"},
        ],
        "comments": [],
        "reviews": [],
    }
    with tempfile.TemporaryDirectory() as ws_dir, mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(
            stdout=json.dumps(payload), stderr="", returncode=0
        ),
    ):
      res = poll_ci_status(
          pr_number=12, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
      )
    self.assertEqual(res["ciStatus"], "FAILURE")
    self.assertIs(res["readyToLand"], False)
    self.assertEqual(res["failedChecks"], ["unit", "lint"])

  def test_bot_comments_reviews_and_human_filtering(self):
    """Collects bot comments and actionable bot reviews while ignoring humans and approvals."""
    payload = {
        "statusCheckRollup": [{
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "completedAt": "not-a-timestamp",
        }],
        "comments": [
            {
                "author": {"login": "alice"},
                "body": "Looks good",
                "createdAt": "2026-11-15T10:00:00Z",
            },
            {
                "author": {"login": "coderabbitai[bot]"},
                "body": "Fix edge case",
                "createdAt": "2026-11-15T10:01:00Z",
            },
        ],
        "reviews": [
            {
                "author": {"login": "gemini-code-assist"},
                "body": "Changes needed",
                "state": "COMMENTED",
                "submittedAt": "2026-11-15T10:02:00Z",
            },
            {
                "author": {"login": "copilot"},
                "body": "LGTM",
                "state": "APPROVED",
                "submittedAt": "2026-11-15T10:03:00Z",
            },
            {
                "author": {"login": "sonarcloud"},
                "body": "Old review",
                "state": "DISMISSED",
                "submittedAt": "2026-11-15T10:03:00Z",
            },
        ],
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
    }
    with tempfile.TemporaryDirectory() as ws_dir, mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(
            stdout=json.dumps(payload), stderr="", returncode=0
        ),
    ):
      res = poll_ci_status(
          pr_number=15,
          ws=ws_dir,
          quiescence_sec=0,
          max_wait_sec=1,
          hosting_mode="github",
      )
    self.assertEqual(res["ciStatus"], "SUCCESS")
    self.assertIs(res["quiescenceSatisfied"], True)
    self.assertIs(res["readyToLand"], False)
    self.assertEqual(res["unresolvedBotCommentsCount"], 2)
    authors = [c["author"] for c in res["botComments"]]
    self.assertEqual(authors, ["coderabbitai[bot]", "gemini-code-assist"])

  def test_pending_and_quiescence_zero_and_invalid_poll_interval(self):
    """Handles pending max_wait<=1, quiescence=0 no-sleep, and invalid poll interval fallback."""
    pending_payload = {
        "statusCheckRollup": [{"name": "ci", "status": "IN_PROGRESS"}],
        "comments": [],
        "reviews": [],
    }
    completed_payload = {
        "statusCheckRollup": [{
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "completedAt": "2026-11-15T12:00:00Z",
        }],
        "comments": [],
        "reviews": [],
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
    }
    base_ts = datetime.datetime(
        2026, 11, 15, 12, 0, 0, tzinfo=datetime.timezone.utc
    ).timestamp()

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      wf_dir = os.path.join(ws_dir, ".workflow")
      os.makedirs(wf_dir)
      with open(
          os.path.join(wf_dir, "config.json"), "w", encoding="utf-8"
      ) as f:
        json.dump(
            {"ci": {"quiescenceSeconds": 0, "pollIntervalSeconds": 7}}, f
        )

      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # Pending with max_wait_sec=1 returns PENDING immediately without sleeping
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(pending_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.sleep") as mock_sleep:
          res_pending = poll_ci_status(
              pr_number=20, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
          )
        self.assertEqual(res_pending["ciStatus"], "PENDING")
        self.assertIs(res_pending["readyToLand"], False)
        mock_sleep.assert_not_called()

        # Quiescence=0 returns SUCCESS on poll 1 without sleeping
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(completed_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.time", return_value=base_ts), mock.patch(
            "time.sleep"
        ) as mock_sleep:
          res_zero_q = poll_ci_status(
              pr_number=20, ws=ws_dir, max_wait_sec=600, hosting_mode="github"
          )
        self.assertEqual(res_zero_q["ciStatus"], "SUCCESS")
        self.assertIs(res_zero_q["readyToLand"], True)
        mock_sleep.assert_not_called()

        # Invalid poll_interval_sec (0) falls back to configured default (7s)
        now = [base_ts]
        sleep_calls = []

        def fake_sleep(sec):
          sleep_calls.append(sec)
          now[0] += sec

        with mock.patch(
            "subprocess.run",
            side_effect=[
                mock.MagicMock(
                    stdout=json.dumps(pending_payload), stderr="", returncode=0
                ),
                mock.MagicMock(
                    stdout=json.dumps(completed_payload), stderr="", returncode=0
                ),
            ],
        ), mock.patch("time.time", side_effect=lambda: now[0]), mock.patch(
            "time.sleep", side_effect=fake_sleep
        ):
          res_poll = poll_ci_status(
              pr_number=20,
              ws=ws_dir,
              poll_interval_sec=0,
              max_wait_sec=60,
              hosting_mode="github",
          )
        self.assertEqual(res_poll["ciStatus"], "SUCCESS")
        self.assertEqual(sleep_calls, [7])


class TestCiPollingReExportsAndArchitecture(unittest.TestCase):
  """Verifies SCAR-LANG-DART-GENUI-0008 re-export identity and SCAR-ARCH-0005 zero-shebang invariant (GH-213)."""

  def test_mcp_server_reexports_ci_polling_by_identity(self):
    """Verifies mcp.server re-exports detect_hosting_mode and poll_ci_status identically."""
    self.assertIs(
        mcp_server.detect_hosting_mode, ci_polling.detect_hosting_mode
    )
    self.assertIs(mcp_server.poll_ci_status, ci_polling.poll_ci_status)

  def test_lib_ci_polling_has_no_shebang_header(self):
    """Verifies lib/ci_polling.py complies with SCAR-ARCH-0005 zero-shebang library rule."""
    mod_path = os.path.join(REPO_ROOT, "lib", "ci_polling.py")
    with open(mod_path, "r", encoding="utf-8") as f:
      first_line = f.readline()
    self.assertFalse(first_line.startswith("#!"))


def _make_graphql_pr_payload(
    *,
    pr_number: int = 47,
    head_branch: str = "feat/47-multi-contributor",
    head_oid: str = "sha_head_001",
    base_branch: str = "main",
    url: str = "https://github.com/org/repo/pull/47",
    is_draft: bool = False,
    mergeable: str = "MERGEABLE",
    merge_state: str = "CLEAN",
    review_decision: str = "APPROVED",
    branch_protection=None,
    checks=None,
    review_requests=None,
    latest_opinionated_reviews=None,
    reviews=None,
    review_threads=None,
    comments=None,
):
  """Builds a realistic GraphQL pullRequest response payload for unit tests."""
  if checks is None:
    checks = [{
        "__typename": "CheckRun",
        "name": "ci",
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "completedAt": "2026-11-01T10:00:00Z",
    }]
  return {
      "data": {
          "repository": {
              "pullRequest": {
                  "number": pr_number,
                  "url": url,
                  "state": "OPEN",
                  "isDraft": is_draft,
                  "headRefName": head_branch,
                  "headRefOid": head_oid,
                  "baseRefName": base_branch,
                  "mergeable": mergeable,
                  "mergeStateStatus": merge_state,
                  "reviewDecision": review_decision,
                  "baseRef": {
                      "branchProtectionRule": branch_protection,
                  },
                  "commits": {
                      "nodes": [{
                          "commit": {
                              "oid": head_oid,
                              "statusCheckRollup": {
                                  "contexts": {"nodes": checks},
                              },
                          }
                      }]
                  },
                  "reviewRequests": {"nodes": review_requests or []},
                  "latestOpinionatedReviews": {
                      "nodes": latest_opinionated_reviews or []
                  },
                  "reviews": {"nodes": reviews or []},
                  "reviewThreads": {"nodes": review_threads or []},
                  "comments": {"nodes": comments or []},
              }
          }
      }
  }


def _write_ci_config(ws_dir: str, ci_dict: dict) -> None:
  """Writes .workflow/config.json with the given ci section inside ws_dir."""
  wf_dir = os.path.join(ws_dir, ".workflow")
  os.makedirs(wf_dir, exist_ok=True)
  with open(os.path.join(wf_dir, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"ci": ci_dict}, f)


class TestMultiContributorPeerReviewsAndParking(unittest.TestCase):
  """Hermetic unit tests for sole-dev defaults, opt-in peer reviews, CODEOWNERS, and parking (GH-47)."""

  def test_ci_config_defaults_and_validation_and_env_overrides(self):
    """Verifies opt-in ci.* defaults (false/0/''), invalid-type fallbacks, and env overrides."""
    from lib.config import get_workflow_config, resolve_workflow_config

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        cfg = resolve_workflow_config(ws_dir)
        self.assertIs(cfg["ci"]["enablePeerReviews"], False)
        self.assertEqual(cfg["ci"]["minApprovals"], 0)
        self.assertIs(cfg["ci"]["requireCodeOwnerReviews"], False)
        self.assertIs(cfg["ci"]["enableSessionParking"], False)
        self.assertEqual(cfg["ci"]["parkingCronExpression"], "")

        # Invalid types fall back cleanly to sole-dev defaults
        _write_ci_config(
            ws_dir,
            {
                "enablePeerReviews": "yes",
                "minApprovals": -2,
                "requireCodeOwnerReviews": 1,
                "enableSessionParking": "true",
                "parkingCronExpression": 123,
            },
        )
        bad_cfg = resolve_workflow_config(ws_dir)
        self.assertIs(bad_cfg["ci"]["enablePeerReviews"], False)
        self.assertEqual(bad_cfg["ci"]["minApprovals"], 0)
        self.assertIs(bad_cfg["ci"]["requireCodeOwnerReviews"], False)
        self.assertIs(bad_cfg["ci"]["enableSessionParking"], False)
        self.assertEqual(bad_cfg["ci"]["parkingCronExpression"], "")

        # Boolean minApprovals rejected too
        _write_ci_config(ws_dir, {"minApprovals": True})
        self.assertEqual(resolve_workflow_config(ws_dir)["ci"]["minApprovals"], 0)

      # Env overrides apply consistently across resolve_workflow_config and get_workflow_config
      env = _clean_env(
          fake_home,
          MAKEFILE_WORKFLOW_CI_ENABLE_PEER_REVIEWS="true",
          MAKEFILE_WORKFLOW_CI_MIN_APPROVALS="2",
          MAKEFILE_WORKFLOW_CI_REQUIRE_CODEOWNER_REVIEWS="1",
          MAKEFILE_WORKFLOW_CI_ENABLE_SESSION_PARKING="true",
          MAKEFILE_WORKFLOW_CI_PARKING_CRON="*/30 * * * *",
      )
      with mock.patch.dict(os.environ, env, clear=True):
        env_cfg = resolve_workflow_config(ws_dir)
        hook_cfg, _ = get_workflow_config([ws_dir])
        for target_cfg in (env_cfg["ci"], hook_cfg["ci"]):
          self.assertIs(target_cfg["enablePeerReviews"], True)
          self.assertEqual(target_cfg["minApprovals"], 2)
          self.assertIs(target_cfg["requireCodeOwnerReviews"], True)
          self.assertIs(target_cfg["enableSessionParking"], True)
          self.assertEqual(target_cfg["parkingCronExpression"], "*/30 * * * *")

  def test_sole_dev_default_never_blocks_or_parks_on_missing_peer_reviews(self):
    """Sole-developer defaults (enablePeerReviews=False, enableSessionParking=False) stay zero-wait on missing approvals."""
    payload = _make_graphql_pr_payload(
        review_decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        branch_protection={
            "requiredApprovingReviewCount": 2,
            "dismissesStaleReviews": True,
            "requiresCodeOwnerReviews": True,
        },
        review_requests=[
            {"requestedReviewer": {"__typename": "Team", "combinedSlug": "org/core"}}
        ],
    )
    payload_with_thread = _make_graphql_pr_payload(
        review_decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        branch_protection={
            "requiredApprovingReviewCount": 2,
            "dismissesStaleReviews": True,
            "requiresCodeOwnerReviews": True,
        },
        review_requests=[
            {"requestedReviewer": {"__typename": "Team", "combinedSlug": "org/core"}}
        ],
        review_threads=[{
            "isResolved": False,
            "isOutdated": False,
            "path": "lib/app.py",
            "line": 10,
            "comments": {
                "nodes": [{
                    "author": {"login": "alice"},
                    "body": "Consider renaming",
                    "createdAt": "2026-11-01T10:05:00Z",
                }]
            },
        }],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          ),
      ) as mock_run:
        res = poll_ci_status(
            pr_number=47,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
      # Single PR-scoped GraphQL call, no REST branch protection call in sole-dev mode
      self.assertEqual(mock_run.call_count, 1)
      cmd = mock_run.call_args.args[0]
      self.assertEqual(cmd[:3], ["gh", "api", "graphql"])
      self.assertIn("number=47", " ".join(cmd))

      self.assertEqual(res["ciStatus"], "SUCCESS")
      self.assertIs(res["quiescenceSatisfied"], True)
      self.assertIs(res["readyToLand"], True)
      self.assertIs(res["parkingRecommended"], False)
      # Passive review metadata is still surfaced
      self.assertEqual(res["reviewDecision"], "REVIEW_REQUIRED")
      self.assertEqual(res["approvalsCount"], 0)
      self.assertEqual(res["requiredApprovals"], 2)
      self.assertEqual(res["pendingReviewers"], ["org/core"])
      self.assertEqual(res["unresolvedThreadsCount"], 0)

      # Unresolved human thread surfaces for triage under default humanCommentPolicy='triage'
      # without parking on missing peer approvals, and stays readyToLand=True under 'advisory'.
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload_with_thread), stderr="", returncode=0
          ),
      ):
        res_triage = poll_ci_status(
            pr_number=47,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
        res_adv = poll_ci_status(
            pr_number=47,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
            human_comment_policy="advisory",
        )
      self.assertEqual(res_triage["unresolvedThreadsCount"], 1)
      self.assertEqual(res_triage["humanCommentsCount"], 1)
      self.assertIs(res_triage["readyToLand"], False)
      self.assertIs(res_triage["parkingRecommended"], False)
      self.assertEqual(res_adv["unresolvedThreadsCount"], 1)
      self.assertEqual(res_adv["humanCommentsCount"], 1)
      self.assertIs(res_adv["readyToLand"], True)

  def test_opt_in_session_parking_alone_parks_on_long_running_ci(self):
    """Enabling enableSessionParking=True without peer reviews parks on pending/timed-out CI."""
    pending_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "e2e-suite",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir,
          {
              "quiescenceSeconds": 0,
              "enablePeerReviews": False,
              "enableSessionParking": True,
          },
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(pending_payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertEqual(res["ciStatus"], "PENDING")
      self.assertIs(res["readyToLand"], False)
      self.assertIs(res["parkingRecommended"], True)
      self.assertEqual(res["sessionStatus"], "PARKED")

  def test_team_mode_approvals_min_floor_codeowners_and_stale_reviews(self):
    """Team mode enforces M/N approvals, minApprovals floor, CODEOWNERS, and stale review dismissal."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir,
          {
              "quiescenceSeconds": 0,
              "enablePeerReviews": True,
              "minApprovals": 2,
              "requireCodeOwnerReviews": True,
              "enableSessionParking": True,
          },
      )
      # 1. Stale approval (old commit OID) excluded when dismissesStaleReviews=True
      stale_payload = _make_graphql_pr_payload(
          head_oid="sha_new",
          review_decision="REVIEW_REQUIRED",
          branch_protection={
              "requiredApprovingReviewCount": 1,
              "dismissesStaleReviews": True,
              "requiresCodeOwnerReviews": True,
          },
          latest_opinionated_reviews=[
              {
                  "author": {"login": "alice"},
                  "state": "APPROVED",
                  "body": "LGTM",
                  "submittedAt": "2026-11-01T09:00:00Z",
                  "commit": {"oid": "sha_old"},
              },
              {
                  "author": {"login": "bob"},
                  "state": "APPROVED",
                  "body": "+1",
                  "submittedAt": "2026-11-01T09:30:00Z",
                  "commit": {"oid": "sha_new"},
              },
          ],
          review_requests=[
              {"requestedReviewer": {"__typename": "Team", "combinedSlug": "org/sec"}}
          ],
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(stale_payload), stderr="", returncode=0
          ),
      ):
        res_stale = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      # Only bob's fresh approval counts -> 1/2 (minApprovals floor = max(1, 2) = 2)
      self.assertEqual(res_stale["approvalsCount"], 1)
      self.assertEqual(res_stale["requiredApprovals"], 2)
      self.assertIs(res_stale["readyToLand"], False)
      self.assertIs(res_stale["parkingRecommended"], True)
      self.assertEqual(res_stale["sessionStatus"], "PARKED")
      self.assertEqual(res_stale["pendingReviewers"], ["org/sec"])

      # 2. Both fresh approvals + no pending CODEOWNERS -> readyToLand=True
      approved_payload = _make_graphql_pr_payload(
          head_oid="sha_new",
          review_decision="APPROVED",
          branch_protection={
              "requiredApprovingReviewCount": 1,
              "dismissesStaleReviews": True,
              "requiresCodeOwnerReviews": True,
          },
          latest_opinionated_reviews=[
              {
                  "author": {"login": "alice"},
                  "state": "APPROVED",
                  "body": "LGTM",
                  "submittedAt": "2026-11-01T10:00:00Z",
                  "commit": {"oid": "sha_new"},
              },
              {
                  "author": {"login": "bob"},
                  "state": "APPROVED",
                  "body": "+1",
                  "submittedAt": "2026-11-01T10:01:00Z",
                  "commit": {"oid": "sha_new"},
              },
          ],
          review_requests=[],
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(approved_payload), stderr="", returncode=0
          ),
      ):
        res_ok = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertEqual(res_ok["approvalsCount"], 2)
      self.assertEqual(res_ok["requiredApprovals"], 2)
      self.assertIs(res_ok["readyToLand"], True)
      self.assertIs(res_ok["parkingRecommended"], False)
      self.assertEqual(res_ok["sessionStatus"], "READY")

  def test_team_mode_changes_requested_conflicts_and_threads(self):
    """Classifies CHANGES_REQUESTED/CONFLICTING as REMEDIATION_REQUIRED and blocks unresolved threads."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir,
          {
              "quiescenceSeconds": 0,
              "enablePeerReviews": True,
              "enableSessionParking": True,
          },
      )
      # CHANGES_REQUESTED -> REMEDIATION_REQUIRED (never parked)
      changes_payload = _make_graphql_pr_payload(
          review_decision="CHANGES_REQUESTED",
          latest_opinionated_reviews=[{
              "author": {"login": "carol"},
              "state": "CHANGES_REQUESTED",
              "body": "Please add bounds check",
              "submittedAt": "2026-11-01T10:00:00Z",
              "commit": {"oid": "sha_head_001"},
          }],
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(changes_payload), stderr="", returncode=0
          ),
      ):
        res_cr = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertIs(res_cr["readyToLand"], False)
      self.assertIs(res_cr["parkingRecommended"], False)
      self.assertEqual(res_cr["sessionStatus"], "REMEDIATION_REQUIRED")
      self.assertEqual(res_cr["changesRequestedBy"], ["carol"])

      # Unresolved vs resolved reviewThreads
      unresolved_payload = _make_graphql_pr_payload(
          review_decision="APPROVED",
          review_threads=[
              {
                  "isResolved": False,
                  "isOutdated": False,
                  "path": "lib/a.py",
                  "line": 12,
                  "comments": {"nodes": [{"author": {"login": "dan"}, "body": "Fix"}]},
              },
              {
                  "isResolved": True,
                  "isOutdated": False,
                  "path": "lib/b.py",
                  "line": 5,
                  "comments": {"nodes": [{"author": {"login": "dan"}, "body": "Done"}]},
              },
          ],
      )
      resolved_only_payload = _make_graphql_pr_payload(
          review_decision="APPROVED",
          review_threads=[{
              "isResolved": True,
              "isOutdated": False,
              "path": "lib/b.py",
              "line": 5,
              "comments": {"nodes": [{"author": {"login": "dan"}, "body": "Done"}]},
          }],
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(unresolved_payload), stderr="", returncode=0
            ),
        ):
          res_unres = poll_ci_status(
              pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
          )
        self.assertEqual(res_unres["unresolvedThreadsCount"], 1)
        self.assertIs(res_unres["readyToLand"], False)
        self.assertIs(res_unres["parkingRecommended"], True)

        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(resolved_only_payload), stderr="", returncode=0
            ),
        ):
          res_res = poll_ci_status(
              pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
          )
        self.assertEqual(res_res["unresolvedThreadsCount"], 0)
        self.assertIs(res_res["readyToLand"], True)

  def test_non_admin_rest_branch_protection_fallback_and_403_404_degradation(
      self,
  ):
    """Falls back to REST branch protection and degrades cleanly on HTTP 403/404 (SCAR-TEST-0024)."""
    no_bp_payload = _make_graphql_pr_payload(
        branch_protection=None,
        review_decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        latest_opinionated_reviews=[{
            "author": {"login": "alice"},
            "state": "APPROVED",
            "body": "+1",
            "submittedAt": "2026-11-01T10:00:00Z",
            "commit": {"oid": "sha_head_001"},
        }],
    )
    rest_ok = {
        "required_pull_request_reviews": {
            "required_approving_review_count": 2,
            "dismiss_stale_reviews": True,
            "require_code_owner_reviews": True,
        }
    }
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir,
          {
              "quiescenceSeconds": 0,
              "enablePeerReviews": True,
              "minApprovals": 2,
              "enableSessionParking": True,
          },
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # 1. REST 200 populates policy from REST
        def rest_success(cmd, **kwargs):
          if cmd[:3] == ["gh", "api", "graphql"]:
            return mock.MagicMock(
                stdout=json.dumps(no_bp_payload), stderr="", returncode=0
            )
          return mock.MagicMock(
              stdout=json.dumps(rest_ok), stderr="", returncode=0
          )

        with mock.patch("subprocess.run", side_effect=rest_success):
          res_rest = poll_ci_status(
              pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
          )
        self.assertEqual(res_rest["policySource"], "rest")
        self.assertEqual(res_rest["requiredApprovals"], 2)
        self.assertIs(res_rest["requireCodeOwnerReviews"], True)
        self.assertIs(res_rest["parkingRecommended"], True)

        # 2. REST HTTP 403/404 degrades gracefully without crashing
        for status_msg in ("gh: HTTP 403 Forbidden", "gh: HTTP 404 Not Found"):
          with self.subTest(status_msg=status_msg):
            def rest_denied(cmd, **kwargs):
              if cmd[:3] == ["gh", "api", "graphql"]:
                return mock.MagicMock(
                    stdout=json.dumps(no_bp_payload), stderr="", returncode=0
                )
              return mock.MagicMock(stdout="", stderr=status_msg, returncode=1)

            with mock.patch("subprocess.run", side_effect=rest_denied):
              res_fb = poll_ci_status(
                  pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
              )
            self.assertEqual(res_fb["ciStatus"], "SUCCESS")
            self.assertEqual(res_fb["policySource"], "fallback")
            self.assertEqual(res_fb["requiredApprovals"], 2)
            self.assertIs(res_fb["readyToLand"], False)
            self.assertIs(res_fb["parkingRecommended"], True)

  def test_legacy_status_context_and_branch_firewall_and_quiescence_accuracy(
      self,
  ):
    """Handles legacy StatusContext, always-on headRefName firewalling, and single-probe quiescence."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # 1. Legacy StatusContext PENDING and FAILURE
        sc_pending = _make_graphql_pr_payload(
            checks=[{
                "__typename": "StatusContext",
                "context": "ci/circleci",
                "state": "PENDING",
                "createdAt": "2026-11-01T10:00:00Z",
            }]
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(sc_pending), stderr="", returncode=0
            ),
        ):
          res_p = poll_ci_status(
              pr_number=47,
              ws=ws_dir,
              quiescence_sec=0,
              max_wait_sec=1,
              hosting_mode="github",
          )
        self.assertEqual(res_p["ciStatus"], "PENDING")
        self.assertIs(res_p["readyToLand"], False)

        sc_fail = _make_graphql_pr_payload(
            checks=[{
                "__typename": "StatusContext",
                "context": "ci/jenkins",
                "state": "ERROR",
                "createdAt": "2026-11-01T10:00:00Z",
            }]
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(sc_fail), stderr="", returncode=0
            ),
        ):
          res_f = poll_ci_status(
              pr_number=47,
              ws=ws_dir,
              quiescence_sec=0,
              max_wait_sec=1,
              hosting_mode="github",
          )
        self.assertEqual(res_f["ciStatus"], "FAILURE")
        self.assertEqual(res_f["failedChecks"], ["ci/jenkins"])

        # 2. Always-on PR-branch firewalling (explicit expected_branch)
        wrong_branch_payload = _make_graphql_pr_payload(
            head_branch="feat/99-someone-elses-pr"
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(wrong_branch_payload), stderr="", returncode=0
            ),
        ):
          res_mm = poll_ci_status(
              pr_number=47,
              ws=ws_dir,
              quiescence_sec=0,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-my-branch",
          )
        self.assertEqual(res_mm["ciStatus"], "ERROR")
        self.assertIs(res_mm["branchMismatch"], True)
        self.assertIs(res_mm["readyToLand"], False)

        # 3. Auto-detected local .git/HEAD feature branch firewalling
        git_dir = os.path.join(ws_dir, ".git")
        os.makedirs(git_dir, exist_ok=True)
        with open(os.path.join(git_dir, "HEAD"), "w", encoding="utf-8") as f:
          f.write("ref: refs/heads/feat/47-local-branch\n")
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(wrong_branch_payload), stderr="", returncode=0
            ),
        ):
          res_auto_mm = poll_ci_status(
              pr_number=47,
              ws=ws_dir,
              quiescence_sec=0,
              max_wait_sec=1,
              hosting_mode="github",
          )
        self.assertEqual(res_auto_mm["ciStatus"], "ERROR")
        self.assertIs(res_auto_mm["branchMismatch"], True)

        # 4. Accurate single-probe quiescenceSatisfied when elapsed < quiescence_sec
        recent_ts = datetime.datetime(
            2026, 11, 23, 12, 0, 0, tzinfo=datetime.timezone.utc
        )
        recent_payload = _make_graphql_pr_payload(
            head_branch="feat/47-local-branch",
            checks=[{
                "__typename": "CheckRun",
                "name": "ci",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-11-23T12:00:00Z",
            }],
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(recent_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.time", return_value=recent_ts.timestamp() + 10):
          res_q = poll_ci_status(
              pr_number=47,
              ws=ws_dir,
              quiescence_sec=180,
              max_wait_sec=1,
              hosting_mode="github",
          )
        self.assertEqual(res_q["ciStatus"], "SUCCESS")
        self.assertIs(res_q["quiescenceSatisfied"], False)
        self.assertIs(res_q["readyToLand"], False)

  def test_non_admin_graphql_forbidden_branch_protection_succeeds_sole_and_team(
      self,
  ):
    """Non-admin tokens succeed in sole-dev mode (no BP field) and degrade cleanly on GraphQL FORBIDDEN in team mode (BLOCKER-1)."""
    # 1. Sole-developer default query omits admin-gated branchProtectionRule
    sole_payload = _make_graphql_pr_payload(branch_protection=None)
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(sole_payload), stderr="", returncode=0
          ),
      ) as mock_run:
        res_sole = poll_ci_status(
            pr_number=47,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
      self.assertEqual(res_sole["ciStatus"], "SUCCESS")
      self.assertIs(res_sole["readyToLand"], True)
      query_arg = " ".join(mock_run.call_args.args[0])
      self.assertNotIn("branchProtectionRule", query_arg)

      # 2. Team mode accepts partial GraphQL data when gh exits 1 with FORBIDDEN on branchProtectionRule
      _write_ci_config(
          ws_dir,
          {
              "quiescenceSeconds": 0,
              "enablePeerReviews": True,
              "minApprovals": 2,
              "enableSessionParking": True,
          },
      )
      partial_forbidden = _make_graphql_pr_payload(
          branch_protection=None,
          review_decision="REVIEW_REQUIRED",
          merge_state="BLOCKED",
          latest_opinionated_reviews=[{
              "author": {"login": "alice"},
              "state": "APPROVED",
              "body": "+1",
              "submittedAt": "2026-11-01T10:00:00Z",
              "commit": {"oid": "sha_head_001"},
          }],
      )
      partial_forbidden["errors"] = [{
          "type": "FORBIDDEN",
          "path": ["repository", "pullRequest", "baseRef", "branchProtectionRule"],
          "message": "Resource not accessible by personal access token",
      }]

      def graphql_partial_then_rest_403(cmd, **kwargs):
        if cmd[:3] == ["gh", "api", "graphql"]:
          return mock.MagicMock(
              stdout=json.dumps(partial_forbidden),
              stderr="gh: Resource not accessible by personal access token",
              returncode=1,
          )
        return mock.MagicMock(
            stdout="", stderr="gh: HTTP 403 Forbidden", returncode=1
        )

      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run", side_effect=graphql_partial_then_rest_403
      ):
        res_team = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertEqual(res_team["mode"], "github")
      self.assertEqual(res_team["ciStatus"], "SUCCESS")
      self.assertEqual(res_team["policySource"], "fallback")
      self.assertEqual(res_team["approvalsCount"], 1)
      self.assertEqual(res_team["requiredApprovals"], 2)
      self.assertIs(res_team["readyToLand"], False)
      self.assertIs(res_team["parkingRecommended"], True)

      # 3. Genuine non-permission GraphQL failure (null PR) still returns github_error
      null_pr_err = {
          "data": {"repository": {"pullRequest": None}},
          "errors": [{"type": "NOT_FOUND", "message": "Could not resolve to a PullRequest"}],
      }
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(null_pr_err),
              stderr="gh: Could not resolve to a PullRequest",
              returncode=1,
          ),
      ):
        res_err = poll_ci_status(
            pr_number=999, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertEqual(res_err["mode"], "github_error")
      self.assertEqual(res_err["ciStatus"], "ERROR")

  def test_status_context_expected_and_single_probe_remediation_precedence(
      self,
  ):
    """Treats StatusContext EXPECTED as incomplete and enforces REMEDIATION_REQUIRED ahead of PARKED on single-probe (BLOCKER-4)."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir,
          {
              "quiescenceSeconds": 0,
              "enablePeerReviews": True,
              "enableSessionParking": True,
          },
      )
      # 1. StatusContext state=EXPECTED is incomplete (PENDING), never falsely green
      expected_payload = _make_graphql_pr_payload(
          checks=[{
              "__typename": "StatusContext",
              "context": "ci/required-gate",
              "state": "EXPECTED",
              "createdAt": "2026-11-01T10:00:00Z",
          }]
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(expected_payload), stderr="", returncode=0
          ),
      ):
        res_exp = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertEqual(res_exp["ciStatus"], "PENDING")
      self.assertIs(res_exp["readyToLand"], False)
      self.assertIs(res_exp["parkingRecommended"], True)
      self.assertEqual(res_exp["sessionStatus"], "PARKED")

      # 2. Single-probe with PENDING CI + CHANGES_REQUESTED -> REMEDIATION_REQUIRED beats PARKED
      pending_changes_payload = _make_graphql_pr_payload(
          checks=[{
              "__typename": "CheckRun",
              "name": "e2e",
              "status": "IN_PROGRESS",
              "conclusion": None,
          }],
          review_decision="CHANGES_REQUESTED",
          latest_opinionated_reviews=[{
              "author": {"login": "bob"},
              "state": "CHANGES_REQUESTED",
              "body": "Fix null deref",
              "submittedAt": "2026-11-01T10:00:00Z",
              "commit": {"oid": "sha_head_001"},
          }],
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(pending_changes_payload), stderr="", returncode=0
          ),
      ):
        res_cr = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertEqual(res_cr["ciStatus"], "PENDING")
      self.assertEqual(res_cr["sessionStatus"], "REMEDIATION_REQUIRED")
      self.assertIs(res_cr["parkingRecommended"], False)
      self.assertIs(res_cr["readyToLand"], False)

      # 3. Single-probe with PENDING CI + CONFLICTING -> REMEDIATION_REQUIRED beats PARKED
      pending_conflict_payload = _make_graphql_pr_payload(
          checks=[{
              "__typename": "CheckRun",
              "name": "e2e",
              "status": "IN_PROGRESS",
              "conclusion": None,
          }],
          mergeable="CONFLICTING",
          merge_state="DIRTY",
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(pending_conflict_payload), stderr="", returncode=0
          ),
      ):
        res_conf = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertEqual(res_conf["sessionStatus"], "REMEDIATION_REQUIRED")
      self.assertIs(res_conf["parkingRecommended"], False)

  def test_zero_check_pr_merged_closed_slash_base_null_commit_and_timeout_meta(
      self,
  ):
    """Covers NBOs 1-5: zero-check single-probe, MERGED/CLOSED prState, URL-encoded base_ref, null commit stale dismissal, and TIMEOUT metadata."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir,
          {
              "quiescenceSeconds": 180,
              "enablePeerReviews": True,
              "enableSessionParking": True,
          },
      )
      # NBO-1: Zero-check docs PR approved and quiescent on single-probe -> readyToLand=True
      zero_check_payload = _make_graphql_pr_payload(
          checks=[],
          review_decision="APPROVED",
          latest_opinionated_reviews=[{
              "author": {"login": "alice"},
              "state": "APPROVED",
              "body": "LGTM",
              "submittedAt": "2026-11-01T10:00:00Z",
              "commit": {"oid": "sha_head_001"},
          }],
      )
      zero_check_payload["data"]["repository"]["pullRequest"]["updatedAt"] = (
          "2026-11-01T10:00:00Z"
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(zero_check_payload), stderr="", returncode=0
          ),
      ):
        res_zero = poll_ci_status(
            pr_number=47, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
        )
      self.assertEqual(res_zero["ciStatus"], "SUCCESS")
      self.assertIs(res_zero["quiescenceSatisfied"], True)
      self.assertIs(res_zero["readyToLand"], True)
      self.assertEqual(res_zero["prState"], "OPEN")

      # NBO-2: MERGED / CLOSED PR surfaces prState and never returns readyToLand=True
      for terminal_state in ("MERGED", "CLOSED"):
        with self.subTest(terminal_state=terminal_state):
          term_payload = _make_graphql_pr_payload(review_decision="APPROVED")
          term_payload["data"]["repository"]["pullRequest"]["state"] = terminal_state
          with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
              "subprocess.run",
              return_value=mock.MagicMock(
                  stdout=json.dumps(term_payload), stderr="", returncode=0
              ),
          ):
            res_term = poll_ci_status(
                pr_number=47,
                ws=ws_dir,
                quiescence_sec=0,
                max_wait_sec=1,
                hosting_mode="github",
            )
          self.assertEqual(res_term["prState"], terminal_state)
          self.assertIs(res_term["readyToLand"], False)
          self.assertIs(res_term["parkingRecommended"], False)
          self.assertEqual(res_term["sessionStatus"], f"PR_{terminal_state}")

      # NBO-3: Slash-containing base branch URL-encoded in REST protection call
      slash_payload = _make_graphql_pr_payload(
          base_branch="release/2.0",
          branch_protection=None,
      )
      called_cmds = []

      def capture_rest(cmd, **kwargs):
        called_cmds.append(cmd)
        if cmd[:3] == ["gh", "api", "graphql"]:
          return mock.MagicMock(
              stdout=json.dumps(slash_payload), stderr="", returncode=0
          )
        return mock.MagicMock(stdout="", stderr="HTTP 404", returncode=1)

      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run", side_effect=capture_rest
      ):
        poll_ci_status(
            pr_number=47,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
      rest_cmds = [c for c in called_cmds if c[:2] == ["gh", "api"] and "graphql" not in c]
      self.assertEqual(len(rest_cmds), 1)
      self.assertIn("branches/release%2F2.0/protection", rest_cmds[0][2])

      # NBO-4: Null commit on APPROVED review treated as stale when dismissesStaleReviews=True
      orphan_payload = _make_graphql_pr_payload(
          head_oid="sha_head_002",
          review_decision="REVIEW_REQUIRED",
          branch_protection={
              "requiredApprovingReviewCount": 1,
              "dismissesStaleReviews": True,
              "requiresCodeOwnerReviews": False,
          },
          latest_opinionated_reviews=[{
              "author": {"login": "alice"},
              "state": "APPROVED",
              "body": "Old approval",
              "submittedAt": "2026-11-01T10:00:00Z",
              "commit": None,
          }],
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(orphan_payload), stderr="", returncode=0
          ),
      ):
        res_orphan = poll_ci_status(
            pr_number=47,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
      self.assertEqual(res_orphan["approvalsCount"], 0)
      self.assertIs(res_orphan["readyToLand"], False)

      # NBO-5: TIMEOUT preserves last-observed PR metadata (prUrl, headBranch, review counts)
      pending_meta_payload = _make_graphql_pr_payload(
          url="https://github.com/org/repo/pull/47",
          head_branch="feat/47-timeout-meta",
          checks=[{
              "__typename": "CheckRun",
              "name": "slow-e2e",
              "status": "IN_PROGRESS",
              "conclusion": None,
          }],
          branch_protection={
              "requiredApprovingReviewCount": 2,
              "dismissesStaleReviews": False,
              "requiresCodeOwnerReviews": False,
          },
          latest_opinionated_reviews=[{
              "author": {"login": "alice"},
              "state": "APPROVED",
              "body": "+1",
              "submittedAt": "2026-11-01T10:00:00Z",
              "commit": {"oid": "sha_head_001"},
          }],
      )
      clock = [1000.0, 1000.0, 1700.0]
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(pending_meta_payload), stderr="", returncode=0
          ),
      ), mock.patch("time.monotonic", side_effect=clock), mock.patch(
          "time.time", return_value=1000.0
      ), mock.patch("time.sleep"):
        res_to = poll_ci_status(
            pr_number=47,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=600,
            hosting_mode="github",
        )
      self.assertEqual(res_to["ciStatus"], "TIMEOUT")
      self.assertEqual(res_to["prUrl"], "https://github.com/org/repo/pull/47")
      self.assertEqual(res_to["headBranch"], "feat/47-timeout-meta")
      self.assertEqual(res_to["approvalsCount"], 1)
      self.assertEqual(res_to["requiredApprovals"], 2)


class TestCiPollTimingMetadata(unittest.TestCase):
  """Hermetic unit tests for CI polling timing metadata exposed in workflow_poll_ci (GH-537)."""

  def test_single_probe_pending_ci_exposes_config_poll_interval_and_quiescence(
      self,
  ):
    """Single-probe pending CI surfaces pollIntervalSeconds, quiescenceSeconds, remaining, and recommendation."""
    pending_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }]
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir,
          {"pollIntervalSeconds": 5, "quiescenceSeconds": 180},
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(pending_payload), stderr="", returncode=0
          ),
      ), mock.patch("time.sleep") as mock_sleep:
        res = poll_ci_status(
            pr_number=537,
            ws=ws_dir,
            max_wait_sec=1,
            hosting_mode="github",
            expected_branch="feat/47-multi-contributor",
        )
      mock_sleep.assert_not_called()
      self.assertEqual(res["ciStatus"], "PENDING")
      self.assertEqual(res["sessionStatus"], "PENDING")
      self.assertEqual(res["pollIntervalSeconds"], 5)
      self.assertEqual(res["quiescenceSeconds"], 180)
      self.assertEqual(res["quiescenceRemainingSeconds"], 180)
      self.assertEqual(res["recommendedNextPollSeconds"], 5)

      # With quiescenceSeconds=0 and checks still IN_PROGRESS, remaining is 0 and next poll is pollIntervalSeconds
      _write_ci_config(
          ws_dir,
          {"pollIntervalSeconds": 5, "quiescenceSeconds": 0},
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(pending_payload), stderr="", returncode=0
          ),
      ):
        res_zero_q = poll_ci_status(
            pr_number=537,
            ws=ws_dir,
            max_wait_sec=1,
            hosting_mode="github",
            expected_branch="feat/47-multi-contributor",
        )
      self.assertEqual(res_zero_q["pollIntervalSeconds"], 5)
      self.assertEqual(res_zero_q["quiescenceSeconds"], 0)
      self.assertEqual(res_zero_q["quiescenceRemainingSeconds"], 0)
      self.assertEqual(res_zero_q["recommendedNextPollSeconds"], 5)

  def test_single_probe_post_ci_quiescence_wait_and_peer_review_and_timeout(
      self,
  ):
    """Computes quiescenceRemainingSeconds with ceiling rounding, min cap, peer review wait, and timeout."""
    completed_ts = datetime.datetime(
        2026, 11, 23, 12, 0, 0, tzinfo=datetime.timezone.utc
    ).timestamp()
    completed_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "completedAt": "2026-11-23T12:00:00Z",
        }]
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # 1. 175s of 180s elapsed with pollInterval=30 -> remaining=5, recommended=5 (capped)
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(completed_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.time", return_value=completed_ts + 175.0):
          res_cap = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              quiescence_sec=180,
              poll_interval_sec=30,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertIs(res_cap["quiescenceSatisfied"], False)
        self.assertEqual(res_cap["pollIntervalSeconds"], 30)
        self.assertEqual(res_cap["quiescenceSeconds"], 180)
        self.assertEqual(res_cap["quiescenceRemainingSeconds"], 5)
        self.assertEqual(res_cap["recommendedNextPollSeconds"], 5)

        # 2. 10s of 180s elapsed with pollInterval=5 -> remaining=170, recommended=5
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(completed_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.time", return_value=completed_ts + 10.0):
          res_short = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              quiescence_sec=180,
              poll_interval_sec=5,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_short["quiescenceRemainingSeconds"], 170)
        self.assertEqual(res_short["recommendedNextPollSeconds"], 5)

        # 3. 9.4s of 10s elapsed -> math.ceil(0.6) == 1 (never 0 while quiescenceSatisfied is False)
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(completed_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.time", return_value=completed_ts + 9.4):
          res_ceil = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              quiescence_sec=10,
              poll_interval_sec=5,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertIs(res_ceil["quiescenceSatisfied"], False)
        self.assertEqual(res_ceil["quiescenceRemainingSeconds"], 1)
        self.assertEqual(res_ceil["recommendedNextPollSeconds"], 1)

        # 4. Quiescence satisfied but WAITING_REVIEW -> remaining=0, recommended=pollIntervalSeconds
        waiting_review_payload = _make_graphql_pr_payload(
            review_decision="REVIEW_REQUIRED",
            branch_protection={
                "requiredApprovingReviewCount": 1,
                "dismissesStaleReviews": False,
                "requiresCodeOwnerReviews": False,
            },
            checks=[{
                "__typename": "CheckRun",
                "name": "ci",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-11-23T12:00:00Z",
            }],
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(waiting_review_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.time", return_value=completed_ts + 200.0):
          res_wait = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              quiescence_sec=180,
              poll_interval_sec=8,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
              enable_peer_reviews=True,
          )
        self.assertEqual(res_wait["sessionStatus"], "WAITING_REVIEW")
        self.assertIs(res_wait["quiescenceSatisfied"], True)
        self.assertEqual(res_wait["pollIntervalSeconds"], 8)
        self.assertEqual(res_wait["quiescenceSeconds"], 180)
        self.assertEqual(res_wait["quiescenceRemainingSeconds"], 0)
        self.assertEqual(res_wait["recommendedNextPollSeconds"], 8)

        # 5. TIMEOUT preserves timing metadata and computes recommendedNextPollSeconds
        clock = [completed_ts + 175.0, completed_ts + 175.0, completed_ts + 250.0]
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(completed_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.monotonic", side_effect=clock), mock.patch(
            "time.time", return_value=completed_ts + 175.0
        ), mock.patch("time.sleep"):
          res_to = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              quiescence_sec=180,
              poll_interval_sec=30,
              max_wait_sec=60,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_to["ciStatus"], "TIMEOUT")
        self.assertEqual(res_to["pollIntervalSeconds"], 30)
        self.assertEqual(res_to["quiescenceSeconds"], 180)
        self.assertEqual(res_to["quiescenceRemainingSeconds"], 5)
        self.assertEqual(res_to["recommendedNextPollSeconds"], 5)

  def test_non_pending_github_responses_keep_config_and_omit_next_poll_fields(
      self,
  ):
    """READY, REMEDIATION_REQUIRED, ERROR, branchMismatch, MERGED, and CLOSED omit next-poll keys."""
    completed_ts = datetime.datetime(
        2026, 11, 23, 12, 0, 0, tzinfo=datetime.timezone.utc
    ).timestamp()
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir, {"pollIntervalSeconds": 7, "quiescenceSeconds": 60}
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # 1. READY
        ready_payload = _make_graphql_pr_payload(
            checks=[{
                "__typename": "CheckRun",
                "name": "ci",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-11-23T12:00:00Z",
            }]
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(ready_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.time", return_value=completed_ts + 120.0):
          res_ready = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_ready["sessionStatus"], "READY")
        self.assertEqual(res_ready["pollIntervalSeconds"], 7)
        self.assertEqual(res_ready["quiescenceSeconds"], 60)
        self.assertNotIn("quiescenceRemainingSeconds", res_ready)
        self.assertNotIn("recommendedNextPollSeconds", res_ready)

        # 2. CI FAILURE -> REMEDIATION_REQUIRED
        fail_payload = _make_graphql_pr_payload(
            checks=[{
                "__typename": "CheckRun",
                "name": "ci",
                "status": "COMPLETED",
                "conclusion": "FAILURE",
            }]
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(fail_payload), stderr="", returncode=0
            ),
        ):
          res_fail = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_fail["sessionStatus"], "REMEDIATION_REQUIRED")
        self.assertEqual(res_fail["pollIntervalSeconds"], 7)
        self.assertEqual(res_fail["quiescenceSeconds"], 60)
        self.assertNotIn("quiescenceRemainingSeconds", res_fail)
        self.assertNotIn("recommendedNextPollSeconds", res_fail)

        # 3. Bot comment during unelapsed quiescence -> REMEDIATION_REQUIRED
        bot_payload = _make_graphql_pr_payload(
            checks=[{
                "__typename": "CheckRun",
                "name": "ci",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-11-23T12:00:00Z",
            }],
            comments=[{
                "author": {"login": "coderabbitai[bot]"},
                "body": "Fix bug",
                "createdAt": "2026-11-23T12:00:05Z",
            }],
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(bot_payload), stderr="", returncode=0
            ),
        ), mock.patch("time.time", return_value=completed_ts + 10.0):
          res_bot = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_bot["sessionStatus"], "REMEDIATION_REQUIRED")
        self.assertEqual(res_bot["pollIntervalSeconds"], 7)
        self.assertEqual(res_bot["quiescenceSeconds"], 60)
        self.assertNotIn("quiescenceRemainingSeconds", res_bot)
        self.assertNotIn("recommendedNextPollSeconds", res_bot)

        # 4. Single-probe pending CI + CONFLICTING -> REMEDIATION_REQUIRED
        conflict_payload = _make_graphql_pr_payload(
            checks=[{
                "__typename": "CheckRun",
                "name": "ci",
                "status": "IN_PROGRESS",
                "conclusion": None,
            }],
            mergeable="CONFLICTING",
            merge_state="DIRTY",
        )
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(conflict_payload), stderr="", returncode=0
            ),
        ):
          res_conf = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_conf["sessionStatus"], "REMEDIATION_REQUIRED")
        self.assertEqual(res_conf["pollIntervalSeconds"], 7)
        self.assertEqual(res_conf["quiescenceSeconds"], 60)
        self.assertNotIn("quiescenceRemainingSeconds", res_conf)
        self.assertNotIn("recommendedNextPollSeconds", res_conf)

        # 5. ERROR (CLI error, JSON parse error, branchMismatch) and MERGED/CLOSED
        with mock.patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(
                returncode=1, cmd=["gh"], stderr="auth fail"
            ),
        ):
          res_err = poll_ci_status(
              pr_number=537, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
          )
        self.assertEqual(res_err["pollIntervalSeconds"], 7)
        self.assertEqual(res_err["quiescenceSeconds"], 60)
        self.assertNotIn("quiescenceRemainingSeconds", res_err)
        self.assertNotIn("recommendedNextPollSeconds", res_err)

        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout="{bad json", stderr="", returncode=0
            ),
        ):
          res_parse = poll_ci_status(
              pr_number=537, ws=ws_dir, max_wait_sec=1, hosting_mode="github"
          )
        self.assertEqual(res_parse["pollIntervalSeconds"], 7)
        self.assertEqual(res_parse["quiescenceSeconds"], 60)
        self.assertNotIn("quiescenceRemainingSeconds", res_parse)
        self.assertNotIn("recommendedNextPollSeconds", res_parse)

        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(ready_payload), stderr="", returncode=0
            ),
        ):
          res_mm = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/other-branch",
          )
        self.assertIs(res_mm["branchMismatch"], True)
        self.assertEqual(res_mm["pollIntervalSeconds"], 7)
        self.assertEqual(res_mm["quiescenceSeconds"], 60)
        self.assertNotIn("quiescenceRemainingSeconds", res_mm)
        self.assertNotIn("recommendedNextPollSeconds", res_mm)

        for terminal_state in ("MERGED", "CLOSED"):
          with self.subTest(terminal_state=terminal_state):
            term_payload = _make_graphql_pr_payload()
            term_payload["data"]["repository"]["pullRequest"]["state"] = (
                terminal_state
            )
            with mock.patch(
                "subprocess.run",
                return_value=mock.MagicMock(
                    stdout=json.dumps(term_payload), stderr="", returncode=0
                ),
            ):
              res_term = poll_ci_status(
                  pr_number=537,
                  ws=ws_dir,
                  max_wait_sec=1,
                  hosting_mode="github",
                  expected_branch="feat/47-multi-contributor",
              )
            self.assertEqual(res_term["sessionStatus"], f"PR_{terminal_state}")
            self.assertEqual(res_term["pollIntervalSeconds"], 7)
            self.assertEqual(res_term["quiescenceSeconds"], 60)
            self.assertNotIn("quiescenceRemainingSeconds", res_term)
            self.assertNotIn("recommendedNextPollSeconds", res_term)

  def test_pending_ci_short_quiescence_preserves_poll_interval(self):
    """While CI is IN_PROGRESS, recommendedNextPollSeconds uses pollIntervalSeconds even if quiescenceSeconds is smaller."""
    pending_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }]
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir, {"pollIntervalSeconds": 30, "quiescenceSeconds": 5}
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(pending_payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=537,
            ws=ws_dir,
            max_wait_sec=1,
            hosting_mode="github",
            expected_branch="feat/47-multi-contributor",
        )
      self.assertEqual(res["ciStatus"], "PENDING")
      self.assertEqual(res["pollIntervalSeconds"], 30)
      self.assertEqual(res["quiescenceSeconds"], 5)
      self.assertEqual(res["quiescenceRemainingSeconds"], 5)
      self.assertEqual(res["recommendedNextPollSeconds"], 30)

  def test_facade_normalizes_timing_for_pure_git_and_custom_forge_providers(
      self,
  ):
    """poll_ci_status sets pollIntervalSeconds/quiescenceSeconds on pure_git and pending defaults on custom forges."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir, {"pollIntervalSeconds": 11, "quiescenceSeconds": 45}
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        res_pure = poll_ci_status(
            pr_number=0, ws=ws_dir, hosting_mode="pure_git"
        )
        self.assertEqual(res_pure["mode"], "pure_git")
        self.assertEqual(res_pure["pollIntervalSeconds"], 11)
        self.assertEqual(res_pure["quiescenceSeconds"], 45)
        self.assertNotIn("quiescenceRemainingSeconds", res_pure)
        self.assertNotIn("recommendedNextPollSeconds", res_pure)

        fake_forge = mock.MagicMock()
        fake_forge.provider_name = "custom_forge"
        fake_forge.poll_change_request.return_value = {
            "mode": "custom_forge",
            "ciStatus": "PENDING",
            "quiescenceSatisfied": False,
            "readyToLand": False,
            "sessionStatus": "PENDING",
            "parkingRecommended": False,
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
            "message": "CI running on custom forge.",
        }
        with mock.patch(
            "lib.ci_polling.resolve_forge_provider", return_value=fake_forge
        ):
          res_custom = poll_ci_status(
              pr_number=99,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="custom_forge",
          )
        self.assertEqual(res_custom["pollIntervalSeconds"], 11)
        self.assertEqual(res_custom["quiescenceSeconds"], 45)
        self.assertEqual(res_custom["quiescenceRemainingSeconds"], 45)
        self.assertEqual(res_custom["recommendedNextPollSeconds"], 11)

  def test_env_override_explicit_override_and_mcp_workflow_poll_ci_payload(
      self,
  ):
    """MCP workflow_poll_ci exposes config, env, and explicit overrides plus tool schema docs."""
    pending_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }]
    )
    tools = mcp_server.handle_tools_list(1)["result"]["tools"]
    poll_tool = next(t for t in tools if t["name"] == "workflow_poll_ci")
    self.assertIn("pollIntervalSeconds", poll_tool["description"])
    self.assertIn("recommendedNextPollSeconds", poll_tool["description"])

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir, {"pollIntervalSeconds": 5, "quiescenceSeconds": 180}
      )
      env = _clean_env(fake_home, MAKEFILE_WORKFLOW_CI_POLL_INTERVAL="9")
      with mock.patch.dict(os.environ, env, clear=True), mock.patch(
          "lib.ci_polling.detect_hosting_mode", return_value="github"
      ), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(pending_payload), stderr="", returncode=0
          ),
      ):
        # 1. Env override (9s) beats config (5s) through MCP workflow_poll_ci
        resp_env = mcp_server.handle_tools_call(
            10,
            "workflow_poll_ci",
            {
                "prNumber": 537,
                "workspaceDir": ws_dir,
                "maxWaitSeconds": 1,
                "expectedBranch": "feat/47-multi-contributor",
            },
        )
        self.assertFalse(resp_env["result"].get("isError"))
        body_env = json.loads(resp_env["result"]["content"][0]["text"])
        self.assertEqual(body_env["pollIntervalSeconds"], 9)
        self.assertEqual(body_env["quiescenceSeconds"], 180)
        self.assertEqual(body_env["quiescenceRemainingSeconds"], 180)
        self.assertEqual(body_env["recommendedNextPollSeconds"], 9)

        # 2. Explicit MCP pollIntervalSeconds argument (4s) beats env (9s) and config (5s)
        resp_arg = mcp_server.handle_tools_call(
            11,
            "workflow_poll_ci",
            {
                "prNumber": 537,
                "workspaceDir": ws_dir,
                "pollIntervalSeconds": 4,
                "maxWaitSeconds": 1,
                "expectedBranch": "feat/47-multi-contributor",
            },
        )
        self.assertFalse(resp_arg["result"].get("isError"))
        body_arg = json.loads(resp_arg["result"]["content"][0]["text"])
        self.assertEqual(body_arg["pollIntervalSeconds"], 4)
        self.assertEqual(body_arg["recommendedNextPollSeconds"], 4)

        # 3. Direct poll_ci_status rejects bool/zero override and falls back to env default (9s)
        for bad_val in (0, -3, True):
          with self.subTest(bad_val=bad_val):
            res_fb = poll_ci_status(
                pr_number=537,
                ws=ws_dir,
                poll_interval_sec=bad_val,
                max_wait_sec=1,
                hosting_mode="github",
                expected_branch="feat/47-multi-contributor",
            )
            self.assertEqual(res_fb["pollIntervalSeconds"], 9)
            self.assertEqual(res_fb["recommendedNextPollSeconds"], 9)

  def test_target70_workflow_docs_bind_schedule_to_poll_interval(self):
    """Verifies SKILL.md, 07_ci_and_bot_triage.md, and triage-worker prompts bind timer duration to pollIntervalSeconds."""
    contract_files = {
        "skills/makeflow/SKILL.md": (
            "ci.pollIntervalSeconds",
            "recommendedNextPollSeconds",
            "DurationSeconds",
        ),
        "skills/makeflow/references/07_ci_and_bot_triage.md": (
            "ci.pollIntervalSeconds",
            "pollIntervalSeconds",
            "quiescenceSeconds",
            "quiescenceRemainingSeconds",
            "recommendedNextPollSeconds",
            "DurationSeconds",
        ),
        "agents/triage-worker.md": (
            "ci.pollIntervalSeconds",
            "recommendedNextPollSeconds",
            "DurationSeconds",
        ),
        "adapters/opencode/agents/triage-worker.md": (
            "ci.pollIntervalSeconds",
            "recommendedNextPollSeconds",
        ),
    }
    for rel_path, expected_tokens in contract_files.items():
      full_path = os.path.join(REPO_ROOT, rel_path)
      with open(full_path, "r", encoding="utf-8") as fh:
        content = fh.read()
      for token in expected_tokens:
        with self.subTest(file=rel_path, token=token):
          self.assertIn(token, content)

  def test_direct_github_provider_sanitizes_invalid_poll_and_quiescence_inputs(
      self,
  ):
    """Direct GitHubForgeProvider.poll_change_request rejects invalid or boolean timing inputs (NBO-3)."""
    pending_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }]
    )
    with tempfile.TemporaryDirectory() as ws_dir:
      provider = ci_polling.GitHubForgeProvider(repo_root=ws_dir)
      for bad_poll, bad_quiescence in (
          (0, -1),
          (-5, -10),
          (True, True),
          (False, False),
      ):
        with self.subTest(bad_poll=bad_poll, bad_quiescence=bad_quiescence):
          with mock.patch(
              "subprocess.run",
              return_value=mock.MagicMock(
                  stdout=json.dumps(pending_payload), stderr="", returncode=0
              ),
          ):
            res = provider.poll_change_request(
                pr_number=537,
                ws=ws_dir,
                quiescence_sec=bad_quiescence,
                poll_interval_sec=bad_poll,
                max_wait_sec=1,
                expected_branch="feat/47-multi-contributor",
            )
          self.assertEqual(res["pollIntervalSeconds"], 30)
          self.assertEqual(res["quiescenceSeconds"], 180)
          self.assertEqual(res["quiescenceRemainingSeconds"], 180)
          self.assertEqual(res["recommendedNextPollSeconds"], 30)

  def test_multi_iteration_blocking_loop_progression_and_restart_reset(self):
    """Multi-iteration blocking loops sleep poll_interval_sec and reset quiescence state if checks restart (NBO-2)."""
    base_dt = datetime.datetime(
        2026, 11, 23, 12, 0, 0, tzinfo=datetime.timezone.utc
    )
    base_ts = base_dt.timestamp()
    pending_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }]
    )
    completed_t0_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "completedAt": "2026-11-23T12:00:00Z",
        }]
    )
    completed_t10_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "completedAt": "2026-11-23T12:00:10Z",
        }]
    )
    completed_t195_payload = _make_graphql_pr_payload(
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "completedAt": "2026-11-23T12:03:15Z",
        }]
    )

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # 1. Normal multi-iteration loop: IN_PROGRESS -> COMPLETED (wait quiescence) -> READY
        now = [base_ts]
        sleep_calls = []

        def advance_sleep(sec):
          sleep_calls.append(sec)
          now[0] += sec

        with mock.patch(
            "subprocess.run",
            side_effect=[
                mock.MagicMock(
                    stdout=json.dumps(pending_payload), stderr="", returncode=0
                ),
                mock.MagicMock(
                    stdout=json.dumps(completed_t10_payload),
                    stderr="",
                    returncode=0,
                ),
                mock.MagicMock(
                    stdout=json.dumps(completed_t10_payload),
                    stderr="",
                    returncode=0,
                ),
                mock.MagicMock(
                    stdout=json.dumps(completed_t10_payload),
                    stderr="",
                    returncode=0,
                ),
                mock.MagicMock(
                    stdout=json.dumps(completed_t10_payload),
                    stderr="",
                    returncode=0,
                ),
            ],
        ), mock.patch("time.monotonic", side_effect=lambda: now[0]), mock.patch(
            "time.time", side_effect=lambda: now[0]
        ), mock.patch(
            "time.sleep", side_effect=advance_sleep
        ):
          res_prog = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              quiescence_sec=25,
              poll_interval_sec=10,
              max_wait_sec=120,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_prog["ciStatus"], "SUCCESS")
        self.assertEqual(res_prog["sessionStatus"], "READY")
        self.assertIs(res_prog["quiescenceSatisfied"], True)
        self.assertIs(res_prog["readyToLand"], True)
        self.assertEqual(res_prog["pollIntervalSeconds"], 10)
        self.assertEqual(res_prog["quiescenceSeconds"], 25)
        self.assertNotIn("quiescenceRemainingSeconds", res_prog)
        self.assertNotIn("recommendedNextPollSeconds", res_prog)
        self.assertEqual(sleep_calls, [10, 10, 10, 10])

        # 2. Checks complete (5s quiescence left) -> re-enter IN_PROGRESS -> TIMEOUT resets stale remaining
        now_restart = [base_ts + 175.0]
        restart_sleeps = []

        def advance_restart_sleep(sec):
          restart_sleeps.append(sec)
          now_restart[0] += sec

        with mock.patch(
            "subprocess.run",
            side_effect=[
                mock.MagicMock(
                    stdout=json.dumps(completed_t0_payload),
                    stderr="",
                    returncode=0,
                ),
                mock.MagicMock(
                    stdout=json.dumps(pending_payload),
                    stderr="",
                    returncode=0,
                ),
            ],
        ), mock.patch(
            "time.monotonic", side_effect=lambda: now_restart[0]
        ), mock.patch(
            "time.time", side_effect=lambda: now_restart[0]
        ), mock.patch("time.sleep", side_effect=advance_restart_sleep):
          res_restart_to = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              quiescence_sec=180,
              poll_interval_sec=30,
              max_wait_sec=55,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_restart_to["ciStatus"], "TIMEOUT")
        self.assertEqual(res_restart_to["pollIntervalSeconds"], 30)
        self.assertEqual(res_restart_to["quiescenceSeconds"], 180)
        self.assertEqual(res_restart_to["quiescenceRemainingSeconds"], 180)
        self.assertEqual(res_restart_to["recommendedNextPollSeconds"], 30)
        self.assertEqual(restart_sleeps, [30, 30])

        # 3. Checks complete -> re-enter IN_PROGRESS -> complete again with newer timestamp (fresh quiescence)
        now_recomplete = [base_ts + 175.0]
        recomplete_sleeps = []

        def advance_recomplete_sleep(sec):
          recomplete_sleeps.append(sec)
          now_recomplete[0] += sec

        with mock.patch(
            "subprocess.run",
            side_effect=[
                mock.MagicMock(
                    stdout=json.dumps(completed_t0_payload),
                    stderr="",
                    returncode=0,
                ),
                mock.MagicMock(
                    stdout=json.dumps(pending_payload),
                    stderr="",
                    returncode=0,
                ),
                mock.MagicMock(
                    stdout=json.dumps(completed_t195_payload),
                    stderr="",
                    returncode=0,
                ),
            ],
        ), mock.patch(
            "time.monotonic", side_effect=lambda: now_recomplete[0]
        ), mock.patch(
            "time.time", side_effect=lambda: now_recomplete[0]
        ), mock.patch("time.sleep", side_effect=advance_recomplete_sleep):
          res_recomplete = poll_ci_status(
              pr_number=537,
              ws=ws_dir,
              quiescence_sec=180,
              poll_interval_sec=10,
              max_wait_sec=25,
              hosting_mode="github",
              expected_branch="feat/47-multi-contributor",
          )
        self.assertEqual(res_recomplete["ciStatus"], "TIMEOUT")
        self.assertIs(res_recomplete["readyToLand"], False)
        self.assertEqual(res_recomplete["quiescenceRemainingSeconds"], 180)
        self.assertEqual(res_recomplete["recommendedNextPollSeconds"], 10)
        self.assertEqual(recomplete_sleeps, [10, 10, 10])


class TestGitHubSubprocessTimeout(unittest.TestCase):
  """Hermetic unit tests for bounded gh subprocess timeouts and TimeoutExpired handling (GH-603)."""

  def test_graphql_poll_passes_bounded_timeout_and_caps_to_remaining_budget(
      self,
  ):
    """Passes 30s default in single-probe mode and caps timeout to remaining max_wait_sec budget."""
    pending_payload = _make_graphql_pr_payload(
        pr_number=603,
        head_branch="feat/603-github-poll-timeout",
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }],
    )
    completed_payload = _make_graphql_pr_payload(
        pr_number=603,
        head_branch="feat/603-github-poll-timeout",
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "completedAt": "2026-12-22T12:00:00Z",
        }],
    )
    base_ts = datetime.datetime(
        2026, 12, 22, 12, 0, 0, tzinfo=datetime.timezone.utc
    ).timestamp()

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # 1. Single-probe (max_wait_sec=1) uses 30.0s finite default
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(pending_payload), stderr="", returncode=0
            ),
        ) as mock_run:
          poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 30.0)

        # 2. Multi-iteration with max_wait_sec=12 caps timeout to 12.0s
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(completed_payload), stderr="", returncode=0
            ),
        ) as mock_run_short, mock.patch(
            "time.monotonic", return_value=base_ts
        ), mock.patch("time.time", return_value=base_ts):
          poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              quiescence_sec=0,
              max_wait_sec=12,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(mock_run_short.call_args.kwargs.get("timeout"), 12.0)

        # 3. Multi-iteration caps later poll timeout to remaining budget (60 - 50 = 10s)
        now = [base_ts]
        seen_timeouts = []

        def fake_sleep(sec):
          now[0] += sec

        def capture_graphql(cmd, **kwargs):
          seen_timeouts.append(kwargs.get("timeout"))
          payload = pending_payload if len(seen_timeouts) == 1 else completed_payload
          return mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          )

        with mock.patch(
            "subprocess.run", side_effect=capture_graphql
        ), mock.patch("time.monotonic", side_effect=lambda: now[0]), mock.patch(
            "time.time", side_effect=lambda: now[0]
        ), mock.patch(
            "time.sleep", side_effect=fake_sleep
        ):
          res = poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              quiescence_sec=0,
              poll_interval_sec=50,
              max_wait_sec=60,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(res["ciStatus"], "SUCCESS")
        self.assertEqual(seen_timeouts, [30.0, 10.0])

        # 4. Exact boundary (elapsed == max_wait_sec) enforces 1.0s positive floor
        boundary_clock = [base_ts, base_ts + 25.0]
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(
                stdout=json.dumps(completed_payload), stderr="", returncode=0
            ),
        ) as mock_run_floor, mock.patch(
            "time.monotonic", side_effect=boundary_clock
        ), mock.patch("time.time", return_value=base_ts):
          poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              quiescence_sec=0,
              max_wait_sec=25,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(mock_run_floor.call_args.kwargs.get("timeout"), 1.0)

  def test_graphql_timeout_expired_returns_structured_retryable_error_and_preserves_metadata(
      self,
  ):
    """Handles subprocess.TimeoutExpired with retryable ERROR payload and preserved PR metadata."""
    pending_payload = _make_graphql_pr_payload(
        pr_number=603,
        url="https://github.com/org/repo/pull/603",
        head_branch="feat/603-github-poll-timeout",
        checks=[{
            "__typename": "CheckRun",
            "name": "ci",
            "status": "IN_PROGRESS",
            "conclusion": None,
        }],
    )
    base_ts = datetime.datetime(
        2026, 12, 22, 12, 0, 0, tzinfo=datetime.timezone.utc
    ).timestamp()

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir, {"pollIntervalSeconds": 7, "quiescenceSeconds": 60}
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # 1. Single-probe TimeoutExpired returns structured retryable error
        with mock.patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(
                cmd=["gh", "api", "graphql"], timeout=30.0
            ),
        ):
          res = poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(res["mode"], "github_error")
        self.assertEqual(res["ciStatus"], "ERROR")
        self.assertEqual(res["sessionStatus"], "ERROR")
        self.assertIs(res["quiescenceSatisfied"], False)
        self.assertIs(res["readyToLand"], False)
        self.assertIs(res["parkingRecommended"], False)
        self.assertIs(res["retryable"], True)
        self.assertEqual(res["pollIntervalSeconds"], 7)
        self.assertEqual(res["quiescenceSeconds"], 60)
        self.assertNotIn("quiescenceRemainingSeconds", res)
        self.assertNotIn("recommendedNextPollSeconds", res)
        self.assertEqual(
            res["message"], "gh api graphql timed out after 30s."
        )

        # 2. Multi-iteration TimeoutExpired preserves prior common_meta fields
        now = [base_ts]

        def advance_sleep(sec):
          now[0] += sec

        with mock.patch(
            "subprocess.run",
            side_effect=[
                mock.MagicMock(
                    stdout=json.dumps(pending_payload), stderr="", returncode=0
                ),
                subprocess.TimeoutExpired(
                    cmd=["gh", "api", "graphql"], timeout=12.5
                ),
            ],
        ), mock.patch("time.monotonic", side_effect=lambda: now[0]), mock.patch(
            "time.time", side_effect=lambda: now[0]
        ), mock.patch(
            "time.sleep", side_effect=advance_sleep
        ):
          res_mid = poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              poll_interval_sec=10,
              max_wait_sec=60,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(res_mid["mode"], "github_error")
        self.assertEqual(res_mid["ciStatus"], "ERROR")
        self.assertEqual(res_mid["sessionStatus"], "ERROR")
        self.assertIs(res_mid["readyToLand"], False)
        self.assertIs(res_mid["retryable"], True)
        self.assertEqual(
            res_mid["prUrl"], "https://github.com/org/repo/pull/603"
        )
        self.assertEqual(
            res_mid["headBranch"], "feat/603-github-poll-timeout"
        )
        self.assertEqual(
            res_mid["message"], "gh api graphql timed out after 12.5s."
        )

  def test_rest_branch_protection_fallback_passes_bounded_timeout_and_degrades_on_timeout_expired(
      self,
  ):
    """REST branch-protection fallback passes bounded timeout and degrades on TimeoutExpired."""
    no_bp_payload = _make_graphql_pr_payload(
        pr_number=603,
        head_branch="feat/603-github-poll-timeout",
        branch_protection=None,
        review_decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        latest_opinionated_reviews=[{
            "author": {"login": "alice"},
            "state": "APPROVED",
            "body": "+1",
            "submittedAt": "2026-12-22T12:00:00Z",
            "commit": {"oid": "sha_head_001"},
        }],
    )
    rest_ok = {
        "required_pull_request_reviews": {
            "required_approving_review_count": 2,
            "dismiss_stale_reviews": True,
            "require_code_owner_reviews": True,
        }
    }
    base_ts = datetime.datetime(
        2026, 12, 22, 12, 0, 0, tzinfo=datetime.timezone.utc
    ).timestamp()

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      _write_ci_config(
          ws_dir,
          {
              "quiescenceSeconds": 0,
              "enablePeerReviews": True,
              "minApprovals": 2,
              "enableSessionParking": True,
          },
      )
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        # 1. Single-probe REST fallback passes 15.0s default timeout
        single_probe_rest_timeouts = []

        def rest_success_single(cmd, **kwargs):
          if cmd[:3] == ["gh", "api", "graphql"]:
            return mock.MagicMock(
                stdout=json.dumps(no_bp_payload), stderr="", returncode=0
            )
          single_probe_rest_timeouts.append(kwargs.get("timeout"))
          return mock.MagicMock(
              stdout=json.dumps(rest_ok), stderr="", returncode=0
          )

        with mock.patch("subprocess.run", side_effect=rest_success_single):
          res_single = poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(res_single["policySource"], "rest")
        self.assertEqual(single_probe_rest_timeouts, [15.0])

        # 2. Multi-iteration tight max_wait_sec=10 caps REST timeout to 10.0s
        capped_rest_timeouts = []

        def rest_success_capped(cmd, **kwargs):
          if cmd[:3] == ["gh", "api", "graphql"]:
            return mock.MagicMock(
                stdout=json.dumps(no_bp_payload), stderr="", returncode=0
            )
          capped_rest_timeouts.append(kwargs.get("timeout"))
          return mock.MagicMock(
              stdout=json.dumps(rest_ok), stderr="", returncode=0
          )

        with mock.patch(
            "subprocess.run", side_effect=rest_success_capped
        ), mock.patch("time.monotonic", return_value=base_ts), mock.patch(
            "time.time", return_value=base_ts
        ):
          res_capped = poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              max_wait_sec=10,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(res_capped["policySource"], "rest")
        self.assertEqual(capped_rest_timeouts, [10.0])

        # 3. REST TimeoutExpired degrades cleanly to policySource='fallback'
        rest_timeout_seen = []

        def rest_times_out(cmd, **kwargs):
          if cmd[:3] == ["gh", "api", "graphql"]:
            return mock.MagicMock(
                stdout=json.dumps(no_bp_payload), stderr="", returncode=0
            )
          rest_timeout_seen.append(kwargs.get("timeout"))
          raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout"))

        with mock.patch("subprocess.run", side_effect=rest_times_out):
          res_fb = poll_ci_status(
              pr_number=603,
              ws=ws_dir,
              max_wait_sec=1,
              hosting_mode="github",
              expected_branch="feat/603-github-poll-timeout",
          )
        self.assertEqual(rest_timeout_seen, [15.0])
        self.assertEqual(res_fb["ciStatus"], "SUCCESS")
        self.assertEqual(res_fb["policySource"], "fallback")
        self.assertEqual(res_fb["requiredApprovals"], 2)
        self.assertIs(res_fb["readyToLand"], False)
        self.assertIs(res_fb["parkingRecommended"], True)


if __name__ == "__main__":
  unittest.main()

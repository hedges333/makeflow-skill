"""Hermetic unit tests for pre-merge human PR comment detection and gating (GH-687)."""

import datetime
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from lib.approval_state import ApprovalStateStore
from lib.ci_polling import poll_ci_status
from lib.config import (
    DEFAULT_CI_HUMAN_COMMENT_POLICY,
    VALID_CI_HUMAN_COMMENT_POLICIES,
    resolve_workflow_config,
)
from lib.forges.base import ForgeCapabilities, GitForgeProvider
from lib.forges.registry import ForgeRegistry
from lib.gates.autopilot_gates import check_poll_ci_autopilot_halt
from lib.gates.pr_comments import (
    collect_live_pr_comments,
    evaluate_pre_merge_pr_comments,
    format_unseen_comments_summary,
)
from lib.gates.state_machine import advance_workflow_target_outcome
from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
from lib.guards.pre_tool_guard import GOVERNANCE_FILE_RELPATHS
from lib.state_reports import StateReportStore, validate_bot_triage_payload


def _clean_env(home_dir: str) -> dict:
  """Returns an isolated environment dictionary rooted at ``home_dir``."""
  return {
      "HOME": home_dir,
      "PATH": os.environ.get("PATH", ""),
  }


def _make_graphql_pr(
    *,
    pr_number: int = 678,
    pr_author: str = "dev1",
    comments=None,
    reviews=None,
    review_threads=None,
    checks=None,
    review_decision: str = "",
    merge_state: str = "CLEAN",
) -> dict:
  """Builds a minimal GitHub GraphQL pull request payload for hermetic tests."""
  default_checks = [
      {
          "__typename": "CheckRun",
          "name": "ci",
          "status": "COMPLETED",
          "conclusion": "SUCCESS",
          "completedAt": "2026-12-25T09:04:00Z",
      }
  ]
  return {
      "data": {
          "repository": {
              "pullRequest": {
                  "number": pr_number,
                  "url": f"https://github.com/org/repo/pull/{pr_number}",
                  "state": "OPEN",
                  "updatedAt": "2026-12-25T09:04:53Z",
                  "isDraft": False,
                  "author": {"login": pr_author},
                  "headRefName": "feat/687-test",
                  "headRefOid": "abc1234",
                  "baseRefName": "main",
                  "mergeable": "MERGEABLE",
                  "mergeStateStatus": merge_state,
                  "reviewDecision": review_decision,
                  "commits": {
                      "nodes": [
                          {
                              "commit": {
                                  "oid": "abc1234",
                                  "statusCheckRollup": {
                                      "contexts": {
                                          "nodes": (
                                              checks
                                              if checks is not None
                                              else default_checks
                                          )
                                      }
                                  },
                              }
                          }
                      ]
                  },
                  "reviewRequests": {"nodes": []},
                  "latestOpinionatedReviews": {"nodes": []},
                  "reviews": {"nodes": reviews or []},
                  "reviewThreads": {"nodes": review_threads or []},
                  "comments": {"nodes": comments or []},
              }
          }
      }
  }


class TestHumanPrCommentsConfigAndPolling(unittest.TestCase):
  """Tests ci.humanCommentPolicy configuration and GitHub human comment extraction (GH-687)."""

  def test_ci_human_comment_policy_defaults_normalization_and_env_override(self):
    """Verifies ci.humanCommentPolicy defaults to triage and validates overrides."""
    self.assertEqual(DEFAULT_CI_HUMAN_COMMENT_POLICY, "triage")
    self.assertEqual(
        VALID_CI_HUMAN_COMMENT_POLICIES,
        frozenset({"triage", "advisory", "ignore"}),
    )

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        cfg_default = resolve_workflow_config(ws_dir)
      self.assertEqual(cfg_default["ci"]["humanCommentPolicy"], "triage")

      wf_dir = os.path.join(ws_dir, ".workflow")
      os.makedirs(wf_dir)
      cfg_path = os.path.join(wf_dir, "config.json")
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"ci": {"humanCommentPolicy": "advisory"}}, fh)
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        cfg_adv = resolve_workflow_config(ws_dir)
      self.assertEqual(cfg_adv["ci"]["humanCommentPolicy"], "advisory")

      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"ci": {"humanCommentPolicy": "bogus_value"}}, fh)
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        cfg_fallback = resolve_workflow_config(ws_dir)
      self.assertEqual(cfg_fallback["ci"]["humanCommentPolicy"], "triage")

      env_ignore = {
          **_clean_env(fake_home),
          "MAKEFILE_WORKFLOW_CI_HUMAN_COMMENT_POLICY": "ignore",
      }
      with mock.patch.dict(os.environ, env_ignore, clear=True):
        cfg_env = resolve_workflow_config(ws_dir)
      self.assertEqual(cfg_env["ci"]["humanCommentPolicy"], "ignore")

  def test_human_approved_review_with_body_triggers_triage(self):
    """Surfaces non-author APPROVED review containing a body and blocks auto-ready in triage mode."""
    payload = _make_graphql_pr(
        pr_number=678,
        pr_author="hedges333",
        reviews=[
            {
                "id": "PRR_kwDOVcIXFc8AAAABg8xIWA",
                "author": {"login": "chiragjangiir"},
                "authorAssociation": "NONE",
                "state": "APPROVED",
                "body": "Minor note: regex fallback does not strip quotes.",
                "submittedAt": "2026-12-25T09:04:53Z",
                "url": "https://github.com/org/repo/pull/678#pullrequestreview-6506170456",
                "commit": {"oid": "abc1234"},
            }
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
    self.assertEqual(res["ciStatus"], "SUCCESS")
    self.assertIs(res["quiescenceSatisfied"], True)
    self.assertIs(res["readyToLand"], False)
    self.assertEqual(res["sessionStatus"], "REMEDIATION_REQUIRED")
    self.assertIs(res["parkingRecommended"], False)
    self.assertEqual(res["prAuthor"], "hedges333")
    self.assertEqual(res["humanCommentPolicy"], "triage")
    self.assertEqual(res["unresolvedBotCommentsCount"], 0)
    self.assertEqual(res["humanCommentsCount"], 1)
    self.assertEqual(len(res["humanComments"]), 1)
    item = res["humanComments"][0]
    self.assertEqual(item["id"], "PRR_kwDOVcIXFc8AAAABg8xIWA")
    self.assertEqual(item["type"], "review")
    self.assertEqual(item["author"], "chiragjangiir")
    self.assertEqual(item["authorAssociation"], "NONE")
    self.assertEqual(item["state"], "APPROVED")
    self.assertIn("regex fallback", item["body"])
    self.assertEqual(
        item["url"],
        "https://github.com/org/repo/pull/678#pullrequestreview-6506170456",
    )

  def test_empty_approved_review_and_pr_author_self_comment_keep_zero_wait(self):
    """Ignores empty-body APPROVED reviews and PR author self-comments."""
    payload = _make_graphql_pr(
        pr_author="dev1",
        comments=[
            {
                "id": "IC_self_1",
                "author": {"login": "dev1"},
                "authorAssociation": "OWNER",
                "body": "Notes for myself",
                "createdAt": "2026-12-25T09:04:10Z",
                "url": "https://github.com/org/repo/pull/678#issuecomment-1",
            }
        ],
        reviews=[
            {
                "id": "PRR_empty_approve",
                "author": {"login": "reviewer1"},
                "authorAssociation": "MEMBER",
                "state": "APPROVED",
                "body": "   ",
                "submittedAt": "2026-12-25T09:04:20Z",
                "url": "https://github.com/org/repo/pull/678#pullrequestreview-2",
                "commit": {"oid": "abc1234"},
            }
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
    self.assertIs(res["readyToLand"], True)
    self.assertEqual(res["sessionStatus"], "READY")
    self.assertEqual(res["humanCommentsCount"], 0)
    self.assertEqual(res["humanComments"], [])

  def test_human_top_level_comment_and_unresolved_thread_surface_in_triage_mode(self):
    """Surfaces non-author conversation comments and unresolved inline threads while skipping resolved threads."""
    payload = _make_graphql_pr(
        pr_author="dev1",
        comments=[
            {
                "id": "IC_human_1",
                "author": {"login": "alice"},
                "authorAssociation": "CONTRIBUTOR",
                "body": "Please double-check timeout handling.",
                "createdAt": "2026-12-25T09:04:15Z",
                "url": "https://github.com/org/repo/pull/678#issuecomment-10",
            }
        ],
        review_threads=[
            {
                "id": "PRRT_open_1",
                "isResolved": False,
                "isOutdated": False,
                "path": "lib/app.py",
                "line": 42,
                "comments": {
                    "nodes": [
                        {
                            "id": "PRRC_open_1",
                            "author": {"login": "bob"},
                            "authorAssociation": "MEMBER",
                            "body": "Rename helper for clarity.",
                            "createdAt": "2026-12-25T09:04:20Z",
                            "url": "https://github.com/org/repo/pull/678#discussion_r1",
                        }
                    ]
                },
            },
            {
                "id": "PRRT_closed_2",
                "isResolved": True,
                "isOutdated": False,
                "path": "lib/app.py",
                "line": 10,
                "comments": {
                    "nodes": [
                        {
                            "id": "PRRC_closed_2",
                            "author": {"login": "bob"},
                            "authorAssociation": "MEMBER",
                            "body": "Already fixed.",
                            "createdAt": "2026-12-25T09:01:00Z",
                            "url": "https://github.com/org/repo/pull/678#discussion_r2",
                        }
                    ]
                },
            },
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
    self.assertIs(res["readyToLand"], False)
    self.assertIs(res["parkingRecommended"], False)
    self.assertEqual(res["humanCommentsCount"], 2)
    types = [c["type"] for c in res["humanComments"]]
    self.assertEqual(types, ["comment", "review_thread"])
    thread_item = res["humanComments"][1]
    self.assertEqual(thread_item["id"], "PRRC_open_1")
    self.assertEqual(thread_item["path"], "lib/app.py")
    self.assertEqual(thread_item["line"], 42)
    self.assertEqual(thread_item["author"], "bob")

  def test_advisory_policy_surfaces_human_comments_without_blocking(self):
    """Advisory policy surfaces humanComments while keeping readyToLand True."""
    payload = _make_graphql_pr(
        pr_author="dev1",
        comments=[
            {
                "id": "IC_adv_1",
                "author": {"login": "alice"},
                "authorAssociation": "NONE",
                "body": "Nice refactor.",
                "createdAt": "2026-12-25T09:04:15Z",
                "url": "https://github.com/org/repo/pull/678#issuecomment-20",
            }
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
            human_comment_policy="advisory",
        )
    self.assertIs(res["readyToLand"], True)
    self.assertEqual(res["sessionStatus"], "READY")
    self.assertEqual(res["humanCommentPolicy"], "advisory")
    self.assertEqual(res["humanCommentsCount"], 1)

  def test_ignore_policy_preserves_legacy_bot_only_behavior(self):
    """Ignore policy omits humanComments completely."""
    payload = _make_graphql_pr(
        pr_author="dev1",
        comments=[
            {
                "id": "IC_ign_1",
                "author": {"login": "alice"},
                "authorAssociation": "NONE",
                "body": "Wait a second.",
                "createdAt": "2026-12-25T09:04:15Z",
                "url": "https://github.com/org/repo/pull/678#issuecomment-30",
            }
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
            human_comment_policy="ignore",
        )
    self.assertIs(res["readyToLand"], True)
    self.assertEqual(res["humanCommentPolicy"], "ignore")
    self.assertEqual(res["humanCommentsCount"], 0)
    self.assertEqual(res["humanComments"], [])

  def test_pure_git_and_legacy_custom_forge_provider_compatibility(self):
    """Pure Git returns zero humanComments and legacy custom forges remain compatible."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True):
        pg = poll_ci_status(
            pr_number=0,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="pure_git",
        )
    self.assertEqual(pg["humanCommentsCount"], 0)
    self.assertEqual(pg["humanComments"], [])
    self.assertEqual(pg["humanCommentPolicy"], "triage")

    class _LegacyForge(GitForgeProvider):
      provider_name = "legacy_custom"
      capabilities = ForgeCapabilities(supports_change_requests=True)

      @classmethod
      def matches_remote_url(cls, remote_url: str) -> bool:
        return False

      @classmethod
      def detect(cls, repo_root: str) -> bool:
        return False

      def create_change_request(
          self, branch: str, base_branch: str = "main", title: str = "", body: str = "", draft: bool = False
      ) -> dict:
        return {}

      def poll_change_request(
          self,
          pr_number: int,
          ws: str,
          quiescence_sec: int = 180,
          poll_interval_sec: int = 30,
          max_wait_sec: int = 600,
          expected_branch=None,
          enable_peer_reviews: bool = False,
          min_approvals: int = 0,
          require_code_owner_reviews: bool = False,
          enable_session_parking: bool = False,
          *,
          wait_fn=None,
          progress_fn=None,
      ) -> dict:
        return {
            "mode": "legacy_custom",
            "ciStatus": "SUCCESS",
            "quiescenceSatisfied": True,
            "readyToLand": True,
            "sessionStatus": "READY",
            "unresolvedBotCommentsCount": 0,
            "botComments": [],
        }

      def merge_change_request(
          self, pr_number: int = 0, branch: str = "", strategy: str = "squash", delete_branch: bool = True
      ) -> dict:
        return {"merged": True}

    reg = ForgeRegistry()
    reg.register("legacy_custom", _LegacyForge)
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "lib.ci_polling.resolve_forge_provider",
          side_effect=lambda repo_root, config=None, explicit_provider=None: reg.resolve(
              repo_root=repo_root, config=config, explicit_provider=explicit_provider
          ),
      ):
        res = poll_ci_status(
            pr_number=5,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="legacy_custom",
        )
    self.assertIs(res["readyToLand"], True)
    self.assertEqual(res["humanCommentsCount"], 0)
    self.assertEqual(res["humanComments"], [])


class TestAutopilotDisarmOnHumanComments(unittest.TestCase):
  """Tests fail-closed Post-Commit Autopilot disarming on human PR comments (GH-687)."""

  def test_autopilot_disarms_on_human_comments_in_triage_mode(self):
    """Disarms armed autopilot when humanComments appear under triage policy."""
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir)
      store = ApprovalStateStore(state_dir)
      store.arm_autopilot(
          ticket_id="GH-687",
          human_turn_step_index=1,
          transcript_path="/tmp/tr.jsonl",
      )
      poll_result = {
          "mode": "github",
          "ciStatus": "SUCCESS",
          "sessionStatus": "READY",
          "humanCommentPolicy": "triage",
          "humanCommentsCount": 1,
          "humanComments": [
              {
                  "id": "PRR_1",
                  "type": "review",
                  "author": "chiragjangiir",
                  "state": "APPROVED",
                  "body": "Minor note on regex quotes.",
              }
          ],
      }
      reason = check_poll_ci_autopilot_halt(state_dir, poll_result)
      self.assertIsNotNone(reason)
      self.assertIn("chiragjangiir", reason)
      self.assertFalse(store.load().has_armed_autopilot())

  def test_autopilot_stays_armed_in_advisory_and_ignore_modes(self):
    """Keeps autopilot armed when humanCommentPolicy is advisory or ignore."""
    for policy in ("advisory", "ignore"):
      with self.subTest(policy=policy), tempfile.TemporaryDirectory() as tmp:
        state_dir = os.path.join(tmp, ".workflow", "state")
        os.makedirs(state_dir)
        store = ApprovalStateStore(state_dir)
        store.arm_autopilot(
            ticket_id="GH-687",
            human_turn_step_index=1,
            transcript_path="/tmp/tr.jsonl",
        )
        poll_result = {
            "mode": "github",
            "ciStatus": "SUCCESS",
            "sessionStatus": "READY",
            "humanCommentPolicy": policy,
            "humanCommentsCount": 1 if policy == "advisory" else 0,
            "humanComments": (
                [{"id": "IC_1", "author": "alice", "body": "FYI"}]
                if policy == "advisory"
                else []
            ),
        }
        reason = check_poll_ci_autopilot_halt(state_dir, poll_result)
        self.assertIsNone(reason)
        self.assertTrue(store.load().has_armed_autopilot())


class TestBotTriageReviewedCommentIds(unittest.TestCase):
  """Tests optional reviewed_comment_ids validation and Markdown rendering (GH-687)."""

  def _base_triage(self) -> dict:
    return {
        "hosting_mode": "GITHUB",
        "pr_number": 678,
        "ci_status": "PASSING",
        "quiescence_satisfied": True,
        "checks": [{"name": "ci", "status": "SUCCESS", "details": "ok"}],
        "findings": [],
        "ready_to_land": True,
        "session_status": "READY_TO_LAND",
    }

  def test_bot_triage_accepts_deduplicates_and_renders_reviewed_comment_ids(self):
    """Accepts valid reviewed_comment_ids, preserves empty list and omission, and renders count."""
    payload = {
        **self._base_triage(),
        "reviewed_comment_ids": [" PRR_1 ", "IC_2", "PRR_1"],
    }
    res = validate_bot_triage_payload(payload)
    self.assertTrue(res.valid, res.errors)
    self.assertEqual(
        res.normalized_payload["reviewed_comment_ids"], ["PRR_1", "IC_2"]
    )

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir)
      sub = StateReportStore(state_dir).submit("bot_triage", payload)
      self.assertTrue(sub.ok, sub.errors)
      with open(sub.md_path, "r", encoding="utf-8") as fh:
        md_text = fh.read()
      self.assertIn("- **Reviewed Comment IDs**: 2 recorded", md_text)

    res_empty = validate_bot_triage_payload({
        **self._base_triage(),
        "reviewed_comment_ids": [],
    })
    self.assertTrue(res_empty.valid, res_empty.errors)
    self.assertEqual(res_empty.normalized_payload["reviewed_comment_ids"], [])

    res_omitted = validate_bot_triage_payload(self._base_triage())
    self.assertTrue(res_omitted.valid, res_omitted.errors)
    self.assertNotIn("reviewed_comment_ids", res_omitted.normalized_payload)

  def test_bot_triage_rejects_invalid_reviewed_comment_ids(self):
    """Rejects non-list, empty-string, or non-string reviewed_comment_ids values."""
    for bad in ("PRR_1", [""], [123], [None]):
      with self.subTest(bad=bad):
        res = validate_bot_triage_payload({
            **self._base_triage(),
            "reviewed_comment_ids": bad,
        })
        self.assertFalse(res.valid)
        self.assertTrue(
            any("reviewed_comment_ids" in err for err in res.errors),
            res.errors,
        )


class TestPreMergePrCommentsGate(unittest.TestCase):
  """Tests Target 80 pre-merge PR comment freshness checks and governance parity (GH-687)."""

  def _setup_t75_repo(
      self,
      tmp: str,
      *,
      reviewed_ids=None,
      human_comment_policy: str = "triage",
      with_github_remote: bool = True,
  ) -> str:
    subprocess.run(
        ["git", "init", "-b", "main"],
        cwd=tmp,
        check=True,
        capture_output=True,
        text=True,
    )
    if with_github_remote:
      subprocess.run(
          ["git", "remote", "add", "origin", "https://github.com/org/repo.git"],
          cwd=tmp,
          check=True,
          capture_output=True,
          text=True,
      )
    wf_dir = os.path.join(tmp, ".workflow")
    state_dir = os.path.join(wf_dir, "state")
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(wf_dir, "config.json"), "w", encoding="utf-8") as fh:
      json.dump({"ci": {"humanCommentPolicy": human_comment_policy}}, fh)
    triage = {
        "hosting_mode": "GITHUB",
        "pr_number": 678,
        "ci_status": "PASSING",
        "quiescence_satisfied": True,
        "checks": [{"name": "ci", "status": "SUCCESS", "details": "ok"}],
        "findings": [],
        "ready_to_land": True,
        "session_status": "READY_TO_LAND",
    }
    if reviewed_ids is not None:
      triage["reviewed_comment_ids"] = list(reviewed_ids)
    sub = StateReportStore(state_dir).submit("bot_triage", triage)
    self.assertTrue(sub.ok, sub.errors)
    return state_dir

  def test_blocks_land_when_unseen_human_comment_arrives_and_disarms_autopilot(self):
    """Halts with UNSEEN_PR_COMMENTS_BEFORE_MERGE and disarms autopilot on late review."""
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = self._setup_t75_repo(tmp, reviewed_ids=[])
      store = ApprovalStateStore(state_dir)
      store.arm_autopilot(
          ticket_id="GH-687",
          human_turn_step_index=1,
          transcript_path="/tmp/tr.jsonl",
      )

      def _fake_poll(**_kwargs):
        return {
            "mode": "github",
            "ciStatus": "SUCCESS",
            "humanCommentPolicy": "triage",
            "botComments": [],
            "humanComments": [
                {
                    "id": "PRR_kwDOVcIXFc8AAAABg8xIWA",
                    "type": "review",
                    "state": "APPROVED",
                    "author": "chiragjangiir",
                    "authorAssociation": "NONE",
                    "body": "Minor note: regex fallback ignores quotes.",
                    "url": "https://github.com/org/repo/pull/678#pullrequestreview-6506170456",
                }
            ],
        }

      decision = evaluate_pre_merge_pr_comments(
          state_dir, tmp, evidence={}, poll_fn=_fake_poll
      )
      self.assertFalse(decision.allowed)
      self.assertIsNotNone(decision.failure)
      self.assertEqual(decision.failure.code, "UNSEEN_PR_COMMENTS_BEFORE_MERGE")
      self.assertEqual(decision.failure.scar_id, "PROC-0107")
      self.assertIn("chiragjangiir", decision.failure.trigger)
      self.assertIn("PRR_kwDOVcIXFc8AAAABg8xIWA", decision.failure.trigger)
      self.assertEqual(len(decision.unseen_comments), 1)
      self.assertFalse(store.load().has_armed_autopilot())

  def test_passes_land_when_all_live_comments_are_recorded_in_reviewed_ids(self):
    """Allows T75->T80 when every live comment ID is already in reviewed_comment_ids."""
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = self._setup_t75_repo(
          tmp, reviewed_ids=["PRR_kwDOVcIXFc8AAAABg8xIWA"]
      )

      def _fake_poll(**_kwargs):
        return {
            "mode": "github",
            "ciStatus": "SUCCESS",
            "humanCommentPolicy": "triage",
            "botComments": [],
            "humanComments": [
                {
                    "id": "PRR_kwDOVcIXFc8AAAABg8xIWA",
                    "type": "review",
                    "state": "APPROVED",
                    "author": "chiragjangiir",
                    "authorAssociation": "NONE",
                    "body": "Minor note: regex fallback ignores quotes.",
                }
            ],
        }

      decision = evaluate_pre_merge_pr_comments(
          state_dir, tmp, evidence={}, poll_fn=_fake_poll
      )
      self.assertTrue(decision.allowed)
      self.assertIsNone(decision.failure)
      self.assertEqual(decision.unseen_comments, ())

  def test_advisory_mode_allows_land_with_pre_merge_comments_notice(self):
    """Advisory policy allows land and emits PRE_MERGE_COMMENTS_NOTICE for unseen comments."""
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = self._setup_t75_repo(
          tmp, reviewed_ids=[], human_comment_policy="advisory"
      )

      def _fake_poll(**_kwargs):
        return {
            "mode": "github",
            "ciStatus": "SUCCESS",
            "humanCommentPolicy": "advisory",
            "botComments": [],
            "humanComments": [
                {
                    "id": "IC_new_adv",
                    "type": "comment",
                    "author": "alice",
                    "authorAssociation": "CONTRIBUTOR",
                    "body": "Looks good overall.",
                }
            ],
        }

      decision = evaluate_pre_merge_pr_comments(
          state_dir, tmp, evidence={}, poll_fn=_fake_poll
      )
      self.assertTrue(decision.allowed)
      self.assertIsNone(decision.failure)
      self.assertIn("PRE_MERGE_COMMENTS_NOTICE", decision.notice)
      self.assertIn("alice", decision.notice)

  def test_probe_error_fails_closed_in_triage_mode_and_disarms_autopilot(self):
    """Fails closed with PR_COMMENT_PROBE_FAILED when GitHub probe errors in triage mode."""
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = self._setup_t75_repo(tmp, reviewed_ids=[])
      store = ApprovalStateStore(state_dir)
      store.arm_autopilot(
          ticket_id="GH-687",
          human_turn_step_index=1,
          transcript_path="/tmp/tr.jsonl",
      )

      def _failing_poll(**_kwargs):
        return {
            "mode": "github_error",
            "ciStatus": "ERROR",
            "message": "gh api graphql failed: network timeout",
        }

      decision = evaluate_pre_merge_pr_comments(
          state_dir, tmp, evidence={}, poll_fn=_failing_poll
      )
      self.assertFalse(decision.allowed)
      self.assertIsNotNone(decision.failure)
      self.assertEqual(decision.failure.code, "PR_COMMENT_PROBE_FAILED")
      self.assertFalse(store.load().has_armed_autopilot())

  def test_skip_main_fetch_and_non_github_remote_bypass_live_probe(self):
    """Skips live network probe when skipMainFetch=True or remote is non-GitHub."""
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = self._setup_t75_repo(tmp, reviewed_ids=[])
      called = []

      def _spy_poll(**_kwargs):
        called.append(True)
        return {"mode": "github", "ciStatus": "SUCCESS", "botComments": [], "humanComments": []}

      d_skip = evaluate_pre_merge_pr_comments(
          state_dir, tmp, evidence={"skipMainFetch": True}, poll_fn=_spy_poll
      )
      self.assertTrue(d_skip.allowed)
      self.assertEqual(called, [])

    with tempfile.TemporaryDirectory() as tmp2:
      state_dir2 = self._setup_t75_repo(
          tmp2, reviewed_ids=[], with_github_remote=False
      )
      local_gh_like = os.path.join(tmp2, "github.com", "org", "repo.git")
      os.makedirs(local_gh_like, exist_ok=True)
      subprocess.run(
          ["git", "remote", "add", "origin", local_gh_like],
          cwd=tmp2,
          check=True,
          capture_output=True,
          text=True,
      )
      d_local = evaluate_pre_merge_pr_comments(state_dir2, tmp2, evidence={})
      self.assertTrue(d_local.allowed)

  def test_state_machine_t75_to_t80_wires_pre_merge_comment_gate(self):
    """advance_workflow_target_outcome('T75', 'T80') halts on unseen PR comments."""
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = self._setup_t75_repo(tmp, reviewed_ids=[])
      payload = _make_graphql_pr(
          pr_number=678,
          pr_author="hedges333",
          reviews=[
              {
                  "id": "PRR_late_1",
                  "author": {"login": "chiragjangiir"},
                  "authorAssociation": "NONE",
                  "state": "APPROVED",
                  "body": "Late review comment.",
                  "submittedAt": "2026-12-25T09:05:30Z",
                  "url": "https://github.com/org/repo/pull/678#pullrequestreview-99",
                  "commit": {"oid": "abc1234"},
              }
          ],
      )
      with mock.patch(
          "lib.gates.state_machine._evaluate_upstream_sync",
          return_value=mock.MagicMock(ok=True, message=""),
      ), mock.patch(
          "lib.gates.state_machine.verify_mcp_gate_exit",
          return_value=(True, ""),
      ), mock.patch(
          "lib.forges.github.subprocess.run",
          return_value=mock.MagicMock(
              returncode=0, stdout=json.dumps(payload), stderr=""
          ),
      ):
        outcome = advance_workflow_target_outcome(
            "T75",
            "T80",
            evidence={"humanLandingApproved": True},
            workspace_dir=tmp,
            state_dir=state_dir,
        )
      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      self.assertEqual(outcome.failure.code, "UNSEEN_PR_COMMENTS_BEFORE_MERGE")
      self.assertIn("chiragjangiir", outcome.message)

  def test_collect_format_and_governance_registration_parity(self):
    """Verifies deduplication, passive summary formatting, and guard registration."""
    comments = collect_live_pr_comments(
        {
            "botComments": [{"id": "B1", "type": "comment", "author": "copilot", "body": "Check nil"}],
            "humanComments": [
                {"id": "H1", "type": "review", "state": "APPROVED", "author": "alice", "authorAssociation": "NONE", "body": "Line1\nLine2"},
                {"id": "H1", "type": "review", "state": "APPROVED", "author": "alice", "body": "Duplicate"},
            ],
        },
        human_comment_policy="triage",
    )
    self.assertEqual([c["id"] for c in comments], ["B1", "H1"])
    formatted = format_unseen_comments_summary(comments)
    self.assertIn("@alice", formatted)
    self.assertIn("Line1 Line2", formatted)
    self.assertIn("lib/gates/pr_comments.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/gates/pr_comments.py", HARNESS_INTERNAL_RELPATHS)

  def test_unseen_bot_comment_blocks_land_across_all_human_comment_policies(self):
    """BLOCKER-1: Unseen bot comments always halt T75->T80 regardless of humanCommentPolicy."""
    for policy in ("triage", "advisory", "ignore"):
      with self.subTest(policy=policy), tempfile.TemporaryDirectory() as tmp:
        state_dir = self._setup_t75_repo(
            tmp, reviewed_ids=[], human_comment_policy=policy
        )
        store = ApprovalStateStore(state_dir)
        store.arm_autopilot(
            ticket_id="GH-687",
            human_turn_step_index=1,
            transcript_path="/tmp/tr.jsonl",
        )

        def _poll_with_bot(**_kwargs):
          return {
              "mode": "github",
              "ciStatus": "SUCCESS",
              "humanCommentPolicy": policy,
              "botComments": [
                  {
                      "id": "IC_bot_late",
                      "type": "comment",
                      "author": "coderabbitai[bot]",
                      "authorAssociation": "NONE",
                      "body": "Null dereference in handler.",
                  }
              ],
              "humanComments": (
                  [
                      {
                          "id": "IC_human_adv",
                          "type": "comment",
                          "author": "alice",
                          "authorAssociation": "CONTRIBUTOR",
                          "body": "FYI note.",
                      }
                  ]
                  if policy != "ignore"
                  else []
              ),
          }

        decision = evaluate_pre_merge_pr_comments(
            state_dir, tmp, evidence={}, poll_fn=_poll_with_bot
        )
        self.assertFalse(decision.allowed, f"Expected block under {policy}")
        self.assertIsNotNone(decision.failure)
        self.assertEqual(
            decision.failure.code, "UNSEEN_PR_COMMENTS_BEFORE_MERGE"
        )
        self.assertIn("coderabbitai[bot]", decision.failure.trigger)
        self.assertFalse(store.load().has_armed_autopilot())

  def test_has_failure_preserves_bot_and_human_comments_in_poll_result(self):
    """BLOCKER-2: FAILURE poll payloads preserve already-fetched bot and human comments."""
    payload = _make_graphql_pr(
        pr_author="dev1",
        checks=[
            {
                "__typename": "CheckRun",
                "name": "lint",
                "status": "COMPLETED",
                "conclusion": "FAILURE",
                "completedAt": "2026-12-25T09:04:00Z",
            }
        ],
        comments=[
            {
                "id": "IC_bot_fail",
                "author": {"login": "copilot"},
                "authorAssociation": "NONE",
                "body": "Lint error on line 5.",
                "createdAt": "2026-12-25T09:04:05Z",
                "url": "https://github.com/org/repo/pull/678#issuecomment-5",
            }
        ],
        reviews=[
            {
                "id": "PRR_human_fail",
                "author": {"login": "chiragjangiir"},
                "authorAssociation": "NONE",
                "state": "COMMENTED",
                "body": "Saw the lint failure too.",
                "submittedAt": "2026-12-25T09:04:10Z",
                "url": "https://github.com/org/repo/pull/678#pullrequestreview-5",
                "commit": {"oid": "abc1234"},
            }
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
    self.assertEqual(res["ciStatus"], "FAILURE")
    self.assertEqual(res["unresolvedBotCommentsCount"], 1)
    self.assertEqual(res["humanCommentsCount"], 1)
    self.assertEqual(res["humanComments"][0]["author"], "chiragjangiir")

  def test_probe_timeout_and_interrupted_fail_closed_in_triage_mode(self):
    """BLOCKER-2: TIMEOUT and INTERRUPTED probe outcomes fail closed with PR_COMMENT_PROBE_FAILED."""
    for status in ("TIMEOUT", "INTERRUPTED"):
      with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp:
        state_dir = self._setup_t75_repo(tmp, reviewed_ids=[])
        store = ApprovalStateStore(state_dir)
        store.arm_autopilot(
            ticket_id="GH-687",
            human_turn_step_index=1,
            transcript_path="/tmp/tr.jsonl",
        )

        def _non_fresh_poll(**_kwargs):
          return {
              "mode": "github",
              "ciStatus": status,
              "message": f"Probe ended with {status}.",
          }

        decision = evaluate_pre_merge_pr_comments(
            state_dir, tmp, evidence={}, poll_fn=_non_fresh_poll
        )
        self.assertFalse(decision.allowed)
        self.assertIsNotNone(decision.failure)
        self.assertEqual(decision.failure.code, "PR_COMMENT_PROBE_FAILED")
        self.assertFalse(store.load().has_armed_autopilot())

  def test_multi_reply_review_thread_without_comment_ids_gets_distinct_ids(self):
    """NBO-2: Multi-reply threads missing per-comment IDs receive distinct SHA-256 IDs."""
    payload = _make_graphql_pr(
        pr_author="dev1",
        review_threads=[
            {
                "id": "PRRT_shared",
                "isResolved": False,
                "isOutdated": False,
                "path": "lib/app.py",
                "line": 12,
                "comments": {
                    "nodes": [
                        {
                            "author": {"login": "alice"},
                            "authorAssociation": "MEMBER",
                            "body": "First question.",
                            "createdAt": "2026-12-25T09:01:00Z",
                        },
                        {
                            "author": {"login": "bob"},
                            "authorAssociation": "CONTRIBUTOR",
                            "body": "Second follow-up.",
                            "createdAt": "2026-12-25T09:02:00Z",
                        },
                    ]
                },
            }
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload), stderr="", returncode=0
          ),
      ):
        res = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
        )
    self.assertEqual(res["humanCommentsCount"], 2)
    ids = [c["id"] for c in res["humanComments"]]
    self.assertEqual(len(set(ids)), 2)
    self.assertNotIn("PRRT_shared", ids)

  def test_human_comment_quiescence_peer_review_parking_and_invalid_policy_autopilot(self):
    """NBO-3: Covers human quiescence extension, peer-review parking, and invalid policy disarm."""
    base_now = datetime.datetime(
        2026, 12, 25, 9, 5, 0, tzinfo=datetime.timezone.utc
    ).timestamp()
    payload_recent = _make_graphql_pr(
        pr_author="dev1",
        checks=[
            {
                "__typename": "CheckRun",
                "name": "ci",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-12-25T09:02:00Z",
            }
        ],
        reviews=[
            {
                "id": "PRR_recent",
                "author": {"login": "chiragjangiir"},
                "authorAssociation": "NONE",
                "state": "APPROVED",
                "body": "Recent note.",
                "submittedAt": "2026-12-25T09:04:50Z",
                "url": "https://github.com/org/repo/pull/678#pullrequestreview-10",
                "commit": {"oid": "abc1234"},
            }
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload_recent), stderr="", returncode=0
          ),
      ), mock.patch("lib.forges.github.time.time", return_value=base_now):
        res_triage = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=60,
            max_wait_sec=1,
            hosting_mode="github",
            human_comment_policy="triage",
        )
        res_adv = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=60,
            max_wait_sec=1,
            hosting_mode="github",
            human_comment_policy="advisory",
        )
        res_ignore = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=60,
            max_wait_sec=1,
            hosting_mode="github",
            human_comment_policy="ignore",
        )
    self.assertIs(res_triage["quiescenceSatisfied"], False)
    self.assertEqual(res_triage["sessionStatus"], "REMEDIATION_REQUIRED")
    self.assertIn("10s of 60s quiescence elapsed", res_triage["message"])
    self.assertIs(res_adv["quiescenceSatisfied"], False)
    self.assertEqual(res_adv["quiescenceRemainingSeconds"], 50)
    self.assertIs(res_ignore["quiescenceSatisfied"], True)
    self.assertIs(res_ignore["readyToLand"], True)

    payload_thread = _make_graphql_pr(
        pr_author="dev1",
        review_threads=[
            {
                "id": "PRRT_team_1",
                "isResolved": False,
                "isOutdated": False,
                "path": "lib/x.py",
                "line": 7,
                "comments": {
                    "nodes": [
                        {
                            "id": "PRRC_team_1",
                            "author": {"login": "alice"},
                            "authorAssociation": "MEMBER",
                            "body": "Resolve thread before merge.",
                            "createdAt": "2026-12-25T09:01:00Z",
                        }
                    ]
                },
            }
        ],
    )
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _clean_env(fake_home), clear=True), mock.patch(
          "subprocess.run",
          return_value=mock.MagicMock(
              stdout=json.dumps(payload_thread), stderr="", returncode=0
          ),
      ):
        res_team = poll_ci_status(
            pr_number=678,
            ws=ws_dir,
            quiescence_sec=0,
            max_wait_sec=1,
            hosting_mode="github",
            enable_peer_reviews=True,
            enable_session_parking=True,
        )
    self.assertEqual(res_team["humanCommentsCount"], 1)
    self.assertIs(res_team["parkingRecommended"], True)
    self.assertEqual(res_team["sessionStatus"], "PARKED")

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir)
      store = ApprovalStateStore(state_dir)
      store.arm_autopilot(
          ticket_id="GH-687",
          human_turn_step_index=1,
          transcript_path="/tmp/tr.jsonl",
      )
      reason = check_poll_ci_autopilot_halt(
          state_dir,
          {
              "mode": "github",
              "ciStatus": "SUCCESS",
              "sessionStatus": "READY",
              "humanCommentPolicy": "unknown_policy",
              "humanCommentsCount": 1,
              "humanComments": [{"id": "IC_1", "author": "alice", "body": "Hi"}],
          },
      )
      self.assertIsNotNone(reason)
      self.assertFalse(store.load().has_armed_autopilot())


if __name__ == "__main__":
  unittest.main()

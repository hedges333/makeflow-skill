#!/usr/bin/env python3
"""Hermetic unit tests for factored JSON approval state store (GH-388)."""

import dataclasses
import hashlib
import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.active_state import (  # noqa: E402
    INTERNAL_STATE_JSON_FILES,
    is_state_card_filename,
)
from lib.approval_state import (  # noqa: E402
    APPROVAL_STATE_FILENAME,
    ApprovalState,
    ApprovalStateStore,
    PlanApproval,
    ReviewApproval,
    compute_file_sha256,
)


class TestApprovalStateAndStore(unittest.TestCase):
  """Unit tests for PlanApproval, ReviewApproval, ApprovalState, and ApprovalStateStore."""

  def test_lib_approval_state_has_no_shebang_and_is_internal_state_json(
      self,
  ) -> None:
    """Verifies zero-shebang compliance (SCAR-ARCH-0005) and INTERNAL_STATE_JSON_FILES registration."""
    mod_path = os.path.join(REPO_ROOT, "lib", "approval_state.py")
    with open(mod_path, "r", encoding="utf-8") as fh:
      first_line = fh.readline()
    self.assertFalse(first_line.startswith("#!"))
    self.assertEqual(APPROVAL_STATE_FILENAME, "approvals.json")
    self.assertIn(APPROVAL_STATE_FILENAME, INTERNAL_STATE_JSON_FILES)
    self.assertFalse(is_state_card_filename(APPROVAL_STATE_FILENAME))

  def test_value_objects_are_frozen_and_normalize_paths(self) -> None:
    """Verifies frozen dataclasses, path deduplication/sorting, and state-file exclusion."""
    plan = PlanApproval.from_dict({
        "plan_sha256": "A" * 64,
        "authorized_governance_files": [
            "./lib/gates/state_machine.py",
            "lib\\approval_state.py",
            "lib/gates/state_machine.py",
            ".workflow/state/approvals.json",
            ".workflow/state/Makefile",
            "../outside.py",
            "lib/../secrets.py",
        ],
        "approved_at": "2026-12-05T01:00:00Z",
    })
    self.assertIsNotNone(plan)
    self.assertEqual(plan.plan_sha256, "a" * 64)
    self.assertEqual(
        plan.authorized_governance_files,
        ("lib/approval_state.py", "lib/gates/state_machine.py"),
    )
    self.assertTrue(plan.allows_path("lib/approval_state.py"))
    self.assertTrue(plan.allows_path("./lib/gates/state_machine.py"))
    self.assertFalse(plan.allows_path(".workflow/state/approvals.json"))
    self.assertFalse(plan.allows_path("../outside.py"))
    self.assertFalse(plan.allows_path("lib/../secrets.py"))
    self.assertFalse(plan.allows_path("lib/config/loader.py"))

    with self.assertRaises(dataclasses.FrozenInstanceError):
      plan.plan_sha256 = "b" * 64  # type: ignore[misc]

    review = ReviewApproval.from_dict({
        "review_round": 2,
        "locked_tree_sha": "1234567890abcdef" * 2 + "12345678",
        "approved_at": "2026-12-05T02:00:00Z",
    })
    self.assertIsNotNone(review)
    self.assertEqual(review.review_round, 2)
    with self.assertRaises(dataclasses.FrozenInstanceError):
      review.review_round = 3  # type: ignore[misc]

    # Invalid round or missing sha fails closed to None
    self.assertIsNone(PlanApproval.from_dict({"plan_sha256": ""}))
    self.assertIsNone(PlanApproval.from_dict({"plan_sha256": "not-a-sha"}))
    self.assertIsNone(ReviewApproval.from_dict({"review_round": 0}))
    self.assertIsNone(ReviewApproval.from_dict({"review_round": True}))

  def test_compute_file_sha256_and_plan_drift_detection(self) -> None:
    """Verifies SHA-256 calculation matches hashlib and detects post-approval plan edits."""
    with tempfile.TemporaryDirectory() as tmp:
      plan_path = os.path.join(tmp, "20_plan.md")
      body = "# Target 20 Implementation Plan\n\nContent.\n"
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write(body)
      expected_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
      self.assertEqual(compute_file_sha256(plan_path), expected_sha)
      self.assertEqual(compute_file_sha256(os.path.join(tmp, "missing.md")), "")

      approval = PlanApproval(
          plan_sha256=expected_sha,
          authorized_governance_files=("lib/approval_state.py",),
          approved_at="2026-12-05T01:00:00Z",
      )
      self.assertTrue(approval.matches_plan_file(plan_path))

      # Mutating 20_plan.md invalidates the SHA-256 match
      with open(plan_path, "a", encoding="utf-8") as fh:
        fh.write("- `lib/guards/pre_tool_guard.py`\n")
      self.assertFalse(approval.matches_plan_file(plan_path))

  def test_review_approval_matches_locked_tree_when_present(self) -> None:
    """Verifies ReviewApproval checks approved_tree.txt parity when the lock exists."""
    tree_sha = "a" * 40
    review = ReviewApproval(
        review_round=1,
        locked_tree_sha=tree_sha,
        approved_at="2026-12-05T02:00:00Z",
    )
    with tempfile.TemporaryDirectory() as state_dir:
      # When locked_tree_sha is non-empty, missing approved_tree.txt fails closed
      self.assertFalse(review.matches_locked_tree(state_dir))
      # When locked_tree_sha is empty, missing approved_tree.txt passes
      empty_lock = ReviewApproval(
          review_round=1,
          locked_tree_sha="",
          approved_at="2026-12-05T02:00:00Z",
      )
      self.assertTrue(empty_lock.matches_locked_tree(state_dir))

      tree_file = os.path.join(state_dir, "approved_tree.txt")
      with open(tree_file, "w", encoding="utf-8") as fh:
        fh.write(tree_sha + "\n")
      self.assertTrue(review.matches_locked_tree(state_dir))

      with open(tree_file, "w", encoding="utf-8") as fh:
        fh.write("b" * 40 + "\n")
      self.assertFalse(review.matches_locked_tree(state_dir))

  def test_store_atomic_persistence_selective_clearing_and_summary(self) -> None:
    """Verifies ApprovalStateStore record, preserve, clear_review, clear_all, and summary_dict."""
    with tempfile.TemporaryDirectory() as tmp:
      store = ApprovalStateStore.from_repo_root(tmp)
      self.assertFalse(store.exists())
      self.assertTrue(store.load().is_empty())

      sha = "c" * 64
      tree = "d" * 40
      after_plan = store.record_plan_approval(
          plan_sha256=sha,
          authorized_governance_files=("lib/gates/state_machine.py", "lib/approval_state.py"),
          approved_at="2026-12-05T01:00:00Z",
      )
      self.assertTrue(store.exists())
      self.assertTrue(after_plan.has_plan_approval())
      self.assertFalse(after_plan.has_review_approval())

      after_review = store.record_review_approval(
          review_round=2,
          locked_tree_sha=tree,
          approved_at="2026-12-05T02:00:00Z",
      )
      self.assertTrue(after_review.has_plan_approval())
      self.assertTrue(after_review.has_review_approval())
      self.assertEqual(after_review.plan.plan_sha256, sha)
      self.assertEqual(after_review.review.review_round, 2)
      self.assertEqual(after_review.review.locked_tree_sha, tree)

      # Verify JSON formatting on disk
      with open(store.path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
      self.assertEqual(raw["plan"]["plan_sha256"], sha)
      self.assertEqual(raw["review"]["review_round"], 2)

      summary = store.load().summary_dict()
      self.assertTrue(summary["planApproved"])
      self.assertEqual(summary["planSha256"], sha)
      self.assertEqual(
          summary["authorizedGovernanceFiles"],
          ["lib/approval_state.py", "lib/gates/state_machine.py"],
      )
      self.assertTrue(summary["reviewApproved"])
      self.assertEqual(summary["reviewRound"], 2)
      self.assertEqual(summary["lockedTreeSha"], tree)

      # Clearing review preserves plan approval
      cleared_rev = store.clear_review_approval()
      self.assertTrue(cleared_rev.has_plan_approval())
      self.assertFalse(cleared_rev.has_review_approval())
      self.assertTrue(store.exists())

      # Clearing all removes approvals.json
      self.assertTrue(store.clear_all())
      self.assertFalse(store.exists())
      self.assertFalse(store.clear_all())

  def test_store_fails_closed_on_corrupt_non_utf8_or_non_dict_json(self) -> None:
    """Failure-injection test ensuring corrupt approvals.json returns empty ApprovalState."""
    with tempfile.TemporaryDirectory() as state_dir:
      store = ApprovalStateStore(state_dir)
      for bad_bytes in (b"{broken", b"[]", b"\xff\xfe\xfd", b'{"plan": 42}'):
        with self.subTest(payload=bad_bytes):
          with open(store.path, "wb") as fh:
            fh.write(bad_bytes)
          loaded = store.load()
          self.assertFalse(loaded.has_plan_approval())
          self.assertFalse(loaded.has_review_approval())
          self.assertTrue(loaded.is_empty())


if __name__ == "__main__":
  unittest.main()

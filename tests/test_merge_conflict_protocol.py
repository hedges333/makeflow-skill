#!/usr/bin/env python3
"""Hermetic unit and contract tests for workflow-wide merge-conflict inspection and complexity gating (GH-326)."""

import os
import re
import subprocess
import sys
import tempfile
from typing import List
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

_MODULE_HOST_LOCK_TMPDIR = None
_MODULE_HOST_LOCK_PATCH = None


def setUpModule() -> None:
  """Isolates WORKFLOW_HOST_LOCK_DIR per test module run (GH-834, SCAR-TEST-0045)."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  _MODULE_HOST_LOCK_TMPDIR = tempfile.TemporaryDirectory(
      prefix="makeflow-mcp-host-lock-"
  )
  _MODULE_HOST_LOCK_PATCH = mock.patch.dict(
      os.environ,
      {"WORKFLOW_HOST_LOCK_DIR": _MODULE_HOST_LOCK_TMPDIR.name},
      clear=False,
  )
  _MODULE_HOST_LOCK_PATCH.start()


def tearDownModule() -> None:
  """Restores WORKFLOW_HOST_LOCK_DIR and removes the ephemeral lock directory."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  if _MODULE_HOST_LOCK_PATCH is not None:
    _MODULE_HOST_LOCK_PATCH.stop()
    _MODULE_HOST_LOCK_PATCH = None
  if _MODULE_HOST_LOCK_TMPDIR is not None:
    _MODULE_HOST_LOCK_TMPDIR.cleanup()
    _MODULE_HOST_LOCK_TMPDIR = None

import lib.gates.main_sync as main_sync_mod
import lib.gates.state_machine as state_machine_mod
import lib.gates.trial_merge as trial_merge_mod

_AUTONOMOUS_REBASE_RE = re.compile(
    r"(?i)\bstop at once\.\s*rebase\b|\bautonomously\s+rebase\b|\brebase\s+onto\s+`?origin/main`?\b"
)


def _assert_uniform_conflict_reflex(
    test_case: unittest.TestCase,
    reflex: str,
    *,
    expected_git_cmd: str,
    expect_semantic_detail: bool = False,
) -> None:
  """Asserts that a runtime conflict reflex contains every GH-326 sequence clause."""
  lower = reflex.lower()
  required_substrings = (
      "without altering git state",
      "scar-git-0025",
      "git log --oneline --stat head..",
      "conflicting hunks",
      "trivial/mechanical",
      "complex/semantic",
      "trade-offs",
      "conflict-resolution plan",
      "20_plan.md",
      "target 20",
      "tdd-worker",
      expected_git_cmd.lower(),
      "verify-regression",
      "approved_tree.txt",
      "scar-git-0023",
      "make test-static",
      "target 40 adversarial review",
      "adversarial-critic",
      "skills/makeflow/references/04_six_pillars_adversarial_review.md",
      "scar-proc-0105",
  )
  for token in required_substrings:
    test_case.assertIn(token, lower, f"Missing '{token}' in reflex: {reflex}")
  if expect_semantic_detail:
    test_case.assertIn("failing trial-merge test output", lower)


def _read_repo_file(rel_path: str) -> str:
  """Reads a UTF-8 repository file relative to REPO_ROOT."""
  full_path = os.path.join(REPO_ROOT, rel_path)
  with open(full_path, "r", encoding="utf-8") as handle:
    return handle.read()


def _extract_required_match(
    text: str, pattern: str, label: str, *, flags: int = re.MULTILINE | re.DOTALL
) -> str:
  """Extracts a scoped governance section or returns empty string when absent."""
  match = re.search(pattern, text, flags)
  if match is None:
    return ""
  return match.group(0)


def extract_clean_commit_conflict_section(text: str) -> str:
  """Extracts Section 1 (including 1.1) from 06_clean_commit_and_pr.md."""
  return _extract_required_match(
      text,
      r"^##\s+1\.\s+Pre-Push Merge Check.*?(?=^##\s+2\b|\Z)",
      "06_clean_commit_and_pr.md Section 1",
  )


def extract_skill_conflict_section(text: str) -> str:
  """Extracts the workflow-wide conflict protocol bullet from SKILL.md."""
  return _extract_required_match(
      text,
      r"(?m)^\d+\.\s+Workflow-wide conflict protocol[^\n]*$",
      "skills/makeflow/SKILL.md conflict protocol bullet",
      flags=re.MULTILINE,
  )


def extract_agents_section_1_10(text: str) -> str:
  """Extracts Section 1.10 from rules/AGENTS.md."""
  return _extract_required_match(
      text,
      r"^###\s+1\.10\b.*?(?=^###\s+1\.11\b|^##\s+2\b|\Z)",
      "rules/AGENTS.md Section 1.10",
  )


def extract_scar_section(text: str, scar_id: str) -> str:
  """Extracts a single ### SCAR-* section from a scar spoke file."""
  return _extract_required_match(
      text,
      rf"^###\s+{re.escape(scar_id)}\b.*?(?=^###\s+SCAR-|\Z)",
      scar_id,
  )


def extract_usage_conflict_section(text: str) -> str:
  """Extracts the Target 60 conflict bullet from docs/usage.md."""
  return _extract_required_match(
      text,
      r"(?m)^-\s+\*\*Target 60 \(`push`\)\*\*:[^\n]*$",
      "docs/usage.md Target 60 bullet",
      flags=re.MULTILINE,
  )


def extract_adapter_conflict_rule(text: str) -> str:
  """Extracts the workflow-wide merge-conflict rule from a cross-agent adapter."""
  return _extract_required_match(
      text,
      r"(?m)^(?:\d+\.|-)\s+On upstream merge or rebase conflicts[^\n]*$",
      "adapter conflict rule",
      flags=re.MULTILINE,
  )


def extract_phase_manual_conflict_section(rel_path: str, text: str) -> str:
  """Extracts the conflict-protocol section or paragraph for a phase manual."""
  if rel_path.endswith("03_tdd_and_code_quality.md"):
    return _extract_required_match(
        text,
        r"^##\s+5\.\s+Upstream Merge-Conflict Protocol.*?(?=^##\s+\d+\.|\Z)",
        rel_path,
    )
  if rel_path.endswith("04_six_pillars_adversarial_review.md"):
    return _extract_required_match(
        text,
        r"(?m)^If upstream `origin/main` introduces merge conflicts at Target 40[^\n]*$",
        rel_path,
        flags=re.MULTILINE,
    )
  if rel_path.endswith("05_pre_commit_hygiene.md"):
    return _extract_required_match(
        text,
        r"(?m)^8\.\s+If upstream `origin/main` introduces merge conflicts at Target 50[^\n]*$",
        rel_path,
        flags=re.MULTILINE,
    )
  if rel_path.endswith("07_ci_and_bot_triage.md"):
    return _extract_required_match(
        text,
        r"If textual or semantic conflicts occur at Target 70[^\n]*",
        rel_path,
        flags=re.MULTILINE,
    )
  if rel_path.endswith("08_subagent_orchestration.md"):
    return _extract_required_match(
        text,
        r"On any merge conflict \(`SCAR-GIT-0020`\)[^\n]*",
        rel_path,
        flags=re.MULTILINE,
    )
  raise ValueError(f"Unsupported phase manual path: {rel_path}")


def validate_canonical_conflict_manual(text: str) -> List[str]:
  """Validates skills/makeflow/references/06_clean_commit_and_pr.md conflict protocol."""
  section = extract_clean_commit_conflict_section(text)
  if not section:
    return ["06_clean_commit_and_pr.md missing Section 1 Pre-Push Merge Check"]
  errors: List[str] = []
  lower = section.lower()
  required = (
      ("git log --oneline --stat", "document upstream commit summary inspection"),
      ("conflicting hunks", "document conflicting hunk inspection"),
      ("trivial", "define trivial/mechanical conflict tier"),
      ("mechanical", "define trivial/mechanical conflict tier"),
      ("complex", "define complex/semantic conflict tier"),
      ("semantic", "define complex/semantic conflict tier"),
      ("trade-offs", "require reporting affected hunks and trade-offs"),
      ("conflict-resolution plan", "require prompting for a conflict-resolution plan"),
      ("20_plan.md", "allow revising 20_plan.md at Target 20 for complex conflicts"),
      ("tdd-worker", "require inspection and complexity-gating before dispatching tdd-worker"),
      ("verify-regression", "require verify-regression after conflict resolution"),
      ("approved_tree.txt", "require re-locking approved_tree.txt"),
      ("scar-git-0023", "cite SCAR-GIT-0023 on Merkle tree re-lock"),
      ("make test-static", "require make test-static before re-audit"),
      ("adversarial-critic", "require Target 40 adversarial-critic re-audit"),
      (
          "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          "preserve explicit Six Pillars manual path",
      ),
      ("scar-proc-0105", "cite SCAR-PROC-0105"),
      ("scar-git-0025", "cite SCAR-GIT-0025"),
      ("scar-git-0018", "preserve SCAR-GIT-0018 open-PR merge rule"),
  )
  for token, desc in required:
    if token not in lower:
      errors.append(f"06_clean_commit_and_pr.md must {desc} (missing '{token}')")
  for target_label in (
      "target 30",
      "target 40",
      "target 45",
      "target 50",
      "target 60",
      "target 70",
      "target 75",
      "target 80",
  ):
    if target_label not in lower:
      errors.append(
          f"06_clean_commit_and_pr.md must document workflow-wide coverage including {target_label}"
      )
  if _AUTONOMOUS_REBASE_RE.search(section):
    errors.append("06_clean_commit_and_pr.md must not command autonomous rebase")
  return errors


def validate_governance_conflict_summary(section_text: str, label: str) -> List[str]:
  """Validates a scoped workflow-wide conflict summary section against GH-326 invariants."""
  if not section_text.strip():
    return [f"{label} missing workflow-wide conflict protocol section"]
  errors: List[str] = []
  lower = section_text.lower()
  required = (
      ("conflicting hunks", "require inspecting conflicting hunks"),
      ("trivial", "define trivial/mechanical conflict tier"),
      ("mechanical", "define trivial/mechanical conflict tier"),
      ("complex", "define complex/semantic conflict tier"),
      ("semantic", "define complex/semantic conflict tier"),
      ("conflict-resolution plan", "require complex-conflict planning prompt"),
      ("20_plan.md", "reference 20_plan.md revision option on complex conflicts"),
      ("scar-git-0025", "require SCAR-GIT-0025 operator approval without altering Git state"),
      ("verify-regression", "require verify-regression after conflict resolution"),
      ("approved_tree.txt", "require re-locking approved_tree.txt"),
      ("scar-git-0023", "cite SCAR-GIT-0023"),
      ("adversarial-critic", "require adversarial-critic re-audit"),
      ("target 40", "require Target 40 re-audit"),
  )
  for token, desc in required:
    if token not in lower:
      errors.append(f"{label} must {desc} (missing '{token}')")
  if not any(
      phrase in lower
      for phrase in (
          "any target",
          "any workflow target",
          "all targets",
          "target 30 through target 80",
          "`target 30` through `target 80`",
      )
  ):
    errors.append(
        f"{label} must explicitly state workflow-wide target scope"
    )
  if _AUTONOMOUS_REBASE_RE.search(section_text):
    errors.append(f"{label} must not command autonomous rebase")
  return errors


def validate_phase_manual_conflict_alignment(section_text: str, label: str) -> List[str]:
  """Validates a phase manual's extracted conflict section against GH-326 invariants."""
  if not section_text.strip():
    return [f"{label} missing merge-conflict protocol section"]
  errors: List[str] = []
  lower = section_text.lower()
  required = (
      ("scar-git-0020", "cite SCAR-GIT-0020"),
      ("scar-git-0025", "cite SCAR-GIT-0025 without altering Git state"),
      ("conflicting hunks", "require inspecting conflicting hunks"),
      ("trivial", "mention trivial/mechanical tier"),
      ("mechanical", "mention trivial/mechanical tier"),
      ("complex", "mention complex/semantic tier"),
      ("semantic", "mention complex/semantic tier"),
      ("conflict-resolution plan", "mention complex-conflict planning prompt"),
      ("20_plan.md", "mention 20_plan.md revision option"),
      ("verify-regression", "mention verify-regression"),
      ("approved_tree.txt", "mention approved_tree.txt re-lock"),
      ("scar-git-0023", "cite SCAR-GIT-0023"),
      ("target 40", "mention Target 40 re-audit"),
      ("adversarial-critic", "mention adversarial-critic re-audit"),
  )
  for token, desc in required:
    if token not in lower:
      errors.append(f"{label} must {desc} (missing '{token}')")
  if _AUTONOMOUS_REBASE_RE.search(section_text):
    errors.append(f"{label} must not command autonomous rebase")
  return errors


class TestRuntimeConflictReflexAlignment(unittest.TestCase):
  """Tests uniform SCAR-GIT-0020 / GH-326 conflict reflexes across all workflow gates."""

  def test_format_upstream_conflict_reflex_modes_boundaries_and_validation(
      self,
  ) -> None:
    """format_upstream_conflict_reflex renders consistent reflexes, sanitizes boundaries, and rejects invalid modes."""
    self.assertTrue(hasattr(main_sync_mod, "format_upstream_conflict_reflex"))
    fmt = main_sync_mod.format_upstream_conflict_reflex

    pre_pr = fmt(
        "origin/main",
        ["lib/gates/state_machine.py", "lib/config/loader.py"],
        integration_mode="rebase",
        conflict_kind="textual",
    )
    _assert_uniform_conflict_reflex(
        self, pre_pr, expected_git_cmd="git rebase origin/main"
    )
    self.assertIn("lib/gates/state_machine.py", pre_pr)
    self.assertIn("lib/config/loader.py", pre_pr)

    open_pr_textual = fmt(
        "origin/main",
        ["lib/gates/main_sync.py"],
        integration_mode="merge",
        conflict_kind="textual",
    )
    _assert_uniform_conflict_reflex(
        self,
        open_pr_textual,
        expected_git_cmd="git fetch origin main && git merge origin/main",
    )
    self.assertIn("lib/gates/main_sync.py", open_pr_textual)

    open_pr_semantic = fmt(
        "origin/master",
        [],
        integration_mode="merge",
        conflict_kind="semantic",
    )
    _assert_uniform_conflict_reflex(
        self,
        open_pr_semantic,
        expected_git_cmd="git fetch origin master && git merge origin/master",
        expect_semantic_detail=True,
    )

    # Boundary inputs: blank upstream_ref falls back to origin/main; blank files are ignored.
    blank_ref = fmt(
        "   ",
        ["", "   ", "\t"],
        integration_mode="rebase",
        conflict_kind="textual",
    )
    _assert_uniform_conflict_reflex(
        self, blank_ref, expected_git_cmd="git rebase origin/main"
    )
    self.assertNotIn("()", blank_ref)
    self.assertIn("HEAD..origin/main", blank_ref)

    with self.assertRaises(ValueError):
      fmt("origin/main", [], integration_mode="force_push")
    with self.assertRaises(ValueError):
      fmt("origin/main", [], conflict_kind="unknown")

  def test_evaluate_main_sync_gate_conflict_uses_uniform_reflex(self) -> None:
    """evaluate_main_sync_gate emits the uniform inspection and complexity-gating reflex."""
    decision = main_sync_mod.evaluate_main_sync_gate({
        "status": "CONFLICT",
        "upstream_ref": "origin/main",
        "behind_count": 4,
        "conflicting_files": ["lib/gates/state_machine.py", "lib/config/loader.py"],
    })
    self.assertFalse(decision.ok)
    self.assertIsNotNone(decision.failure)
    self.assertEqual(decision.failure.scar_id, "GIT-0020")
    self.assertEqual(decision.failure.code, "UPSTREAM_MAIN_CONFLICT")
    _assert_uniform_conflict_reflex(
        self,
        decision.failure.reflex,
        expected_git_cmd="git rebase origin/main",
    )

  def test_state_machine_upstream_conflict_reflex_consistent_across_targets(
      self,
  ) -> None:
    """advance_workflow_target_outcome applies the same inspection and re-audit sequence across T30..T80."""
    sync_payload = {
        "status": "CONFLICT",
        "upstream_ref": "origin/main",
        "behind_count": 3,
        "conflicting_files": ["lib/gates/state_machine.py"],
    }
    cases = [
        ("T30", "T40", {}, "git rebase origin/main"),
        ("T40", "T45", {"blockersCount": 0}, "git rebase origin/main"),
        ("T45", "T50", {"humanReviewApproved": True}, "git rebase origin/main"),
        ("T50", "T60", {"humanCommitApproved": True}, "git rebase origin/main"),
        (
            "T60",
            "T70",
            {"humanPushApproved": True},
            "git fetch origin main && git merge origin/main",
        ),
        (
            "T70",
            "T75",
            {},
            "git fetch origin main && git merge origin/main",
        ),
        (
            "T75",
            "T80",
            {"humanLandingApproved": True},
            "git fetch origin main && git merge origin/main",
        ),
    ]
    with tempfile.TemporaryDirectory() as tmp:
      with mock.patch(
          "lib.gates.state_machine.inspect_main_sync", return_value=sync_payload
      ):
        for current, next_t, extra_ev, expected_cmd in cases:
          with self.subTest(transition=f"{current}->{next_t}"):
            ev = {"skipMainFetch": True, **extra_ev}
            outcome = state_machine_mod.advance_workflow_target_outcome(
                current,
                next_t,
                evidence=ev,
                workspace_dir=tmp,
            )
            self.assertFalse(outcome.ok)
            self.assertIsNotNone(outcome.failure)
            self.assertEqual(outcome.failure.scar_id, "GIT-0020")
            self.assertEqual(outcome.failure.code, "UPSTREAM_MAIN_CONFLICT")
            _assert_uniform_conflict_reflex(
                self,
                outcome.failure.reflex,
                expected_git_cmd=expected_cmd,
            )

  def test_trial_merge_textual_conflict_uses_uniform_reflex(self) -> None:
    """run_trial_merge_verification emits the uniform open-PR conflict sequence on textual CONFLICT."""
    with tempfile.TemporaryDirectory() as tmp:
      decision = trial_merge_mod.run_trial_merge_verification(
          tmp,
          no_fetch=True,
          sync={
              "status": "CONFLICT",
              "upstream_ref": "origin/main",
              "behind_count": 2,
              "head_sha": "a" * 40,
              "upstream_sha": "b" * 40,
              "conflicting_files": ["lib/gates/main_sync.py"],
          },
      )
    self.assertFalse(decision.ok)
    self.assertIsNotNone(decision.failure)
    self.assertEqual(decision.failure.scar_id, "GIT-0020")
    self.assertEqual(decision.failure.code, "UPSTREAM_MAIN_CONFLICT")
    _assert_uniform_conflict_reflex(
        self,
        decision.failure.reflex,
        expected_git_cmd="git fetch origin main && git merge origin/main",
    )

  def test_trial_merge_worktree_merge_failure_uses_uniform_reflex(self) -> None:
    """run_trial_merge_verification emits the uniform reflex when git merge fails inside the worktree."""
    behind_clean_sync = {
        "status": "BEHIND_CLEAN",
        "upstream_ref": "origin/main",
        "behind_count": 2,
        "head_sha": "a" * 40,
        "upstream_sha": "b" * 40,
        "conflicting_files": [],
    }

    def _fake_git(cwd, *git_args, **kwargs):
      if "worktree" in git_args and "add" in git_args:
        wt_path = git_args[git_args.index("--detach") + 1]
        os.makedirs(wt_path, exist_ok=True)
        return subprocess.CompletedProcess(git_args, 0, stdout="", stderr="")
      if "merge" in git_args and "--no-edit" in git_args:
        return subprocess.CompletedProcess(
            git_args, 1, stdout="", stderr="CONFLICT (content): Merge conflict"
        )
      return subprocess.CompletedProcess(git_args, 0, stdout="", stderr="")

    with tempfile.TemporaryDirectory() as tmp:
      with mock.patch.object(trial_merge_mod, "_run_repo_git", side_effect=_fake_git):
        decision = trial_merge_mod.run_trial_merge_verification(
            tmp,
            explicit_cmd="python3 -m unittest",
            no_fetch=True,
            sync=behind_clean_sync,
        )
    self.assertFalse(decision.ok)
    self.assertEqual(decision.status, "WORKTREE_ERROR")
    self.assertIsNotNone(decision.failure)
    self.assertEqual(decision.failure.scar_id, "GIT-0018")
    self.assertEqual(decision.failure.code, "TRIAL_MERGE_WORKTREE_ERROR")
    _assert_uniform_conflict_reflex(
        self,
        decision.failure.reflex,
        expected_git_cmd="git fetch origin main && git merge origin/main",
    )

  def test_trial_merge_missing_subproject_divergence_uses_uniform_reflex(
      self,
  ) -> None:
    """run_trial_merge_verification emits the uniform semantic reflex when a subproject disappears after merge."""
    behind_clean_sync = {
        "status": "BEHIND_CLEAN",
        "upstream_ref": "origin/main",
        "behind_count": 1,
        "head_sha": "a" * 40,
        "upstream_sha": "b" * 40,
        "conflicting_files": [],
    }

    def _fake_git(cwd, *git_args, **kwargs):
      if "worktree" in git_args and "add" in git_args:
        wt_path = git_args[git_args.index("--detach") + 1]
        os.makedirs(wt_path, exist_ok=True)
        return subprocess.CompletedProcess(git_args, 0, stdout="", stderr="")
      return subprocess.CompletedProcess(git_args, 0, stdout="", stderr="")

    with tempfile.TemporaryDirectory() as tmp:
      os.makedirs(os.path.join(tmp, "subpkg"), exist_ok=True)
      with mock.patch.object(trial_merge_mod, "_run_repo_git", side_effect=_fake_git):
        decision = trial_merge_mod.run_trial_merge_verification(
            tmp,
            explicit_cmd="python3 -m unittest",
            subproject="subpkg",
            no_fetch=True,
            sync=behind_clean_sync,
        )
    self.assertFalse(decision.ok)
    self.assertEqual(decision.status, "WORKTREE_ERROR")
    self.assertIsNotNone(decision.failure)
    self.assertEqual(decision.failure.scar_id, "GIT-0018")
    self.assertEqual(decision.failure.code, "TRIAL_MERGE_WORKTREE_ERROR")
    _assert_uniform_conflict_reflex(
        self,
        decision.failure.reflex,
        expected_git_cmd="git fetch origin main && git merge origin/main",
        expect_semantic_detail=True,
    )

  def test_trial_merge_semantic_conflict_uses_uniform_reflex(self) -> None:
    """run_trial_merge_verification emits the uniform semantic reflex when combined-tree tests fail."""
    behind_clean_sync = {
        "status": "BEHIND_CLEAN",
        "upstream_ref": "origin/main",
        "behind_count": 1,
        "head_sha": "a" * 40,
        "upstream_sha": "b" * 40,
        "conflicting_files": [],
    }

    def _fake_git(cwd, *git_args, **kwargs):
      if "worktree" in git_args and "add" in git_args:
        wt_path = git_args[git_args.index("--detach") + 1]
        os.makedirs(wt_path, exist_ok=True)
        return subprocess.CompletedProcess(git_args, 0, stdout="", stderr="")
      return subprocess.CompletedProcess(git_args, 0, stdout="", stderr="")

    failed_proc = subprocess.CompletedProcess(
        ["python3"], 1, stdout="", stderr="AssertionError: contract changed"
    )
    with tempfile.TemporaryDirectory() as tmp:
      with (
          mock.patch.object(trial_merge_mod, "_run_repo_git", side_effect=_fake_git),
          mock.patch.object(
              trial_merge_mod,
              "_run_regression_shell",
              return_value=(failed_proc, ""),
          ),
      ):
        decision = trial_merge_mod.run_trial_merge_verification(
            tmp,
            explicit_cmd="python3 -m unittest",
            no_fetch=True,
            sync=behind_clean_sync,
        )
    self.assertFalse(decision.ok)
    self.assertEqual(decision.status, "SEMANTIC_CONFLICT")
    self.assertIsNotNone(decision.failure)
    self.assertEqual(decision.failure.scar_id, "GIT-0018")
    self.assertEqual(decision.failure.code, "TRIAL_MERGE_SEMANTIC_CONFLICT")
    _assert_uniform_conflict_reflex(
        self,
        decision.failure.reflex,
        expected_git_cmd="git fetch origin main && git merge origin/main",
        expect_semantic_detail=True,
    )


class TestCoreGovernanceConflictContracts(unittest.TestCase):
  """Scoped contract and full-file negative-falsification tests for core manuals and SCAR-GIT-0020/23."""

  def test_clean_commit_manual_documents_workflow_wide_conflict_sequence(
      self,
  ) -> None:
    """06_clean_commit_and_pr.md Section 1 defines the complete workflow-wide conflict sequence."""
    text = _read_repo_file("skills/makeflow/references/06_clean_commit_and_pr.md")
    self.assertEqual(validate_canonical_conflict_manual(text), [])

  def test_skill_agents_scars_and_usage_align_on_conflict_sequence(self) -> None:
    """Scoped conflict sections in SKILL.md, AGENTS.md 1.10, SCAR-GIT-0020/23, and docs/usage.md align."""
    skill_section = extract_skill_conflict_section(
        _read_repo_file("skills/makeflow/SKILL.md")
    )
    self.assertEqual(
        validate_governance_conflict_summary(
            skill_section, "skills/makeflow/SKILL.md"
        ),
        [],
    )

    agents_section = extract_agents_section_1_10(
        _read_repo_file("rules/AGENTS.md")
    )
    self.assertEqual(
        validate_governance_conflict_summary(
            agents_section, "rules/AGENTS.md Section 1.10"
        ),
        [],
    )

    scar_text = _read_repo_file("skills/makeflow/references/scars/git_and_shell.md")
    self.assertIn(
        "| `SCAR-GIT-0020` | Pre-Push Merge Check and Workflow-Wide Conflict Inspection |",
        scar_text,
        "SCAR-GIT-0020 summary table row must match its section heading",
    )
    sec20 = extract_scar_section(scar_text, "SCAR-GIT-0020")
    self.assertEqual(
        validate_governance_conflict_summary(sec20, "SCAR-GIT-0020"),
        [],
    )
    sec23 = extract_scar_section(scar_text, "SCAR-GIT-0023").lower()
    self.assertIn("verify-regression", sec23)
    self.assertTrue(
        any(
            tok in sec23
            for tok in ("any target", "any workflow target", "all targets")
        ),
        "SCAR-GIT-0023 must apply Merkle tree re-lock and re-audit at any workflow target",
    )

    usage_section = extract_usage_conflict_section(
        _read_repo_file("docs/usage.md")
    )
    self.assertEqual(
        validate_governance_conflict_summary(usage_section, "docs/usage.md"),
        [],
    )

  def test_related_phase_manuals_align_with_conflict_protocol(self) -> None:
    """Scoped conflict sections in phase manuals 03, 04, 05, 07, and 08 align with GH-326."""
    manuals = (
        "skills/makeflow/references/03_tdd_and_code_quality.md",
        "skills/makeflow/references/04_six_pillars_adversarial_review.md",
        "skills/makeflow/references/05_pre_commit_hygiene.md",
        "skills/makeflow/references/07_ci_and_bot_triage.md",
        "skills/makeflow/references/08_subagent_orchestration.md",
    )
    for rel_path in manuals:
      with self.subTest(manual=rel_path):
        section = extract_phase_manual_conflict_section(
            rel_path, _read_repo_file(rel_path)
        )
        self.assertEqual(
            validate_phase_manual_conflict_alignment(section, rel_path),
            [],
        )

  def test_full_file_negative_falsification_catches_stripped_and_autonomous_rebase_prose(
      self,
  ) -> None:
    """Mutating real full governance files or injecting autonomous rebase fails all three validators."""
    # 1. Stripping the conflict bullet from full SKILL.md fails (cannot pass via unrelated words).
    full_skill = _read_repo_file("skills/makeflow/SKILL.md")
    skill_bullet = extract_skill_conflict_section(full_skill)
    self.assertTrue(skill_bullet)
    stripped_skill = full_skill.replace(skill_bullet, "")
    self.assertTrue(
        validate_governance_conflict_summary(
            extract_skill_conflict_section(stripped_skill), "mutated-SKILL.md"
        )
    )

    # 2. Replacing the GH-326 paragraph in full 08_subagent_orchestration.md with an autonomous rebase fails.
    full_orch = _read_repo_file("skills/makeflow/references/08_subagent_orchestration.md")
    orch_section = extract_phase_manual_conflict_section(
        "skills/makeflow/references/08_subagent_orchestration.md", full_orch
    )
    self.assertTrue(orch_section)
    broken_orch = full_orch.replace(
        orch_section,
        "On any merge conflict (`SCAR-GIT-0020`), check hunks and verify-regression, then autonomously rebase.",
    )
    broken_orch_errs = validate_phase_manual_conflict_alignment(
        extract_phase_manual_conflict_section(
            "skills/makeflow/references/08_subagent_orchestration.md", broken_orch
        ),
        "mutated-08",
    )
    self.assertTrue(
        any("autonomous rebase" in err for err in broken_orch_errs),
        f"Expected autonomous rebase rejection, got: {broken_orch_errs}",
    )

    # 3. Injecting autonomous rebase into full 06_clean_commit_and_pr.md fails validate_canonical_conflict_manual.
    full_06 = _read_repo_file("skills/makeflow/references/06_clean_commit_and_pr.md")
    mutated_06 = full_06.replace(
        "Never push a branch that conflicts with the remote default branch.",
        "Stop at once. Rebase onto `origin/main` immediately.",
    )
    mutated_06_errs = validate_canonical_conflict_manual(mutated_06)
    self.assertTrue(
        any("autonomous rebase" in err for err in mutated_06_errs),
        f"Expected autonomous rebase rejection in 06 manual, got: {mutated_06_errs}",
    )

    # 4. Injecting autonomous rebase into AGENTS.md Section 1.10 fails validate_governance_conflict_summary.
    full_agents = _read_repo_file("rules/AGENTS.md")
    sec_1_10 = extract_agents_section_1_10(full_agents)
    mutated_agents_sec = sec_1_10 + "\nAutonomously rebase whenever conflicts appear.\n"
    mutated_agents_errs = validate_governance_conflict_summary(
        mutated_agents_sec, "mutated-AGENTS-1.10"
    )
    self.assertTrue(
        any("autonomous rebase" in err for err in mutated_agents_errs),
        f"Expected autonomous rebase rejection in AGENTS 1.10, got: {mutated_agents_errs}",
    )


class TestCrossAgentAdapterConflictContracts(unittest.TestCase):
  """Scoped contract and full-file negative-falsification tests for all five cross-agent adapters."""

  ADAPTERS = (
      "CLAUDE.md",
      ".cursorrules",
      ".cursor/rules/makeflow.mdc",
      ".github/copilot-instructions.md",
      "adapters/chatgpt/instructions.md",
  )

  def test_all_cross_agent_adapters_encode_workflow_wide_conflict_sequence(
      self,
  ) -> None:
    """Every cross-agent adapter encodes the workflow-wide conflict rule inside its dedicated conflict rule."""
    for rel_path in self.ADAPTERS:
      with self.subTest(adapter=rel_path):
        rule_text = extract_adapter_conflict_rule(_read_repo_file(rel_path))
        self.assertEqual(
            validate_governance_conflict_summary(rule_text, rel_path),
            [],
        )

  def test_adapter_full_file_negative_falsification_catches_omissions(self) -> None:
    """Stripping the conflict rule from full CLAUDE.md or omitting planning prompts fails validation."""
    full_claude = _read_repo_file("CLAUDE.md")
    conflict_rule = extract_adapter_conflict_rule(full_claude)
    self.assertTrue(conflict_rule)
    stripped_claude = full_claude.replace(conflict_rule, "")
    self.assertTrue(
        validate_governance_conflict_summary(
            extract_adapter_conflict_rule(stripped_claude), "mutated-CLAUDE.md"
        )
    )

    missing_plan_prompt = (
        "On upstream merge or rebase conflicts at any workflow target (Target 30 through Target 80), "
        "stop without altering Git state (SCAR-GIT-0025), inspect conflicting hunks, classify trivial/mechanical "
        "vs complex/semantic conflicts, run verify-regression, re-lock approved_tree.txt (SCAR-GIT-0023), "
        "and re-run Target 40 adversarial-critic."
    )
    errs = validate_governance_conflict_summary(
        missing_plan_prompt, "synthetic-adapter"
    )
    self.assertTrue(
        any("planning prompt" in err for err in errs),
        f"Expected missing planning prompt error, got: {errs}",
    )


if __name__ == "__main__":
  unittest.main()

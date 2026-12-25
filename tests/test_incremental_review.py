#!/usr/bin/env python3
"""Hermetic unit tests for incremental tree-SHA delta auditing (GH-661).

Verifies review.incrementalReaudit and review.incrementalMaxDeltaRatio config
cascade and sanity envelopes, per-round baseline persistence and ephemeral Git
tree ref pinning/cleanup, deterministic T30 -> T40 eligibility and all six
fail-closed fallbacks, critic_review auditScope validation/rendering, and
orthogonality with review.skipCriticReauditForNboOnly.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.active_state import (
    INTERNAL_STATE_JSON_FILES,
    ActiveStateStore,
    ActiveTargetState,
    is_state_card_filename,
    list_state_card_files,
)
from lib.approval_state import ApprovalStateStore, compute_file_sha256
from lib.config import (
    DEFAULT_WORKFLOW_CONFIG,
    PathContext,
    WorkflowConfigLoader,
    _apply_review_env_overrides,
    _normalize_review_config,
    is_ticket_active,
    load_default_config,
)
from lib.gates.intake_gates import cleanup_tdd_receipt
from lib.gates.review_promotion import (
    promote_review_round,
    validate_critic_review_text,
)
from lib.gates.state_machine import (
    _finalize_completed_ticket,
    advance_workflow_target_outcome,
)
from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
from lib.guards.pre_tool_guard import (
    GOVERNANCE_FILE_RELPATHS,
    STATE_GOVERNANCE_RELPATHS,
)
from lib.guards.regression_gate import compute_working_tree_hash
from lib.report_renderers import render_critic_review_markdown
from lib.state_reports import StateReportStore, validate_critic_review_payload
from mcp.server import _summarize_canonical_reports


def _git_env() -> dict:
  """Returns an isolated Git environment for hermetic temporary repos."""
  env = dict(os.environ)
  env["GIT_CONFIG_GLOBAL"] = "/dev/null"
  env["GIT_CONFIG_NOSYSTEM"] = "1"
  env["GIT_AUTHOR_NAME"] = "Test Author"
  env["GIT_AUTHOR_EMAIL"] = "test@example.com"
  env["GIT_COMMITTER_NAME"] = "Test Author"
  env["GIT_COMMITTER_EMAIL"] = "test@example.com"
  return env


def _run_git(repo_root: str, *args: str) -> subprocess.CompletedProcess:
  """Runs a Git command inside a temporary test repository."""
  return subprocess.run(
      ["git", "-C", repo_root, *args],
      capture_output=True,
      text=True,
      check=False,
      env=_git_env(),
  )


def _init_temp_git_repo(tmpdir: str, files: dict) -> tuple:
  """Initializes a hermetic Git repository with an initial commit."""
  repo = os.path.join(tmpdir, "repo")
  os.makedirs(repo, exist_ok=True)
  _run_git(repo, "init", "-b", "main")
  _run_git(repo, "config", "user.name", "Test Author")
  _run_git(repo, "config", "user.email", "test@example.com")
  for rel, content in files.items():
    full = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    mode = "wb" if isinstance(content, bytes) else "w"
    kwargs = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
    with open(full, mode, **kwargs) as fh:
      fh.write(content)
  _run_git(repo, "add", "-A")
  _run_git(repo, "commit", "-m", "chore: initial commit")
  head_sha = _run_git(repo, "rev-parse", "HEAD").stdout.strip()
  state_dir = os.path.join(repo, ".workflow", "state")
  os.makedirs(state_dir, exist_ok=True)
  with open(
      os.path.join(repo, ".git", "info", "exclude"), "a", encoding="utf-8"
  ) as fh:
    fh.write("\n.workflow/state/\n.workflow/archive/\n")
  return repo, state_dir, head_sha


def _sample_critic_payload(
    round_num: int = 1,
    verdict: str = "REJECTED",
    blocker_ids: tuple = ("BLOCKER-1",),
    nbo_ids: tuple = ("NBO-1",),
) -> dict:
  """Builds a valid canonical Target 40 critic_review JSON payload."""
  blockers = [
      {
          "id": bid,
          "pillar": "Verification",
          "location": "src/app.py:10",
          "wound": "Missing validation check on boundary input.",
          "trap": "Assumed callers always pass positive integers.",
          "diagnostic_invariant": "Reject non-positive inputs fail-closed.",
      }
      for bid in blocker_ids
  ]
  nbos = [
      {
          "id": nid,
          "pillar": "Architecture",
          "location": "src/app.py:20",
          "relationship": "Somewhat related",
          "disposition": "Skip",
          "summary": "Helper name could be more descriptive.",
          "recommended_action": "Skip renaming in this ticket to keep diff small.",
      }
      for nid in nbo_ids
  ]
  return {
      "round": round_num,
      "verdict": verdict,
      "pillars": {
          "intent": "Changes match the ticket scope and documentation rules cleanly.",
          "verification": "Hermetic unit tests exercise boundary and error cases.",
          "architecture": "Modules keep cohesive boundaries and clean dependencies.",
          "blast_radius": "Sibling callers remain unaffected by this localized update.",
          "reviewer_defense": "Trade-offs stay narrow and prose follows Simple English.",
          "immune_defenses": "Inputs validate fail-closed and resources clean up safely.",
      },
      "blockers": blockers,
      "non_blocking_observations": nbos,
  }


class TestIncrementalReviewConfig(unittest.TestCase):
  """Tests review.incrementalReaudit and review.incrementalMaxDeltaRatio config (GH-661)."""

  def test_defaults_exist_in_code_default_config_and_example(self) -> None:
    """Verifies canonical defaults across DEFAULT_WORKFLOW_CONFIG, default_config.json, and example."""
    self.assertIs(DEFAULT_WORKFLOW_CONFIG["review"]["incrementalReaudit"], True)
    self.assertEqual(
        DEFAULT_WORKFLOW_CONFIG["review"]["incrementalMaxDeltaRatio"], 0.5
    )

    loaded = load_default_config(plugin_root=REPO_ROOT)
    self.assertIs(loaded["review"]["incrementalReaudit"], True)
    self.assertEqual(loaded["review"]["incrementalMaxDeltaRatio"], 0.5)

    for rel_path in ("default_config.json", ".workflow/config.json.example"):
      full_path = os.path.join(REPO_ROOT, rel_path)
      with open(full_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertIs(
          data["review"]["incrementalReaudit"],
          True,
          msg=f"{rel_path} must default review.incrementalReaudit to true",
      )
      self.assertEqual(
          data["review"]["incrementalMaxDeltaRatio"],
          0.5,
          msg=f"{rel_path} must default review.incrementalMaxDeltaRatio to 0.5",
      )
      if rel_path == "default_config.json":
        comment = data["review"].get("$comment", "")
        self.assertIn("incrementalReaudit", comment, msg=rel_path)
        self.assertIn("incrementalMaxDeltaRatio", comment, msg=rel_path)
      else:
        for field_key in (
            "$comment_incrementalReaudit",
            "$comment_incrementalMaxDeltaRatio",
        ):
          field_comment = str(data["review"].get(field_key) or "")
          self.assertTrue(field_comment, msg=f"{rel_path} missing {field_key}")
          self.assertLessEqual(len(field_comment), 50, msg=rel_path)

  def test_normalizer_enforces_strict_bool_and_finite_ratio_envelope(
      self,
  ) -> None:
    """Verifies strict bool and finite (0.0, 1.0] sanity envelope normalization."""
    empty = _normalize_review_config({})
    self.assertIs(empty["incrementalReaudit"], True)
    self.assertEqual(empty["incrementalMaxDeltaRatio"], 0.5)

    self.assertIs(
        _normalize_review_config({"incrementalReaudit": False})[
            "incrementalReaudit"
        ],
        False,
    )
    for bad_bool in ("false", "0", 0, 1, None, [], {}):
      with self.subTest(bad_bool=bad_bool):
        norm = _normalize_review_config({"incrementalReaudit": bad_bool})
        self.assertIs(norm["incrementalReaudit"], True)

    for valid_ratio, expected in (
        (0.01, 0.01),
        (0.25, 0.25),
        (0.5, 0.5),
        (1, 1.0),
        (1.0, 1.0),
    ):
      with self.subTest(valid_ratio=valid_ratio):
        norm = _normalize_review_config(
            {"incrementalMaxDeltaRatio": valid_ratio}
        )
        self.assertEqual(norm["incrementalMaxDeltaRatio"], expected)
        self.assertIsInstance(norm["incrementalMaxDeltaRatio"], float)

    for bad_ratio in (
        True,
        False,
        0,
        0.0,
        -0.1,
        1.01,
        2.0,
        float("nan"),
        float("inf"),
        float("-inf"),
        "0.5",
        None,
        [],
    ):
      with self.subTest(bad_ratio=bad_ratio):
        norm = _normalize_review_config({"incrementalMaxDeltaRatio": bad_ratio})
        self.assertEqual(norm["incrementalMaxDeltaRatio"], 0.5)

  def test_cascade_across_global_local_and_env_overrides(self) -> None:
    """Verifies default -> user-global -> .workflow/config.json -> env cascade."""
    with tempfile.TemporaryDirectory() as tmpdir:
      home_dir = os.path.join(tmpdir, "home")
      ws_dir = os.path.join(tmpdir, "repo")
      global_cfg_dir = os.path.join(
          home_dir, ".gemini", "antigravity-cli", "plugin_data", "makeflow"
      )
      os.makedirs(global_cfg_dir, exist_ok=True)
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)

      global_cfg_path = os.path.join(global_cfg_dir, "config.json")
      with open(global_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "review": {
                    "incrementalReaudit": False,
                    "incrementalMaxDeltaRatio": 0.35,
                }
            },
            fh,
        )

      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=home_dir,
          plugin_root=REPO_ROOT,
      )
      loader = WorkflowConfigLoader(context=ctx, env={})
      resolved_global = loader.resolve_workflow_config()
      hook_global, _ = loader.get_workflow_config([ws_dir])
      self.assertIs(resolved_global["review"]["incrementalReaudit"], False)
      self.assertEqual(
          resolved_global["review"]["incrementalMaxDeltaRatio"], 0.35
      )
      self.assertIs(hook_global["review"]["incrementalReaudit"], False)
      self.assertEqual(hook_global["review"]["incrementalMaxDeltaRatio"], 0.35)

      local_cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "review": {
                    "incrementalReaudit": True,
                    "incrementalMaxDeltaRatio": 0.75,
                }
            },
            fh,
        )

      resolved_local = loader.resolve_workflow_config()
      hook_local, _ = loader.get_workflow_config([ws_dir])
      self.assertIs(resolved_local["review"]["incrementalReaudit"], True)
      self.assertEqual(
          resolved_local["review"]["incrementalMaxDeltaRatio"], 0.75
      )
      self.assertIs(hook_local["review"]["incrementalReaudit"], True)
      self.assertEqual(hook_local["review"]["incrementalMaxDeltaRatio"], 0.75)

      env_loader = WorkflowConfigLoader(
          context=ctx,
          env={
              "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT": "false",
              "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO": "0.2",
          },
      )
      resolved_env = env_loader.resolve_workflow_config()
      hook_env, _ = env_loader.get_workflow_config([ws_dir])
      self.assertIs(resolved_env["review"]["incrementalReaudit"], False)
      self.assertEqual(resolved_env["review"]["incrementalMaxDeltaRatio"], 0.2)
      self.assertIs(hook_env["review"]["incrementalReaudit"], False)
      self.assertEqual(hook_env["review"]["incrementalMaxDeltaRatio"], 0.2)

      bad_env_cfg = {
          "incrementalReaudit": True,
          "incrementalMaxDeltaRatio": 0.75,
      }
      applied = _apply_review_env_overrides(
          bad_env_cfg,
          env={
              "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT": "maybe",
              "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO": "nan",
          },
      )
      self.assertEqual(applied, [])
      self.assertIs(bad_env_cfg["incrementalReaudit"], True)
      self.assertEqual(bad_env_cfg["incrementalMaxDeltaRatio"], 0.75)

      for bad_ratio_env in ("0", "0.0", "-0.5", "1.5", "inf", "-inf", "abc"):
        with self.subTest(bad_ratio_env=bad_ratio_env):
          cfg_copy = {"incrementalMaxDeltaRatio": 0.6}
          res = _apply_review_env_overrides(
              cfg_copy,
              env={
                  "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO": (
                      bad_ratio_env
                  )
              },
          )
          self.assertEqual(res, [])
          self.assertEqual(cfg_copy["incrementalMaxDeltaRatio"], 0.6)


class TestReviewRoundBaselineAndRefs(unittest.TestCase):
  """Tests 40_review_rounds.json persistence, tree ref pinning, and cleanup (GH-661)."""

  def test_governance_and_harness_registration(self) -> None:
    """Verifies incremental_review.py and 40_review_rounds.json governance registration."""
    self.assertIn("lib/gates/incremental_review.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/gates/incremental_review.py", HARNESS_INTERNAL_RELPATHS)
    self.assertIn(
        ".workflow/state/40_review_rounds.json", STATE_GOVERNANCE_RELPATHS
    )
    self.assertIn("40_review_rounds.json", INTERNAL_STATE_JSON_FILES)
    self.assertFalse(is_state_card_filename("40_review_rounds.json"))

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "40_review_rounds.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump({"ticketSlug": "gh-661", "rounds": []}, fh)
      self.assertEqual(list_state_card_files(state_dir), [])
      self.assertFalse(is_ticket_active(state_dir))

  def test_promote_review_records_baseline_and_pins_ephemeral_tree_ref(
      self,
  ) -> None:
    """Verifies Round 1 promotion records baseline metadata and pins tree ref with zero commits or branches."""
    from lib.gates.incremental_review import (
        REVIEW_ROUNDS_FILENAME,
        ReviewRoundsStore,
        list_review_round_refs,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      repo, state_dir, head_sha = _init_temp_git_repo(
          tmpdir,
          {
              "src/alpha.py": "line1\nline2\nline3\n",
              "src/beta.py": "b1\nb2\n",
          },
      )
      plan_path = os.path.join(state_dir, "20_plan.md")
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write("# Plan for GH-661\n")
      expected_plan_sha = compute_file_sha256(plan_path)

      with open(
          os.path.join(repo, "src/alpha.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write("line1\nline2_changed\nline3\nline4_added\n")

      tree_sha = compute_working_tree_hash(repo)
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree_sha + "\n")
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T40",
              target_name="adversarial-review",
              previous_target="T30",
              ticket_id="GH-661",
              branch="feat/661-incremental-tree-sha-delta-audit",
              min_review_round=1,
              review_tree_sha=tree_sha,
          )
      )

      branches_before = _run_git(repo, "branch", "--list").stdout
      index_before = _run_git(repo, "status", "--porcelain").stdout

      store = StateReportStore(state_dir)
      sub = store.submit(
          "critic_review",
          _sample_critic_payload(
              round_num=1,
              verdict="REJECTED",
              blocker_ids=("BLOCKER-1", "BLOCKER-2"),
              nbo_ids=("NBO-1",),
          ),
      )
      self.assertTrue(sub.ok, msg=sub.errors)

      outcome = promote_review_round(repo, 1)
      self.assertTrue(outcome.promoted, msg=outcome.validation.errors)

      # Zero WIP commits, zero extra branches, zero HEAD or index mutations.
      self.assertEqual(
          _run_git(repo, "rev-parse", "HEAD").stdout.strip(), head_sha
      )
      self.assertEqual(_run_git(repo, "branch", "--list").stdout, branches_before)
      self.assertEqual(
          _run_git(repo, "status", "--porcelain").stdout, index_before
      )

      rounds_path = os.path.join(state_dir, REVIEW_ROUNDS_FILENAME)
      self.assertTrue(os.path.isfile(rounds_path))
      with open(rounds_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
      self.assertEqual(raw["ticketSlug"], "gh-661")
      self.assertEqual(len(raw["rounds"]), 1)
      r1 = raw["rounds"][0]
      self.assertEqual(r1["roundNumber"], 1)
      self.assertEqual(r1["treeSha"], tree_sha)
      self.assertEqual(r1["headSha"], head_sha)
      self.assertEqual(r1["planSha256"], expected_plan_sha)
      self.assertEqual(r1["diffFileCount"], 1)
      self.assertEqual(r1["diffChangedLines"], 3)
      self.assertEqual(r1["verdict"], "REJECTED")
      self.assertEqual(r1["blockerIds"], ["BLOCKER-1", "BLOCKER-2"])
      self.assertEqual(r1["nboIds"], ["NBO-1"])
      self.assertEqual(r1["refName"], "refs/makeflow/review/gh-661/round-1")

      refs = list_review_round_refs(repo, "gh-661")
      self.assertEqual(refs, ("refs/makeflow/review/gh-661/round-1",))
      pinned_sha = _run_git(
          repo, "rev-parse", "refs/makeflow/review/gh-661/round-1"
      ).stdout.strip()
      self.assertEqual(pinned_sha, tree_sha)
      obj_type = _run_git(
          repo, "cat-file", "-t", "refs/makeflow/review/gh-661/round-1"
      ).stdout.strip()
      self.assertEqual(obj_type, "tree")

      loaded = ReviewRoundsStore(state_dir).load()
      self.assertIsNotNone(loaded)
      self.assertFalse(loaded.corrupt)
      self.assertEqual(len(loaded.rounds), 1)

  def test_finish_and_release_cleanup_delete_ephemeral_review_refs(
      self,
  ) -> None:
    """Verifies make finish and release-intake cleanup delete ticket refs while preserving other tickets."""
    from lib.gates.incremental_review import (
        list_review_round_refs,
        pin_review_round_ref,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      repo, state_dir, _ = _init_temp_git_repo(tmpdir, {"a.py": "x = 1\n"})
      tree_sha = compute_working_tree_hash(repo)

      pin_review_round_ref(repo, "gh-661", 1, tree_sha)
      pin_review_round_ref(repo, "gh-661", 2, tree_sha)
      pin_review_round_ref(repo, "gh-999", 1, tree_sha)
      self.assertEqual(
          list_review_round_refs(repo, "gh-661"),
          (
              "refs/makeflow/review/gh-661/round-1",
              "refs/makeflow/review/gh-661/round-2",
          ),
      )

      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="codified-scars-consolidated",
              previous_target="T80",
              ticket_id="GH-661",
              branch="main",
          )
      )
      _finalize_completed_ticket(state_dir, repo, "T90")
      self.assertEqual(list_review_round_refs(repo, "gh-661"), ())
      # Unrelated ticket ref stays intact.
      self.assertEqual(
          list_review_round_refs(repo, "gh-999"),
          ("refs/makeflow/review/gh-999/round-1",),
      )

      # Release-intake cleanup also deletes remaining refs for GH-999.
      cleanup_tdd_receipt(repo, "GH-999")
      self.assertEqual(list_review_round_refs(repo, "gh-999"), ())


class TestIncrementalReviewEligibilityAndFallbacks(unittest.TestCase):
  """Tests deterministic T30 -> T40 incremental eligibility and all six fallbacks (GH-661)."""

  def _setup_round1_repo(
      self,
      tmpdir: str,
      *,
      file_count: int = 2,
      lines_per_file: int = 20,
      review_config: dict | None = None,
  ) -> dict:
    """Creates a temp Git repo with Round 1 promoted and ready for Round 2 edits."""
    initial_files = {
        f"src/mod_{idx}.py": "\n".join(
            f"orig_{idx}_{line}" for line in range(lines_per_file)
        )
        + "\n"
        for idx in range(file_count)
    }
    repo, state_dir, head_sha = _init_temp_git_repo(tmpdir, initial_files)
    if review_config is not None:
      cfg_path = os.path.join(repo, ".workflow", "config.json")
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"review": review_config}, fh)

    plan_path = os.path.join(state_dir, "20_plan.md")
    with open(plan_path, "w", encoding="utf-8") as fh:
      fh.write("# Plan for GH-661\nInitial scope.\n")
    ApprovalStateStore(state_dir).record_plan_approval(
        compute_file_sha256(plan_path), ()
    )

    # Apply Round 1 feature edits across all files (20 changed lines per file).
    for idx in range(file_count):
      with open(
          os.path.join(repo, f"src/mod_{idx}.py"), "w", encoding="utf-8"
      ) as fh:
        fh.write(
            "\n".join(f"feat_{idx}_{line}" for line in range(lines_per_file))
            + "\n"
        )

    tree1 = compute_working_tree_hash(repo)
    with open(
        os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
    ) as fh:
      fh.write(tree1 + "\n")
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target="T40",
            target_name="adversarial-review",
            previous_target="T30",
            ticket_id="GH-661",
            branch="feat/661-incremental-tree-sha-delta-audit",
            min_review_round=1,
            review_tree_sha=tree1,
        )
    )
    StateReportStore(state_dir).submit(
        "critic_review", _sample_critic_payload(round_num=1, verdict="REJECTED")
    )
    outcome = promote_review_round(repo, 1)
    self.assertTrue(outcome.promoted, msg=outcome.validation.errors)

    # Seed valid tdd_report and active state at T30 for Round 2 T30 -> T40.
    tdd_sub = StateReportStore(state_dir).submit(
        "tdd_report",
        {
            "ticket_id": "GH-661",
            "changed_files": ["src/mod_0.py"],
            "test_commands_run": [
                {"command": "python3 -m unittest", "exit_code": 0, "phase": "green"}
            ],
            "applied_scars": ["SCAR-GIT-0023"],
            "summary": "Applied Round 1 blocker remediation.",
        },
    )
    self.assertTrue(tdd_sub.ok, msg=tdd_sub.errors)
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target="T30",
            target_name="implementation-diff",
            previous_target="T42",
            ticket_id="GH-661",
            branch="feat/661-incremental-tree-sha-delta-audit",
            min_review_round=1,
        )
    )
    return {
        "repo": repo,
        "state_dir": state_dir,
        "head_sha": head_sha,
        "tree1": tree1,
        "plan_path": plan_path,
    }

  def test_t30_to_t40_emits_incremental_scope_when_eligible(self) -> None:
    """Verifies eligible Round 2 T30 -> T40 emits incremental scope details and git diff command."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir, file_count=2, lines_per_file=20)
      repo, state_dir, tree1 = ctx["repo"], ctx["state_dir"], ctx["tree1"]

      # Small Round 2 remediation: edit 1 line in 1 file (2 changed lines vs 80 full).
      mod0 = os.path.join(repo, "src/mod_0.py")
      with open(mod0, "r", encoding="utf-8") as fh:
        content = fh.read()
      with open(mod0, "w", encoding="utf-8") as fh:
        fh.write(content.replace("feat_0_0", "fix_0_0", 1))

      tree2 = compute_working_tree_hash(repo)
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree2 + "\n")

      outcome = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(outcome.ok, msg=outcome.message)
      self.assertIn("INCREMENTAL_REVIEW_SCOPE", outcome.message)
      self.assertIn("auditScope: incremental", outcome.message)
      self.assertIn("previousRound: 1", outcome.message)
      self.assertIn(f"previousTreeSha: {tree1}", outcome.message)
      self.assertIn(f"currentTreeSha: {tree2}", outcome.message)
      self.assertIn(
          ".workflow/state/40_critic_review_round1.json", outcome.message
      )
      self.assertIn(f"git diff --stat {tree1} {tree2}", outcome.message)
      self.assertIn(f"git diff {tree1} {tree2}", outcome.message)

      next_action_path = os.path.join(state_dir, "99_next_action.md")
      with open(next_action_path, "r", encoding="utf-8") as fh:
        next_action = fh.read()
      self.assertIn(f"git diff {tree1} {tree2}", next_action)

  def test_fallback_1_config_disabled(self) -> None:
    """Fallback 1: review.incrementalReaudit=false fails closed to full audit."""
    from lib.gates.incremental_review import evaluate_incremental_review_scope

    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(
          tmpdir, review_config={"incrementalReaudit": False}
      )
      tree2 = compute_working_tree_hash(ctx["repo"])
      dec = evaluate_incremental_review_scope(
          ctx["state_dir"], ctx["repo"], 2, tree2
      )
      self.assertEqual(dec.mode, "full")
      self.assertEqual(dec.fallback_reason, "config_disabled")

  def test_fallback_2_round_1_or_missing_or_corrupt_baseline(self) -> None:
    """Fallback 2: minReviewRound < 2, missing baseline, or corrupt JSON fails closed."""
    from lib.gates.incremental_review import (
        REVIEW_ROUNDS_FILENAME,
        evaluate_incremental_review_scope,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir)
      tree2 = compute_working_tree_hash(ctx["repo"])

      dec_r1 = evaluate_incremental_review_scope(
          ctx["state_dir"], ctx["repo"], 1, tree2
      )
      self.assertEqual(dec_r1.mode, "full")
      self.assertEqual(dec_r1.fallback_reason, "first_round_or_no_baseline")

      rounds_path = os.path.join(ctx["state_dir"], REVIEW_ROUNDS_FILENAME)
      with open(rounds_path, "w", encoding="utf-8") as fh:
        fh.write("{corrupt json")
      dec_corrupt = evaluate_incremental_review_scope(
          ctx["state_dir"], ctx["repo"], 2, tree2
      )
      self.assertEqual(dec_corrupt.mode, "full")
      self.assertEqual(
          dec_corrupt.fallback_reason, "first_round_or_no_baseline"
      )

      os.unlink(rounds_path)
      dec_missing = evaluate_incremental_review_scope(
          ctx["state_dir"], ctx["repo"], 2, tree2
      )
      self.assertEqual(dec_missing.mode, "full")
      self.assertEqual(
          dec_missing.fallback_reason, "first_round_or_no_baseline"
      )

  def test_fallback_3_head_changed(self) -> None:
    """Fallback 3: HEAD change (such as rebase/merge in T60 -> T40) fails closed."""
    from lib.gates.incremental_review import evaluate_incremental_review_scope

    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir)
      repo = ctx["repo"]
      with open(os.path.join(repo, "upstream.txt"), "w", encoding="utf-8") as fh:
        fh.write("upstream change\n")
      _run_git(repo, "add", "upstream.txt")
      _run_git(repo, "commit", "-m", "chore: simulate rebase")

      tree2 = compute_working_tree_hash(repo)
      dec = evaluate_incremental_review_scope(
          ctx["state_dir"], repo, 2, tree2
      )
      self.assertEqual(dec.mode, "full")
      self.assertEqual(dec.fallback_reason, "head_changed")

  def test_fallback_4_plan_changed(self) -> None:
    """Fallback 4: 20_plan.md modification fails closed to full audit."""
    from lib.gates.incremental_review import evaluate_incremental_review_scope

    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir)
      with open(ctx["plan_path"], "a", encoding="utf-8") as fh:
        fh.write("\nRevised scope after T42 -> T20.\n")

      tree2 = compute_working_tree_hash(ctx["repo"])
      dec = evaluate_incremental_review_scope(
          ctx["state_dir"], ctx["repo"], 2, tree2
      )
      self.assertEqual(dec.mode, "full")
      self.assertEqual(dec.fallback_reason, "plan_changed")

  def test_fallback_5_missing_tree_object_or_prior_report(self) -> None:
    """Fallback 5: Unreachable prev_tree_sha or missing Round N report fails closed."""
    from lib.gates.incremental_review import (
        REVIEW_ROUNDS_FILENAME,
        evaluate_incremental_review_scope,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir)
      tree2 = compute_working_tree_hash(ctx["repo"])

      # Missing prior Round 1 report.
      r1_report = os.path.join(ctx["state_dir"], "40_critic_review_round1.json")
      os.unlink(r1_report)
      dec_no_report = evaluate_incremental_review_scope(
          ctx["state_dir"], ctx["repo"], 2, tree2
      )
      self.assertEqual(dec_no_report.mode, "full")
      self.assertEqual(
          dec_no_report.fallback_reason, "missing_prior_tree_or_report"
      )

      # Restore report, corrupt treeSha to nonexistent Git object.
      StateReportStore(ctx["state_dir"]).submit(
          "critic_review", _sample_critic_payload(round_num=1, verdict="REJECTED")
      )
      rounds_path = os.path.join(ctx["state_dir"], REVIEW_ROUNDS_FILENAME)
      with open(rounds_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
      raw["rounds"][0]["treeSha"] = "0" * 40
      with open(rounds_path, "w", encoding="utf-8") as fh:
        json.dump(raw, fh)
      dec_no_tree = evaluate_incremental_review_scope(
          ctx["state_dir"], ctx["repo"], 2, tree2
      )
      self.assertEqual(dec_no_tree.mode, "full")
      self.assertEqual(
          dec_no_tree.fallback_reason, "missing_prior_tree_or_report"
      )

  def test_fallback_6_delta_ratio_exceeded_lines_and_four_file_threshold(
      self,
  ) -> None:
    """Fallback 6: Delta ratio checked on changed lines and on file ratio when full diff >= 4 files."""
    from lib.gates.incremental_review import evaluate_incremental_review_scope

    # Case A: Line delta exceeds 0.5 while touching only 2 of 2 files (< 4 files).
    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir, file_count=2, lines_per_file=10)
      repo = ctx["repo"]
      # Rewrite all lines in both files -> delta_lines == full_lines (ratio 1.0 > 0.5).
      for idx in range(2):
        with open(
            os.path.join(repo, f"src/mod_{idx}.py"), "w", encoding="utf-8"
        ) as fh:
          fh.write(
              "\n".join(f"rewrite_{idx}_{line}" for line in range(10)) + "\n"
          )
      tree2 = compute_working_tree_hash(repo)
      dec_lines = evaluate_incremental_review_scope(
          ctx["state_dir"], repo, 2, tree2
      )
      self.assertEqual(dec_lines.mode, "full")
      self.assertEqual(dec_lines.fallback_reason, "delta_ratio_exceeded")

    # Case B: < 4 files in full diff (3 files) -> touching 2 of 3 files (0.67) with tiny line delta stays incremental.
    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir, file_count=3, lines_per_file=20)
      repo = ctx["repo"]
      for idx in range(2):
        path = os.path.join(repo, f"src/mod_{idx}.py")
        with open(path, "r", encoding="utf-8") as fh:
          text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
          fh.write(text.replace(f"feat_{idx}_0", f"fix_{idx}_0", 1))
      tree2 = compute_working_tree_hash(repo)
      dec_lt4 = evaluate_incremental_review_scope(
          ctx["state_dir"], repo, 2, tree2
      )
      self.assertEqual(dec_lt4.mode, "incremental")

    # Case C: >= 4 files in full diff (4 files) -> touching 3 of 4 files (0.75 > 0.5) even with tiny line delta fails closed.
    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir, file_count=4, lines_per_file=20)
      repo = ctx["repo"]
      for idx in range(3):
        path = os.path.join(repo, f"src/mod_{idx}.py")
        with open(path, "r", encoding="utf-8") as fh:
          text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
          fh.write(text.replace(f"feat_{idx}_0", f"fix_{idx}_0", 1))
      tree2 = compute_working_tree_hash(repo)
      dec_ge4 = evaluate_incremental_review_scope(
          ctx["state_dir"], repo, 2, tree2
      )
      self.assertEqual(dec_ge4.mode, "full")
      self.assertEqual(dec_ge4.fallback_reason, "delta_ratio_exceeded")

    # Case D: Exact boundary (2 of 4 files = 0.5 <= 0.5, tiny line delta) remains incremental.
    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir, file_count=4, lines_per_file=20)
      repo = ctx["repo"]
      for idx in range(2):
        path = os.path.join(repo, f"src/mod_{idx}.py")
        with open(path, "r", encoding="utf-8") as fh:
          text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
          fh.write(text.replace(f"feat_{idx}_0", f"fix_{idx}_0", 1))
      tree2 = compute_working_tree_hash(repo)
      dec_exact = evaluate_incremental_review_scope(
          ctx["state_dir"], repo, 2, tree2
      )
      self.assertEqual(dec_exact.mode, "incremental")

  def test_orthogonality_with_skip_critic_reaudit_for_nbo_only(self) -> None:
    """Verifies review.skipCriticReauditForNboOnly remains independent of review.incrementalReaudit."""
    from lib.gates.auto_remediate import evaluate_t40_auto_remediate_entry
    from lib.gates.incremental_review import evaluate_incremental_review_scope

    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(
          tmpdir,
          review_config={
              "autoRemediate": "blockers_and_recommended_nbos",
              "skipCriticReauditForNboOnly": True,
              "incrementalReaudit": False,
          },
      )
      approved_with_apply_nbo = _sample_critic_payload(
          round_num=1, verdict="APPROVED", blocker_ids=(), nbo_ids=("NBO-1",)
      )
      approved_with_apply_nbo["non_blocking_observations"][0][
          "disposition"
      ] = "Apply"
      ar_dec = evaluate_t40_auto_remediate_entry(
          ctx["state_dir"], ctx["repo"], approved_with_apply_nbo
      )
      self.assertTrue(ar_dec.allowed)
      self.assertTrue(ar_dec.skip_reaudit_eligible)

      tree2 = compute_working_tree_hash(ctx["repo"])
      inc_dec = evaluate_incremental_review_scope(
          ctx["state_dir"], ctx["repo"], 2, tree2
      )
      self.assertEqual(inc_dec.mode, "full")
      self.assertEqual(inc_dec.fallback_reason, "config_disabled")

  def test_binary_file_numstat_and_round2_fallback_notice(self) -> None:
    """Verifies binary-file numstat handling and Round 2 full fallback notice in T30 -> T40."""
    from lib.gates.incremental_review import compute_tree_diff_stats

    with tempfile.TemporaryDirectory() as tmpdir:
      repo, state_dir, head_sha = _init_temp_git_repo(
          tmpdir, {"assets/blob.bin": b"\x00\x01\x02\x03"}
      )
      with open(os.path.join(repo, "assets/blob.bin"), "wb") as fh:
        fh.write(b"\x00\x01\x02\x03\x04\x05\xff")
      tree1 = compute_working_tree_hash(repo)
      stats = compute_tree_diff_stats(repo, head_sha, tree1)
      self.assertIsNotNone(stats)
      self.assertEqual(stats.file_count, 1)
      self.assertEqual(stats.changed_lines, 0)
      self.assertEqual(stats.binary_file_count, 1)

    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(
          tmpdir, review_config={"incrementalReaudit": False}
      )
      tree2 = compute_working_tree_hash(ctx["repo"])
      with open(
          os.path.join(ctx["state_dir"], "approved_tree.txt"),
          "w",
          encoding="utf-8",
      ) as fh:
        fh.write(tree2 + "\n")
      outcome = advance_workflow_target_outcome(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=ctx["repo"],
          state_dir=ctx["state_dir"],
      )
      self.assertTrue(outcome.ok, msg=outcome.message)
      self.assertIn("REVIEW_SCOPE: full (fallback: config_disabled", outcome.message)

  def test_partial_and_malformed_review_config_defaults_incremental_true(
      self,
  ) -> None:
    """BLOCKER-2: Partial or non-boolean review_config overrides default incrementalReaudit to True."""
    from lib.gates.incremental_review import evaluate_incremental_review_scope

    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir, file_count=2, lines_per_file=20)
      mod0 = os.path.join(ctx["repo"], "src/mod_0.py")
      with open(mod0, "r", encoding="utf-8") as fh:
        text = fh.read()
      with open(mod0, "w", encoding="utf-8") as fh:
        fh.write(text.replace("feat_0_0", "fix_0_0", 1))
      tree2 = compute_working_tree_hash(ctx["repo"])

      for label, override in (
          ("partial_only_ratio", {"incrementalMaxDeltaRatio": 0.25}),
          ("non_bool_str", {"incrementalReaudit": "false"}),
          ("non_bool_none", {"incrementalReaudit": None}),
      ):
        with self.subTest(case=label):
          dec = evaluate_incremental_review_scope(
              ctx["state_dir"],
              ctx["repo"],
              2,
              tree2,
              review_config=override,
          )
          self.assertEqual(dec.mode, "incremental", msg=dec.fallback_detail)

  def test_binary_only_delta_ratio_fallback_and_t60_to_t40_head_changed_notice(
      self,
  ) -> None:
    """NBO-2: Covers full_stats.changed_lines == 0 fallback and end-to-end T60 -> T40 head_changed notice."""
    from lib.gates.incremental_review import evaluate_incremental_review_scope

    # Binary-only diff: 2 binary files changed in Round 1, both changed again in Round 2 (ratio 1.0 > 0.5).
    with tempfile.TemporaryDirectory() as tmpdir:
      repo, state_dir, _ = _init_temp_git_repo(
          tmpdir,
          {
              "assets/a.bin": b"\x00\x01",
              "assets/b.bin": b"\x02\x03",
          },
      )
      plan_path = os.path.join(state_dir, "20_plan.md")
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write("# Binary plan\n")
      for name, data in (
          ("assets/a.bin", b"\x00\x01\x09"),
          ("assets/b.bin", b"\x02\x03\x09"),
      ):
        with open(os.path.join(repo, name), "wb") as fh:
          fh.write(data)
      tree1 = compute_working_tree_hash(repo)
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree1 + "\n")
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T40",
              target_name="adversarial-review",
              previous_target="T30",
              ticket_id="GH-661",
              branch="feat/661-incremental-tree-sha-delta-audit",
              min_review_round=1,
              review_tree_sha=tree1,
          )
      )
      StateReportStore(state_dir).submit(
          "critic_review", _sample_critic_payload(round_num=1, verdict="REJECTED")
      )
      self.assertTrue(promote_review_round(repo, 1).promoted)

      # Modify both binary files again -> full_lines=0, delta_files=2, full_files=2 -> 1.0 > 0.5.
      for name, data in (
          ("assets/a.bin", b"\x00\x01\x09\xff"),
          ("assets/b.bin", b"\x02\x03\x09\xff"),
      ):
        with open(os.path.join(repo, name), "wb") as fh:
          fh.write(data)
      tree2 = compute_working_tree_hash(repo)
      dec_bin = evaluate_incremental_review_scope(state_dir, repo, 2, tree2)
      self.assertEqual(dec_bin.mode, "full")
      self.assertEqual(dec_bin.fallback_reason, "delta_ratio_exceeded")

      # Revert both binary files to HEAD -> empty full diff (full_files=0, full_lines=0) fails closed.
      for name, data in (
          ("assets/a.bin", b"\x00\x01"),
          ("assets/b.bin", b"\x02\x03"),
      ):
        with open(os.path.join(repo, name), "wb") as fh:
          fh.write(data)
      tree_empty = compute_working_tree_hash(repo)
      dec_empty = evaluate_incremental_review_scope(
          state_dir, repo, 2, tree_empty
      )
      self.assertEqual(dec_empty.mode, "full")
      self.assertEqual(dec_empty.fallback_reason, "delta_ratio_exceeded")

    # End-to-end T60 -> T40 transition after HEAD move emits head_changed fallback notice.
    with tempfile.TemporaryDirectory() as tmpdir:
      ctx = self._setup_round1_repo(tmpdir)
      repo, state_dir = ctx["repo"], ctx["state_dir"]
      with open(os.path.join(repo, "rebased.txt"), "w", encoding="utf-8") as fh:
        fh.write("upstream commit\n")
      _run_git(repo, "add", "rebased.txt")
      _run_git(repo, "commit", "-m", "chore: simulated rebase onto main")
      tree2 = compute_working_tree_hash(repo)
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree2 + "\n")
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T60",
              target_name="push",
              previous_target="T50",
              ticket_id="GH-661",
              branch="feat/661-incremental-tree-sha-delta-audit",
              min_review_round=1,
          )
      )
      outcome = advance_workflow_target_outcome(
          "T60",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=repo,
          state_dir=state_dir,
      )
      self.assertTrue(outcome.ok, msg=outcome.message)
      self.assertIn("REVIEW_SCOPE: full (fallback: head_changed", outcome.message)


class TestCriticReportAuditScopeAndDocs(unittest.TestCase):
  """Tests optional auditScope metadata validation, rendering, MCP summary, and docs (GH-661)."""

  def test_validate_critic_review_payload_accepts_optional_audit_scope(
      self,
  ) -> None:
    """Verifies backward compatibility and valid full/incremental auditScope payloads."""
    base_payload = _sample_critic_payload(
        round_num=1, verdict="APPROVED", blocker_ids=()
    )
    res_omitted = validate_critic_review_payload(base_payload)
    self.assertTrue(res_omitted.valid, msg=res_omitted.errors)
    self.assertNotIn("auditScope", res_omitted.normalized_payload)

    full_payload = dict(base_payload, auditScope="full")
    res_full = validate_critic_review_payload(full_payload)
    self.assertTrue(res_full.valid, msg=res_full.errors)
    self.assertEqual(res_full.normalized_payload["auditScope"], "full")

    inc_payload = dict(
        base_payload,
        round=2,
        auditScope="incremental",
        baseTreeSha="ABCDEF1234567890",
        targetTreeSha="0123456789ABCDEF",
    )
    res_inc = validate_critic_review_payload(inc_payload)
    self.assertTrue(res_inc.valid, msg=res_inc.errors)
    self.assertEqual(res_inc.normalized_payload["auditScope"], "incremental")
    self.assertEqual(
        res_inc.normalized_payload["baseTreeSha"], "abcdef1234567890"
    )
    self.assertEqual(
        res_inc.normalized_payload["targetTreeSha"], "0123456789abcdef"
    )

    rendered = render_critic_review_markdown(res_inc.normalized_payload)
    self.assertIn("incremental", rendered)
    self.assertIn("abcdef1234567890", rendered)
    self.assertIn("0123456789abcdef", rendered)
    md_val = validate_critic_review_text(rendered)
    self.assertTrue(md_val.valid, msg=md_val.errors)

  def test_validate_critic_review_payload_rejects_invalid_audit_scope(
      self,
  ) -> None:
    """Verifies invalid auditScope enum, bad SHAs, and incremental missing SHAs fail."""
    base = _sample_critic_payload(round_num=2, verdict="APPROVED", blocker_ids=())

    bad_cases = [
        ("invalid_enum", dict(base, auditScope="partial")),
        ("non_str_enum", dict(base, auditScope=123)),
        ("inc_missing_both", dict(base, auditScope="incremental")),
        (
            "inc_missing_target",
            dict(base, auditScope="incremental", baseTreeSha="abcdef1234"),
        ),
        (
            "inc_missing_base",
            dict(base, auditScope="incremental", targetTreeSha="abcdef1234"),
        ),
        (
            "bad_base_sha",
            dict(
                base,
                auditScope="incremental",
                baseTreeSha="not-hex-sha",
                targetTreeSha="abcdef1234",
            ),
        ),
        (
            "short_target_sha",
            dict(
                base,
                auditScope="incremental",
                baseTreeSha="abcdef1234",
                targetTreeSha="abc12",
            ),
        ),
    ]
    for label, payload in bad_cases:
      with self.subTest(case=label):
        res = validate_critic_review_payload(payload)
        self.assertFalse(res.valid, msg=f"Expected failure for {label}")
        self.assertTrue(res.errors)

  def test_mcp_summary_exposes_audit_scope_when_present(self) -> None:
    """Verifies workflow_get_state report summary includes auditScope when present."""
    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      payload = dict(
          _sample_critic_payload(round_num=2, verdict="APPROVED", blocker_ids=()),
          auditScope="incremental",
          baseTreeSha="a" * 40,
          targetTreeSha="b" * 40,
      )
      with open(
          os.path.join(state_dir, "40_critic_review.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(payload, fh)
      summary = _summarize_canonical_reports(state_dir)
      self.assertEqual(summary["critic_review"]["auditScope"], "incremental")

  def test_documentation_and_agent_prompts_cover_incremental_reaudit(
      self,
  ) -> None:
    """Verifies manuals, agent prompts, and config docs document GH-661 contracts."""
    checks = {
        "agents/adversarial-critic.md": (
            "auditScope",
            "baseTreeSha",
            "targetTreeSha",
            "40_critic_review_round",
        ),
        "adapters/opencode/agents/adversarial-critic.md": (
            "auditScope",
            "40_critic_review_round",
        ),
        "skills/makeflow/references/04_six_pillars_adversarial_review.md": (
            "review.incrementalReaudit",
            "review.incrementalMaxDeltaRatio",
            "auditScope",
            "baseTreeSha",
            "targetTreeSha",
            "40_review_rounds.json",
        ),
        "skills/makeflow/SKILL.md": (
            "review.incrementalReaudit",
        ),
        "skills/makeflow/references/13_configuration_and_user_preferences.md": (
            "review.incrementalReaudit",
            "review.incrementalMaxDeltaRatio",
            "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT",
            "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO",
            '"incrementalReaudit": true',
            '"incrementalMaxDeltaRatio": 0.5',
        ),
        "docs/configuration.md": (
            "review.incrementalReaudit",
            "review.incrementalMaxDeltaRatio",
            "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT",
            "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO",
            '"incrementalReaudit": true',
            '"incrementalMaxDeltaRatio": 0.5',
        ),
    }
    for rel_path, tokens in checks.items():
      full_path = os.path.join(REPO_ROOT, rel_path)
      with open(full_path, "r", encoding="utf-8") as fh:
        text = fh.read()
      for token in tokens:
        with self.subTest(file=rel_path, token=token):
          self.assertIn(token, text, msg=f"{rel_path} missing {token!r}")


if __name__ == "__main__":
  unittest.main()

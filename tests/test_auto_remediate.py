"""Hermetic unit and negative-falsification tests for GH-597 opt-in auto-remediation.

Covers review.autoRemediate configuration defaults, bounds, env overrides,
.workflow/config.json.example feature-off documentation, bounded T40 -> T30
auto-remediation and fail-closed Target 42 halts, verified NBO-only re-lock
preserving Target 45 human approval, SCAR-PROC-0108 gh issue create guards,
strictly read-only adversarial-critic tool permissions, and documentation parity.
"""

import json
import os
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.config import (  # noqa: E402
    AgentPathRegistry,
    DEFAULT_WORKFLOW_CONFIG,
    PathContext,
    WorkflowConfigLoader,
    _apply_review_env_overrides,
    _normalize_review_config,
    load_default_config,
)


def _isolated_env(home_dir: str, extra=None):
  """Returns an isolated environment mapping without host MAKEFILE_WORKFLOW_* vars."""
  env = {
      "HOME": home_dir,
      "PATH": os.environ.get("PATH", ""),
      "MAKEFLOW_AGENT": "gemini",
  }
  if extra:
    env.update(extra)
  return env


class TestAutoRemediateConfig(unittest.TestCase):
  """Slice 1: Configuration defaults, validation bounds, cascade, and example template."""

  def test_default_constants_and_json_manifests_keep_auto_remediate_off(self):
    """GH-597: Default config and .workflow/config.json.example disable auto-remediation with $comment."""
    from lib.config import (
        DEFAULT_REVIEW_AUTO_REMEDIATE,
        DEFAULT_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS,
        DEFAULT_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY,
        REVIEW_AUTO_REMEDIATE_ENV_VAR,
        REVIEW_AUTO_REMEDIATE_MAX_ROUNDS_ENV_VAR,
        REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY_ENV_VAR,
        VALID_REVIEW_AUTO_REMEDIATE_MODES,
    )

    self.assertEqual(DEFAULT_REVIEW_AUTO_REMEDIATE, "off")
    self.assertEqual(
        VALID_REVIEW_AUTO_REMEDIATE_MODES,
        ("off", "blockers", "blockers_and_recommended_nbos"),
    )
    self.assertEqual(DEFAULT_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS, 1)
    self.assertIs(DEFAULT_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY, False)
    self.assertEqual(
        REVIEW_AUTO_REMEDIATE_ENV_VAR,
        "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE",
    )
    self.assertEqual(
        REVIEW_AUTO_REMEDIATE_MAX_ROUNDS_ENV_VAR,
        "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS",
    )
    self.assertEqual(
        REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY_ENV_VAR,
        "MAKEFILE_WORKFLOW_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY",
    )

    default_review = DEFAULT_WORKFLOW_CONFIG["review"]
    self.assertEqual(default_review["autoRemediate"], "off")
    self.assertEqual(default_review["autoRemediateMaxRounds"], 1)
    self.assertIs(default_review["skipCriticReauditForNboOnly"], False)

    loaded_default = load_default_config()["review"]
    self.assertEqual(loaded_default["autoRemediate"], "off")
    self.assertEqual(loaded_default["autoRemediateMaxRounds"], 1)
    self.assertIs(loaded_default["skipCriticReauditForNboOnly"], False)

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(_REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      rev = data["review"]
      self.assertEqual(rev["autoRemediate"], "off", msg=rel_path)
      self.assertEqual(rev["autoRemediateMaxRounds"], 1, msg=rel_path)
      self.assertIs(rev["skipCriticReauditForNboOnly"], False, msg=rel_path)
      if rel_path == "default_config.json":
        comment = str(rev.get("$comment") or "")
        for token in (
            "off",
            "blockers",
            "blockers_and_recommended_nbos",
            "autoRemediateMaxRounds",
            "skipCriticReauditForNboOnly",
            "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE",
        ):
          self.assertIn(
              token, comment, msg=f"{rel_path} review.$comment missing {token}"
          )
      else:
        for field_key in (
            "$comment_autoRemediate",
            "$comment_autoRemediateMaxRounds",
            "$comment_skipCriticReauditForNboOnly",
        ):
          field_comment = str(rev.get(field_key) or "")
          self.assertTrue(
              field_comment, msg=f"{rel_path} review missing {field_key}"
          )
          self.assertLessEqual(
              len(field_comment), 50, msg=f"{rel_path} review.{field_key} > 50"
          )
        auto_comment = str(rev.get("$comment_autoRemediate") or "")
        for token in ("off", "blockers", "blockers_and_recommended_nbos"):
          self.assertIn(
              token,
              auto_comment,
              msg=f"{rel_path} review.$comment_autoRemediate missing {token}",
          )

  def test_normalize_review_config_bounds_and_bool_rejection(self):
    """GH-597: Normalizer validates modes, rejects bools for ints, and clamps max rounds."""
    for valid_mode in ("off", " BLOCKERS ", "Blockers_And_Recommended_NBOs"):
      with self.subTest(valid_mode=valid_mode):
        norm = _normalize_review_config({"autoRemediate": valid_mode})
        self.assertEqual(norm["autoRemediate"], valid_mode.strip().lower())

    for invalid_mode in (None, "", "   ", "all", True, 1, ["blockers"]):
      with self.subTest(invalid_mode=invalid_mode):
        norm = _normalize_review_config({"autoRemediate": invalid_mode})
        self.assertEqual(norm["autoRemediate"], "off")

    # Bounded by maxReviewRounds
    clamped = _normalize_review_config(
        {"maxReviewRounds": 2, "autoRemediateMaxRounds": 5}
    )
    self.assertEqual(clamped["autoRemediateMaxRounds"], 2)

    valid_str_rounds = _normalize_review_config(
        {"maxReviewRounds": 4, "autoRemediateMaxRounds": "3"}
    )
    self.assertEqual(valid_str_rounds["autoRemediateMaxRounds"], 3)

    # Rejects bools, zero, negatives, floats, invalid strings (SCAR-LANG-PYTHON-DATA-0005)
    for bad_rounds in (True, False, 0, -2, 1.5, "0", "-1", "two", None, []):
      with self.subTest(bad_rounds=bad_rounds):
        norm = _normalize_review_config(
            {"maxReviewRounds": 3, "autoRemediateMaxRounds": bad_rounds}
        )
        self.assertEqual(norm["autoRemediateMaxRounds"], 1)

    # Strict bool for skipCriticReauditForNboOnly
    self.assertIs(
        _normalize_review_config({"skipCriticReauditForNboOnly": True})[
            "skipCriticReauditForNboOnly"
        ],
        True,
    )
    for bad_skip in ("true", "1", 1, 0, None, []):
      with self.subTest(bad_skip=bad_skip):
        norm = _normalize_review_config({"skipCriticReauditForNboOnly": bad_skip})
        self.assertIs(norm["skipCriticReauditForNboOnly"], False)

  def test_review_cascade_and_env_overrides_across_loader_methods(self):
    """GH-597: Both resolve_workflow_config and get_workflow_config cascade review settings and env overrides."""
    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "review": {
                    "maxReviewRounds": 2,
                    "autoRemediate": "blockers",
                    "autoRemediateMaxRounds": 2,
                    "skipCriticReauditForNboOnly": False,
                }
            },
            fh,
        )

      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "review": {
                    "autoRemediate": "blockers_and_recommended_nbos",
                    "skipCriticReauditForNboOnly": True,
                }
            },
            fh,
        )

      ctx = PathContext(workspace_dir=ws_dir, agent="gemini", home_dir=fake_home)
      loader = WorkflowConfigLoader(context=ctx, env=_isolated_env(fake_home))
      resolved = loader.resolve_workflow_config()
      hook_cfg, _ = loader.get_workflow_config([ws_dir])

      for cfg in (resolved, hook_cfg):
        self.assertEqual(cfg["review"]["autoRemediate"], "blockers_and_recommended_nbos")
        self.assertEqual(cfg["review"]["autoRemediateMaxRounds"], 2)
        self.assertIs(cfg["review"]["skipCriticReauditForNboOnly"], True)

      # Env overrides clamp autoRemediateMaxRounds to maxReviewRounds=2
      env_override = _isolated_env(
          fake_home,
          {
              "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE": "blockers",
              "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS": "9",
              "MAKEFILE_WORKFLOW_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY": "false",
          },
      )
      env_loader = WorkflowConfigLoader(context=ctx, env=env_override)
      env_resolved = env_loader.resolve_workflow_config()
      env_hook, _ = env_loader.get_workflow_config([ws_dir])
      for cfg in (env_resolved, env_hook):
        self.assertEqual(cfg["review"]["autoRemediate"], "blockers")
        self.assertEqual(cfg["review"]["autoRemediateMaxRounds"], 2)
        self.assertIs(cfg["review"]["skipCriticReauditForNboOnly"], False)

      # Direct helper rejects invalid env values without mutating existing values
      sample = _normalize_review_config({"maxReviewRounds": 3})
      applied = _apply_review_env_overrides(
          sample,
          env={
              "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE": "invalid",
              "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS": "0",
              "MAKEFILE_WORKFLOW_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY": "maybe",
          },
      )
      self.assertEqual(applied, [])
      self.assertEqual(sample["autoRemediate"], "off")
      self.assertEqual(sample["autoRemediateMaxRounds"], 1)
      self.assertIs(sample["skipCriticReauditForNboOnly"], False)


def _sample_critic_review(
    *,
    round_num: int = 1,
    verdict: str = "REJECTED",
    blockers=None,
    nbos=None,
):
  """Constructs a valid canonical 40_critic_review.json payload for hermetic tests."""
  eff_blockers = (
      list(blockers)
      if blockers is not None
      else (
          [
              {
                  "id": "BLOCKER-1",
                  "pillar": "Verification",
                  "location": "lib/demo.py:42",
                  "wound": "Missing negative guard check.",
                  "trap": "Accepted malformed boolean input as integer.",
                  "diagnostic_invariant": "Reject bool values before int checks.",
              }
          ]
          if verdict == "REJECTED"
          else []
      )
  )
  eff_nbos = list(nbos) if nbos is not None else []
  return {
      "round": round_num,
      "verdict": verdict,
      "pillars": {
          "intent": "Intent reviewed thoroughly across all requirements.",
          "verification": "Verification reviewed with boundary assertions.",
          "architecture": "Architecture matches existing layer boundaries.",
          "blast_radius": "Blast radius is confined to scoped modules.",
          "reviewer_defense": "Trade-offs are documented in Simple English.",
          "immune_defenses": "Defensive guards handle malformed inputs cleanly.",
      },
      "blockers": eff_blockers,
      "non_blocking_observations": eff_nbos,
  }


def _setup_t40_workspace(
    root_dir: str,
    review_cfg: dict,
    review_payload=None,
    *,
    min_review_round: int = 1,
    tree_sha: str = "a" * 40,
):
  """Prepares a temporary workspace sitting at Target 40 with optional review JSON."""
  wf_dir = os.path.join(root_dir, ".workflow")
  state_dir = os.path.join(wf_dir, "state")
  os.makedirs(state_dir, exist_ok=True)
  with open(os.path.join(wf_dir, "config.json"), "w", encoding="utf-8") as fh:
    json.dump({"review": review_cfg}, fh)
  with open(
      os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
  ) as fh:
    fh.write(tree_sha + "\n")
  with open(
      os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
  ) as fh:
    json.dump(
        {
            "target": "T40",
            "targetName": "adversarial-review",
            "previousTarget": "T30",
            "status": "ACTIVE",
            "complete": False,
            "ticketId": "GH-597",
            "branch": "feat/597-auto-remediate-review",
            "minReviewRound": min_review_round,
            "reviewTreeSha": tree_sha,
        },
        fh,
    )
  if review_payload is not None:
    with open(
        os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump(review_payload, fh)
  return state_dir


class TestAutoRemediatePolicyAndStateMachine(unittest.TestCase):
  """Slice 2: Auto-remediation store, blocker fingerprinting, and T40 -> T30 enforcement."""

  def test_state_store_round_trip_and_bool_rejection(self):
    """GH-597: AutoRemediateStateStore persists atomically and rejects malformed/bool fields."""
    from lib.active_state import INTERNAL_STATE_JSON_FILES, is_state_card_filename
    from lib.gates.auto_remediate import (
        AUTO_REMEDIATE_STATE_FILENAME,
        AutoRemediateRoundRecord,
        AutoRemediateState,
        AutoRemediateStateStore,
        PendingNboRelock,
    )

    self.assertIn(AUTO_REMEDIATE_STATE_FILENAME, INTERNAL_STATE_JSON_FILES)
    self.assertFalse(is_state_card_filename(AUTO_REMEDIATE_STATE_FILENAME))

    with tempfile.TemporaryDirectory() as state_dir:
      store = AutoRemediateStateStore(state_dir)
      self.assertEqual(store.load(), AutoRemediateState())

      state = AutoRemediateState(
          rounds_used=1,
          blocker_fingerprints=("loc:verification|lib/demo.py:42",),
          applied_records=(
              AutoRemediateRoundRecord(
                  round_number=1,
                  kind="recommended_nbos",
                  item_ids=("NBO-1",),
                  fingerprints=(),
                  source_tree_sha="a" * 40,
              ),
          ),
          pending_nbo_relock=PendingNboRelock(
              source_round=1,
              source_tree_sha="a" * 40,
              applied_nbo_ids=("NBO-1",),
              remaining_nbo_ids=("NBO-2",),
          ),
      )
      store.save(state)
      loaded = store.load()
      self.assertEqual(loaded.rounds_used, 1)
      self.assertEqual(loaded.blocker_fingerprints, ("loc:verification|lib/demo.py:42",))
      self.assertIsNotNone(loaded.pending_nbo_relock)
      self.assertEqual(loaded.pending_nbo_relock.applied_nbo_ids, ("NBO-1",))

      # Bool masquerading as int fails closed (SCAR-LANG-PYTHON-DATA-0005)
      with open(store.path, "w", encoding="utf-8") as fh:
        json.dump({"roundsUsed": True, "blockerFingerprints": []}, fh)
      self.assertEqual(store.load().rounds_used, 0)

      self.assertTrue(store.clear())
      self.assertFalse(store.exists())

  def test_blocker_fingerprinting_catches_shifted_lines_without_false_positives(self):
    """GH-597: Repeated blocker detection catches exact and shifted-line repeats while allowing new blockers."""
    from lib.gates.auto_remediate import (
        compute_blocker_fingerprints,
        find_repeated_blockers,
    )

    b1 = {
        "id": "BLOCKER-1",
        "pillar": "Verification",
        "location": "lib/demo.py:42",
        "wound": "Missing negative guard check.",
        "trap": "Accepted malformed boolean input as integer.",
        "diagnostic_invariant": "Reject bool values.",
    }
    prior = compute_blocker_fingerprints(b1)

    # Shifted line number, same file & trap -> repeated!
    b1_shifted = {**b1, "location": "lib/demo.py:51"}
    self.assertEqual(find_repeated_blockers([b1_shifted], prior), ["BLOCKER-1"])

    # Same exact location with reworded trap -> repeated!
    b1_same_loc = {**b1, "trap": "Different phrasing at identical line."}
    self.assertEqual(find_repeated_blockers([b1_same_loc], prior), ["BLOCKER-1"])

    # Distinct file and trap even with reused BLOCKER-1 id -> NOT repeated!
    b2_distinct = {
        "id": "BLOCKER-1",
        "pillar": "Architecture",
        "location": "lib/other.py:10",
        "wound": "Circular import introduced.",
        "trap": "Imported workflow_gates from state_machine.",
        "diagnostic_invariant": "Keep imports acyclic.",
    }
    self.assertEqual(find_repeated_blockers([b2_distinct], prior), [])

  def test_default_off_blocks_t40_to_t30_after_promoted_blockers_and_allows_prereview(self):
    """GH-597: Default autoRemediate='off' preserves Target 42 pause gate while allowing pre-review recovery."""
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "off"},
          review_payload=_sample_critic_review(round_num=1, verdict="REJECTED"),
      )
      outcome = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      self.assertEqual(outcome.failure.code, "AUTO_REMEDIATE_DISABLED")
      self.assertEqual(outcome.failure.scar_id, "PROC-0102")
      self.assertIn("triaged-blockers", outcome.failure.reflex)

    # Pre-review T40 -> T30 without promoted 40_critic_review.json stays allowed
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir, {"autoRemediate": "off"}, review_payload=None
      )
      outcome = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertTrue(outcome.ok, msg=outcome.message)

  def test_blockers_mode_bounds_rounds_and_halts_on_exhaustion_or_repeat(self):
    """GH-597: autoRemediate='blockers' allows bounded passes and halts fail-closed at T42 when exhausted or repeated."""
    from lib.gates.auto_remediate import AutoRemediateStateStore
    from lib.gates.state_machine import advance_workflow_target_outcome

    # 1. Exhaustion after 1 round (autoRemediateMaxRounds=1)
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "blockers", "autoRemediateMaxRounds": 1},
          review_payload=_sample_critic_review(round_num=1, verdict="REJECTED"),
      )
      r1 = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertTrue(r1.ok, msg=r1.message)
      store = AutoRemediateStateStore(state_dir)
      st = store.load()
      self.assertEqual(st.rounds_used, 1)
      self.assertTrue(len(st.blocker_fingerprints) >= 1)

      # Readerboard surfaces auto-remediation summary
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as fh:
        self.assertIn("Auto-Remediation:", fh.read())

      # Simulate Round 2 returning a different blocker -> exhausted!
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T40",
                "targetName": "adversarial-review",
                "previousTarget": "T30",
                "status": "ACTIVE",
                "complete": False,
                "minReviewRound": 2,
                "reviewTreeSha": "a" * 40,
            },
            fh,
        )
      with open(
          os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            _sample_critic_review(
                round_num=2,
                verdict="REJECTED",
                blockers=[
                    {
                        "id": "BLOCKER-1",
                        "pillar": "Architecture",
                        "location": "lib/other.py:8",
                        "wound": "New wound.",
                        "trap": "New trap.",
                        "diagnostic_invariant": "New invariant.",
                    }
                ],
            ),
            fh,
        )
      r2 = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertFalse(r2.ok)
      self.assertEqual(r2.failure.code, "AUTO_REMEDIATE_ROUNDS_EXHAUSTED")
      self.assertIn("triaged-blockers", r2.failure.reflex)

    # 2. Repeated blocker halts even when autoRemediateMaxRounds=2 has budget left
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "blockers", "autoRemediateMaxRounds": 2},
          review_payload=_sample_critic_review(round_num=1, verdict="REJECTED"),
      )
      self.assertTrue(
          advance_workflow_target_outcome(
              "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
          ).ok
      )
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T40",
                "targetName": "adversarial-review",
                "previousTarget": "T30",
                "status": "ACTIVE",
                "complete": False,
                "minReviewRound": 2,
                "reviewTreeSha": "a" * 40,
            },
            fh,
        )
      with open(
          os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            _sample_critic_review(
                round_num=2,
                verdict="REJECTED",
                blockers=[
                    {
                        "id": "BLOCKER-1",
                        "pillar": "Verification",
                        "location": "lib/demo.py:49",
                        "wound": "Missing negative guard check.",
                        "trap": "Accepted malformed boolean input as integer.",
                        "diagnostic_invariant": "Reject bool values before int checks.",
                    }
                ],
            ),
            fh,
        )
      r2_rep = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertFalse(r2_rep.ok)
      self.assertEqual(r2_rep.failure.code, "AUTO_REMEDIATE_REPEATED_BLOCKER")
      self.assertIn("triaged-blockers", r2_rep.failure.reflex)

    # 3. 'blockers' mode refuses T40 -> T30 on APPROVED review with Apply NBOs
    with tempfile.TemporaryDirectory() as ws_dir:
      nbo_apply = {
          "id": "NBO-1",
          "pillar": "Architecture",
          "location": "lib/demo.py:12",
          "relationship": "Somewhat related",
          "disposition": "Apply",
          "summary": "Extract duplicated helper.",
          "recommended_action": "Move helper to shared function.",
      }
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "blockers", "autoRemediateMaxRounds": 2},
          review_payload=_sample_critic_review(
              round_num=1, verdict="APPROVED", nbos=[nbo_apply]
          ),
      )
      res_nbo = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertFalse(res_nbo.ok)
      self.assertEqual(res_nbo.failure.code, "AUTO_REMEDIATE_NBO_DISABLED")

  def test_blockers_and_recommended_nbos_mode_handles_apply_and_empty_nbos(self):
    """GH-597: Recommended NBO mode allows T40 -> T30 only when Apply NBOs exist and records pending relock."""
    from lib.gates.auto_remediate import AutoRemediateStateStore
    from lib.gates.state_machine import advance_workflow_target_outcome

    nbo_apply = {
        "id": "NBO-1",
        "pillar": "Architecture",
        "location": "lib/demo.py:12",
        "relationship": "Somewhat related",
        "disposition": "Apply",
        "summary": "Extract duplicated helper.",
        "recommended_action": "Move helper to shared function.",
    }
    nbo_defer = {
        "id": "NBO-2",
        "pillar": "Reviewer Defense",
        "location": "lib/other.py:99",
        "relationship": "Totally unrelated",
        "disposition": "Defer to issue",
        "summary": "Unrelated legacy naming.",
        "recommended_action": "Propose follow-up issue after human confirmation.",
    }

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {
              "autoRemediate": "blockers_and_recommended_nbos",
              "autoRemediateMaxRounds": 1,
              "skipCriticReauditForNboOnly": True,
          },
          review_payload=_sample_critic_review(
              round_num=1, verdict="APPROVED", nbos=[nbo_apply, nbo_defer]
          ),
      )
      res = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertTrue(res.ok, msg=res.message)
      st = AutoRemediateStateStore(state_dir).load()
      self.assertEqual(st.rounds_used, 1)
      self.assertIsNotNone(st.pending_nbo_relock)
      self.assertEqual(st.pending_nbo_relock.applied_nbo_ids, ("NBO-1",))
      self.assertEqual(st.pending_nbo_relock.remaining_nbo_ids, ("NBO-2",))

    # Zero Apply NBOs -> blocks T40 -> T30 and directs to T45
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {
              "autoRemediate": "blockers_and_recommended_nbos",
              "autoRemediateMaxRounds": 1,
          },
          review_payload=_sample_critic_review(
              round_num=1, verdict="APPROVED", nbos=[nbo_defer]
          ),
      )
      res_none = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertFalse(res_none.ok)
      self.assertEqual(res_none.failure.code, "AUTO_REMEDIATE_NO_APPLY_NBOS")
      self.assertIn("approved-review", res_none.failure.reflex)


def _init_git_repo_with_file(repo_dir: str, rel_file: str = "app.py", content: str = "x = 1\n"):
  """Initializes a minimal hermetic Git repo with one committed file."""
  import subprocess

  subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True, capture_output=True)
  subprocess.run(
      ["git", "config", "user.email", "test@example.com"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
  )
  subprocess.run(
      ["git", "config", "user.name", "Test User"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
  )
  subprocess.run(
      ["git", "config", "commit.gpgsign", "false"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
  )
  fpath = os.path.join(repo_dir, rel_file)
  with open(fpath, "w", encoding="utf-8") as fh:
    fh.write(content)
  subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True, capture_output=True)
  subprocess.run(
      ["git", "commit", "-q", "-m", "chore: init"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
  )
  tree_sha = subprocess.run(
      ["git", "rev-parse", "HEAD^{tree}"],
      cwd=repo_dir,
      check=True,
      capture_output=True,
      text=True,
  ).stdout.strip()
  return tree_sha


def _write_transcript(path: str, steps: list):
  """Writes JSONL transcript steps for hermetic PreToolUse testing."""
  with open(path, "w", encoding="utf-8") as fh:
    for idx, step in enumerate(steps):
      rec = {"step_index": idx, **step}
      fh.write(json.dumps(rec) + "\n")


class TestNboRelockAndPreToolGuards(unittest.TestCase):
  """Slice 3: Verified relock-nbo-remediation, T45 turn boundary, SCAR-PROC-0108, and read-only critic."""

  def test_relock_nbo_remediation_succeeds_and_lands_on_t45_pause_gate(self):
    """GH-597: relock-nbo-remediation re-locks approved_tree.txt and enters T45 AWAITING_DECLARATION."""
    from lib.active_state import ActiveStateStore
    from lib.gates.auto_remediate import (
        AutoRemediateStateStore,
        NboRelockRequest,
        run_relock_nbo_remediation_gate,
    )
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.gates.state_makefile import generate_state_makefile
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards.turn_boundary import read_gate_entry

    nbo_apply = {
        "id": "NBO-1",
        "pillar": "Architecture",
        "location": "app.py:1",
        "relationship": "Somewhat related",
        "disposition": "Apply",
        "summary": "Clarify constant name.",
        "recommended_action": "Rename x to value.",
    }
    with tempfile.TemporaryDirectory() as repo_dir:
      mk_text = generate_state_makefile(repo_dir)
      self.assertIn("relock-nbo-remediation:", mk_text)

      # Verify CLI --help succeeds for relock-nbo-remediation
      import io
      out_buf, err_buf = io.StringIO(), io.StringIO()
      rc_help = WorkflowGatesScript().execute(
          args=["relock-nbo-remediation", "--help"], stdout=out_buf, stderr=err_buf
      )
      self.assertEqual(rc_help, 0)
      self.assertIn("relock-nbo-remediation", out_buf.getvalue())

      tree1 = _init_git_repo_with_file(repo_dir)
      state_dir = _setup_t40_workspace(
          repo_dir,
          {
              "autoRemediate": "blockers_and_recommended_nbos",
              "autoRemediateMaxRounds": 1,
              "skipCriticReauditForNboOnly": True,
          },
          review_payload=_sample_critic_review(
              round_num=1, verdict="APPROVED", nbos=[nbo_apply]
          ),
          tree_sha=tree1,
      )
      from dataclasses import replace

      seeded_state = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(seeded_state)
      ActiveStateStore(state_dir).save(
          replace(seeded_state, supervisor_conversation_id="conv-sup-nbo")
      )
      t30_res = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=repo_dir, state_dir=state_dir
      )
      self.assertTrue(t30_res.ok, msg=t30_res.message)

      # Apply the recommended NBO edit in Target 30
      with open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("value = 1\n")

      # Negative falsification: failing static check blocks re-lock
      bad_static = run_relock_nbo_remediation_gate(
          NboRelockRequest(repo_root=repo_dir),
          regression_runner=lambda *a, **kw: (True, {"ok": True}),
          static_check_runner=lambda *a, **kw: (False, "ast-lint failed"),
      )
      self.assertFalse(bad_static.ok)
      self.assertEqual(bad_static.failure.code, "NBO_RELOCK_STATIC_CHECK_FAILED")

      # Negative falsification: failing regression blocks re-lock
      bad_reg = run_relock_nbo_remediation_gate(
          NboRelockRequest(repo_root=repo_dir),
          regression_runner=lambda *a, **kw: (
              False,
              {"scar_id": "TEST-0012", "code": "REGRESSION_FAILED", "trigger": "fail", "reflex": "fix"},
          ),
          static_check_runner=lambda *a, **kw: (True, "ok"),
      )
      self.assertFalse(bad_reg.ok)
      self.assertEqual(bad_reg.failure.code, "REGRESSION_FAILED")

      # Passing regression + static checks re-locks tree and lands on T45
      ok_res = run_relock_nbo_remediation_gate(
          NboRelockRequest(repo_root=repo_dir),
          regression_runner=lambda *a, **kw: (True, {"ok": True}),
          static_check_runner=lambda *a, **kw: (True, "ok"),
      )
      self.assertTrue(ok_res.ok, msg=str(ok_res.failure))
      new_tree = ok_res.json_payload["approvedTreeSha"]
      self.assertNotEqual(new_tree, tree1)
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8"
      ) as fh:
        self.assertEqual(fh.read().strip(), new_tree)

      active = ActiveStateStore(state_dir).load()
      self.assertEqual(active.target, "T45")
      self.assertEqual(active.review_tree_sha, new_tree)
      self.assertEqual(active.supervisor_conversation_id, "conv-sup-nbo")
      gate_entry = read_gate_entry(state_dir)
      self.assertIsNotNone(gate_entry)
      self.assertEqual(gate_entry["gate"], "T45")

      ar_state = AutoRemediateStateStore(state_dir).load()
      self.assertIsNone(ar_state.pending_nbo_relock)
      self.assertTrue(ar_state.applied_records[-1].skip_reaudit_applied)

  def test_relock_nbo_remediation_skips_duplicate_static_checks_when_receipt_includes_static(
      self,
  ):
    """GH-686: relock-nbo-remediation skips static runner only when static_checks_included=True with tree_hash."""
    from lib.gates.auto_remediate import (
        NboRelockRequest,
        run_relock_nbo_remediation_gate,
    )
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.guards.regression_gate import compute_working_tree_hash

    nbo_apply = {
        "id": "NBO-1",
        "pillar": "Architecture",
        "location": "app.py:1",
        "relationship": "Somewhat related",
        "disposition": "Apply",
        "summary": "Clarify constant name.",
        "recommended_action": "Rename x to value.",
    }
    cases = (
        ("skip_when_included_and_tree_hash", ".", ".", True, True, 0),
        ("run_when_not_included", ".", ".", False, True, 1),
        ("run_when_tree_hash_missing", ".", ".", True, False, 1),
        ("run_when_req_subproject_non_root", "backend", ".", True, True, 1),
        ("run_when_receipt_subproject_non_root", ".", "backend", True, True, 1),
    )
    for (
        label,
        req_subproject,
        receipt_subproject,
        static_included,
        include_tree_hash,
        expected_static_calls,
    ) in cases:
      with self.subTest(case=label):
        with tempfile.TemporaryDirectory() as repo_dir:
          tree1 = _init_git_repo_with_file(repo_dir)
          state_dir = _setup_t40_workspace(
              repo_dir,
              {
                  "autoRemediate": "blockers_and_recommended_nbos",
                  "autoRemediateMaxRounds": 1,
                  "skipCriticReauditForNboOnly": True,
              },
              review_payload=_sample_critic_review(
                  round_num=1, verdict="APPROVED", nbos=[nbo_apply]
              ),
              tree_sha=tree1,
          )
          t30_res = advance_workflow_target_outcome(
              "T40", "T30", workspace_dir=repo_dir, state_dir=state_dir
          )
          self.assertTrue(t30_res.ok, msg=t30_res.message)

          with open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8") as fh:
            fh.write("value = 2\n")
          live_tree = compute_working_tree_hash(repo_dir)

          reg_payload = {
              "ok": True,
              "static_checks_included": static_included,
              "subproject": receipt_subproject,
          }
          if include_tree_hash:
            reg_payload["tree_hash"] = live_tree

          static_calls = []

          def _track_static(*args, **kwargs):
            static_calls.append((args, kwargs))
            return True, "ok"

          res = run_relock_nbo_remediation_gate(
              NboRelockRequest(repo_root=repo_dir, subproject=req_subproject),
              regression_runner=lambda *a, **kw: (True, reg_payload),
              static_check_runner=_track_static,
          )
          self.assertTrue(res.ok, msg=f"{label}: {res.failure}")
          self.assertEqual(
              len(static_calls),
              expected_static_calls,
              f"{label}: expected {expected_static_calls} static call(s), got {len(static_calls)}",
          )

  def test_relock_nbo_remediation_output_and_next_action_preserve_t45_summary_parity(
      self,
  ):
    """GH-637: relock-nbo-remediation stdout and 99_next_action.md enforce full T45 parity across mirror/format modes."""
    from lib.gates.auto_remediate import (
        NboRelockRequest,
        run_relock_nbo_remediation_gate,
    )
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.review_chat_template import validate_t45_chat_response

    nbo_apply = {
        "id": "NBO-1",
        "pillar": "Architecture",
        "location": "app.py:1",
        "relationship": "Somewhat related",
        "disposition": "Apply",
        "summary": "Clarify constant name.",
        "recommended_action": "Rename x to value.",
    }
    nbo_skip = {
        "id": "NBO-2",
        "pillar": "Reviewer Defense",
        "location": "app.py:1",
        "relationship": "Totally unrelated",
        "disposition": "Skip",
        "summary": "Optional docstring phrasing.",
        "recommended_action": "Leave as is.",
    }

    cases = [
        ("list", True, [nbo_apply], "all_applied_list_mirror"),
        ("table", False, [nbo_apply, nbo_skip], "mixed_table_no_mirror"),
    ]
    for nbo_fmt, mirror_flag, nbos, label in cases:
      with self.subTest(case=label):
        with tempfile.TemporaryDirectory() as repo_dir:
          tree1 = _init_git_repo_with_file(repo_dir)
          state_dir = _setup_t40_workspace(
              repo_dir,
              {
                  "autoRemediate": "blockers_and_recommended_nbos",
                  "autoRemediateMaxRounds": 1,
                  "skipCriticReauditForNboOnly": True,
                  "nboDisplayFormat": nbo_fmt,
                  "mirrorArtifact": mirror_flag,
              },
              review_payload=_sample_critic_review(
                  round_num=1, verdict="APPROVED", nbos=nbos
              ),
              tree_sha=tree1,
          )
          t30_res = advance_workflow_target_outcome(
              "T40", "T30", workspace_dir=repo_dir, state_dir=state_dir
          )
          self.assertTrue(t30_res.ok, msg=t30_res.message)

          with open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8") as fh:
            fh.write("value = 42\n")

          ok_res = run_relock_nbo_remediation_gate(
              NboRelockRequest(repo_root=repo_dir),
              regression_runner=lambda *a, **kw: (True, {"ok": True}),
              static_check_runner=lambda *a, **kw: (True, "ok"),
          )
          self.assertTrue(ok_res.ok, msg=str(ok_res.failure))
          new_tree = ok_res.json_payload["approvedTreeSha"]

          with open(
              os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
          ) as fh:
            next_action = fh.read()

          for surface_name, text in (
              ("stdout", ok_res.text_output),
              ("99_next_action.md", next_action),
          ):
            self.assertIn("### 1. Intent", text, msg=surface_name)
            self.assertIn("### 6. Immune Defenses & Crash Antibodies", text, msg=surface_name)
            self.assertIn("40_critic_review.md", text, msg=surface_name)
            self.assertIn("### Non-Blocking Observations", text, msg=surface_name)
            self.assertIn("### Auto-Remediation Applied", text, msg=surface_name)
            self.assertIn("Round 1 recommended_nbos [NBO-1]", text, msg=surface_name)
            self.assertNotIn("Round ?", text, msg=surface_name)
            self.assertIn(new_tree[:12], text, msg=surface_name)
            self.assertIn("auto-applied", text.lower(), msg=surface_name)
            self.assertIn(f"review.nboDisplayFormat={nbo_fmt}", text, msg=surface_name)
            self.assertNotIn("COMPLETE", text, msg=surface_name)
            if mirror_flag:
              self.assertIn("<brain>/critic_review.md", text, msg=surface_name)
              self.assertNotIn("skip <brain>/critic_review.md mirroring", text, msg=surface_name)
            else:
              self.assertIn("skip <brain>/critic_review.md mirroring", text, msg=surface_name)
            if nbo_fmt == "table":
              self.assertIn("| # | Observation |", text, msg=surface_name)
            else:
              self.assertIn("1. **`NBO-1`**", text, msg=surface_name)

          # Rendered template in stdout itself satisfies Target 45 validator
          val = validate_t45_chat_response(
              ok_res.text_output, nbo_display_format=nbo_fmt, has_nbos=True
          )
          self.assertTrue(val.valid, msg=f"{label}: {val.errors}")

  def test_t40_to_t30_and_post_remediation_approved_review_emit_parity_guidance(
      self,
  ):
    """GH-637: T40 -> T30 emits non-pausing Round N summary guidance and post-remediation T45 appends Auto-Remediation Applied."""
    from lib.gates.state_machine import advance_workflow_target_outcome

    # 1. REJECTED blockers T40 -> T30 -> Round 2 APPROVED -> T45
    with tempfile.TemporaryDirectory() as repo_dir:
      tree1 = _init_git_repo_with_file(repo_dir)
      state_dir = _setup_t40_workspace(
          repo_dir,
          {
              "autoRemediate": "blockers",
              "autoRemediateMaxRounds": 1,
              "nboDisplayFormat": "table",
              "mirrorArtifact": False,
          },
          review_payload=_sample_critic_review(
              round_num=1, verdict="REJECTED"
          ),
          tree_sha=tree1,
      )
      t30_res = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=repo_dir, state_dir=state_dir
      )
      self.assertTrue(t30_res.ok, msg=t30_res.message)
      self.assertIn("Round 1", t30_res.message)
      self.assertIn("BLOCKER-1", t30_res.message)
      self.assertIn("### 1. Blocker Manifest", t30_res.message)
      self.assertIn("without pausing", t30_res.message.lower())
      self.assertNotIn("stop tool calls", t30_res.message.lower())

      # Simulate Round 2 APPROVED with 0 NBOs entering T45 via approved-review
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T40",
                "targetName": "adversarial-review",
                "previousTarget": "T30",
                "status": "ACTIVE",
                "complete": False,
                "minReviewRound": 2,
                "reviewTreeSha": tree1,
            },
            fh,
        )
      with open(
          os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            _sample_critic_review(round_num=2, verdict="APPROVED", nbos=[]),
            fh,
        )
      t45_res = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0},
          workspace_dir=repo_dir,
          state_dir=state_dir,
      )
      self.assertTrue(t45_res.ok, msg=t45_res.message)
      self.assertIn("### 1. Intent", t45_res.message)
      self.assertIn("### Auto-Remediation Applied", t45_res.message)
      self.assertIn("Round 1 blockers [BLOCKER-1]", t45_res.message)
      self.assertNotIn("Round ?", t45_res.message)
      self.assertIn("BLOCKER-1", t45_res.message)
      self.assertIn("skip <brain>/critic_review.md mirroring", t45_res.message)

    # 2. APPROVED Apply NBOs T40 -> T30 emits Six Pillars + NBO summary guidance without pausing,
    # and under skipCriticReauditForNboOnly=False a fresh Round 2 NBO-1 is NOT annotated auto-applied
    nbo_apply = {
        "id": "NBO-1",
        "pillar": "Architecture",
        "location": "app.py:1",
        "relationship": "Somewhat related",
        "disposition": "Apply",
        "summary": "Clarify constant name.",
        "recommended_action": "Rename x to value.",
    }
    nbo_round2 = {
        "id": "NBO-1",
        "pillar": "Reviewer Defense",
        "location": "app.py:2",
        "relationship": "Totally unrelated",
        "disposition": "Skip",
        "summary": "Fresh Round 2 NBO not auto-applied.",
        "recommended_action": "Skip.",
    }
    with tempfile.TemporaryDirectory() as repo_dir:
      tree1 = _init_git_repo_with_file(repo_dir)
      state_dir = _setup_t40_workspace(
          repo_dir,
          {
              "autoRemediate": "blockers_and_recommended_nbos",
              "autoRemediateMaxRounds": 1,
              "skipCriticReauditForNboOnly": False,
              "nboDisplayFormat": "list",
              "mirrorArtifact": True,
          },
          review_payload=_sample_critic_review(
              round_num=1, verdict="APPROVED", nbos=[nbo_apply]
          ),
          tree_sha=tree1,
      )
      t30_nbo = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=repo_dir, state_dir=state_dir
      )
      self.assertTrue(t30_nbo.ok, msg=t30_nbo.message)
      self.assertIn("Round 1", t30_nbo.message)
      self.assertIn("NBO-1", t30_nbo.message)
      self.assertIn("### 1. Intent", t30_nbo.message)
      self.assertIn("### Non-Blocking Observations", t30_nbo.message)
      self.assertIn("without pausing", t30_nbo.message.lower())
      self.assertNotIn("stop tool calls", t30_nbo.message.lower())
      self.assertNotIn("/artifact", t30_nbo.message)

      # Round 2 APPROVED critic re-audit reports a fresh unapplied NBO-1 -> T45
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T40",
                "targetName": "adversarial-review",
                "previousTarget": "T30",
                "status": "ACTIVE",
                "complete": False,
                "minReviewRound": 2,
                "reviewTreeSha": tree1,
            },
            fh,
        )
      with open(
          os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            _sample_critic_review(
                round_num=2, verdict="APPROVED", nbos=[nbo_round2]
            ),
            fh,
        )
      t45_r2 = advance_workflow_target_outcome(
          "T40",
          "T45",
          evidence={"blockersCount": 0},
          workspace_dir=repo_dir,
          state_dir=state_dir,
      )
      self.assertTrue(t45_r2.ok, msg=t45_r2.message)
      self.assertIn("### Auto-Remediation Applied", t45_r2.message)
      self.assertIn("Round 1 recommended_nbos [NBO-1]", t45_r2.message)
      self.assertNotIn("Round ?", t45_r2.message)
      nbo_section = t45_r2.message.split("### Auto-Remediation Applied", 1)[0]
      self.assertNotIn("auto-applied", nbo_section.lower())

  def test_relock_nbo_remediation_fails_closed_when_disabled_or_after_blockers(self):
    """GH-597: relock-nbo-remediation fails closed if disabled, no pending snapshot, or review REJECTED."""
    from lib.gates.auto_remediate import (
        NboRelockRequest,
        run_relock_nbo_remediation_gate,
    )
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as repo_dir:
      tree1 = _init_git_repo_with_file(repo_dir)
      state_dir = _setup_t40_workspace(
          repo_dir,
          {
              "autoRemediate": "blockers_and_recommended_nbos",
              "skipCriticReauditForNboOnly": False,
          },
          review_payload=_sample_critic_review(round_num=1, verdict="APPROVED"),
          tree_sha=tree1,
      )
      res_off = run_relock_nbo_remediation_gate(NboRelockRequest(repo_root=repo_dir))
      self.assertFalse(res_off.ok)
      self.assertEqual(res_off.failure.code, "NBO_RELOCK_NOT_ENABLED")

    # After a BLOCKER pass (not NBO-only), no pending_nbo_relock exists -> fail closed!
    with tempfile.TemporaryDirectory() as repo_dir:
      tree1 = _init_git_repo_with_file(repo_dir)
      state_dir = _setup_t40_workspace(
          repo_dir,
          {
              "autoRemediate": "blockers_and_recommended_nbos",
              "skipCriticReauditForNboOnly": True,
          },
          review_payload=_sample_critic_review(round_num=1, verdict="REJECTED"),
          tree_sha=tree1,
      )
      self.assertTrue(
          advance_workflow_target_outcome(
              "T40", "T30", workspace_dir=repo_dir, state_dir=state_dir
          ).ok
      )
      res_blk = run_relock_nbo_remediation_gate(NboRelockRequest(repo_root=repo_dir))
      self.assertFalse(res_blk.ok)
      self.assertEqual(res_blk.failure.code, "NBO_RELOCK_NO_PENDING_STATE")

  def test_pre_tool_guard_enforces_t45_pause_gate_after_relock_nbo_remediation(self):
    """GH-597: PreToolUse treats relock-nbo-remediation as T45 entry and blocks same-turn T45 -> T50."""
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      tr_path = os.path.join(ws_dir, "transcript.jsonl")

      # 1. Bundling relock-nbo-remediation && commit APPROVED=1 is denied immediately
      bundle_dec = evaluate_tool_call(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile relock-nbo-remediation"
                          " && make -f .workflow/state/Makefile commit APPROVED=1"
                      )
                  },
              },
          }
      )
      self.assertEqual(bundle_dec["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", bundle_dec["reason"])

      # 2. Same-turn exit T45 -> T50 after relock-nbo-remediation without human USER_INPUT is denied
      _write_transcript(
          tr_path,
          [
              {"type": "USER_INPUT", "content": "Approved plan."},
              {
                  "type": "PLANNER_RESPONSE",
                  "content": "Re-locking NBO remediation.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": "make -f .workflow/state/Makefile relock-nbo-remediation"
                          },
                      }
                  ],
              },
          ],
      )
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T45",
                "targetName": "approved-review",
                "previousTarget": "T40",
                "status": "ACTIVE",
                "complete": False,
            },
            fh,
        )
      same_turn_dec = evaluate_tool_call(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "make -f .workflow/state/Makefile commit APPROVED=1"
                  },
              },
          }
      )
      self.assertEqual(same_turn_dec["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", same_turn_dec["reason"])

  def test_pre_tool_guard_and_transcript_audit_validate_relock_t45_parity(self):
    """GH-637: PreToolUse and transcript_audit validate relock-nbo-remediation T45 identically to approved-review."""
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.transcript_audit import (
        audit_transcripts,
        extract_review_chat_template_checks,
    )

    nbo_apply = {
        "id": "NBO-1",
        "pillar": "Architecture",
        "location": "app.py:1",
        "relationship": "Somewhat related",
        "disposition": "Apply",
        "summary": "Clarify constant name.",
        "recommended_action": "Rename x to value.",
    }
    nbo_skip = {
        "id": "NBO-2",
        "pillar": "Reviewer Defense",
        "location": "app.py:2",
        "relationship": "Totally unrelated",
        "disposition": "Skip",
        "summary": "Optional docstring wording.",
        "recommended_action": "Skip for now.",
    }

    six_pillars = (
        "Full review: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md).\n\n"
        "### 1. Intent\nDiff matches ticket scope.\n\n"
        "### 2. Verification\nHermetic tests verify all branches.\n\n"
        "### 3. Architecture\nLeaf boundaries stay intact.\n\n"
        "### 4. Blast Radius\nNo sibling regressions observed.\n\n"
        "### 5. Reviewer Defense\nTrade-offs are documented.\n\n"
        "### 6. Immune Defenses & Crash Antibodies\nScars checked and clean.\n\n"
    )
    auto_applied_footer = (
        "\n### Auto-Remediation Applied\n\n"
        "- **Applied Passes**: Round 1 recommended_nbos [NBO-1] (NBO-only re-lock)\n"
        "- **Verification**: `verify-regression` and `make test-static` passed.\n"
        "- **Updated Tree Hash (`approved_tree.txt`)**: `abcdef123456`\n"
    )
    valid_list_all_applied = (
        six_pillars
        + "### Non-Blocking Observations (SCAR-PROC-0108)\n\n"
        + "1. **`NBO-1`** (`Architecture`, `app.py:1`)\n"
        + "   - **Observation**: Constant name was unclear.\n"
        + "   - **Impact & Rationale**: Low risk rename improves clarity.\n"
        + "   - **Scope Relationship**: `Somewhat related`\n"
        + "   - **Proposed Disposition**: `Apply` (auto-applied) - Renamed x to value in Target 30.\n"
        + auto_applied_footer
    )
    valid_table_mixed = (
        six_pillars
        + "### Non-Blocking Observations (SCAR-PROC-0108)\n\n"
        + "| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |\n"
        + "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
        + "| `NBO-1` | Constant name was unclear. | `app.py:1` | Low risk rename. | `Somewhat related` | `Apply` (auto-applied) - Renamed x to value. |\n"
        + "| `NBO-2` | Optional docstring wording. | `app.py:2` | Negligible risk. | `Totally unrelated` | `Skip` - Remaining for human decision. |\n"
        + auto_applied_footer
    )
    abbreviated_bad = (
        "Applied remediations: NBO-1. Remaining NBOs: None. Tree hash: abcdef123456."
    )
    omitted_nbo_bad = (
        six_pillars
        + "### Non-Blocking Observations (SCAR-PROC-0108)\n\n- None.\n"
        + auto_applied_footer
    )

    scenarios = [
        ("all_applied_list", "list", [nbo_apply], valid_list_all_applied, abbreviated_bad),
        ("all_applied_list_none_nbo", "list", [nbo_apply], valid_list_all_applied, omitted_nbo_bad),
        ("mixed_table", "table", [nbo_apply, nbo_skip], valid_table_mixed, valid_list_all_applied),
    ]
    for label, nbo_fmt, nbos, good_chat, bad_chat in scenarios:
      with self.subTest(case=label):
        with tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir, exist_ok=True)
          with open(
              os.path.join(ws_dir, ".workflow", "config.json"),
              "w",
              encoding="utf-8",
          ) as fh:
            json.dump(
                {
                    "review": {
                        "autoRemediate": "blockers_and_recommended_nbos",
                        "skipCriticReauditForNboOnly": True,
                        "nboDisplayFormat": nbo_fmt,
                    }
                },
                fh,
            )
          with open(
              os.path.join(state_dir, "active_target.json"),
              "w",
              encoding="utf-8",
          ) as fh:
            json.dump(
                {
                    "target": "T45",
                    "targetName": "approved-review",
                    "previousTarget": "T40",
                    "status": "ACTIVE",
                    "complete": False,
                },
                fh,
            )
          with open(
              os.path.join(state_dir, "40_critic_review.json"),
              "w",
              encoding="utf-8",
          ) as fh:
            json.dump(
                _sample_critic_review(round_num=1, verdict="APPROVED", nbos=nbos),
                fh,
            )

          tr_path = os.path.join(ws_dir, "transcript.jsonl")

          # 1. Non-conforming presentation after relock-nbo-remediation fails both PreToolUse and audit
          _write_transcript(
              tr_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Approved plan."},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "",
                      "tool_calls": [
                          {
                              "name": "run_command",
                              "args": {
                                  "CommandLine": "make -f .workflow/state/Makefile relock-nbo-remediation"
                              },
                          }
                      ],
                  },
                  {
                      "step_index": 3,
                      "type": "GENERIC",
                      "content": "Command exited with code 2.\nBLOCKED: NBO_RELOCK_STATIC_CHECK_FAILED",
                  },
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "content": "",
                      "tool_calls": [
                          {
                              "name": "run_command",
                              "args": {
                                  "CommandLine": "make -f .workflow/state/Makefile relock-nbo-remediation"
                              },
                          }
                      ],
                  },
                  {
                      "step_index": 5,
                      "type": "GENERIC",
                      "content": "Command exited with code 0.\nSUCCESS: Verified NBO-only auto-remediation [NBO-1].",
                  },
                  {
                      "step_index": 6,
                      "type": "PLANNER_RESPONSE",
                      "content": bad_chat,
                      "tool_calls": [],
                  },
                  {"step_index": 7, "type": "USER_INPUT", "content": "Approved."},
              ],
          )
          deny_dec = evaluate_tool_call(
              {
                  "workspacePaths": [ws_dir],
                  "transcriptPath": tr_path,
                  "toolCall": {
                      "name": "run_command",
                      "args": {
                          "CommandLine": "make -f .workflow/state/Makefile commit APPROVED=1"
                      },
                  },
              }
          )
          self.assertEqual(deny_dec["decision"], "deny", msg=deny_dec)
          self.assertIn("REVIEW_CHAT_TEMPLATE_VIOLATION", deny_dec["reason"])

          bad_checks = extract_review_chat_template_checks(
              tr_path, nbo_display_format=nbo_fmt, state_dir=state_dir
          )
          self.assertEqual(len(bad_checks), 1, msg=bad_checks)
          self.assertEqual(bad_checks[0].target, "T45")
          self.assertEqual(bad_checks[0].entry_step_index, 4)
          self.assertFalse(bad_checks[0].valid, msg=bad_checks)

          # 2. Conforming presentation passes both PreToolUse and audit_transcripts
          _write_transcript(
              tr_path,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Approved plan."},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "",
                      "tool_calls": [
                          {
                              "name": "run_command",
                              "args": {
                                  "CommandLine": "make -f .workflow/state/Makefile relock-nbo-remediation"
                              },
                          }
                      ],
                  },
                  {
                      "step_index": 3,
                      "type": "GENERIC",
                      "content": "Command exited with code 0.\nSUCCESS: Verified NBO-only auto-remediation [NBO-1].",
                  },
                  {
                      "step_index": 4,
                      "type": "PLANNER_RESPONSE",
                      "content": good_chat,
                      "tool_calls": [],
                  },
                  {"step_index": 5, "type": "USER_INPUT", "content": "Approved."},
              ],
          )
          allow_dec = evaluate_tool_call(
              {
                  "workspacePaths": [ws_dir],
                  "transcriptPath": tr_path,
                  "toolCall": {
                      "name": "run_command",
                      "args": {
                          "CommandLine": "make -f .workflow/state/Makefile commit APPROVED=1"
                      },
                  },
              }
          )
          self.assertEqual(allow_dec["decision"], "allow", msg=allow_dec)

          report = audit_transcripts(
              tr_path,
              include_review_templates=True,
              nbo_display_format=nbo_fmt,
              state_dir=state_dir,
          )
          self.assertIsNotNone(report.review_chat_templates)
          assert report.review_chat_templates is not None
          self.assertEqual(report.review_chat_templates.total_checked, 1)
          self.assertEqual(report.review_chat_templates.conforming, 1)
          self.assertEqual(report.review_chat_templates.violations, 0)

  def test_scar_proc_108_blocks_automatic_gh_issue_create_during_review_remediation(self):
    """GH-597: SCAR-PROC-0108 denies autonomous gh issue create during review/remediation and force-asks otherwise."""
    from lib.guards.git_safety import classify_git_tokens, evaluate_git_safety
    from lib.guards.pre_tool_guard import evaluate_tool_call

    verdict = classify_git_tokens(
        ["gh", "issue", "create", "--title", "NBO-2 cleanup", "--body", "details"]
    )
    self.assertEqual(verdict.decision, "force_ask")
    self.assertEqual(verdict.rule, "gh_issue_create")

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "blockers_and_recommended_nbos"},
          review_payload=_sample_critic_review(round_num=1, verdict="APPROVED"),
      )
      safe, mcp_reason = evaluate_git_safety(
          "gh issue create --title 'NBO-2' --body 'follow-up'",
          state_dir=state_dir,
      )
      self.assertTrue(safe)
      self.assertIn("SCAR-PROC-0108", mcp_reason)
      tr_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_transcript(
          tr_path,
          [
              {"type": "USER_INPUT", "content": "Proceed with plan."},
              {
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering Target 40.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": "make -f .workflow/state/Makefile adversarial-review"
                          },
                      }
                  ],
              },
          ],
      )
      deny_dec = evaluate_tool_call(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "gh issue create --title 'Deferred NBO' --body 'body'"
                  },
              },
          }
      )
      self.assertEqual(deny_dec["decision"], "deny")
      self.assertIn("SCAR-PROC-0108", deny_dec["reason"])
      self.assertIn("AUTONOMOUS_ISSUE_CREATION_BLOCKED", deny_dec["reason"])

      # Outside autonomous review turn (e.g. after human reply at T90) -> force_ask, never allow
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T90",
                "targetName": "finish",
                "previousTarget": "T80",
                "status": "ACTIVE",
                "complete": False,
            },
            fh,
        )
      ask_dec = evaluate_tool_call(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "gh issue create --title 'User requested' --body 'body'"
                  },
              },
          }
      )
      self.assertEqual(ask_dec["decision"], "force_ask")
      self.assertIn("SCAR-PROC-0108", ask_dec["reason"])

  def test_unpromoted_round_file_fails_closed_on_t40_to_t30(self):
    """GH-597 BLOCKER-1: Unpromoted 40_critic_review_round<N>.json blocks T40 -> T30 bypasses."""
    from lib.gates.auto_remediate import AutoRemediateState, AutoRemediateStateStore
    from lib.gates.state_machine import advance_workflow_target_outcome

    # 1. autoRemediate='off' with unpromoted Round 1 report must fail closed
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "off"},
          review_payload=None,
          min_review_round=1,
      )
      with open(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(_sample_critic_review(round_num=1, verdict="REJECTED"), fh)
      res = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertFalse(res.ok)
      self.assertEqual(res.failure.code, "UNPROMOTED_CRITIC_REVIEW_ROUND")
      self.assertIn("promote-review ROUND=1", res.failure.reflex)

    # 2. Exhausted Round 2 with unpromoted Round 2 report must fail closed
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "blockers", "autoRemediateMaxRounds": 1},
          review_payload=None,
          min_review_round=2,
      )
      AutoRemediateStateStore(state_dir).save(
          AutoRemediateState(rounds_used=1)
      )
      with open(
          os.path.join(state_dir, "40_critic_review_round2.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(_sample_critic_review(round_num=2, verdict="REJECTED"), fh)
      res2 = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertFalse(res2.ok)
      self.assertEqual(res2.failure.code, "UNPROMOTED_CRITIC_REVIEW_ROUND")
      self.assertIn("promote-review ROUND=2", res2.failure.reflex)

    # 3. Pre-review T40 -> T30 recovery remains allowed when only stale prior round exists
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "off"},
          review_payload=None,
          min_review_round=2,
      )
      with open(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(_sample_critic_review(round_num=1, verdict="REJECTED"), fh)
      res_pre = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertTrue(res_pre.ok, msg=res_pre.message)

  def test_state_dir_only_t40_to_t30_persists_auto_remediate_state(self):
    """GH-597 BLOCKER-3: Omitted workspace_dir without .git persists 40_auto_remediate_state.json."""
    from lib.gates.auto_remediate import AutoRemediateStateStore
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "blockers", "autoRemediateMaxRounds": 2},
          review_payload=_sample_critic_review(round_num=1, verdict="REJECTED"),
      )
      res = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir="", state_dir=state_dir
      )
      self.assertTrue(res.ok, msg=res.message)
      store = AutoRemediateStateStore(state_dir)
      self.assertTrue(store.exists())
      loaded = store.load()
      self.assertEqual(loaded.rounds_used, 1)
      self.assertGreater(len(loaded.blocker_fingerprints), 0)

  def test_corrupt_auto_remediate_state_fails_closed_to_t42(self):
    """GH-597 NBO-3: Corrupt 40_auto_remediate_state.json fails closed instead of resetting rounds_used."""
    from lib.gates.auto_remediate import AutoRemediateStateStore
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "blockers", "autoRemediateMaxRounds": 2},
          review_payload=_sample_critic_review(round_num=1, verdict="REJECTED"),
      )
      store = AutoRemediateStateStore(state_dir)
      with open(store.path, "w", encoding="utf-8") as fh:
        fh.write("{corrupt json\n")
      self.assertTrue(store.load().corrupt)
      res = advance_workflow_target_outcome(
          "T40", "T30", workspace_dir=ws_dir, state_dir=state_dir
      )
      self.assertFalse(res.ok)
      self.assertEqual(res.failure.code, "AUTO_REMEDIATE_STATE_CORRUPT")
      self.assertEqual(res.failure.target, "T42")

  def test_relock_nbo_remediation_enforces_sync_plan_drift_tree_parity_and_timeout(self):
    """GH-597 BLOCKER-4: relock-nbo-remediation fails closed on sync, plan drift, tree mismatch, and bad timeout."""
    from lib.approval_state import ApprovalStateStore, compute_file_sha256
    from lib.gates.auto_remediate import (
        NboRelockRequest,
        _default_static_check_runner,
        run_relock_nbo_remediation_gate,
    )
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.sync_state import SyncCheckpointState, SyncStateStore

    nbo_apply = {
        "id": "NBO-1",
        "pillar": "Architecture",
        "location": "app.py:1",
        "relationship": "Somewhat related",
        "disposition": "Apply",
        "summary": "Clarify constant name.",
        "recommended_action": "Rename x to value.",
    }
    with tempfile.TemporaryDirectory() as repo_dir:
      tree1 = _init_git_repo_with_file(repo_dir)
      state_dir = _setup_t40_workspace(
          repo_dir,
          {
              "autoRemediate": "blockers_and_recommended_nbos",
              "autoRemediateMaxRounds": 1,
              "skipCriticReauditForNboOnly": True,
          },
          review_payload=_sample_critic_review(
              round_num=1, verdict="APPROVED", nbos=[nbo_apply]
          ),
          tree_sha=tree1,
      )
      plan_path = os.path.join(state_dir, "20_plan.md")
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write("# Plan\nApproved content.\n")
      ApprovalStateStore(state_dir).record_plan_approval(
          compute_file_sha256(plan_path), []
      )
      self.assertTrue(
          advance_workflow_target_outcome(
              "T40", "T30", workspace_dir=repo_dir, state_dir=state_dir
          ).ok
      )

      # 1. Invalid timeout values fail closed in both gate and _default_static_check_runner
      for bad_timeout in (0, -5, float("nan"), float("inf"), True):
        bad_to_res = run_relock_nbo_remediation_gate(
            NboRelockRequest(repo_root=repo_dir, timeout_seconds=bad_timeout),
            regression_runner=lambda *a, **kw: (True, {"ok": True}),
            static_check_runner=lambda *a, **kw: (True, "ok"),
        )
        self.assertFalse(bad_to_res.ok, msg=f"timeout={bad_timeout!r} should fail")
        self.assertEqual(bad_to_res.failure.code, "NBO_RELOCK_INVALID_TIMEOUT")
        self.assertEqual(bad_to_res.failure.scar_id, "ARCH-0024")
        st_ok, st_detail = _default_static_check_runner(
            repo_dir, timeout_seconds=bad_timeout
        )
        self.assertFalse(st_ok)
        self.assertIn("timeout", st_detail.lower())

      # 2. Active pre-Target-50 sync fails closed with SYNC_IN_PROGRESS
      SyncStateStore(state_dir).save(
          SyncCheckpointState(
              active=True,
              source_target="T30",
              return_target="T30",
              upstream_ref="origin/main",
          )
      )
      sync_res = run_relock_nbo_remediation_gate(
          NboRelockRequest(repo_root=repo_dir),
          regression_runner=lambda *a, **kw: (True, {"ok": True}),
          static_check_runner=lambda *a, **kw: (True, "ok"),
      )
      self.assertFalse(sync_res.ok)
      self.assertEqual(sync_res.failure.code, "SYNC_IN_PROGRESS")
      SyncStateStore(state_dir).clear()

      # 3. Drifted 20_plan.md fails closed with PLAN_APPROVAL_DRIFT
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write("# Plan\nTampered after approval.\n")
      drift_res = run_relock_nbo_remediation_gate(
          NboRelockRequest(repo_root=repo_dir),
          regression_runner=lambda *a, **kw: (True, {"ok": True}),
          static_check_runner=lambda *a, **kw: (True, "ok"),
      )
      self.assertFalse(drift_res.ok)
      self.assertEqual(drift_res.failure.code, "PLAN_APPROVAL_DRIFT")
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write("# Plan\nApproved content.\n")

      # 4. Mismatched regression tree_hash fails closed without overwriting approved_tree.txt
      with open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("value = 2\n")
      mismatch_res = run_relock_nbo_remediation_gate(
          NboRelockRequest(repo_root=repo_dir),
          regression_runner=lambda *a, **kw: (
              True,
              {"ok": True, "tree_hash": "0" * 40},
          ),
          static_check_runner=lambda *a, **kw: (True, "ok"),
      )
      self.assertFalse(mismatch_res.ok)
      self.assertEqual(mismatch_res.failure.code, "NBO_RELOCK_TREE_HASH_MISMATCH")
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8"
      ) as fh:
        self.assertEqual(fh.read().strip(), tree1)

  def test_scar_proc_108_handles_model_picker_wakeup_and_post_compaction_t45(self):
    """GH-597 BLOCKER-2: Model-picker wakeup/T40->T30 denies gh issue create; post-compaction T45 user reply force-asks."""
    from lib.gates.auto_remediate import AutoRemediateState, AutoRemediateStateStore
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import (
        is_autonomous_review_remediation_context,
        record_gate_entry,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = _setup_t40_workspace(
          ws_dir,
          {"autoRemediate": "blockers_and_recommended_nbos"},
          review_payload=_sample_critic_review(round_num=1, verdict="APPROVED"),
      )
      tr_path = os.path.join(ws_dir, "transcript.jsonl")

      # 1. Post-T40 GH-81 model-picker human reply followed by critic SYSTEM_MESSAGE wakeup -> DENY
      _write_transcript(
          tr_path,
          [
              {"type": "USER_INPUT", "content": "Approved plan."},
              {
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering Target 40.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": "make -f .workflow/state/Makefile adversarial-review"
                          },
                      }
                  ],
              },
              {"type": "USER_INPUT", "content": "Use inherit for critic model."},
              {"type": "SYSTEM_MESSAGE", "content": "Subagent adversarial-critic finished."},
          ],
      )
      self.assertTrue(
          is_autonomous_review_remediation_context(state_dir, transcript_path=tr_path)
      )
      wakeup_dec = evaluate_tool_call(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_path,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "gh issue create --title 'NBO-2' --body 'auto'"
                  },
              },
          }
      )
      self.assertEqual(wakeup_dec["decision"], "deny")
      self.assertIn("AUTONOMOUS_ISSUE_CREATION_BLOCKED", wakeup_dec["reason"])

      # 2. Post-T40 model-picker reply followed by T40 -> T30 auto-remediation -> DENY
      AutoRemediateStateStore(state_dir).save(AutoRemediateState(rounds_used=1))
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T30",
                "targetName": "implementation-diff",
                "previousTarget": "T40",
                "status": "ACTIVE",
                "complete": False,
            },
            fh,
        )
      _write_transcript(
          tr_path,
          [
              {
                  "type": "PLANNER_RESPONSE",
                  "content": "Entering Target 40.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": "make -f .workflow/state/Makefile adversarial-review"
                          },
                      }
                  ],
              },
              {"type": "USER_INPUT", "content": "Use inherit."},
              {
                  "type": "PLANNER_RESPONSE",
                  "content": "Starting auto-remediation.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": "make -f .workflow/state/Makefile implementation-diff FROM=T40"
                          },
                      }
                  ],
              },
          ],
      )
      self.assertTrue(
          is_autonomous_review_remediation_context(state_dir, transcript_path=tr_path)
      )

      # 3. Compacted/rotated transcript at T45 with explicit human USER_INPUT after gate_entry -> force_ask
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T45",
                "targetName": "approved-review",
                "previousTarget": "T40",
                "status": "ACTIVE",
                "complete": False,
            },
            fh,
        )
      compact_tr = os.path.join(ws_dir, "compacted_transcript.jsonl")
      _write_transcript(
          compact_tr,
          [
              {"type": "PLANNER_RESPONSE", "content": "Resumed at T45."},
          ],
      )
      record_gate_entry(state_dir, "T40", "T45", transcript_path=compact_tr)
      # Same-turn before human reply -> still autonomous (deny)
      self.assertTrue(
          is_autonomous_review_remediation_context(
              state_dir, transcript_path=compact_tr
          )
      )
      # After human confirmation in the compacted transcript -> False (escalate to force_ask)
      _write_transcript(
          compact_tr,
          [
              {"type": "PLANNER_RESPONSE", "content": "Resumed at T45."},
              {"type": "USER_INPUT", "content": "Please create the follow-up issue."},
          ],
      )
      self.assertFalse(
          is_autonomous_review_remediation_context(
              state_dir, transcript_path=compact_tr
          )
      )
      post_compact_dec = evaluate_tool_call(
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": compact_tr,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "gh issue create --title 'Follow-up' --body 'Confirmed'"
                  },
              },
          }
      )
      self.assertEqual(post_compact_dec["decision"], "force_ask")

  def test_post_relock_t45_approval_cli_dispatch_and_state_cleanup(self):
    """GH-597 NBO-2 & NBO-4: Post-relock T45->T50 approval, CLI dispatch 0/2, cleanup, and CLI usage text."""
    import io
    from unittest import mock
    from lib.gates.auto_remediate import AutoRemediateState, AutoRemediateStateStore
    from lib.gates.state_machine import (
        _finalize_completed_ticket,
        advance_workflow_target_outcome,
    )
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.gates.workflow_gates_cli import parse_workflow_gates_args
    from lib.guards.pre_tool_guard import evaluate_tool_call

    nbo_apply = {
        "id": "NBO-1",
        "pillar": "Architecture",
        "location": "app.py:1",
        "relationship": "Somewhat related",
        "disposition": "Apply",
        "summary": "Clarify constant name.",
        "recommended_action": "Rename x to value.",
    }
    with tempfile.TemporaryDirectory() as repo_dir:
      tree1 = _init_git_repo_with_file(repo_dir)
      state_dir = _setup_t40_workspace(
          repo_dir,
          {
              "autoRemediate": "blockers_and_recommended_nbos",
              "autoRemediateMaxRounds": 1,
              "skipCriticReauditForNboOnly": True,
          },
          review_payload=_sample_critic_review(
              round_num=1, verdict="APPROVED", nbos=[nbo_apply]
          ),
          tree_sha=tree1,
      )
      # CLI exit 2 when called outside T30/pending state
      out_fail, err_fail = io.StringIO(), io.StringIO()
      rc_fail = WorkflowGatesScript().execute(
          args=["--repo-root", repo_dir, "relock-nbo-remediation"],
          stdout=out_fail,
          stderr=err_fail,
      )
      self.assertEqual(rc_fail, 2)

      # Enter T30 NBO pass and apply edit
      self.assertTrue(
          advance_workflow_target_outcome(
              "T40", "T30", workspace_dir=repo_dir, state_dir=state_dir
          ).ok
      )
      with open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("value = 99\n")

      tr_path = os.path.join(repo_dir, "transcript.jsonl")
      _write_transcript(
          tr_path,
          [
              {"type": "USER_INPUT", "content": "Approved plan."},
              {
                  "type": "PLANNER_RESPONSE",
                  "content": "Running relock-nbo-remediation.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": "make -f .workflow/state/Makefile relock-nbo-remediation"
                          },
                      }
                  ],
              },
          ],
      )

      # CLI exit 0 via WorkflowGatesScript().execute
      out_ok, err_ok = io.StringIO(), io.StringIO()
      with (
          mock.patch(
              "lib.guards.regression_gate.run_verify_regression",
              return_value=(True, {"ok": True}),
          ),
          mock.patch(
              "lib.gates.auto_remediate._default_static_check_runner",
              return_value=(True, "ok"),
          ),
      ):
        rc_ok = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                repo_dir,
                "relock-nbo-remediation",
                "--transcript",
                tr_path,
            ],
            stdout=out_ok,
            stderr=err_ok,
        )
      self.assertEqual(rc_ok, 0, msg=err_ok.getvalue())

      # After human approval turn at T45, T45 -> T50 passes both PreToolUse and state machine
      t45_chat = (
          "Full review: [40_critic_review.md](file:///tmp/40_critic_review.md)\n\n"
          "### 1. Intent\nIntent verified.\n\n"
          "### 2. Verification\nTests verified.\n\n"
          "### 3. Architecture\nArchitecture verified.\n\n"
          "### 4. Blast Radius\nBlast radius verified.\n\n"
          "### 5. Reviewer Defense\nDefense verified.\n\n"
          "### 6. Immune Defenses & Crash Antibodies\nDefenses verified.\n\n"
          "### Non-Blocking Observations (SCAR-PROC-0108)\n\n"
          "1. **`NBO-1`** (`Architecture`, `app.py:1`)\n"
          "   - **Observation**: Constant name was unclear.\n"
          "   - **Impact & Rationale**: Low risk rename applied.\n"
          "   - **Scope Relationship**: `Somewhat related`\n"
          "   - **Proposed Disposition**: `Apply` - Applied in Target 30.\n"
      )
      _write_transcript(
          tr_path,
          [
              {"type": "USER_INPUT", "content": "Approved plan."},
              {
                  "type": "PLANNER_RESPONSE",
                  "content": "Running relock-nbo-remediation.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {
                              "CommandLine": "make -f .workflow/state/Makefile relock-nbo-remediation"
                          },
                      }
                  ],
              },
              {"type": "PLANNER_RESPONSE", "content": t45_chat},
              {"type": "USER_INPUT", "content": "Review approved, proceed to commit."},
          ],
      )
      allow_dec = evaluate_tool_call(
          {
              "workspacePaths": [repo_dir],
              "transcriptPath": tr_path,
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "make -f .workflow/state/Makefile commit APPROVED=1"
                  },
              },
          }
      )
      self.assertEqual(allow_dec["decision"], "allow", msg=allow_dec)
      t50_res = advance_workflow_target_outcome(
          "T45",
          "T50",
          evidence={"humanReviewApproved": True, "transcriptPath": tr_path},
          workspace_dir=repo_dir,
          state_dir=state_dir,
      )
      self.assertTrue(t50_res.ok, msg=t50_res.message)

      # Cleanup of 40_auto_remediate_state.json on T10, T15, T20, and finish
      ar_store = AutoRemediateStateStore(state_dir)
      for curr_t, next_t in (("T00", "T10"), ("T10", "T15"), ("T30", "T20")):
        ar_store.save(AutoRemediateState(rounds_used=1))
        self.assertTrue(ar_store.exists())
        if next_t == "T20":
          plan_path = os.path.join(state_dir, "20_plan.md")
          with open(plan_path, "w", encoding="utf-8") as fh:
            fh.write(
                "# Plan\n"
                "## 1. Problem Statement and Root Cause Summary\nA\n"
                "## 2. BDD Discovery and Acceptance Criteria\n"
                "- Given a repo.\n"
                "- When T20 runs.\n"
                "- Then state resets.\n"
                "## 3. Target Subprojects, Planned File Edits, and Layer Posture\n"
                "### Specific Edits to Existing Files\n- `app.py`\n"
                "### New Files to Create\n- None\n"
                "### Untouched Files and Scope Quarantine\n- None\n"
                "## 4. OO Design Patterns, Module Cohesion, and Documentation Standard\nC\n"
                "## 5. Testing Strategy, Commands, and Burden-Balance Analysis\nD\n"
                "## 6. Red-Green-Refactor TDD Plan\nE\n"
                "## 7. Socratic Invariant Audit Table\n"
                "| File | Layer Role | Invariant |\n| --- | --- | --- |\n| app.py | Lib | Clean |\n"
                "## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward\nF\n"
            )
        if next_t == "T15":
          with open(
              os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
          ) as fh:
            json.dump({"ticketId": "GH-597", "title": "t", "url": "u", "branch": "main"}, fh)
        adv_clean = advance_workflow_target_outcome(
            curr_t, next_t, workspace_dir=repo_dir, state_dir=state_dir
        )
        self.assertTrue(adv_clean.ok, msg=f"{curr_t}->{next_t}: {adv_clean.message}")
        self.assertFalse(ar_store.exists(), msg=f"Should clear on {next_t}")

      ar_store.save(AutoRemediateState(rounds_used=1))
      self.assertTrue(ar_store.exists())
      _finalize_completed_ticket(state_dir, repo_dir, "T90")
      self.assertFalse(ar_store.exists(), msg="Should clear on finish")

    # NBO-4: Missing-subcommand CLI usage includes relock-nbo-remediation
    from lib.base_script import ReflexArgumentError
    with self.assertRaises(ReflexArgumentError) as ctx:
      parse_workflow_gates_args(WorkflowGatesScript(), [], _REPO_ROOT)
    self.assertIn("relock-nbo-remediation", str(ctx.exception))

    # NBO-1: review.$comment uses periods instead of semicolons
    for cfg_rel in ("default_config.json", os.path.join(".workflow", "config.json.example")):
      with open(os.path.join(_REPO_ROOT, cfg_rel), "r", encoding="utf-8") as fh:
        cfg_obj = json.load(fh)
      self.assertNotIn(";", cfg_obj["review"]["$comment"], msg=cfg_rel)

  def test_adversarial_critic_agents_remain_strictly_read_only_and_registries_synced(self):
    """GH-597: Critic agents keep zero write/edit tools and auto_remediate.py is governance-registered."""
    import ast
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import (
        GOVERNANCE_FILE_RELPATHS,
        STATE_GOVERNANCE_RELPATHS,
    )
    from lib.guards.tdd_guard import CORE_GOVERNANCE_FILES

    # 1. Antigravity adversarial-critic.md has zero write/edit/subagent tools
    critic_path = os.path.join(_REPO_ROOT, "agents", "adversarial-critic.md")
    with open(critic_path, "r", encoding="utf-8") as fh:
      critic_text = fh.read()
    frontmatter = critic_text.split("---", 2)[1]
    for forbidden_tool in (
        "write_file",
        "edit_file",
        "invoke_subagent",
        "define_subagent",
        "replace_file_content",
    ):
      self.assertNotIn(forbidden_tool, frontmatter)

    # 2. OpenCode adapter adversarial-critic.md explicitly denies edit in V2 permissions
    from tests.cross_agent_helpers import parse_opencode_permissions_frontmatter

    oc_critic = os.path.join(
        _REPO_ROOT, "adapters", "opencode", "agents", "adversarial-critic.md"
    )
    with open(oc_critic, "r", encoding="utf-8") as fh:
      oc_text = fh.read()
    oc_fm = oc_text.split("---", 2)[1]
    self.assertNotIn("tools:", oc_fm)
    self.assertIn(
        ("edit", "*", "deny"),
        parse_opencode_permissions_frontmatter(oc_text),
    )

    # 3. Governance registry parity and workflow_gates.py < 800 lines
    self.assertIn("lib/gates/auto_remediate.py", CORE_GOVERNANCE_FILES)
    self.assertIn("lib/gates/auto_remediate.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/gates/auto_remediate.py", HARNESS_INTERNAL_RELPATHS)
    self.assertIn(
        ".workflow/state/40_auto_remediate_state.json", STATE_GOVERNANCE_RELPATHS
    )

    wg_path = os.path.join(_REPO_ROOT, "lib", "gates", "workflow_gates.py")
    with open(wg_path, "r", encoding="utf-8") as fh:
      self.assertLess(sum(1 for _ in fh), 800)

    # 4. Top-level imports of lib/gates/auto_remediate.py never import workflow_gates/state_machine/turn_boundary
    ar_path = os.path.join(_REPO_ROOT, "lib", "gates", "auto_remediate.py")
    with open(ar_path, "r", encoding="utf-8") as fh:
      tree = ast.parse(fh.read(), filename=ar_path)
    for node in tree.body:
      if isinstance(node, ast.ImportFrom) and node.module:
        self.assertNotIn(
            node.module,
            {
                "lib.gates.workflow_gates",
                "lib.gates.state_machine",
                "lib.guards.turn_boundary",
            },
        )


class TestAutoRemediateDocumentationParity(unittest.TestCase):
  """Slice 4: Documentation manuals, configuration guides, SKILL.md, and API docs parity."""

  def test_docs_and_manuals_document_auto_remediate_and_fail_closed_rules(self):
    """GH-597: Manuals and configuration docs document review.autoRemediate, bounds, and SCAR-PROC-0108."""
    checks = {
        "skills/makeflow/references/04_six_pillars_adversarial_review.md": (
            "review.autoRemediate",
            "review.autoRemediateMaxRounds",
            "review.skipCriticReauditForNboOnly",
            "relock-nbo-remediation",
            "SCAR-PROC-0102",
            "SCAR-PROC-0108",
        ),
        "skills/makeflow/references/13_configuration_and_user_preferences.md": (
            "review.autoRemediate",
            "review.autoRemediateMaxRounds",
            "review.skipCriticReauditForNboOnly",
            "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE",
            "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS",
            "MAKEFILE_WORKFLOW_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY",
        ),
        "skills/makeflow/references/03_tdd_and_code_quality.md": (
            "lib/gates/auto_remediate.py",
        ),
        "skills/makeflow/SKILL.md": (
            "review.autoRemediate",
            "relock-nbo-remediation",
        ),
        "docs/configuration.md": (
            "review.autoRemediate",
            "review.autoRemediateMaxRounds",
            "review.skipCriticReauditForNboOnly",
            "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE",
            "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS",
            "MAKEFILE_WORKFLOW_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY",
        ),
    }
    for rel_path, tokens in checks.items():
      full_path = os.path.join(_REPO_ROOT, rel_path)
      with open(full_path, "r", encoding="utf-8") as fh:
        text = fh.read()
      for tok in tokens:
        self.assertIn(tok, text, msg=f"{rel_path} missing '{tok}'")

    skill_size = os.path.getsize(
        os.path.join(_REPO_ROOT, "skills", "makeflow", "SKILL.md")
    )
    self.assertLessEqual(skill_size, 24576)

    api_doc = os.path.join(
        _REPO_ROOT, "docs", "api", "lib", "gates", "auto_remediate.md"
    )
    self.assertTrue(os.path.isfile(api_doc), msg=f"Missing generated API doc {api_doc}")

  def test_docs_and_manuals_specify_report_summary_parity_under_auto_remediate(self):
    """GH-637: Workflow manuals, configuration docs, and API docs specify full chat summary parity."""
    checks = {
        "skills/makeflow/references/04_six_pillars_adversarial_review.md": (
            "Auto-Remediation Applied",
            "review.mirrorArtifact",
            "review.nboDisplayFormat",
            "without pausing",
        ),
        "skills/makeflow/SKILL.md": (
            "Auto-Remediation Applied",
            "without pausing",
        ),
        "skills/makeflow/references/13_configuration_and_user_preferences.md": (
            "Auto-Remediation Applied",
            "summary parity",
        ),
        "docs/configuration.md": (
            "Auto-Remediation Applied",
            "review.nboDisplayFormat",
            "without pausing",
        ),
        "docs/api/lib/review_chat_template.md": (
            "render_t40_auto_remediate_chat_guidance",
            "auto_remediate_records",
        ),
    }
    for rel_path, tokens in checks.items():
      full_path = os.path.join(_REPO_ROOT, rel_path)
      with open(full_path, "r", encoding="utf-8") as fh:
        text = fh.read()
      for tok in tokens:
        self.assertIn(tok, text, msg=f"{rel_path} missing '{tok}'")

    skill_size = os.path.getsize(
        os.path.join(_REPO_ROOT, "skills", "makeflow", "SKILL.md")
    )
    self.assertLessEqual(skill_size, 24576)


if __name__ == "__main__":
  unittest.main()
